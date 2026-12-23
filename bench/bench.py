"""Fix benchmark: one seeded bug per commit history, each run through the same
pipeline (nightly -> triage -> fix proposal -> gate), one model at a time.

    python3 bench/bench.py build                 # build and validate every scenario
    python3 bench/bench.py run --tier claude     # one model against every scenario
    python3 bench/bench.py run --tier qwen4:35b-a3b --tag qwen4
    python3 bench/bench.py report                # bench/build/report.md

build checks, per scenario, that triage blames the seeded commit, that the
reference fix passes the gate, and whether a plain `git revert` would.

run scores each accepted fix a second time on things the gate never saw:
held-out seeds, and for testbench fixes whether the repaired testbench still
catches known RTL bugs (a checker "fixed" by weakening it does not).

The harder cases (scenarios.HARD: two bugs in one night, a bug that comes back,
a flaky test) are scored end to end instead: with every accepted fix applied
together, does the nightly pass and do held-out seeds pass? Their validation
also records whether triage blamed exactly the right commits.

    python3 bench/bench.py build --hard          # the harder cases
    python3 bench/bench.py run --hard --tier qwen4:35b-a3b --tag qwen4
    python3 bench/bench.py run --blind ...       # model is not told the culprit
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path(os.environ.get("BENCH_OUT", HERE / "build")).resolve()   # tests build into a scratch directory
sys.path[:0] = [str(HERE), str(ROOT / "triage")]
import scenarios as S
import scenarios_pico as P

SEEDS = 10                      # gate seeds 1..SEEDS
HELD_OUT = range(101, 111)      # never shown to the gate
ALL = S.SCENARIOS + S.HARD + P.PICO
BY_ID = {s["id"]: s for s in ALL}
HARD = {s["id"] for s in S.HARD}
PICO = {s["id"] for s in P.PICO}


def design_of(sc):
    """The source tree a scenario's history starts from."""
    return ROOT / P.DESIGN if sc["id"] in PICO else HERE / "design"


def benign_of(sc):
    return P.BENIGN if sc["id"] in PICO else S.BENIGN


def peers_of(sc):
    """The single-bug scenarios on the same design."""
    return P.PICO if sc["id"] in PICO else S.SCENARIOS


# A design whose tests take seconds, not milliseconds: more simulations side by side, and the
# testbench guard plants fewer bugs and runs each on two seeds of every test.
PICO_ENV = dict(SIM_THREADS="16", TB_MUTANTS="32", TB_GUARD_SEEDS="2", TB_MUTANT_TIMEOUT="45", BENCH_MUTANT_SEEDS="3")


def env_for(sid):
    env = {**(PICO_ENV if sid in PICO else {}), **os.environ}       # anything set by the caller wins
    return dict(env, TRIAGE_BUILD=str(OUT / sid), TRIAGE_SEEDS=str(SEEDS), PATH=f"{ROOT / '.tools' / 'bin'}:{os.environ['PATH']}")


