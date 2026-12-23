"""Check out a commit, compile it once, run one test. Also the repro CLI:
   python3 triage/sim.py <sha> <test> <seed> [dump.vcd]"""
import itertools, os, subprocess, sys, threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = Path(os.environ.get("TRIAGE_BUILD", ROOT / "build")).resolve()   # one build dir per history
REPO = BUILD / "repo"
_lock = threading.Lock()
_count = itertools.count(1)
sims_run = 0
SIM_TIMEOUT = int(os.environ.get("SIM_TIMEOUT", 120))   # seconds for one simulation
THREADS = int(os.environ.get("SIM_THREADS", 8))         # simulations run side by side


def rel(p):
    """Path relative to the project if it is inside it, else absolute (a build dir may sit anywhere)."""
    p = Path(p)
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def tool(name):
    local = ROOT / ".tools" / "bin" / name
    return str(local) if local.exists() else name


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True).stdout


def compile_dir(d):
    srcs = sorted(str(p) for p in (d / "rtl").glob("*.v")) + [str(d / "tb" / "tb.v")]
    subprocess.run([tool("iverilog"), "-g2012", "-s", "tb", "-o", str(d / "sim.vvp"), *srcs], check=True, capture_output=True)
    return d / "sim.vvp"


def snapshot(sha):
    """Source tree + compiled simulation for a commit, cached under build/snap."""
    d = BUILD / "snap" / sha[:12]
    with _lock:
        if not (d / "sim.vvp").exists():
            d.mkdir(parents=True, exist_ok=True)
            tar = subprocess.run(["git", "-C", str(REPO), "archive", sha], check=True, capture_output=True).stdout
            subprocess.run(["tar", "-x", "-C", str(d)], input=tar, check=True)
            try:
                compile_dir(d)
            except subprocess.CalledProcessError:      # a commit that does not build fails every job
                (d / "sim.vvp").write_text(BROKEN)
    return d


BROKEN = "does not compile\n"


def run_vvp(vvp_file, test, seed, dump=None, timeout=None):
    global sims_run
    if Path(vvp_file).stat().st_size == len(BROKEN):
        return "FATAL: this commit does not compile\n"
    cmd = [tool("vvp"), "-n", str(Path(vvp_file).resolve()), f"+TEST={test}", f"+SEED={seed}"]
    if dump:
        cmd.append(f"+DUMP={Path(dump).resolve()}")
    with _lock:
        sims_run = next(_count)
    try:
        # run in the source tree, so a testbench can load files that sit beside it (firmware images)
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout or SIM_TIMEOUT,
                              cwd=Path(vvp_file).resolve().parent).stdout
    except subprocess.TimeoutExpired as e:      # a hang is a failure of that job, not of the stage
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return out + f"FATAL: simulation did not finish within {timeout or SIM_TIMEOUT} s (killed)\n"


def run_jobs(vvp_file, jobs, flaky=(), tries=8, timeout=None):
    """{(test, seed): log} for every job. A job of a test known to be flaky counts as
    failing only if it fails `tries` times in a row; the first passing log is kept."""
    from concurrent.futures import ThreadPoolExecutor

    def one(ts):
        for _ in range(tries if ts[0] in flaky else 1):
            log = run_vvp(vvp_file, *ts, timeout=timeout)
            if passed(log):
                break
        return log
    with ThreadPoolExecutor(THREADS) as ex:
        return dict(zip(jobs, ex.map(one, jobs)))


def run(sha, test, seed, dump=None):
    return run_vvp(snapshot(sha) / "sim.vvp", test, seed, dump)


def passed(log):
    return "TEST PASSED" in log


if __name__ == "__main__":
    sha = git("rev-parse", sys.argv[1]).strip()
    print(run(sha, sys.argv[2], sys.argv[3], *sys.argv[4:5]), end="")
