"""Model router: which tiers a cluster is sent to, and in what order.

Without a router, fix.py walks --tiers in the order given and escalates when the
gate rejects. That is safe but slow when the cheap tier was never going to fix
this kind of cluster: a small local model spends its three attempts first. The
router drops a tier up front when one of these holds, and says why:

  frontier off   --frontier-off was given and the tier is the Claude API
  will not fit   the prompt is larger than a local tier's context window
  track record   on past clusters like this one the tier produced a sound fix
                 less than MIN_RATE of the time (needs MIN_N or more of them)

"Like this one" means sharing a key: the culprit's category (RTL, testbench,
mixed), whether it touched one file or several, and each file it touched. The
track record is the policy file, learned from saved benchmark results:

    python3 triage/router.py learn qwen3.5-9b,qwen3.5-9b-8k=qwen3.5:9b qwen4,qwen4-ctx32k=qwen4:35b-a3b claude=claude
    python3 triage/router.py eval      # replay the benchmark with and without routing
    python3 triage/fix.py --tiers qwen3.5:9b,qwen4:35b-a3b,claude --route bench/router_policy.json

A router can only remove tiers. The last tier that is allowed at all is never
dropped for its track record, so every cluster still gets a try, and whatever
is tried still has to pass the gate.
"""
import json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "bench" / "router_policy.json"
MIN_N, MIN_RATE = 5, 1 / 3
CHARS_PER_TOKEN = 3.0      # low for source code, so the fit estimate errs towards "will not fit"


def model_of(tier):
    return tier.partition("@")[0]


def is_local(tier):
    return tier != "claude" and not tier.startswith("replay:")


def keys(c):
    """What a cluster has in common with past ones. Uses only what triage knows."""
    files = sorted(c.get("files", []))
    return [f"category:{c['category']}", f"files:{'several' if len(files) > 1 else 'one'}"] + [f"file:{f}" for f in files]


def record(policy, model, ks):
    """(key, sound, n) for the key on which this model has done worst, among keys seen MIN_N times."""
    worst = None
    for k in ks:
        seen = [r for r in policy.get("results", {}).get(model, []) if k in r["keys"]]
        if len(seen) >= MIN_N:
            sound = sum(r["sound"] for r in seen)
            if worst is None or sound / len(seen) < worst[1] / worst[2]:
                worst = (k, sound, len(seen))
    return worst


def route(c, tiers, policy=None, prompt_chars=0, frontier_off=False, local_ctx=None):
    """Returns (tiers to try in order, [(tier, 'try' or 'skip', reason)])."""
    policy = policy or {}
    ctx = local_ctx or int(os.environ.get("LOCAL_CTX", 16384))
    ks, notes = keys(c), []
    for t in tiers:
        if frontier_off and t == "claude":
            notes.append([t, "skip", "frontier off"])
        elif is_local(t) and prompt_chars / CHARS_PER_TOKEN > ctx:
            notes.append([t, "skip", f"will not fit: about {round(prompt_chars / CHARS_PER_TOKEN)} prompt tokens, context {ctx}"])
        else:
            w = record(policy, model_of(t), ks)
            if w and w[1] / w[2] < MIN_RATE:
                notes.append([t, "skip", f"track record: sound on {w[1]} of {w[2]} past clusters with {w[0]}"])
            else:
                notes.append([t, "try", f"sound on {w[1]} of {w[2]} past clusters with {w[0]}" if w else "no track record for clusters like this"])
    if not any(n[1] == "try" for n in notes):      # never leave a cluster untried over a track record
        for n in reversed(notes):
            if n[2].startswith("track record"):
                n[1], n[2] = "try", "last resort (" + n[2] + ")"
                break
    return [n[0] for n in notes if n[1] == "try"], notes


