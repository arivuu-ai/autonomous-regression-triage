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

    python3 -m pytest tests    # 33 tests, about 20 seconds, no model needed

The tests run the demo end to end with a scripted model, build two of the harder benchmark
cases, and check the gate's rules, bisection and the waveform comparison directly.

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
`LOCAL_FINISH=<tokens>` (off by default) gives a local model that hits the output limit while still
reasoning one more turn to answer from that reasoning, with reasoning switched off.
`replay:<file>` is a scripted tier for testing the loop without a model.

## Fix benchmark (`bench/`)

The four-bug demo is too easy to compare models. `bench/` is a harder test of stage 3 alone:

- `bench/design/` a larger design: skid buffers, FIFO, per-packet MAC, CRC, CSR block with
  interrupts and counters, timer, arbiter (8 modules, 470 lines) and a testbench with 25 tests
  and cycle-accurate reference models.
- `bench/scenarios.py` 26 seeded bugs. Each gets its own commit history (benign commits around
  one culprit), so a result on one bug is not confused by another.
- `bench/bench.py build` builds the 26 histories (`--hard` builds the 8 harder ones), runs the nightly and triage, and checks that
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
checker judging known RTL bugs exactly as the reference testbench does. Every RTL bug in the
catalogue that applies is planted (18 of 21 do), and at least one must fail the tests the fix
repaired, or the fix is not called sound. This check first used only the six easy bugs; a review
then built a testbench "fix" that made a status-register checker vacuous and still passed. All
saved testbench fixes were re-scored with the wider check and stayed sound, except three in the
`qwen3.5-9b-ollama0.23-gpu` column whose edits were not kept and could not be re-scored.

Limits: the bugs were written by the same author as the checks, one bug per history, and the
model is still handed the culprit commit. A pass rate here ranks models against each other on
this design; it is not a pass rate on real RTL.

### Results so far (local models, CPU only, 2026-12-14 and 12-15)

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

### Harder cases (`--hard`)

Eight more histories, each built to break one assumption the pipeline made (`bench/scenarios.py`,
`HARD`). They are scored end to end: with every accepted fix applied together, do the nightly and
the held-out seeds pass? Tests known to be flaky are left out of that check. Validation also runs
the real fix step with a scripted *perfect model*, which answers each blamed cluster with the exact
reference fix for its bug. Where even that fails, the limit is the pipeline, not the model.

| Case | What it breaks | Before the changes below | Now (perfect model) |
|---|---|---|---|
| `two_bugs_disjoint` | nothing: two bugs, separate tests (control case) | resolves | resolves, round 1 |
| `two_bugs_overlap` | jobs broken by two bugs bisect to the older one; its fix alone leaves them failing | rejected | resolves, round 2 |
| `rtl_and_tb_overlap` | as above, with one RTL bug and one testbench bug | rejected | resolves, round 2 |
| `masked_crc_by_skid` | a later bug hides behind an earlier one in 180 jobs | rejected | resolves, round 2 |
| `reappear_timer` | a bug that is removed and comes back; bisection blamed the first commit | no right fix existed | resolves |
| `flaky_alone` | a test that fails at random on about a quarter of runs (a third on the seeds it affects), with no new bug | blamed a benign commit (or crashed) | nothing blamed, nothing changed |
| `flaky_plus_arb` | a real bug plus a flaky test elsewhere that flips under the gate | right fix rejected | resolves |
| `flaky_plus_stall` | a flaky test with the same `[PERF]` error as the real bug, and solid at HEAD | right fix rejected | resolves |

The flaky cases are random by construction. After the changes, the three of them gave the right triage
and resolved in 25 of 25 consecutive builds. The changes:
- **Fixes in rounds** (`fix.py`): after a round that accepts something, rejected clusters are tried
  again on HEAD with the accepted fixes applied. Their earlier proposals are re-checked first, which
  costs no model time, and then the model gets a fresh conversation.
- **A change that has gone away** (`triage.py`): if the first-bad commit's diff no longer
  reverse-applies at HEAD, triage finds the commit that removed it. If the job passes there, it
  bisects again from that point.
- **Flaky tests** (`triage.py`, `fix.py`):
  - Stage 0 reruns every simulation failure 3 times at HEAD.
  - Each job is also rerun 3 times where it was blamed. Noise only ever adds failures, so a pass
    there means the blame came from a flaky result.
  - Bisection and the gate count a flaky test's job as failing only after 8 failures in a row.
  - A flaky test's job that does not really fail where it was blamed is set aside as noise.
  - Before rejecting a fix because unrelated jobs changed, the gate reruns them on both sides. A job
    that gives two answers on the same source marks its test flaky.
  - For a flaky test, the gate's "no other job changed" rule counts only pass to fail, and only
    after the job fails 16 more runs in a row with the fix applied.
- **A crash** found while building these: when a flaky job passed at every commit bisection tried,
  triage blamed HEAD without simulating it and then failed.

Costs and limits of these changes:
- Triage now runs about 3 times as many simulations: 557 to 1,817 on `crc_no_reinit`, and 2.5 to 3 times on the ten cases checked. That is fine
  here, but at real simulation cost the reruns would need sampling.
- A fix that makes an unrelated flaky test fail more often, without breaking it outright, would go
  unnoticed by the gate.
- Fixes accepted in the same round are each checked alone. The report gives the number of jobs
  failing with all of them applied, but nothing rejects a pair that only fails together.
