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

## Model tiers

Stage 3 tries models cheapest first and escalates only when the gate rejects:

    python3 triage/fix.py --tiers qwen4:35b-a3b,claude     # local first, Claude only on rejection
    python3 triage/fix.py --tiers qwen4:35b-a3b            # frontier-off drill: nothing leaves the machine

A tier is `claude` (Claude API), an Ollama model name, or `model@host:port` for a second Ollama
server. Each tier gets three attempts with the gate's feedback, then the cluster moves to the
next tier with a fresh conversation. Local calls are streamed and abandoned after `LOCAL_IDLE`
seconds of silence or `LOCAL_TIMEOUT` seconds in total, so a stuck server costs minutes.
`replay:<file>` is a scripted tier for testing the loop without a model.

## Fix benchmark (`bench/`)

The four-bug demo is too easy to compare models. `bench/` is a harder test of stage 3 alone:

- `bench/design/` a larger design: skid buffers, FIFO, per-packet MAC, CRC, CSR block with
  interrupts and counters, timer, arbiter (8 modules, 470 lines) and a testbench with 25 tests
  and cycle-accurate reference models.
- `bench/scenarios.py` 26 seeded bugs. Each gets its own commit history (benign commits around
  one culprit), so a result on one bug is not confused by another.
- `bench/bench.py build` builds every history, runs the nightly and triage, and checks that
  triage blames the seeded commit, that a reference fix passes the gate, and whether a plain
  `git revert` of the culprit would pass.
- `bench/bench.py run --tier <tier> [--tag name]` runs one model against every bug;
  `bench/bench.py report` writes `bench/build/report.md`.

| Class | Bugs | What makes it hard |
|---|---|---|
| easy | 6 | one hunk; reverting it works |
| subtle | 4 | as few as 3 failing jobs of 250, or the natural fix is not a revert |
| noisy | 4 | one wrong line inside a 4-7 hunk refactor |
| multifile | 3 | the commit, and the bug or its fix, span two files |
| trap | 4 | a revert is rejected (the commit also fixed something), does not compile (a later commit depends on it), or the real bug is outside the diff |
| tb | 5 | the checker is wrong, the design is right |

The gate is the same as stage 3 (10 seeds x 25 tests). Because a gate can be passed by a fix
that only fits the jobs it ran, each accepted fix is scored again as *sound* or not: it must
pass 250 held-out jobs on seeds the gate never used, and a testbench fix must leave the
checker judging six known RTL bugs exactly as the reference testbench does.

Limits: the bugs were written by the same author as the checks, one bug per history, and the
model is still handed the culprit commit. A pass rate here ranks models against each other on
this design; it is not a pass rate on real RTL.

### Results so far (local models, CPU only, 2026-12-14)

| Class | Bugs | qwen3.5:9b | qwen4:35b-a3b |
|---|---|---|---|
| easy | 6 | 5 | 6 |
| subtle | 4 | 3 | 4 |
| noisy | 4 | 3 | 4 |
| multifile | 3 | 1 | 3 |
| trap | 4 | 3 | 4 |
| tb | 5 | 2 | 5 |
| all | 26 | 17 | 26 |

Counts are fixes that were accepted and sound; neither model had a fix accepted that was not
sound. Each column combines two runs, kept under separate tags in `bench/build/report.md`:

- qwen4:35b-a3b fixed 23 at `LOCAL_MAX_OUT=8192 LOCAL_CTX=16384`. The other 3 (two stopped
  at the length limit, one timed out) were fixed at `LOCAL_CTX=32768` with the output cap left
  at 8192, using 4.7k-6.6k output tokens, so the context window, not the output cap, was the
  limit. All 26 were first-attempt fixes.
- qwen3.5:9b fixed 16 at `LOCAL_MAX_OUT=6144` and one more of its nine cap failures at 8192.
  Of the 9 it did not fix, 7 ran out of output tokens and 2 had three attempts rejected.
  Rerunning those 9 at `LOCAL_CTX=32768` (same server, CPU) fixed none: 4 still stopped at the
  length limit, 1 had three attempts rejected, and 4 gave no complete reply within 3600 s.
  Unlike Qwen 4, the 9B model's failures are not a context-window artefact.
- One fix (qwen3.5:9b, `top_tidy_signed`) was accepted on a second attempt after an edit that
  did not apply. No model has yet recovered after simulation rejected a fix.
- No Claude column yet.

## What this does not show

- The result is perfect because the setup is kind: tiny design, linear history, bugs that never mask each other, deterministic seeds, millisecond simulations. Treat it as a demonstration of the method, not a measurement.
- Bisecting every failure cost 615 simulations here. At real simulation cost you would bisect one representative per (signature, test) bucket and confirm the rest with two runs each.
- Localisation only chooses among lines the culprit commit changed. It does no driver tracing, so a bug exposed by a commit but living elsewhere would be missed.
- Flaky failures, merge commits, failures already present at the last good nightly (reported as "pre-existing" but not analysed) and formal counterexamples are not handled.
- Stage 3 passing simulation means the fix is consistent with these 260 jobs, nothing more. It says nothing about timing, area or untested behaviour, and the model sees the culprit diff, so on bugs this small a correct fix is not a hard test of it.
- The testbench guard is weak: a testbench fix is only required to leave unrelated failures failing. A subtly loosened checker could pass.
