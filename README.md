# Regression triage prototype (stages 0-3)

Takes a nightly regression with 156 failing jobs and reduces it to 4 culprit
commits, each with a ranked suspect line and a shortest repro. Everything is
real simulation (Icarus Verilog) on a small design with seeded bugs.

    ./run_demo.sh          # stages 0-2, about 5 seconds; build/report/report.md
    ./run_demo.sh --fix    # also stage 3, about a minute; build/report/fixes.md

Needs `python3`, `git`, and `iverilog`/`vvp` on PATH or in `.tools/bin`
(`conda create -p ./.tools -c conda-forge iverilog`). Stage 3 also needs the
`anthropic` and `pydantic` packages and Claude API credentials
(`ant auth login`, or set `ANTHROPIC_API_KEY`); it sends the design source to
the API.

## What it does

| Stage | Question | Method |
|---|---|---|
| 0 | Farm failure or simulation failure? | Log never reached a verdict and matches a farm pattern; retried once |
| 1 | How many root causes? | Bisect every failing test+seed over the commits since the last good nightly; group by first-bad commit; RTL vs testbench from the files it touches |
| 2 | Which line? | Rerun the shortest repro on the culprit and its parent with waves; rank diff hunks by which one drives the earliest diverging signal |
| 3 | What is the fix? | Claude reads the stage 0-2 evidence and the source at HEAD, proposes edits; the full nightly is rerun on the patched copy and the result decides |

A stage 3 fix is accepted only if every failure in its cluster passes and no
other job changes result. A rejected fix goes back to the model with the
compile error or failing jobs, up to three attempts. Edits are confined to
`rtl/` for RTL clusters and `tb/` for testbench clusters, so an RTL bug cannot
be fixed by weakening a checker. Accepted fixes are candidates for review, not
merges.

Stages 0-2 run experiments (reruns, bisects, wave diffs) instead of reading
logs. The report includes a table showing why log signatures are not enough:
one signature, `acc mismatch`, covers three different root causes.

## Layout

- `design/` baseline RTL (FIFO -> MAC, arbiter) and self-checking testbench
- `triage/history.py` builds a 9-commit history: 3 RTL bugs, 1 testbench bug, 4 benign commits
- `triage/regress.py` runs 13 tests x 20 seeds at HEAD and injects farm failures
- `triage/triage.py` stages 0-2; reads only logs, results and the git repo
- `triage/score.py` checks the output against ground truth built a different way (single-bug builds, not history)
- `triage/fix.py` stage 3; uses `claude-opus-5-5`, with server-side fallback if the model declines
- `triage/trace.py` writes `build/report/trace.html`: one self-contained page per run showing, for each root cause, what was observed, which experiments ran, what the model proposed and which checks gated it, plus a gate self-test with hand-written wrong fixes
- `triage/sim.py` repro: `python3 triage/sim.py <sha> <test> <seed> [dump.vcd]`

## What this does not show

- The result is perfect because the setup is kind: tiny design, linear history, bugs that never mask each other, deterministic seeds, millisecond simulations. Treat it as a demonstration of the method, not a measurement.
- Bisecting every failure cost 615 simulations here. At real simulation cost you would bisect one representative per (signature, test) bucket and confirm the rest with two runs each.
- Localisation only chooses among lines the culprit commit changed. It does no driver tracing, so a bug exposed by a commit but living elsewhere would be missed.
- Flaky failures, merge commits, failures already present at the last good nightly (reported as "pre-existing" but not analysed) and formal counterexamples are not handled.
- Stage 3 passing simulation means the fix is consistent with these 260 jobs, nothing more. It says nothing about timing, area or untested behaviour, and the model sees the culprit diff, so on bugs this small a correct fix is not a hard test of it.
- The testbench guard is weak: a testbench fix is only required to leave unrelated failures failing. A subtly loosened checker could pass.
