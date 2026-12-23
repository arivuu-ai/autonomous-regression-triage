"""Regression triage, stages 0-2.

  0  separate farm/infra failures from simulation failures (and retry them),
     then rerun every simulation failure at HEAD; a test whose failure does not
     repeat is flaky, and is left out of bisection
  1  cluster by root cause: bisect every failing (test, seed) over the commits
     since the last good nightly, group by first-bad commit. A job of a flaky
     test counts as failing only if it fails FLAKY_TRIES runs in a row. Each
     job is then rerun where it was blamed (or at the last good nightly); if it
     passes there its test is flaky too, and that test's jobs are bisected
     again with retries (a flaky test can look solid at HEAD when a real bug
     makes it fail every time there). If the
     first-bad commit's change is no longer in HEAD, look for the commit that
     removed it and, if the job passes there, bisect again from that point
  2  localise: rank the culprit commit's diff hunks by which one drives the
     earliest signal that differs between the last-passing and first-failing run

Inputs: build/manifest.json, build/nightly/results.json + logs, the git repo.
Outputs: build/report/triage.json and build/report/report.md.
"""
import json, os, re, subprocess, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import sim, vcd

REPORT = sim.BUILD / "report"
RERUNS = 3                 # reruns that look for flakiness: at HEAD in stage 0, and where each job was blamed
FLAKY_TRIES = 8            # a job of a flaky test counts as failing only if it fails this many runs in a row
FLAKY = set()              # tests seen to flip at HEAD
INFRA = [(r"licence checkout failed", "licence"), (r"TERM_RUNLIMIT", "run limit")]
KEYWORDS = set("""module endmodule input output inout wire reg integer always assign begin end if else for case
endcase default posedge negedge signed parameter localparam function endfunction task endtask initial""".split())


# ------------------------------------------------------------------ stage 0
def infra_kind(log):
    if "[EOT]" in log:            # the simulation reached its own verdict
        return None
    return next((kind for pat, kind in INFRA if re.search(pat, log)), None)


def signature(log):
    """First error line with times, values and indices normalised away."""
    m = re.search(r"^(ERROR|FATAL).*$", log, re.M)
    if not m:
        return "no error line"
    s = re.sub(r" @ \d+", "", m.group(0))
    return re.sub(r"-?\b\d+\b", "<n>", s)


def fail_time(log):
    m = re.search(r"^(?:ERROR|FATAL) @ (\d+)", log, re.M)
    return int(m.group(1)) if m else 10 ** 12


# ------------------------------------------------------------------ stage 1
_cache = {}


def fails_at(sha, test, seed):
    key = (sha, test, seed)
    if key not in _cache:
        for _ in range(FLAKY_TRIES if test in FLAKY else 1):
            _cache[key] = sim.run(sha, test, seed)
            if sim.passed(_cache[key]):
                break
    return not sim.passed(_cache[key])


def change_present(sha, at):
    """Is the change `sha` made still in the tree of commit `at`? (its diff reverse-applies)"""
    diff = sim.git("diff", f"{sha}^", sha)
    snap = sim.snapshot(at)   # plain directory: keep git from finding the enclosing project repo
    r = subprocess.run(["git", "apply", "--check", "-R"], input=diff, text=True, capture_output=True, cwd=snap,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(snap.parent)))
    return r.returncode == 0


def bisect_latest(commits, last_good, test, seed):
    """bisect, then while the blamed change has since been removed from HEAD and the job
    passes at the commit that removed it, bisect again from there (a bug that came back)."""
    culprit, steps = bisect(commits, last_good, test, seed)
    while culprit and not change_present(culprit, commits[-1]):
        later = commits[commits.index(culprit) + 1:]
        gone = next((c for c in later if not change_present(culprit, c)), None)
        if gone is None or gone == commits[-1] or fails_at(gone, test, seed):
            break
        steps.append([gone, False])
        rest = later[later.index(gone) + 1:]
        culprit, more = bisect(rest, gone, test, seed)
        steps += more[1:]
    return culprit, steps


