"""Run the nightly regression at HEAD. Writes one log per job plus results.json.
A few jobs get a farm failure injected (licence, run limit); which ones is
recorded in build/nightly/.injected.json for scoring only."""
import hashlib, json, os
from concurrent.futures import ThreadPoolExecutor
import sim

TESTS = ["smoke", "fifo_fill_drain", "fifo_backpressure", "pipe_e2e", "pipe_burst", "pipe_throughput",
         "mac_sat_pos", "mac_sat_neg", "mac_random", "mac_clear", "arb_order", "arb_saturate", "arb_random"]
if (sim.REPO / "tests.list").exists():      # a design may ship its own test list
    TESTS = (sim.REPO / "tests.list").read_text().split()
SEEDS = range(1, 1 + int(os.environ.get("TRIAGE_SEEDS", 20)))
OUT = sim.BUILD / "nightly"


def job(head, test, seed):
    h = int(hashlib.sha1(f"{test}:{seed}".encode()).hexdigest(), 16)
    host = f"farm-{h % 48:03d}"
    head_line = f"# job test={test} seed={seed} sha={head[:12]} host={host}\n"
    injected = None
    if h % 100 < 3:
        injected = "licence"
        body = ("FATAL: simulator licence checkout failed: feature 'sim_core', "
                "server licsrv01:27000 not responding (attempt 3 of 3)\n")
    else:
        body = sim.run(head, test, seed)
        if h % 100 < 6:
            injected = "runlimit"
            lines = body.splitlines(keepends=True)
            body = "".join(lines[:max(1, len(lines) * 2 // 5)])
            body += f"TERM_RUNLIMIT: job killed on {host} after reaching the queue run limit (exit 140)\n"
    log = OUT / "logs" / f"{test}.{seed}.log"
    log.write_text(head_line + body)
    status = "PASS" if sim.passed(body) else "FAIL"
    return dict(test=test, seed=seed, status=status, log=str(log.relative_to(sim.ROOT))), injected


def main():
    head = json.loads((sim.BUILD / "manifest.json").read_text())["head"]
    (OUT / "logs").mkdir(parents=True, exist_ok=True)
    sim.snapshot(head)
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda ts: job(head, *ts), [(t, s) for t in TESTS for s in SEEDS]))
    results = [r for r, _ in res]
    (OUT / "results.json").write_text(json.dumps(results, indent=1))
    (OUT / ".injected.json").write_text(json.dumps(
        {f"{r['test']}.{r['seed']}": inj for r, inj in res if inj}, indent=1))
    fails = sum(r["status"] == "FAIL" for r in results)
    print(f"nightly @ {head[:8]}: {len(results)} jobs, {fails} failed")


if __name__ == "__main__":
    main()