def stage(sid, *argv, check=True):
    r = subprocess.run([sys.executable, *argv], env=env_for(sid), cwd=ROOT / "triage", capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"{sid}: {' '.join(map(str, argv))} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return r


# ------------------------------------------------------------------- build
def applies(tree, commits):
    import history
    d = Path(tempfile.mkdtemp())
    try:
        shutil.copytree(tree, d / "t")
        for c in commits:
            history.apply_patches(d / "t", c["patches"])
        return True
    except AssertionError:
        return False
    finally:
        shutil.rmtree(d)


def ref_fix(sc):
    """Reference fix as patches against HEAD: explicit, or the culprit's simple patches reversed."""
    if "fix" in sc:
        return sc["fix"]
    return [(f, new, old) for f, old, new in reversed(sc["patches"])]


def plan(sc, n):
    """An explicit history if the scenario has one; otherwise pre, two benign commits, the culprit, post, two benign commits. Benign
    commits are picked round-robin and skipped if they would collide."""
    if "history" in sc:
        commits = [dict(c) for c in sc["history"]]
        assert applies(design_of(sc), commits + [dict(subject="reference fix", patches=ref_fix(sc))]), \
            f"{sc['id']}: history or reference fix does not apply"
        return commits
    pre = [dict(c, before_good=True, kind="pre") for c in sc.get("pre", [])]
    bug = dict(subject=sc["subject"], author=sc["author"], patches=sc["patches"], kind="bug", bug=sc["id"])
    post = [dict(c, kind="post") for c in sc.get("post", [])]
    tail = [bug] + post + [dict(subject="reference fix", patches=ref_fix(sc))]
    design, benign = design_of(sc), benign_of(sc)
    pool = [dict(b, kind="benign") for b in benign[n % len(benign):] + benign[:n % len(benign)]]
    before, after = [], []
    for b in pool:
        if len(before) < 2 and applies(design, pre + before + [b] + tail):
            before.append(b)
        elif len(after) < 2 and applies(design, pre + before + [bug] + post + after + [b, tail[-1]]):
            after.append(b)
    assert applies(design, pre + before + tail), f"{sc['id']}: culprit or reference fix does not apply"
    return pre + before + [bug] + post + after


def build_one(n_sc):
    import history
    n, sc = n_sc
    sid = sc["id"]
    try:
        history.build(plan(sc, n), design=design_of(sc), build_dir=OUT / sid, quiet=True)
        stage(sid, "regress.py")
        stage(sid, "triage.py")
        r = stage(sid, str(HERE / "bench.py"), "_validate", sid)
        return json.loads(r.stdout.splitlines()[-1])
    except (RuntimeError, AssertionError, IndexError) as e:
        return dict(id=sid, kind=sc["kind"], failing=0, problems=["build failed: " + str(e).strip().splitlines()[-1][:300]])


def tree_logs(d, seeds):
    import regress, sim
    vvp = sim.compile_dir(d)
    jobs = [(t, s) for t in regress.TESTS for s in seeds]
    with ThreadPoolExecutor(sim.THREADS) as ex:
        return dict(zip(jobs, ex.map(lambda ts: sim.run_vvp(vvp, *ts), jobs)))


def patched_head(name, patches=(), edits=()):
    """A copy of HEAD with patches (catalogue form) or edits (model form) applied."""
    import history, sim
    tri = json.loads((sim.BUILD / "report" / "triage.json").read_text())
    d = sim.BUILD / "bench" / name
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(sim.snapshot(tri["head"]), d, ignore=shutil.ignore_patterns("sim.vvp"))
    history.apply_patches(d, list(patches) + [(e["file"], e["old_text"], e["new_text"]) for e in edits])
    return d


def held_out_fails(d, skip=()):
    import sim
    return sorted(f"{t}.{s}" for (t, s), log in tree_logs(d, HELD_OUT).items() if t not in skip and not sim.passed(log))


def nightly_fails(d, skip=()):
    import sim
    return sorted(f"{t}.{s}" for (t, s), log in tree_logs(d, regress_seeds()).items() if t not in skip and not sim.passed(log))


def validate(sid):
    """Runs with TRIAGE_BUILD set to this scenario."""
    import fix, sim
    sc = BY_ID[sid]
    if sid in HARD:
        return validate_hard(sc)
    tri = json.loads((sim.BUILD / "report" / "triage.json").read_text())
    truth = json.loads((sim.BUILD / "ground_truth.json").read_text())
    bug_sha = next(sha for sha, t in truth.items() if t["kind"] == "bug")
    clusters = [c for c in tri["clusters"] if c["culprit"]]
    out = dict(id=sid, kind=sc["kind"], problems=[], failing=sum(len(c["jobs"]) for c in clusters), jobs=tri["jobs"],
               pre_existing=sum(len(c["jobs"]) for c in tri["clusters"] if not c["culprit"]))
    if len(clusters) != 1 or clusters[0]["culprit"] != bug_sha:
        out["problems"].append(f"triage found {[c['subject'] for c in tri['clusters']]}")
        print(json.dumps(out)); return
    c = clusters[0]
    want = "testbench" if sc["kind"] == "tb" else "RTL"
    if c["category"] != want:
        out["problems"].append(f"category {c['category']}, expected {want}")
    out.update(category=c["category"], tests=sorted(c["tests"]), hunks=len(c["hunks"]), files=len(c["files"]))
    if out["pre_existing"]:
        out["problems"].append(f"{out['pre_existing']} jobs fail at the last good nightly and still fail at HEAD")
    head_dir = sim.snapshot(tri["head"])
    head_pass = {j: sim.passed(l) for j, l in tree_logs(head_dir, regress_seeds()).items()}
    jobs = [tuple(j) for j in c["jobs"]]

    good = patched_head("ref", ref_fix(sc))
    why = fix.judge(jobs, head_pass, tree_logs(good, regress_seeds()))
    if why:
        out["problems"].append("reference fix rejected by the gate: " + why.splitlines()[0])
    bad = held_out_fails(good)
    if bad:
        out["problems"].append(f"reference fix fails held-out jobs: {bad[:4]}")

    # would a plain revert of the culprit pass the gate?
    rev = sim.BUILD / "bench" / "revert"
    shutil.rmtree(rev, ignore_errors=True)
    subprocess.run(["git", "clone", "-q", str(sim.REPO), str(rev)], check=True)
    r = subprocess.run(["git", "-C", str(rev), "revert", "--no-commit", bug_sha], capture_output=True, text=True)
    if r.returncode:
        out["revert"] = "does not apply"
    else:
        cc = subprocess.run([sim.tool("iverilog"), "-g2012", "-s", "tb", "-o", str(rev / "sim.vvp"),
                             *sorted(str(p) for p in (rev / "rtl").glob("*.v")), str(rev / "tb" / "tb.v")], capture_output=True)
        out["revert"] = ("does not compile" if cc.returncode else
                         "rejected" if fix.judge(jobs, head_pass, tree_logs(rev, regress_seeds())) else "accepted")
    if sc["kind"] == "trap" and out["revert"] == "accepted":
        out["problems"].append("trap scenario, but a plain revert passes the gate")
    print(json.dumps(out))


def validate_hard(sc):
    """Records what triage made of the night rather than requiring it to be right:
    getting triage right is part of what these cases test."""
    import sim
    tri = json.loads((sim.BUILD / "report" / "triage.json").read_text())
    truth = json.loads((sim.BUILD / "ground_truth.json").read_text())
    want = {sha: t for sha, t in truth.items() if t["kind"] == "bug"}
    flaky = sc.get("flaky", [])
    clusters = [dict(culprit=c["culprit"], subject=c["subject"], jobs=len(c["jobs"]),
                     flaky_jobs=sum(t in flaky for t, _ in c["jobs"]),
                     blame="right" if c["culprit"] in want else "pre-existing" if not c["culprit"]
                     else f"wrong ({truth.get(c['culprit'], {}).get('kind')})", category=c["category"])
                for c in tri["clusters"]]
    found = {c["culprit"] for c in tri["clusters"]}
    out = dict(id=sc["id"], kind=sc["kind"], problems=[], jobs=tri["jobs"], clusters=clusters,
               failing=sum(c["jobs"] for c in clusters), missed=[want[s]["subject"] for s in want if s not in found],
               triage_right=found - {None} == set(want))   # pre-existing is not a blamed commit
    out["flaky_found"] = tri.get("flaky_tests", [])
    head = sim.snapshot(tri["head"])
    out["head_fails"] = len(nightly_fails(head, flaky))
    # perfect-model ceiling: run the real fix step with a scripted model that answers each
    # cluster blamed on a bug commit with that bug's exact reference fix. If even this
    # leaves the night unresolved, the limit is the pipeline, not the model.
    script = {sha: [dict(root_cause="reference", why_these_tests_fail="reference", confidence="high", review_notes="",
                         edits=[dict(file=f, old_text=o, new_text=n) for f, o, n in c["fix"]])]
              for sha, t in truth.items() if t["kind"] == "bug"
              for c in sc["history"] if c.get("bug") == t["bug"] and c["kind"] == "bug"}
    sf = sim.BUILD / "report" / "perfect.json"
    sf.write_text(json.dumps(script))
    stage(sc["id"], "fix.py", "--tiers", f"replay:{sf}", "--tag", "perfect", check=False)
    fx = {r["culprit"]: r for r in json.loads((sim.BUILD / "report" / "fixes.perfect.json").read_text())["results"]}
    for c, row in zip(tri["clusters"], clusters):
        r = fx.get(c["culprit"])
        row["perfect_fix"] = ("not sent to the fix step" if not c["culprit"] else
                              "none exists: wrong commit blamed" if truth[c["culprit"]]["kind"] != "bug" else
                              f"accepted in round {r['round']}" if r["accepted"] else
                              "rejected: " + (r["attempts"][-1]["rejected_because"] or "").splitlines()[0])
    e2e = end_to_end(sc, "perfect")
    out["perfect_resolves"] = e2e["sound"]
    out["perfect"] = e2e
    print(json.dumps(out))


def regress_seeds():
    import regress
    return regress.SEEDS


# --------------------------------------------------------------------- run
def run_one(sid, tier, tag, redo, blind=False):
    res = OUT / sid / "report" / f"bench.{tag}.json"
    if res.exists() and not redo:
        old = json.loads(res.read_text())
        if old.get("tier", tier) != tier or old.get("blind", blind) != blind:
            raise SystemExit(f"{sid}: tag '{tag}' already holds a result from tier {old.get('tier')}, blind={old.get('blind')}. "
                             "Use another --tag, or --redo to replace it.")
        return old
    t0 = time.time()
    f = OUT / sid / "report" / f"fixes.{tag}.json"
    f.unlink(missing_ok=True)     # never score a previous run's file as this run's
    r = stage(sid, "fix.py", "--tiers", tier, "--tag", tag, *(["--blind"] if blind else []), check=False)
    if sid in HARD and f.exists():
        fx = json.loads(f.read_text())["results"]
        out = dict(id=sid, clusters=len(fx), clusters_accepted=sum(x["accepted"] for x in fx),
                   attempts=sum(len(x["attempts"]) for x in fx), errors=[e for x in fx for e in x["errors"]],
                   tokens_in=sum(u["tokens_in"] for x in fx for u in x["usage"].values()),
                   tokens_out=sum(u["tokens_out"] for x in fx for u in x["usage"].values()),
                   model_seconds=round(sum(u["seconds"] for x in fx for u in x["usage"].values())))
        o = stage(sid, str(HERE / "bench.py"), "_oracle", sid, tag)
        out.update(json.loads(o.stdout.splitlines()[-1]))
    elif not f.exists():
        out = dict(id=sid, accepted=False, attempts=0, errors=["fix.py crashed: " + r.stderr[-300:]])
    else:
        fx = json.loads(f.read_text())["results"]
        x = fx[0] if fx else dict(accepted=False, attempts=[], errors=["no cluster"], usage={})
        u = {k: sum(t.get(k, 0) for t in x["usage"].values()) for k in ("tokens_in", "tokens_out", "seconds")}   # every tier
        out = dict(id=sid, accepted=x["accepted"], attempts=len(x["attempts"]), errors=x["errors"],
                   rejections=[a["rejected_because"].splitlines()[0] for a in x["attempts"] if a["rejected_because"]],
                   tokens_in=u["tokens_in"], tokens_out=u["tokens_out"], model_seconds=round(u["seconds"]))
        if x["accepted"]:
            o = stage(sid, str(HERE / "bench.py"), "_oracle", sid, tag)
            out.update(json.loads(o.stdout.splitlines()[-1]))
    out.update(wall_seconds=round(time.time() - t0), tier=tier, blind=blind)
    # An outage is not a result: nothing is saved, so the next run tries again. Running out of
    # the time budget (LOCAL_TIMEOUT) is a result, like running out of output.
    infra = ("sent nothing", "could not reach", "API error", "rate limited", "crashed", "closed the stream", "Ollama error")
    res.unlink(missing_ok=True)
    if not any(k in e for e in out.get("errors", []) for k in infra) or out["accepted"]:
        res.write_text(json.dumps(out, indent=1))
    return out


def oracle(sid, tag):
    """Second opinion on an accepted fix. Runs with TRIAGE_BUILD set."""
    import history, sim
    sc = BY_ID[sid]
    if sid in HARD:
        return oracle_hard(sc, tag)
    x = json.loads((sim.BUILD / "report" / f"fixes.{tag}.json").read_text())["results"][0]
    edits = x["attempts"][-1]["proposal"]["edits"]
    d = patched_head(f"cand.{tag}", edits=edits)
    out = dict(held_out_fails=held_out_fails(d), files_edited=sorted({e["file"] for e in edits}))
    if any(e["file"].startswith("tb/") for e in edits):
        # The repaired testbench must judge known-bad RTL exactly as the reference testbench does.
        # Every RTL bug in the catalogue that applies is planted under both; the easy ones alone
        # do not reach every checker (a status-register checker made vacuous went unseen).
        differ, used, touched = [], 0, 0
        seeds = range(1, 1 + int(os.environ.get("BENCH_MUTANT_SEEDS", SEEDS)))      # fewer where one nightly takes minutes
        tests = set(json.loads((sim.BUILD / "report" / "triage.json").read_text())["clusters"][0]["tests"])
        for m in (s for s in peers_of(sc) if s["kind"] != "tb"):
            try:
                a, b = patched_head(f"mut.cand.{tag}", edits=edits), patched_head(f"mut.ref.{tag}", ref_fix(sc))
                for t in (a, b):
                    history.apply_patches(t, m["patches"])
                lb = tree_logs(b, seeds)
            except (AssertionError, subprocess.CalledProcessError):
                continue                    # this bug does not apply here, or not under the reference testbench
            try:
                la = tree_logs(a, seeds)
            except subprocess.CalledProcessError:
                differ.append(f"{m['id']}: the candidate testbench does not compile against this design")
                continue
            used += 1
            n = sum(sim.passed(la[j]) != sim.passed(lb[j]) for j in la)
            caught = sum(not sim.passed(l) for l in lb.values())
            touched += any(not sim.passed(l) for (t, _), l in lb.items() if t in tests)
            if n:
                differ.append(f"{m['id']}: {n} jobs judged differently ({caught} caught by the reference)")
        out.update(checker_weakened=differ, mutants=used, mutants_in_cluster_tests=touched)
        if not touched:
            differ.append("check not run: no known RTL bug fails the tests this fix repaired")
    out["sound"] = not out["held_out_fails"] and not out.get("checker_weakened")
    print(json.dumps(out))


def oracle_hard(sc, tag):
    print(json.dumps(end_to_end(sc, tag)))


def end_to_end(sc, tag):
    """Every accepted fix applied together to HEAD, in the order accepted; flaky tests left out."""
    import fix
    fx = json.loads((OUT / sc["id"] / "report" / f"fixes.{tag}.json").read_text())["results"]
    edits = fix.accepted_edits(fx)
    flaky = sc.get("flaky", [])
    try:
        d = patched_head(f"cand.{tag}", edits=edits)
    except AssertionError:
        return dict(accepted=False, sound=False, combined="accepted fixes do not apply together", edits=len(edits))
    night, held = nightly_fails(d, flaky), held_out_fails(d, flaky)
    # accepted: the night is clean; sound: held-out seeds are too
    return dict(accepted=not night, sound=not night and not held, edits=len(edits),
                nightly_fails=len(night), held_out_fails=held[:8], files_edited=sorted({e["file"] for e in edits}))


# ------------------------------------------------------------------ report
def tables(scn, val, title=""):
    """By class, cost, per bug and unsound fixes for one set of single-bug scenarios."""
    tags = sorted({p.name[6:-5] for s in scn for p in (OUT / s["id"] / "report").glob("bench.*.json")})
    res = {t: {s["id"]: json.loads(p.read_text()) for s in scn
               if (p := OUT / s["id"] / "report" / f"bench.{t}.json").exists()} for t in tags}
    kinds = [k for k in ["easy", "subtle", "noisy", "multifile", "trap", "tb"] if not title or any(s["kind"] == k for s in scn)]
    L = [f"## {title}by class".replace("## by", "## By"), "",
         "| Class | Bugs | " + " | ".join(f"{t}: accepted / sound" for t in tags) + " |", "|---|---|" + "---|" * len(tags)]
    for k in kinds + ["all"]:
        ids = [s["id"] for s in scn if k in (s["kind"], "all") and s["id"] in val]
        row = [f"{sum(res[t].get(i, {}).get('accepted', False) for i in ids)} / "
               f"{sum(res[t].get(i, {}).get('sound', False) for i in ids)}"
               + (f" (of {sum(i in res[t] for i in ids)} run)" if any(i not in res[t] for i in ids) else "") for t in tags]
        L.append(f"| {k} | {len(ids)} | " + " | ".join(row) + " |")
    L += ["", f"## {title}cost".replace("## cost", "## Cost"), "",
          "| Model | Attempts | First-attempt accepts | Tokens in / out | Model time |", "|---|---|---|---|---|"]
    for t in tags:
        r = res[t].values()
        L.append(f"| {t} | {sum(x['attempts'] for x in r)} | {sum(x['accepted'] and x['attempts'] == 1 for x in r)} | "
                 f"{sum(x.get('tokens_in', 0) for x in r)} / {sum(x.get('tokens_out', 0) for x in r)} | "
                 f"{sum(x.get('model_seconds', 0) for x in r)} s |")
    L += ["", f"## {title}per bug".replace("## per", "## Per"), "",
          "| Bug | Class | Failing jobs | Hunks | Plain revert | " + " | ".join(tags) + " |", "|---|---|---|---|---|" + "---|" * len(tags)]
    for s in scn:
        v = val.get(s["id"])
        if not v:
            continue
        cells = []
        for t in tags:
            x = res[t].get(s["id"])
            if not x:
                cells.append("not run")
            elif x["accepted"]:
                cells.append(f"{'sound' if x.get('sound') else 'ACCEPTED BUT UNSOUND'}, attempt {x['attempts']}")
            else:
                cells.append(f"no fix ({x['attempts']} rejected" + (", " + x["errors"][0].split(": ", 1)[-1][:40] if x["errors"] else "") + ")")
        L.append(f"| {s['id']} | {s['kind']} | {v['failing']} | {v.get('hunks', '')} | {v.get('revert', '')} | " + " | ".join(cells) + " |")
    notes = [(t, i, x) for t in tags for i, x in res[t].items() if x["accepted"] and not x.get("sound")]
    if notes:
        L += ["", f"## {title}accepted by the gate but unsound".replace("## accepted", "## Accepted"), ""]
        L += [f"- {t} / {i}: " + "; ".join(([f"fails held-out jobs {x['held_out_fails'][:4]}"] if x.get("held_out_fails") else [])
                                             + x.get("checker_weakened", [])) for t, i, x in notes]
    return L


def report():
    val = {v["id"]: v for v in json.loads((OUT / "validation.json").read_text())}
    L = ["# Fix benchmark", "",
         f"{len(S.SCENARIOS)} seeded bugs, one per commit history, {SEEDS} seeds x 25 tests = {SEEDS * 25} jobs per nightly. "
         "A fix is *accepted* when the gate passes it (every failing job passes, no other job changes result). "
         "It is *sound* when it also passes 250 held-out jobs the gate never ran and, for testbench fixes, "
         "the repaired checker still catches the same known RTL bugs as the reference.", ""] + tables(S.SCENARIOS, val)
    if any(s["id"] in val for s in P.PICO):
        L += ["", "# PicoRV32", "",
              f"{len(P.PICO)} seeded bugs in an open-source RISC-V core ({P.DESIGN}): {SEEDS} seeds x 48 tests = {SEEDS * 48} jobs "
              "per nightly, scored the same way with 480 held-out jobs.", ""] + tables(P.PICO, val, "PicoRV32: ")
    hard = [s for s in S.HARD if s["id"] in val]
    if hard:
        htags = sorted({p.name[6:-5] for s in hard for p in (OUT / s["id"] / "report").glob("bench.*.json")})
        L += ["", "## Harder cases", "",
              "Scored end to end: *resolved* means that with every accepted fix applied together the nightly and the "
              "held-out seeds pass (tests known to be flaky left out). *Perfect model* hands each blamed cluster the "
              "exact fix for its bug: where even that fails, the limit is the pipeline, not the model.", "",
              "| " + " | ".join(["Case", "Kind", "Failing jobs", "Triage blamed the right commits", "Perfect model"] + htags) + " |",
              "|" + "---|" * (5 + len(htags))]
        for s in hard:
            v, cells = val[s["id"]], []
            for t in htags:
                p = OUT / s["id"] / "report" / f"bench.{t}.json"
                x = json.loads(p.read_text()) if p.exists() else None
                cells.append("not run" if not x else f"{'resolved' if x.get('sound') else 'not resolved'}, "
                             f"{x.get('clusters_accepted', 0)} of {x.get('clusters', 0)} clusters fixed")
            L.append(f"| {s['id']} | {s['kind']} | {v['failing']} | {'yes' if v.get('triage_right') else 'no'} | "
                     f"{'resolves' if v.get('perfect_resolves') else 'fails'} |" + "".join(f" {c} |" for c in cells))
        L += [""] + [f"- **{s['id']}**: {s['about']}" for s in hard]
    (OUT / "report.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "run", "report", "_validate", "_oracle"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--tier", default="claude")
    ap.add_argument("--tag", help="name for this run's results; defaults to the tier")
    ap.add_argument("--only", help="comma-separated scenario ids")
    ap.add_argument("--jobs", type=int, default=1, help="scenarios in parallel (keep 1 for a local model)")
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--hard", action="store_true", help="the harder cases instead of the 26 single-bug ones")
    ap.add_argument("--pico", action="store_true", help="the bugs seeded in PicoRV32 instead")
    ap.add_argument("--blind", action="store_true", help="do not tell the model the culprit commit, its diff or the waveforms")
    a = ap.parse_args()
    ids = [i.strip() for i in a.only.split(",")] if a.only else [s["id"] for s in (S.HARD if a.hard else P.PICO if a.pico else S.SCENARIOS)]
    if a.cmd in ("build", "run") and (unknown := [i for i in ids if i not in BY_ID]):
        raise SystemExit(f"unknown scenario id(s): {', '.join(unknown)}")
    if a.cmd == "_validate":
        return validate(a.args[0])
    if a.cmd == "_oracle":
        return oracle(*a.args)
    if a.cmd == "build":
        OUT.mkdir(exist_ok=True)
        todo = [(n, s) for n, s in enumerate(ALL) if s["id"] in ids]
        with ThreadPoolExecutor(6) as ex:
            val = list(ex.map(build_one, todo))
        old = {v["id"]: v for v in json.loads((OUT / "validation.json").read_text())} if (OUT / "validation.json").exists() else {}
        old.update({v["id"]: v for v in val})
        (OUT / "validation.json").write_text(json.dumps([old[s["id"]] for s in ALL if s["id"] in old], indent=1))
        for v in val:
            if v["id"] in HARD:
                print(f"{v['id']:26} {v['kind']:9} fail={v['failing']:3} triage={'right' if v.get('triage_right') else 'WRONG'} "
                      + ", ".join(f"{c['jobs']}->{c['blame']}" for c in v.get("clusters", []))
                      + f" perfect-model={'resolves' if v.get('perfect_resolves') else 'FAILS'}"
                      + (f" missed={v['missed']}" if v.get("missed") else "") + (f" flaky-found={v['flaky_found']}" if v.get("flaky_found") else "")
                      + ("  OK" if not v["problems"] else "  PROBLEM: " + "; ".join(v["problems"])))
                continue
            print(f"{v['id']:26} {v['kind']:9} fail={v['failing']:3} hunks={v.get('hunks', '-')!s:2} "
                  f"revert={v.get('revert', '-'):16} {'OK' if not v['problems'] else 'PROBLEM: ' + '; '.join(v['problems'])}")
        return
    if a.cmd == "run":
        tag = a.tag or a.tier.split("@")[0].replace(":", "-").replace("/", "-") + ("-blind" if a.blind else "")
        val = {v["id"]: v for v in json.loads((OUT / "validation.json").read_text())}
        if unbuilt := [i for i in ids if i not in val]:
            raise SystemExit(f"not built yet (run `bench.py build{' --hard' if a.hard else ' --pico' if a.pico else ''}` first): {', '.join(unbuilt)}")
        ids = [i for i in ids if not val[i]["problems"]]
        with ThreadPoolExecutor(a.jobs) as ex:
            for x in ex.map(lambda i: run_one(i, a.tier, tag, a.redo, a.blind), ids):
                verdict = ("sound" if x.get("sound") else "accepted, UNSOUND") if x["accepted"] else "no fix"
                if x["id"] in HARD:
                    verdict = ("resolved" if x.get("sound") else "night clean, held-out fails" if x["accepted"] else "not resolved") \
                        + f" {x.get('clusters_accepted', 0)}/{x.get('clusters', 0)}"
                print(f"{x['id']:26} {verdict:18} attempts={x['attempts']} {x.get('model_seconds', 0)} s "
                      f"{'; '.join(x.get('errors', []))[:90]}", flush=True)
        return
    report()


if __name__ == "__main__":
    main()
