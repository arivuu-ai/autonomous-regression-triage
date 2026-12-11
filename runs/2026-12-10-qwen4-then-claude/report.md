# Nightly triage: 9c159bee

156 of 260 jobs failed. 10 were farm failures that pass on retry. The other 146 trace to 4 commits (3 RTL, 1 testbench).

## Stage 0: farm failures

| Kind | Jobs | Pass on retry | Real failure behind it |
|---|---|---|---|
| licence | 15 | 7 | 8 |
| run limit | 8 | 3 | 5 |

## Stage 1: root causes

| # | Failures | Category | First-bad commit | Author | Tests hit |
|---|---|---|---|---|---|
| 1 | 62 | RTL | `6ad8f508` fifo: register full flag to ease in_ready timing | dev-a | fifo_backpressure, fifo_fill_drain, pipe_burst, pipe_e2e |
| 2 | 48 | RTL | `67ed9c86` arb: hold pointer when top requester wins (saves a mux leg) | dev-c | arb_order, arb_random, arb_saturate |
| 3 | 24 | RTL | `a2cea5d4` mac: merge overflow detect into one xor, rename prod to mult | dev-b | mac_random, mac_sat_neg, pipe_throughput |
| 4 | 12 | testbench | `c808be13` tb: model clear/enable priority per review comment | dv-b | mac_clear |

### Why log signatures alone are not enough

Rows are first-error signatures, columns are the root causes above.

| Signature | #1 | #2 | #3 | #4 |
|---|---|---|---|---|
| `ERROR [ASSERT] fifo overflow: push accepted with count=<n>` | 30 |  |  |  |
| `ERROR [SCB] acc mismatch: exp=<n> got=<n> (output #<n>)` | 32 |  | 24 | 12 |
| `ERROR [ARB] grant order mismatch: exp=<n> got=<n>` |  | 20 |  |  |
| `ERROR [ARB] starvation: req[<n>] waited <n> cycles` |  | 28 |  |  |

68 of 146 failures sit in a signature bucket that mixes more than one root cause.

## Stage 2: localisation

### #1 `6ad8f508` fifo: register full flag to ease in_ready timing

- Shortest repro: `python3 triage/sim.py 6ad8f508 fifo_fill_drain 1` fails at 125 ns with `ERROR [ASSERT] fifo overflow: push accepted with count=<n>`
- Same test and seed on the parent commit passes. Of 58 DUT signals compared, 13 differ before the failure.
- First to differ: `tb.dut.full` (wire) at 115 ns, `tb.dut.in_ready` (wire) at 115 ns, `tb.dut.u_fifo.do_push` (wire) at 115 ns, `tb.dut.u_fifo.full` (wire) at 115 ns

| Rank | Location | Evidence | Changed line |
|---|---|---|---|
| 1 | `rtl/fifo.v:20-23` | drives tb.dut.u_fifo.full, which first differs at 115 ns | `reg full_r;` |
| 2 | `rtl/fifo.v:29-30` | drives tb.dut.u_fifo.dout, which first differs at 125 ns | `wire [AW-1:0] raddr = rptr;` |

### #2 `67ed9c86` arb: hold pointer when top requester wins (saves a mux leg)

- Shortest repro: `python3 triage/sim.py 67ed9c86 arb_order 1` fails at 85 ns with `ERROR [ARB] grant order mismatch: exp=<n> got=<n>`
- Same test and seed on the parent commit passes. Of 59 DUT signals compared, 4 differ before the failure.
- First to differ: `tb.dut.u_arb.last` (reg) at 65 ns, `tb.dut.u_arb.gnt` (reg) at 75 ns, `tb.dut.u_arb.idx` (reg) at 75 ns, `tb.dut.gnt` (wire) at 75 ns

| Rank | Location | Evidence | Changed line |
|---|---|---|---|
| 1 | `rtl/arb.v:24` | drives tb.dut.u_arb.last, which first differs at 65 ns | `if (idx != 2'd3) last <= idx;` |
| 2 | `rtl/arb.v:18` | drives tb.dut.u_arb.gnt, which first differs at 75 ns | `gnt   <= {4{1'b0}};` |

### #3 `a2cea5d4` mac: merge overflow detect into one xor, rename prod to mult

- Shortest repro: `python3 triage/sim.py a2cea5d4 mac_sat_neg 8` fails at 190 ns with `ERROR [SCB] acc mismatch: exp=<n> got=<n> (output #<n>)`
- Same test and seed on the parent commit passes. Of 57 DUT signals compared, 3 differ before the failure.
- First to differ: `tb.dut.u_mac.acc` (reg) at 185 ns, `tb.dut.out_acc` (wire) at 185 ns, `tb.dut.u_mac.sum` (wire) at 185 ns

| Rank | Location | Evidence | Changed line |
|---|---|---|---|
| 1 | `rtl/mac.v:30-31` | drives tb.dut.u_mac.acc, which first differs at 185 ns | `acc   <= ovf ? MAXV : sum[AW-1:0];` |
| 2 | `rtl/mac.v:18-19` | drives tb.dut.u_mac.sum, which first differs at 185 ns | `wire signed [15:0] mult = a * b;` |
| 3 | `rtl/mac.v:22` | reads tb.dut.u_mac.sum, which first differs at 185 ns | `wire ovf = sum[AW] ^ sum[AW-1];` |

### #4 `c808be13` tb: model clear/enable priority per review comment

- Shortest repro: `python3 triage/sim.py c808be13 mac_clear 3` fails at 270 ns with `ERROR [SCB] acc mismatch: exp=<n> got=<n> (output #<n>)`
- Same test and seed on the parent commit passes. Of 59 DUT signals compared, 0 differ before the failure.
- DUT behaviour is identical before and after this commit up to the failure, so the checker changed, not the design.

| Rank | Location | Evidence | Changed line |
|---|---|---|---|
| - | `tb/tb.v:81` | no waveform evidence | `if (clear && !dut.mac_en) begin` |
| - | `tb/tb.v:82` | no waveform evidence | `if (dut.mac_en) qh = qh + 1;        // item consumed and dropped: clear wins` |

## Cost

615 extra simulations over 8 commits, 1.9 s wall clock.
## Score against ground truth

- Farm failures: 23 of 23 injected found, 0 false alarms
- Root cause: 146 of 146 failures attributed to a bug that really causes them (0 have more than one independent cause; the earliest commit is reported)
- Clusters: 4 reported, 4 bugs seeded; 4 log-signature buckets for comparison
- fifo_full_lag: category correct (RTL), buggy line rtl/fifo.v:22 is in hunk ranked 1 of 2
- arb_pointer_stuck: category correct (RTL), buggy line rtl/arb.v:24 is in hunk ranked 1 of 2
- mac_neg_sat: category correct (RTL), buggy line rtl/mac.v:30 is in hunk ranked 1 of 3
- tb_clear_priority: category correct (testbench), buggy line tb/tb.v:81 is in hunk ranked 1 of 2
