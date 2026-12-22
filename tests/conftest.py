import os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRIAGE = ROOT / "triage"
sys.path.insert(0, str(TRIAGE))
os.environ["PATH"] = f"{ROOT / '.tools' / 'bin'}:{os.environ['PATH']}"


def stage(build, *argv, check=True, **env):
    """Run one pipeline stage as the demo does, against its own build directory."""
    e = dict(os.environ, TRIAGE_BUILD=str(build), **{"TB_MUTANTS": "24", **env})     # fewer planted bugs than the default: speed
    r = subprocess.run([sys.executable, *argv], cwd=TRIAGE, env=e, capture_output=True, text=True)
    if check and r.returncode:
        raise AssertionError(f"{argv} failed:\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r
