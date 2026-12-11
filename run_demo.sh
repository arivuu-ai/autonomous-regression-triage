#!/usr/bin/env bash
# Build the commit history, run the nightly, triage it, score the triage.
# ./run_demo.sh --fix also runs stage 3 (LLM fix candidates; calls the Claude API).
set -euo pipefail
cd "$(dirname "$0")/triage"
python3 history.py
python3 regress.py
python3 triage.py > /dev/null
cat ../build/report/report.md
python3 score.py | tee -a ../build/report/report.md
if [[ "${1:-}" == "--fix" ]]; then python3 fix.py; fi
python3 trace.py