# ------------------------------------------------------------ learn / eval
def bench_rows(tags):
    """{scenario id: (cluster, result or None)} for the 26 single-bug scenarios; of several tags
    the last one that has a result for a scenario wins (a rerun replaces the first run)."""
    sys.path[:0] = [str(ROOT / "bench")]
    import scenarios as S
    out = {}
    for s in S.SCENARIOS:
        rep = Path(os.environ.get("BENCH_OUT", ROOT / "bench" / "build")) / s["id"] / "report"
        if not (rep / "triage.json").exists():
            continue
        c = next(c for c in json.loads((rep / "triage.json").read_text())["clusters"] if c["culprit"])
        res = None
        for t in tags:
            if (rep / f"bench.{t}.json").exists():
                res = json.loads((rep / f"bench.{t}.json").read_text())
        out[s["id"]] = (c, res)
    return out


def learn(specs):
    policy = dict(min_n=MIN_N, min_rate=MIN_RATE, learned_from={}, results={})
    for spec in specs:
        tags, _, model = spec.partition("=")
        policy["learned_from"][model] = tags.split(",")
        policy["results"][model] = [
            dict(id=i, keys=keys(c), sound=bool(r.get("sound")), seconds=r.get("model_seconds", 0))
            for i, (c, r) in bench_rows(tags.split(",")).items() if r]
    return policy


def evaluate(policy, chain):
    """Replay the benchmark from the saved results: for each bug, walk the fixed chain, then the
    routed chain using a policy that has not seen that bug (leave one out). A tier's saved
    seconds are what it cost whether or not it fixed the bug."""
    by = {m: {r["id"]: r for r in rs} for m, rs in policy["results"].items()}
    ids = [i for i in by[chain[0]] if all(i in by[m] for m in chain)]
    tot = {k: dict(fixed=0, seconds=0, calls={m: 0 for m in chain}) for k in ("fixed chain", "routed")}
    rows = []
    for i in ids:
        loo = dict(policy, results={m: [r for r in rs if r["id"] != i] for m, rs in policy["results"].items()})
        ks = by[chain[0]][i]["keys"]
        cat = next(k for k in ks if k.startswith("category:"))
        c = dict(category=cat[9:], files=[k[5:] for k in ks if k.startswith("file:")])
        routed, notes = route(c, chain, loo)
        row = dict(id=i, skipped=[n[0] for n in notes if n[1] == "skip"])
        for name, order in (("fixed chain", chain), ("routed", routed)):
            secs, by_tier = 0, None
            for m in order:
                tot[name]["calls"][m] += 1
                secs += by[m][i]["seconds"]
                if by[m][i]["sound"]:
                    by_tier = m
                    break
            tot[name]["fixed"] += by_tier is not None
            tot[name]["seconds"] += secs
            row[name] = (by_tier, secs)
        rows.append(row)
    return ids, tot, rows


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "learn":
        POLICY.write_text(json.dumps(learn(sys.argv[2:]), indent=1) + "\n")
        p = json.loads(POLICY.read_text())
        for m, rs in p["results"].items():
            print(f"{m}: {sum(r['sound'] for r in rs)} of {len(rs)} sound")
        print(f"wrote {POLICY.relative_to(ROOT)}")
    elif cmd == "eval":
        policy = json.loads(POLICY.read_text())
        chain = sys.argv[2].split(",") if len(sys.argv) > 2 else list(policy["results"])
        ids, tot, rows = evaluate(policy, chain)
        print(f"{len(ids)} bugs, chain {' -> '.join(chain)}; the routed policy never saw the bug it is routing\n")
        print("| | Bugs fixed | Model time | " + " | ".join(f"Calls to {m}" for m in chain) + " |")
        print("|---|---|---|" + "---|" * len(chain))
        for k, t in tot.items():
            print(f"| {k} | {t['fixed']} of {len(ids)} | {t['seconds']} s | " + " | ".join(str(t["calls"][m]) for m in chain) + " |")
        print("\nBugs where routing changed the path:")
        for r in rows:
            if r["skipped"]:
                print(f"  {r['id']}: skipped {', '.join(r['skipped'])}; fixed by {r['routed'][0]} in {r['routed'][1]} s "
                      f"(fixed chain: {r['fixed chain'][0]} in {r['fixed chain'][1]} s)")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
