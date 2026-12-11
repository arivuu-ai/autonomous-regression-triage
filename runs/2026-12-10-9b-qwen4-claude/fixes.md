# Stage 3: fix candidates

4 of 4 clusters have a fix that passed simulation. With all accepted fixes applied together, 0 of 260 jobs fail (was 146 at HEAD, farm failures excluded).

Every fix below is a candidate for human review, not a merge.

| Tier | Model | Clusters tried | Fixes accepted | Attempts | Tokens in / out | Model time |
|---|---|---|---|---|---|---|
| 1 | qwen3.5:9b (local) | 4 | 1 | 2 | 5180 / 2020 | 3466 s |
| 2 | qwen4:35b-a3b (local) | 3 | 2 | 2 | 8617 / 4910 | 2268 s |
| 3 | claude-opus-5-5 (Claude API) | 1 | 1 | 1 | 4001 / 1467 | 15 s |

## #1 `6ad8f508` fifo: register full flag to ease in_ready timing

- Tier error: qwen3.5:9b: could not reach Ollama at http://127.0.0.1:11435: timed out
- Tier error: qwen4:35b-a3b: could not reach Ollama at http://127.0.0.1:11435: timed out
- Result: accepted from claude on attempt 2 overall: all 62 cluster failures pass, no other job changed result
- Root cause: Commit 6ad8f508 registered the full flag as `full_r <= (count == DEPTH)`. That samples the current `count`, so `full` asserts one cycle after the FIFO actually becomes full. In that cycle `in_ready`/`do_push` stay high and a push is accepted at count=8. This overflows the counter and overwrites the unread entry at wptr==rptr.
- Why these tests fail: The lagging full flag first diverges at 115 ns, the cycle `count` reaches 8. fifo_fill_drain and fifo_backpressure fill the FIFO, so a push is accepted while count==8, which triggers the overflow assertion. The overwritten entry corrupts the data the MAC reads, giving the acc mismatches in pipe_e2e and pipe_burst and the later errors in the fill tests. The `dout`/`raddr` hunk is a pure rename; its divergence at 125 ns is only a downstream effect of the overwrite.
- Model confidence: high
- For the reviewer: This keeps the culprit's timing goal: `full`/`in_ready` still come straight from a flop. The flop now takes `count_nxt == DEPTH` instead of `count == DEPTH`, so the flag is exact rather than one cycle late. There is no combinational loop, because `do_push` depends only on the registered `full_r`.

Things to check that simulation cannot show:
- **Timing:** the D-input path of `full_r` is now push/pop → add/sub → compare. That is the same adder `count` already uses, plus a 4-bit compare. Please confirm it meets timing.
- **Pop input path:** in top, `pop` comes from `drain && !empty`, and that logic now feeds the `full_r` D-input as well as `count`.
- **Area:** no extra flops are added; the count adder is shared.

The `raddr` rename hunk is functionally neutral and was left unchanged.

```diff
--- a/rtl/fifo.v
+++ b/rtl/fifo.v
@@ -17,14 +17,18 @@
   reg [W-1:0]  mem [0:DEPTH-1];
   reg [AW-1:0] wptr, rptr;
 
-  // full is registered so in_ready no longer sits on the count compare path
+  // full is registered so in_ready no longer sits on the count compare path.
+  // It is computed from the next-state count so it is valid in the same
+  // cycle that count reaches DEPTH (no one-cycle lag).
   reg full_r;
-  always @(posedge clk) full_r <= rst ? 1'b0 : (count == DEPTH);
   assign full  = full_r;
   assign empty = (count == 0);
 
   wire do_push = push && !full;
   wire do_pop  = pop  && !empty;
+
+  wire [AW:0] count_nxt = count + do_push - do_pop;
+  always @(posedge clk) full_r <= rst ? 1'b0 : (count_nxt == DEPTH);
 
   wire [AW-1:0] raddr = rptr;
   assign dout = mem[raddr];
--- a/rtl/fifo.v
+++ b/rtl/fifo.v
@@ -44,7 +44,7 @@
         wptr      <= wptr + 1'b1;
       end
       if (do_pop) rptr <= rptr + 1'b1;
-      count <= count + do_push - do_pop;
+      count <= count_nxt;
     end
   end
 endmodule
```

Attempt 1 (qwen3.5:9b) was rejected:

