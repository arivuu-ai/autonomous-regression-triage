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

    python3 -m pytest tests    # 79 tests, about 7 minutes, no model needed

The tests run the demo end to end with a scripted model, build four benchmark cases (two bugs
on the same jobs, a blocked pair, a flaky test, a weakened testbench fix), and check the gate's
rules, the router, bisection and the waveform comparison directly.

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
be fixed by weakening a checker. Three more checks sit behind that gate
(see "Checks behind the gate"). Accepted fixes are candidates for review, not
merges.

Stages 0-2 run experiments (reruns, bisects, wave diffs) instead of reading
logs. The report includes a table showing why log signatures are not enough:
one signature, `acc mismatch`, covers three different root causes.

## Checks behind the gate

The gate's rule (the cluster's jobs pass, nothing else changes) can be satisfied by fixes that
should not be accepted. Four more checks in `fix.py` cover the cases an audit found (2026-12-22):

| Check | What it stops | How |
|---|---|---|
| Testbench guard | A testbench "fix" that makes the failing jobs pass by checking less | Up to 96 small bugs are planted in the design, one at a time (`==` to `!=`, `+` to `-`, a constant flipped). A job that caught one before must still catch it: passing jobs outside the cluster are compared with the testbench as it was, the cluster's own jobs with the culprit's parent commit, where they last passed. `TB_MUTANTS=0` switches it off. |
| Flaky rate | A fix that makes an unrelated flaky test fail more often without breaking it outright | Each flaky test outside the cluster is run 6 times per seed with and without the fix. The fix is rejected if a rise that large would happen by chance less than 1 time in 1,000 (Fisher's exact test). |
| Same-round fixes together | Two fixes that each pass alone but not together | Fixes accepted in one round are gated as a set. If the set fails they are added one at a time, and one that fails on top of the others loses its acceptance and is retried in the next round. |
| Provisional base | Two bugs on the same jobs where the fix that must land first never arrives (the model call failed), so nothing is accepted and nothing is retried | When a round accepts nothing, the best rejected fixes that changed nothing outside their own cluster go into a provisional base and the other clusters get a turn on it. Whatever passes is accepted only if the whole set passes the gate together on the real base. |

Checked on the benchmark: the reference fixes of all 5 testbench bugs pass the guard, and 4
hand-written fixes that switch off the failing check, all of which the gate alone accepts, are
rejected (a fifth is rejected by the gate itself). The guard adds about 3 minutes to a testbench fix
that passes the gate. All 8 harder cases still resolve with the perfect model.

## Layout

- `design/` baseline RTL (FIFO -> MAC, arbiter) and self-checking testbench
- `designs/picorv32/` an open-source RISC-V core with an adapted testbench and 48 firmware tests; `designs/picorv32_fw/` builds the firmware (see "Porting to a real design")
- `triage/history.py` builds a 9-commit history: 3 RTL bugs, 1 testbench bug, 4 benign commits
- `triage/regress.py` runs 13 tests x 20 seeds at HEAD and injects farm failures
- `triage/triage.py` stages 0-2; reads only logs, results and the git repo
- `triage/score.py` checks the output against ground truth built a different way (single-bug builds, not history)
- `triage/fix.py` stage 3; uses `claude-opus-5-5`, with server-side fallback if the model declines
- `triage/router.py` decides which model tiers a cluster is sent to; learns a track record from benchmark results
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

### Router (`triage/router.py`)

Escalation is safe but slow when the cheap tier was never going to fix a cluster: it spends its
three attempts first. The router can drop a tier for a cluster before it is tried, and the report
says why:

    python3 triage/router.py learn qwen3.5-9b=qwen3.5:9b qwen4=qwen4:35b-a3b claude=claude   # tags=model
    python3 triage/router.py eval                                  # replay the benchmark with and without routing
    python3 triage/fix.py --tiers qwen3.5:9b,qwen4:35b-a3b,claude --route bench/router_policy.json
    python3 triage/fix.py --tiers qwen4:35b-a3b,claude --frontier-off     # never calls the API

| Reason a tier is dropped | Rule |
|---|---|
| frontier off | `--frontier-off` was given and the tier is the Claude API |
| will not fit | the prompt is larger than the local context window (`LOCAL_CTX`) |
| track record | on 5 or more past clusters sharing a key, the tier produced a sound fix less than a third of the time |

The keys are the culprit's category (RTL, testbench, mixed), whether it touched one file or several,
and each file it touched. The track record is `bench/router_policy.json`, learned from saved
benchmark results. A router only removes tiers: the last tier allowed is never dropped for its
record, and whatever is tried still has to pass the gate.

What it is worth today, measured by replaying the 26 bugs through the chain
qwen3.5:9b -> qwen4:35b-a3b -> claude with a policy that never saw the bug being routed:

| | Bugs fixed | Model time | Calls to qwen3.5:9b | to qwen4:35b-a3b | to Claude |
|---|---|---|---|---|---|
| Fixed chain (escalate on rejection) | 26 of 26 | 29,233 s | 26 | 9 | 0 |
| Routed, track record needs 5 past clusters | 26 of 26 | 29,233 s | 26 | 9 | 0 |
| Routed, track record needs 3 past clusters | 26 of 26 | 29,268 s | 23 | 12 | 0 |

So on this benchmark the track record buys nothing yet. With 26 bugs no key has enough history to
justify skipping the small model, and with a looser rule the router skipped it on three bugs it
would have fixed and on none of the nine it could not. The nine do not share a feature triage can
see (three touch the FIFO, three are testbench bugs, two more span two files, one is the skid rewrite). The router's value today
is the frontier-off switch, the fit check, and a record of each decision; the track-record rule
needs more bugs before it earns its place. The replay also answers the proposal's question for this
benchmark: with triage evidence, no bug needed the frontier model.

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

### Results so far (local models on CPU, 2026-12-14 and 12-15; Claude API, 2026-12-22)

| Class | Bugs | qwen3.5:9b | qwen4:35b-a3b | claude-opus-5-5 |
|---|---|---|---|---|
| easy | 6 | 5 | 6 | 6 |
| subtle | 4 | 3 | 4 | 4 |
| noisy | 4 | 3 | 4 | 4 |
| multifile | 3 | 1 | 3 | 3 |
| trap | 4 | 3 | 4 | 4 |
| tb | 5 | 2 | 5 | 5 |
| all | 26 | 17 | 26 | 26 |

Counts are fixes that were accepted and sound; no model had a fix accepted that was not
sound. Each local column combines two runs, kept under separate tags in `bench/build/report.md`:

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
  did not apply. With evidence no model has needed to recover after simulation rejected a fix;
  in blind runs and on the harder cases both Qwen 4 and Claude have (accepted on a second or third
  attempt after the gate's feedback).
- A single Qwen 4 run of all 26 at `LOCAL_CTX=32768 LOCAL_MAX_OUT=8192 LOCAL_FINISH=4096` (tag
  `qwen4-finish`, 2026-12-22, with the checks behind the gate switched on) also fixed all 26 on the
  first attempt, with no length-limit failure and no timeout: 10,640 s of model time, 225,848
  tokens in and 81,323 out. The finish turn was used once (`timer_reload_port`). All five testbench
  fixes passed the testbench guard. So the two-run column above is not an artefact of rerunning
  the failures: one setting does it. The run was interrupted by a machine crash after 21 bugs and
  the other 5 were run after the restart; no bug was run twice.
- claude-opus-5-5 fixed all 26 on the first attempt in 241 s of model time in total, against
  16,564 s for Qwen 4 on this CPU (about 9 s a bug against 10 minutes). It used 295,343 tokens in
  and 23,050 out; Qwen 4 used 211,210 in and 78,439 out, most of the output being reasoning.
- So with triage evidence the local model matches the frontier model on fixes, and the frontier
  model's advantage on this benchmark is speed. Both are at the ceiling, which means these 26 bugs
  cannot show how far apart the two are on harder work.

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
- A fix that makes an unrelated flaky test fail more often is now compared by rate (see "Checks behind
  the gate"). With 60 runs a side, a rise from one failure in three to two in three is caught; a
  small rise is not.
- Fixes accepted in the same round are now gated together before the round counts.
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
- Rerun on the code with the checks behind the gate (2026-12-22): without the finish turn it still
  does not resolve. The provisional base did engage: the partial RTL fix went into it and the
  testbench cluster got a turn on top, but that call hit the output limit as well. With the finish
  turn it resolves again the same way (testbench fix accepted in round 1 after passing the
  testbench guard, RTL fix in round 2; 5 attempts, 67 minutes). So for this model on this case the
  finish turn is what matters, and the provisional base has only been shown to work with scripted
  model replies (`tests/test_pipeline.py`).

**Claude on these cases** (claude-opus-5-5, 2026-12-22):
- Before the checks behind the gate were added: 7 of 8. On `two_bugs_overlap` both clusters had a
  fix accepted in round 1, each alone, and the two did not apply together: the timer fix had also
  patched part of the other bug. This is the same-round gap happening for real.
- With the checks: 8 of 8, in 18 attempts and about 9 minutes of model time. In this run the
  conflict did not recur (the model's third attempt differed), so the 8 of 8 does not by itself show
  the together-check working. Replaying the earlier run's proposals through the new code does: the
  second fix loses its acceptance with "passes the gate alone, but not together with the fix
  accepted in the same round for cluster 1", and the night is reported as 1 of 2 fixed with 3 jobs
  still failing, in place of two accepted fixes that cannot be merged.
- Claude also hit its 16,000-token output limit once on `rtl_and_tb_overlap` and once on
  `masked_crc_by_skid`, each time on the cluster that cannot pass until the other bug is fixed.

`python3 bench/bench.py run --blind ...` runs the original 26 with the model told only the failing
tests, their errors, one failing log at HEAD and the source. It does not get the culprit commit, its
diff, the ranked hunks or the waveforms, which measures how much stages 1-2 are worth to the model.

| | With triage evidence | Blind |
|---|---|---|
| **Claude (claude-opus-5-5)**: sound fixes | 26 of 26, all first attempt | 26 of 26, all first attempt |
| Claude: output tokens on the 26 | 23,050 | 20,316 |
| **Qwen 4 (qwen4:35b-a3b, CPU)** | | |
| Sound fixes, 8,192-token output limit | 26 of 26 (3 of them on a rerun with the 32k context) | 11 of 26 |
| Sound fixes, adding a rerun of the 15 failures at 16,384 tokens and a 40k context | not needed | 13 of 26 |
| Sound fixes, adding a rerun of the remaining 13 with a finish turn (`LOCAL_FINISH=4096`) | not needed | 22 of 26 |
| Proposals rejected by the gate | 0 | 0 before the finish turn, 15 with it |
| Output tokens on the 13 bugs fixed both ways without a finish turn | 23,815 | 84,581 |

Qwen 4's blind column is the best of three runs, so it flatters blind mode slightly: each rerun is
also a fresh sample. Claude does not need the evidence on these bugs: blind, it fixed all 26 on the
first attempt with about the same output. On this benchmark the triage evidence is what lets the
local model keep up, not something the frontier model depends on.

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
catch (0 against 15), and about 3.5 times less output. With the evidence, a run of the original 26 with the finish turn switched on used it once and fixed all 26 (above).

## Porting to a real design (`designs/picorv32`)

Everything above runs on a 300-line design written for this prototype. To see what breaks on a real
one, the pipeline was pointed at [PicoRV32](https://github.com/YosysHQ/picorv32) (ISC licence,
commit `ef203c2`): a RISC-V CPU of 3,049 lines and eight modules in one file, behind an AXI4-Lite
adapter, running real firmware. The nightly is 48 tests x 10 seeds: 45 instruction tests from
riscv-tests, two C programs and upstream's whole firmware image. The seed sets the bus handshake
timing and the interrupt phase. A test takes about a second; the two longest take 10 to 15.

    python3 bench/bench.py build --pico                    # 15 seeded-bug histories, validated
    python3 bench/bench.py run --pico --tier claude --tag claude
    python3 bench/bench.py report

The firmware sources and the script that builds the images are in `designs/picorv32_fw/` (needs a
RISC-V gcc; the built images are checked in, so running the benchmark does not).

**What the design has to provide.** The stages read only logs, results and git, but they assume a
layout: `rtl/*.v` and `tb/tb.v`, a top module `tb` with the design instantiated as `dut`, plusargs
`+TEST`, `+SEED` and `+DUMP`, log lines `ERROR @ <time> [TAG] ...` and `TEST PASSED`, and a
`tests.list`. PicoRV32's RTL is used unchanged. Its testbench was adapted to this contract (about
350 lines): seeded bus timing, a console monitor that turns the firmware's own `ERROR` print into a
tagged log line, bus and memory checks, and a cycle budget per test. On a customer's design this
adapter is the first piece of work, and it is their simulator and their log format, not Icarus.

**What had to change in the pipeline.** Four things, none of them in the method:

- *Several modules in one file.* Mapping a changed line to waveform signals assumed one module per
  file. It now maps each line to the module that holds it and to that module's instance names.
- *Files beside the testbench.* A simulation now runs in its source tree, so the testbench can load
  firmware images.
- *Bytes that are not text.* A broken CPU prints garbage on its console; reading a log no longer
  assumes UTF-8.
- *Cost knobs.* Simulations here are a thousand times longer than on the toy design, so the number
  run side by side (`SIM_THREADS`), the time allowed per planted bug (`TB_MUTANT_TIMEOUT`) and the
  seeds each planted bug is run on (`TB_GUARD_SEEDS`) are now settings.

**The 15 bugs.** One per history, each among five benign commits: 6 easy, 2 subtle, 2 noisy, 1 trap
and 4 testbench (`bench/scenarios_pico.py`). They are single-line or few-line slips of the kind a
refactor makes: a sign extension taken from the wrong bit, a signed comparison where unsigned was
meant, a write strobe for the wrong half, a handshake that waits for the wrong signal.

**Stages 0-2.** All 15 histories validate: the 25 injected farm failures are set aside, the seeded
commit is blamed, and the line that holds the bug is ranked first, including the one hidden among
seven changed places. Triage takes 4 to 12 minutes per history, 207 to 477 extra simulations, and
about an hour (4,347 simulations) for each of the three bugs that fail every job, because every
failing job is bisected. Bisecting one representative per signature would remove most of that.

**Stage 3 with a perfect model.** The hand-written fix for each of the 15 was replayed through
fix.py: all 15 were accepted and sound on the held-out jobs, first attempt, and the trap's plain revert
does not compile, as intended. A design fix takes about 4 minutes to gate
(480 jobs at HEAD, 480 on the candidate, then 480 held-out jobs). A testbench fix takes 30 to 40
minutes, nearly all of it the testbench guard: 32 planted bugs, each simulated on two seeds of every
test, under three testbenches.

**What this showed that the toy design did not.**

- *Functional bugs here fail on every seed.* A search over 233 single-token changes in the fetch,
  interrupt and bus logic found one whose failures depend on the seed, and that one breaks almost
  everything. Randomising bus timing does not make a CPU bug intermittent; it would take randomised
  programs. So the benchmark has no seed-dependent RTL bug, and the flaky-rate check is not
  exercised here.
- *Some bugs are invisible.* Four of the first candidate bugs (a branch-target bit, two interrupt
  paths, a jump immediate) failed no test at all. The pipeline cannot triage what the regression
  does not catch.
- *"No design signal differs" is not a reliable sign of a testbench bug.* On the toy design a
  checker bug left every design signal identical. Here a bug in the testbench's memory model
  changes 189 of 421 design signals, because the testbench feeds the design. The category still
  comes from which files the commit touched, which is right in all 15.
- *The whole design no longer fits a small model's window.* The prompt carries every RTL file: 95 KB,
  about 35,000 tokens, more than the 32,768-token context the local model ran with on the toy
  design. The router's "will not fit" rule fires, so the local run below asks for a 65,536-token window. On
  a design ten times this size the prompt must be cut down to the modules around the suspect line.
  Not built.
- *The testbench guard is the expensive check.* At the toy design's settings (96 planted bugs on
  every job) it would take hours per candidate. Cut to 32 planted bugs on two seeds per test it
  takes about half an hour and still accepted all four right testbench fixes.

**Qwen 4 on these 15** (qwen4:35b-a3b on the CPU, 2026-12-22, tag `qwen4-ctx64k`,
`LOCAL_CTX=65536 LOCAL_MAX_OUT=8192 LOCAL_FINISH=4096 LOCAL_IDLE=2400 LOCAL_TIMEOUT=5400`, with the
triage evidence):

| Class | Bugs | Accepted / sound |
|---|---|---|
| easy | 6 | 6 / 6 |
| subtle | 2 | 2 / 2 |
| noisy | 2 | 2 / 2 |
| trap | 1 | 1 / 1 |
| tb | 4 | 4 / 4 |
| all | 15 | 15 / 15 |

All 15 on the first attempt, none needing the finish turn, with no wrong proposal for the gate to
catch: 813,946 tokens in, 57,296 out, 3.0 hours of model time. The cost has moved from writing to
reading. Each prompt is about 39,000 tokens (54,000 with the testbench), so a bug costs 7 to 26
minutes of model time on this CPU against under 7 on the toy design, almost all of it reading the
source. Nothing left the machine.

This is still a kind test of the model: one bug per history, and the model is shown the culprit
diff with the suspect line ranked first. It says the pipeline and a local model carry over to a real
3,000-line core. It does not say how they do on bugs that need the design understood, and the
Claude baseline has not been run on these 15.

## What this does not show

- The result is perfect because the setup is kind: tiny design, linear history, one bug at a time outside the 8 harder cases, mostly deterministic seeds, millisecond simulations. Treat it as a demonstration of the method, not a measurement.
- Bisecting every failure cost 615 simulations on the demo, and 1,491 since the flaky-test reruns were added. At real simulation cost you would bisect one representative per (signature, test) bucket and confirm the rest with two runs each.
- Localisation only chooses among lines the culprit commit changed. It does no driver tracing, so a bug exposed by a commit but living elsewhere would be missed.
- Flaky failures are handled only for the kind in the benchmark (a test that flips at random); merge commits, failures already present at the last good nightly (reported as "pre-existing" but not analysed) and formal counterexamples are not handled.
- Stage 3 passing simulation means the fix is consistent with these 260 jobs, nothing more. It says nothing about timing, area or untested behaviour, and the model sees the culprit diff, so on bugs this small a correct fix is not a hard test of it.
- The testbench guard plants only simple bugs (an operator or a constant changed on one line). A checker loosened in a way none of them exercises would still pass, and a right fix could be rejected if a later commit legitimately changed what a test detects; neither has been seen on the benchmark.
- The provisional base handles bugs that block each other only when at least one rejected fix left every job outside its cluster alone. Three or more bugs blocking each other in a chain have not been tried.
- Budget timeouts from runs before 2026-12-21 were not saved as results, so the saved token and time totals for those runs are slightly low. This cannot be repaired without rerunning them.
- A simulation that runs over 120 seconds is killed and counted as a failure, and a commit that does not compile fails every job, so bisection blames it.
