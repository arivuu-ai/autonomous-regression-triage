"""Score the triage output against ground truth it never saw.

Per-failure truth does not come from the commit history: each seeded bug is
applied on its own to the baseline, and a failure is attributed to every bug
whose single-bug build fails that test and seed."""
import json, shutil
from concurrent.futures import ThreadPoolExecutor
import history, sim


def main():
    tri = json.loads((sim.BUILD / "report" / "triage.json").read_text())
    truth = json.loads((sim.BUILD / "ground_truth.json").read_text())
    injected = json.loads((sim.BUILD / "nightly" / ".injected.json").read_text())

    variants = {}
    for c in history.COMMITS:
        if c["kind"] == "benign":
            continue
        d = sim.BUILD / "variants" / c["bug"]
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(sim.ROOT / "design", d)
        history.apply_patches(d, c["patches"])
        variants[c["bug"]] = sim.compile_dir(d)

    jobs = [(c, t, s) for c in tri["clusters"] for t, s in c["jobs"]]

    def causes(job):
        _, t, s = job
        return {b for b, vvp in variants.items() if not sim.passed(sim.run_vvp(vvp, t, s))}
    with ThreadPoolExecutor(sim.THREADS) as ex:
        cause_sets = list(ex.map(causes, jobs))

    right = multi = 0
    by_sig_cause = {}
    for (c, t, s), cs in zip(jobs, cause_sets):
        predicted = truth.get(c["culprit"] or "", {}).get("bug")
        right += predicted in cs
        multi += len(cs) > 1
    flagged = {f"{i['test']}.{i['seed']}" for i in tri["infra"]}
    print("## Score against ground truth\n")
    print(f"- Farm failures: {len(flagged & set(injected))} of {len(injected)} injected found, "
          f"{len(flagged - set(injected))} false alarms")
    print(f"- Root cause: {right} of {len(jobs)} failures attributed to a bug that really causes them "
          f"({multi} have more than one independent cause; the earliest commit is reported)")
    print(f"- Clusters: {sum(1 for c in tri['clusters'] if c['culprit'])} reported, "
          f"{len(variants)} bugs seeded; {len(tri['signature_buckets'])} log-signature buckets for comparison")
    for c in tri["clusters"]:
        g = truth.get(c["culprit"] or "")
        if not g or not g["truth"]:
            print(f"- {c['subject']}: not a seeded bug  <-- WRONG")
            continue
        kind_ok = {"rtl_bug": "RTL", "tb_bug": "testbench"}[g["kind"]] == c["category"]
        rel, snippet = g["truth"]
        lines = (sim.snapshot(c["culprit"]) / rel).read_text().splitlines()
        line = next(i for i, l in enumerate(lines, 1) if snippet in l)
        ranked = [h for h in c["hunks"] if h["key"]]
        pos = next((k for k, h in enumerate(ranked, 1) if h["file"] == rel and h["start"] <= line <= h["end"]), None)
        where = (f"is in hunk ranked {pos} of {len(c['hunks'])}" if pos else
                 f"is in one of {len(c['hunks'])} hunks, none ranked (no waveform evidence)" if not ranked else
                 f"is in a hunk with no waveform evidence; {len(ranked)} other hunks were ranked above it  <-- WRONG")
        print(f"- {g['bug']}: category {'correct' if kind_ok else 'WRONG'} ({c['category']}), buggy line {rel}:{line} {where}")


if __name__ == "__main__":
    main()