- On 10 of the original 26 cases, rerun on copies, triage blames the same commits and ranks the same
  hunks as before. The 26 were not rebuilt in place, which would discard the saved model results.

**Qwen 4 on these cases** (qwen4:35b-a3b on the CPU, 2026-12-18, `LOCAL_CTX=32768 LOCAL_MAX_OUT=8192`):
7 of 8 resolved. One of the 7, `flaky_alone`, needs no model call, so 6 of the 7 that need a fix.
- `two_bugs_overlap` and `masked_crc_by_skid` resolved through the rounds: the right fix was rejected in
  round 1, then accepted unchanged in round 2 once the other bug was fixed.
- `rtl_and_tb_overlap` did not resolve in that run. Qwen 4 proposed the right RTL fix, which cannot
  pass alone, but hit the output limit on the testbench bug, so no fix was accepted and there was no
  second round. A rerun at 16,384 output tokens and a 40k context ended the same way.
- With the finish turn described below (`LOCAL_FINISH=4096`, 2026-12-22) it resolves: the testbench
  fix came from a finish turn and was accepted in round 1, and the RTL fix was then accepted in
  round 2. That took 5 attempts and 62 minutes of model time. So all 8 resolve with Qwen 4, the
  eighth only with the finish turn.

`python3 bench/bench.py run --blind ...` runs the original 26 with the model told only the failing
tests, their errors, one failing log at HEAD and the source. It does not get the culprit commit, its
diff, the ranked hunks or the waveforms, which measures how much stages 1-2 are worth to the model.

| Qwen 4 (qwen4:35b-a3b, CPU) | With triage evidence | Blind |
|---|---|---|
| Sound fixes, 8,192-token output limit | 26 of 26 (3 of them on a rerun with the 32k context) | 11 of 26 |
| Sound fixes, adding a rerun of the 15 failures at 16,384 tokens and a 40k context | not needed | 13 of 26 |
| Sound fixes, adding a rerun of the remaining 13 with a finish turn (`LOCAL_FINISH=4096`) | not needed | 22 of 26 |
| Proposals rejected by the gate | 0 | 0 before the finish turn, 15 with it |
| Output tokens on the 13 bugs fixed both ways without a finish turn | 23,815 | 84,581 |

The blind column is the best of three runs, so it flatters blind mode slightly: each rerun is also a
fresh sample.

Without a finish turn, every blind failure stopped at the length limit without proposing a fix. Qwen 4
reasons before it answers, and that reasoning counts against the output limit, so "stopped at the
length limit" means the reasoning never ended. `fix.py` saves the reasoning and partial answer of any
stopped reply under `fix.<tag>/`. A probe of `tb_timer_period` (2026-12-21) showed the model naming
the right line and fix in the first eighth of its reasoning (line 40 of 313), then re-checking other
suspects until it was cut off.

The **finish turn** tests that reading. With `LOCAL_FINISH=<tokens>` set, a reply that hits the output
limit while still reasoning gets one more turn: the saved reasoning is handed back, reasoning is
switched off, and the model is asked for its answer. It is off by default, so the other columns are
unchanged. Rerunning the 13 blind failures with it (2026-12-21, CPU, 8.9 hours of model time,
588,740 tokens in and 222,148 out):

- 9 of the 13 now get a sound fix. In 8 of them the accepted answer came from a finish turn; the
  ninth, `skid_fsm_rewrite`, finished its reasoning unaided this time, which is sampling luck.
- Every other attempt in the run also needed the finish turn. Blind, at this limit, this model almost
  never stops reasoning by itself.
- 3 of the 4 that still fail (`csr_w1c_priority`, `timer_reload_port`, `wrap_fix_broke_sat`) used all
  three attempts on wrong fixes, each rejected by the gate.
- The fourth, `event_bundle`, had one wrong fix rejected and then ran out of room inside the finish
  turn itself.

So the earlier "26 against 13" overstated what the evidence is worth in fixes. Most of that gap was a
model that would not stop deliberating, and a cheap second turn closes it to 26 against 22. What the
evidence still buys on this benchmark: the last four bugs, far fewer wrong proposals for the gate to
catch (0 against 15), and about 3.5 times less output. On the original 26 the finish turn has not been tried with the evidence, where it was not needed.

## What this does not show

- The result is perfect because the setup is kind: tiny design, linear history, one bug at a time outside the 8 harder cases, mostly deterministic seeds, millisecond simulations. Treat it as a demonstration of the method, not a measurement.
- Bisecting every failure cost 615 simulations on the demo, and 1,491 since the flaky-test reruns were added. At real simulation cost you would bisect one representative per (signature, test) bucket and confirm the rest with two runs each.
- Localisation only chooses among lines the culprit commit changed. It does no driver tracing, so a bug exposed by a commit but living elsewhere would be missed.
- Flaky failures are handled only for the kind in the benchmark (a test that flips at random); merge commits, failures already present at the last good nightly (reported as "pre-existing" but not analysed) and formal counterexamples are not handled.
- Stage 3 passing simulation means the fix is consistent with these 260 jobs, nothing more. It says nothing about timing, area or untested behaviour, and the model sees the culprit diff, so on bugs this small a correct fix is not a hard test of it.
- The testbench guard in the pipeline itself is weak: a testbench fix is only required to leave unrelated failures failing. A subtly loosened checker could pass; only the benchmark plants known bugs under the repaired checker.
- A simulation that runs over 120 seconds is killed and counted as a failure, and a commit that does not compile fails every job, so bisection blames it.