```
62 of 62 jobs in this cluster still fail, for example:
  fifo_fill_drain seed 1: ERROR @ 125000 [ASSERT] fifo overflow: push accepted with count=8
  fifo_fill_drain seed 2: ERROR @ 125000 [ASSERT] fifo overflow: push accepted with count=8
  fifo_fill_drain seed 3: ERROR @ 125000 [ASSERT] fifo overflow: push accepted with count=8
  fifo_fill_drain seed 4: ERROR @ 125000 [ASSERT] fifo overflow: push accepted with count=8
  fifo_fill_drain seed 5: ERROR @ 125000 [ASSERT] fifo overflow: push accepted with count=8
```

## #2 `67ed9c86` arb: hold pointer when top requester wins (saves a mux leg)

- Result: accepted from qwen3.5:9b on attempt 1 overall: all 48 cluster failures pass, no other job changed result
- Root cause: The first-bad commit (67ed9c86) introduced a bug by adding `if (idx != 2'd3)` to prevent updating `last` when the winner is index 3. This breaks round-robin arbitration because on the next cycle, `last` retains its old value instead of being updated to 3, causing incorrect grant order and starvation.
- Why these tests fail: The arb_order tests expect grants in request order (0→1→2→3). When winner is index 3, `last` should update to 3 for proper rotation. Without this update, subsequent cycles start from wrong `last` value, causing grant order mismatch errors and starvation.
- Model confidence: high
- For the reviewer: The original commit's purpose was to 'save a mux leg' by avoiding an unnecessary update when winner is index 3. However, this optimization breaks round-robin semantics. The fix restores correct rotation behavior. No timing or area impact expected since we're reverting to the original logic.

```diff
--- a/rtl/arb.v
+++ b/rtl/arb.v
@@ -21,7 +21,7 @@
         idx = last + i[1:0];
         if (!found && req[idx]) begin
           gnt[idx] <= 1'b1;
-          if (idx != 2'd3) last <= idx;
+          last <= idx;
           found     = 1'b1;
         end
       end
```

## #3 `a2cea5d4` mac: merge overflow detect into one xor, rename prod to mult

- Tier error: qwen3.5:9b: output hit the 4096-token cap without finishing
- Result: accepted from qwen4:35b-a3b on attempt 1 overall: all 24 cluster failures pass, no other job changed result
- Root cause: Commit a2cea5d4 collapsed the two sign-specific overflow flags (ovf_pos/ovf_neg) into a single direction-less flag `ovf = sum[AW] ^ sum[AW-1]`. The XOR is still a correct *detector* of overflow, but the saturation value was then hard-wired to MAXV for every overflow. Negative overflow (acc goes below MINV) now saturates to +131071 instead of -131072, which is exactly the observed signature: `exp=-131072 got=131071` on mac_sat_neg, and the same wrong-direction saturation on the negative-overflow cases inside mac_random / pipe_throughput. The rename prod->mult is cosmetic and harmless.
- Why these tests fail: mac_sat_neg drives operands that push the accumulator past the negative rail; the reference model clamps to MINV, the DUT now clamps to MAXV. mac_random and pipe_throughput hit the same path on the seeds whose stimulus produces a negative overflow.
- Model confidence: high
- For the reviewer: 1) The commit's stated purposes are preserved: the overflow detect stays a single XOR term and the prod->mult rename is kept. Only the missing half of the semantics (which rail to saturate to) is restored, so this is a correction, not a revert.
2) `MINV` was dead code after a2cea5d4; it is used again here. If any lint/unused-parameter check was added on the assumption MINV is unused, it will now report differently.
3) Timing/area: the acc register D-mux select now depends on sum[AW] in addition to ovf. sum[AW] is already computed for ovf, so this adds at most one 2:1 mux stage on the acc datapath and no new critical path of consequence, but worth a look if mac is on a tight timing corner.
4) `sat` is unchanged (still asserted for any overflow), so downstream consumers that only look at sat see no behavioural change; only the acc value on negative overflow changes. Please confirm no test or downstream block was updated in a2cea5d4 to expect MAXV on negative overflow (the reference model in the failing logs expects MINV, so it looks consistent).
5) pipe_throughput has only 1 failing seed and shares the same signature; if it still fails after this fix it is likely a separate cluster (e.g. the registered `full` in fifo.v changing back-pressure timing) and should be re-bisected rather than patched here.