def bisect(commits, last_good, test, seed):
    """commits: oldest to newest, last is HEAD (known bad).
    Returns (first-bad sha or None, [[sha, failed], ...] in the order tested)."""
    steps = [[last_good, fails_at(last_good, test, seed)]]
    if steps[0][1]:
        return None, steps                # already failing at the last good nightly
    if not commits:
        return None, steps                # nothing landed since the last good nightly
    lo, hi = -1, len(commits) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        steps.append([commits[mid], fails_at(commits[mid], test, seed)])
        if steps[-1][1]:
            hi = mid
        else:
            lo = mid
    return commits[hi], steps


# ------------------------------------------------------------------ stage 2
def diff_hunks(parent, sha):
    hunks, cur, path = [], None, None
    for line in sim.git("diff", "-U0", parent, sha).splitlines():
        if line.startswith("+++ "):
            path = line[6:]
        elif line.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))?", line)
            start, count = int(m.group(1)), int(m.group(2) or 1)
            cur = dict(file=path, start=start, end=start + max(count, 1) - 1, added=[], removed=[])
            hunks.append(cur)
        elif cur is not None and line[:1] in "+-" and not line.startswith(("+++", "---")):
            cur["added" if line[0] == "+" else "removed"].append(line[1:])
    return hunks


def idents(lines):
    code = " ".join(l.split("//")[0] for l in lines)
    flat = code                           # `<=` inside parentheses is a comparison, not an assignment
    while re.search(r"\([^()]*\)", flat):
        flat = re.sub(r"\([^()]*\)", " ", flat)
    flat = re.sub(r"\([^()]*$", " ", flat)      # a condition cut off by the end of the hunk
    lhs = set(re.findall(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*<?=(?!=)", flat)) - KEYWORDS
    every = set(re.findall(r"[A-Za-z_]\w*", code)) - KEYWORDS
    return lhs, every


def instance_map(snap):
    """{rtl file: [(first line, last line, instance names)]}, one entry per module in the file:
    the names that module appears under in the waveform. A module nothing in rtl/ instantiates
    is taken to be the one the testbench instantiates as `dut`."""
    files = {p: p.read_text() for p in (snap / "rtl").glob("*.v")}
    out = {}
    for p, text in files.items():
        mods = [(m.group(1), text.count("\n", 0, m.start()) + 1) for m in re.finditer(r"^\s*module\s+(\w+)", text, re.M)]
        spans = []
        for k, (mod, first) in enumerate(mods):
            last = mods[k + 1][1] - 1 if k + 1 < len(mods) else text.count("\n") + 1
            pat = rf"^\s*{mod}\s*(?:#\s*\((?:[^()]|\([^()]*\))*\))?\s*(\w+)\s*\("
            spans.append((first, last, {m for t in files.values() for m in re.findall(pat, t, re.M)} or {"dut"}))
        if spans:                         # none: a defines or package file
            out[f"rtl/{p.name}"] = spans
    return out


def instances_at(insts, file, line):
    """Instance names of the module that holds this line of this file."""
    spans = insts.get(file, [])
    return next((names for first, last, names in spans if first <= line <= last), spans[0][2] if spans else set())


def localise(cluster, parent):
    sha, rep = cluster["culprit"], cluster["repro"]
    wave = REPORT / "waves"
    wave.mkdir(parents=True, exist_ok=True)
    good_vcd = wave / f"{rep['test']}.{rep['seed']}.{parent[:8]}.pass.vcd"
    bad_vcd = wave / f"{rep['test']}.{rep['seed']}.{sha[:8]}.fail.vcd"
    sim.run(parent, rep["test"], rep["seed"], dump=good_vcd)
    sim.run(sha, rep["test"], rep["seed"], dump=bad_vcd)
    try:
        div, n_common, horizon = vcd.diverge(good_vcd, bad_vcd, until=rep["fail_ps"])
    except FileNotFoundError:             # no waveform (the commit does not compile): hunks stay unranked
        div, n_common, horizon = {}, 0, 0
    first = sorted(div.items(), key=lambda kv: (kv[1][0], kv[1][1] != "reg", kv[0]))
    insts = instance_map(sim.snapshot(sha))
    hunks = diff_hunks(parent, sha)
    for h in hunks:
        h["evidence"], h["key"] = None, None
        if h["file"] not in insts:
            continue
        lhs, every = idents(h["added"] + h["removed"])
        names = instances_at(insts, h["file"], h["start"])
        best = None
        for name, (t, kind) in div.items():
            *scope, leaf = name.split(".")
            if leaf in every and scope and scope[-1] in names:
                key = (t, leaf not in lhs, kind != "reg")
                if best is None or key < best[0]:
                    best = (key, name)
        if best:
            h["key"] = list(best[0])
            role = "drives" if not best[0][1] else "reads"
            h["evidence"] = f"{role} {best[1]}, which first differs at {best[0][0] / 1000:g} ns"
    hunks.sort(key=lambda h: (h["key"] is None, h["key"] or []))
    cluster.update(
        waves=dict(compared=n_common, diverging=len(div), horizon_ps=horizon,
                   first=[dict(signal=n, time_ps=t, kind=k) for n, (t, k) in first[:4]],
                   good_vcd=sim.rel(good_vcd), bad_vcd=sim.rel(bad_vcd)),
        hunks=hunks)


# --------------------------------------------------------------------- main
def main():
    t0 = time.time()
    man = json.loads((sim.BUILD / "manifest.json").read_text())
    head, last_good = man["head"], man["last_good"]
    results = json.loads((sim.BUILD / "nightly" / "results.json").read_text())
    fails = [dict(r, text=(sim.ROOT / r["log"]).read_text()) for r in results if r["status"] == "FAIL"]

    # stage 0: infra failures never reached a verdict; retry them once
    infra, real = [], []
    for f in fails:
        kind = infra_kind(f["text"])
        if kind:
            f["infra"] = kind
            retry = sim.run(head, f["test"], f["seed"])
            f["retry"] = "pass" if sim.passed(retry) else "fail"
            infra.append(f)
            if f["retry"] == "fail":
                f["text"] = retry
                real.append(f)
        else:
            real.append(f)
    # stage 0b: does each simulation failure repeat at HEAD?
    def repeats(f):
        return all(not sim.passed(sim.run(head, f["test"], f["seed"])) for _ in range(RERUNS))
    with ThreadPoolExecutor(sim.THREADS) as ex:
        rep_ok = list(ex.map(repeats, real))
    flaky = [f for f, ok in zip(real, rep_ok) if not ok]
    FLAKY.update(f["test"] for f in flaky)
    real = [f for f, ok in zip(real, rep_ok) if ok]
    for f in real:
        f["sig"] = signature(f["text"])

    # stage 1: bisect each failure to its first-bad commit
    commits = sim.git("rev-list", "--reverse", f"{last_good}..{head}").split()
    for sha in [last_good] + commits:
        sim.snapshot(sha)
    with ThreadPoolExecutor(sim.THREADS) as ex:
        culprits = list(ex.map(lambda f: bisect_latest(commits, last_good, f["test"], f["seed"]), real))
    # confirm: a failure where the job was blamed. Noise only ever adds failures, so a job
    # that passes there was blamed on a flaky result.
    def unconfirmed(fc):
        f, (c, _) = fc
        return f["test"] not in FLAKY and any(sim.passed(sim.run(c or last_good, f["test"], f["seed"]))
                                              for _ in range(RERUNS))
    with ThreadPoolExecutor(sim.THREADS) as ex:
        new = {f["test"] for (f, _), bad in zip(zip(real, culprits), ex.map(unconfirmed, zip(real, culprits))) if bad}
    if new:
        FLAKY.update(new)
        for k in [k for k in _cache if k[1] in new]:
            del _cache[k]
        redo = [i for i, f in enumerate(real) if f["test"] in new]
        with ThreadPoolExecutor(sim.THREADS) as ex:
            for i, r in zip(redo, ex.map(lambda i: bisect_latest(commits, last_good, real[i]["test"], real[i]["seed"]), redo)):
                culprits[i] = r
    # bisection never simulates HEAD (the nightly said it fails), so a flaky job that passed
    # everywhere it was tried lands on HEAD: keep a flaky test's job only if it really fails
    # FLAKY_TRIES runs in a row where it was blamed
    check = [i for i, f in enumerate(real) if f["test"] in FLAKY]
    with ThreadPoolExecutor(sim.THREADS) as ex:
        solid = list(ex.map(lambda i: fails_at(culprits[i][0] or last_good, real[i]["test"], real[i]["seed"]), check))
    noise = {i for i, ok in zip(check, solid) if not ok}
    flaky += [real[i] for i in sorted(noise)]
    real = [f for i, f in enumerate(real) if i not in noise]
    culprits = [c for i, c in enumerate(culprits) if i not in noise]
    groups = defaultdict(list)
    for f, (c, steps) in zip(real, culprits):
        f["culprit"], f["bisect"] = c, steps
        groups[c].append(f)

    clusters = []
    for sha, members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if sha is None:
            clusters.append(dict(culprit=None, category="pre-existing", subject="fails at the last good nightly too",
                                 jobs=[[f["test"], f["seed"]] for f in members]))
            continue
        files = sim.git("show", "--name-only", "--format=", sha).split()
        areas = {p.split("/")[0] for p in files}
        category = "RTL" if areas == {"rtl"} else "testbench" if areas == {"tb"} else "mixed"
        subject, author = sim.git("show", "-s", "--format=%s%n%an", sha).strip().split("\n")
        for f in members:          # HEAD is assumed bad and never simulated if bisection never got there
            fails_at(sha, f["test"], f["seed"])
        rep = min(members, key=lambda f: (f["test"] in FLAKY,     # a flaky repro would compare two random runs
                                          fail_time(_cache[(sha, f["test"], f["seed"])]), f["test"], f["seed"]))
        c = dict(culprit=sha, subject=subject, author=author, category=category, files=files,
                 jobs=[[f["test"], f["seed"]] for f in members],
                 tests=dict(Counter(f["test"] for f in members)),
                 signatures=dict(Counter(f["sig"] for f in members)),
                 repro=dict(test=rep["test"], seed=rep["seed"], bisect=rep["bisect"],
                            fail_ps=fail_time(_cache[(sha, rep["test"], rep["seed"])]),
                            error=signature(_cache[(sha, rep["test"], rep["seed"])])))
        localise(c, sim.git("rev-parse", f"{sha}^").strip())
        clusters.append(c)

    out = dict(head=head, last_good=last_good, jobs=len(results), failed=len(fails),
               infra=[dict(test=f["test"], seed=f["seed"], kind=f["infra"], retry=f["retry"]) for f in infra],
               flaky=[[f["test"], f["seed"]] for f in flaky], flaky_tests=sorted(FLAKY),
               signature_buckets=dict(Counter(f["sig"] for f in real)),
               clusters=clusters, commits_in_range=len(commits),
               extra_sims=sim.sims_run, seconds=round(time.time() - t0, 1))
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / "triage.json").write_text(json.dumps(out, indent=1))
    (REPORT / "report.md").write_text(render(out, real))
    print(render(out, real))


def render(o, real):
    L = []
    transient = sum(i["retry"] == "pass" for i in o["infra"])
    causes = [c for c in o["clusters"] if c["culprit"]]
    L += [f"# Nightly triage: {o['head'][:8]}", "",
          f"{o['failed']} of {o['jobs']} jobs failed. {transient} were farm failures that pass on retry"
          + (f", {len(o['flaky'])} were flaky (did not fail again at HEAD; tests {', '.join(o['flaky_tests'])})" if o["flaky"] else "")
          + ". "
          f"The other {len(real)} trace to {len(causes)} commits "
          f"({sum(c['category'] == 'RTL' for c in causes)} RTL, "
          f"{sum(c['category'] == 'testbench' for c in causes)} testbench).", "",
          "## Stage 0: farm failures", "",
          "| Kind | Jobs | Pass on retry | Real failure behind it |", "|---|---|---|---|"]
    for kind in sorted({i["kind"] for i in o["infra"]}):
        rows = [i for i in o["infra"] if i["kind"] == kind]
        L.append(f"| {kind} | {len(rows)} | {sum(r['retry'] == 'pass' for r in rows)} | "
                 f"{sum(r['retry'] == 'fail' for r in rows)} |")
    L += ["", "## Stage 1: root causes", "",
          "| # | Failures | Category | First-bad commit | Author | Tests hit |", "|---|---|---|---|---|---|"]
    for n, c in enumerate(o["clusters"], 1):
        if c["culprit"]:
            L.append(f"| {n} | {len(c['jobs'])} | {c['category']} | `{c['culprit'][:8]}` {c['subject']} | "
                     f"{c['author']} | {', '.join(sorted(c['tests']))} |")
        else:
            L.append(f"| {n} | {len(c['jobs'])} | {c['category']} | none: {c['subject']} | | |")
    L += ["", "### Why log signatures alone are not enough", "",
          "Rows are first-error signatures, columns are the root causes above.", "",
          "| Signature | " + " | ".join(f"#{n}" for n in range(1, len(o["clusters"]) + 1)) + " |",
          "|---|" + "---|" * len(o["clusters"])]
    for sig in o["signature_buckets"]:
        L.append(f"| `{sig}` | " + " | ".join(str(c.get("signatures", {}).get(sig, "")) for c in o["clusters"]) + " |")
    mixed = sum(n for sig, n in o["signature_buckets"].items()
                if sum(sig in c.get("signatures", {}) for c in o["clusters"]) > 1)
    L += ["", f"{mixed} of {len(real)} failures sit in a signature bucket that mixes more than one root cause."]
    L += ["", "## Stage 2: localisation", ""]
    for n, c in enumerate(o["clusters"], 1):
        if not c["culprit"]:
            continue
        w, r = c["waves"], c["repro"]
        L += [f"### #{n} `{c['culprit'][:8]}` {c['subject']}", "",
              f"- Shortest repro: `python3 triage/sim.py {c['culprit'][:8]} {r['test']} {r['seed']}` "
              f"fails at {r['fail_ps'] / 1000:g} ns with `{r['error']}`",
              f"- Same test and seed on the parent commit passes. Of {w['compared']} DUT signals compared, "
              f"{w['diverging']} differ before the failure."]
        if w["first"]:
            L.append("- First to differ: " + ", ".join(f"`{s['signal']}` ({s['kind']}) at {s['time_ps'] / 1000:g} ns"
                                                         for s in w["first"]))
        else:
            L.append("- DUT behaviour is identical before and after this commit up to the failure, "
                     "so the checker changed, not the design.")
        L += ["", "| Rank | Location | Evidence | Changed line |", "|---|---|---|---|"]
        for k, h in enumerate(c["hunks"], 1):
            loc = f"{h['file']}:{h['start']}" + (f"-{h['end']}" if h["end"] != h["start"] else "")
            lines = [l.strip() for l in h["added"] or h["removed"]]
            text = next((l for l in lines if not l.startswith("//")), lines[0])
            L.append(f"| {k if h['key'] else '-'} | `{loc}` | {h['evidence'] or 'no waveform evidence'} | `{text}` |")
        L.append("")
    L += ["## Cost", "",
          f"{o['extra_sims']} extra simulations over {o['commits_in_range']} commits, {o['seconds']} s wall clock.", ""]
    return "\n".join(L)


if __name__ == "__main__":
    main()