```diff
--- a/rtl/mac.v
+++ b/rtl/mac.v
@@ -18,8 +18,11 @@
   wire signed [15:0] mult = a * b;
   wire signed [AW:0] sum  = acc + mult;
 
-  // sum has one guard bit: overflow when the top two bits disagree
-  wire ovf = sum[AW] ^ sum[AW-1];
+  // sum has one guard bit: overflow when the top two bits disagree.
+  // The XOR still detects overflow in one term; sum[AW] carries the direction
+  // of the overflow (1 = negative, 0 = positive) so saturation picks the right rail.
+  wire ovf     = sum[AW] ^ sum[AW-1];
+  wire ovf_neg = sum[AW];
 
   always @(posedge clk) begin
     valid <= 1'b0;
--- a/rtl/mac.v
+++ b/rtl/mac.v
@@ -30,7 +30,7 @@
       acc <= 0;
       sat <= 1'b0;
     end else if (en) begin
-      acc   <= ovf ? MAXV : sum[AW-1:0];
+      acc   <= ovf ? (ovf_neg ? MINV : MAXV) : sum[AW-1:0];
       sat   <= ovf;
       valid <= 1'b1;
     end
```

## #4 `c808be13` tb: model clear/enable priority per review comment

- Tier error: qwen3.5:9b: output hit the 4096-token cap without finishing
- Result: accepted from qwen4:35b-a3b on attempt 1 overall: all 12 cluster failures pass, no other job changed result
- Root cause: The culprit commit c808be13 inverted the clear/enable priority in the TB reference model. The DUT (rtl/mac.v, documented as 'clear has priority over en') zeroes acc/sat whenever clear is high, regardless of mac_en, and the FIFO still pops the item that was in flight (mac_en = !empty && drain drives fifo.pop). The parent model captured exactly that: on clear it forced exp_acc/exp_sat to 0 and, when mac_en was also high, advanced qh to account for the item that the DUT consumed and dropped. The commit changed the guard to `clear && !dut.mac_en` and deleted the `qh = qh + 1` line, so in the clear&&mac_en case the model now falls into the accumulate branch: it adds an item the DUT threw away and keeps a running sum the DUT reset. That is enable-over-clear priority, the opposite of the DUT, which is why the waveform diff shows zero DUT divergence but the checker drifts (exp=-453 vs got=12 at output #15 and growing). Only mac_clear drives clear_pct, so only this cluster is affected.
- Why these tests fail: mac_clear is the only test with clear_pct > 0, so it is the only one that can assert clear in the same cycle as mac_en. Every failing seed reports the same 'acc mismatch' signature and the divergence starts at the first clear&&mac_en collision.
- Model confidence: high
- For the reviewer: This restores the parent-commit semantics of the scoreboard's clear branch, i.e. it undoes the substance of c808be13 rather than patching around it. The commit's stated purpose ('model clear/enable priority per review comment') is preserved by the restored code: clear does win, matching rtl/mac.v's documented behaviour and the DUT waveform, which the comparison stage showed is identical between the passing parent and the failing commit. Two things for the human reviewer:

1. If the review comment that motivated c808be13 actually asked for enable-over-clear priority, then the disagreement is not in the testbench at all - the DUT (rtl/mac.v, and the mac.v header comment) would have to change, and that is outside the tb/-only scope of this fix. Please confirm the review comment's intent before merging; as written, the DUT is the spec and the TB must follow it.

2. Behavioural note that simulation cannot show: with clear having priority, an item that is in the FIFO at the moment clear asserts is silently consumed and dropped (fifo.pop is driven by mac_en = !empty && drain, independent of clear). The model now accounts for that drop via the qh increment, so the end-of-test output-count check (n_out vs n_exp) stays consistent. If the design intent is that clear should not discard in-flight data, that is a DUT change (gate the pop, or hold the head), not a TB change, and would need its own cluster.

No RTL, timing or area impact: the edit is confined to the testbench reference model and touches only the branch taken when clear is asserted, which no other test exercises (clear_pct is 0 everywhere except mac_clear).

```diff
--- a/tb/tb.v
+++ b/tb/tb.v
@@ -78,8 +78,9 @@
       $display("ERROR @ %0t [SCB] dut consumed an item that was never pushed", $time);
       bump;
     end
-    if (clear && !dut.mac_en) begin
+    if (clear) begin
       exp_acc = 0; exp_sat = 0;
+      if (dut.mac_en) qh = qh + 1;        // item consumed and dropped: clear wins
     end else if (dut.mac_en) begin
       {ra, rb} = q[qh % 16384];
       qh = qh + 1;
```
