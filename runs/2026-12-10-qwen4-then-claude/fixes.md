# Stage 3: fix candidates

4 of 4 clusters have a fix that passed simulation. With all accepted fixes applied together, 0 of 260 jobs fail (was 146 at HEAD, farm failures excluded).

Every fix below is a candidate for human review, not a merge.

| Tier | Model | Clusters tried | Fixes accepted | Attempts | Tokens in / out | Model time |
|---|---|---|---|---|---|---|
| 1 | qwen4:35b-a3b (local) | 4 | 4 | 4 | 13821 / 10077 | 2750 s |
| 2 | claude-opus-5-5 (Claude API) | 0 | 0 | 0 | 0 / 0 | 0 s |

## #1 `6ad8f508` fifo: register full flag to ease in_ready timing

- Result: accepted from qwen4:35b-a3b on attempt 1 overall: all 62 cluster failures pass, no other job changed result
- Root cause: Commit 6ad8f508 replaced the combinational full flag with a registered copy of it. full_r is (count == DEPTH) delayed by one clock, so for exactly one cycle after the FIFO reaches DEPTH entries full/in_ready still read 0 and do_push lets a write through. That is the 'push accepted with count=8' overflow: count runs past DEPTH, wptr wraps over live entries, and the corrupted stream then produces the MAC accumulator mismatches in pipe_e2e/pipe_burst. The waveform diff confirms it — tb.dut.full / in_ready / do_push are the first signals to diverge, at the same instant, and the second changed hunk (raddr) only follows as a consequence of the corrupted read pointer.
- Why these tests fail: fifo_fill_drain and fifo_backpressure drive the FIFO to exactly DEPTH and check the overflow assertion; pipe_e2e and pipe_burst push enough sustained traffic that the one-cycle-late full flag always leaks a write, so the MAC sees wrong operands.
- Model confidence: high
- For the reviewer: The commit's stated purpose (taking the count compare off the in_ready path) is not achievable inside this FIFO without changing the interface contract: full is by definition a function of the registered count, so any registered version of it is either one cycle late (overflow, this bug) or one cycle early (loses a slot of throughput and changes backpressure behaviour the tests observe). I have undone that part rather than trying to keep it. If in_ready timing is a genuine closure problem, do it at the boundary instead: register in_ready in top.v against a credit/almost-full threshold, or pipeline the whole input stage — not by delaying full inside fifo.v. Also note the second hunk of the culprit commit (wire [AW-1:0] raddr = rptr) is functionally inert; I left it in place since it is harmless cleanup, but it can be dropped if you want the file to match the pre-culprit revision exactly. No area/timing regression is expected from this fix beyond restoring the original combinational path from count to full/in_ready, which is what the design had before 6ad8f508.

```diff
--- a/rtl/fifo.v
+++ b/rtl/fifo.v
@@ -17,10 +17,9 @@
   reg [W-1:0]  mem [0:DEPTH-1];
   reg [AW-1:0] wptr, rptr;
 
-  // full is registered so in_ready no longer sits on the count compare path
-  reg full_r;
-  always @(posedge clk) full_r <= rst ? 1'b0 : (count == DEPTH);
-  assign full  = full_r;
+  // full must be exact: a registered copy of (count == DEPTH) is one cycle late,
+  // so a push is accepted on the cycle the FIFO is already full (overflow).
+  assign full  = (count == DEPTH);
   assign empty = (count == 0);
 
   wire do_push = push && !full;
```

## #2 `67ed9c86` arb: hold pointer when top requester wins (saves a mux leg)

- Result: accepted from qwen4:35b-a3b on attempt 1 overall: all 48 cluster failures pass, no other job changed result
- Root cause: Commit 67ed9c86 gated the round-robin pointer update with `if (idx != 2'd3)`. When the winning requester is index 3, `last` is no longer advanced, so the next cycle's search restarts from the same `last` and re-selects the same top requester. Index 3 therefore never hands the pointer on: lower-index requesters are skipped indefinitely (starvation errors) and the grant sequence no longer follows round-robin order (grant order mismatch, e.g. exp=0001 got=1000). The waveform diff confirms `u_arb.last` is the first signal to diverge (65 ns), with `gnt`/`idx` following at 75 ns — exactly the pointer-stuck behaviour.
- Why these tests fail: arb_order (20 seeds) sees the order deviation, arb_saturate (20) and arb_random (8) see the starvation signature; all three are the same single RTL defect in rtl/arb.v.
- Model confidence: high
- For the reviewer: The commit's stated purpose ('hold pointer when top requester wins, saves a mux leg') cannot be kept: holding `last` when idx==3 is precisely what breaks round-robin fairness, so that part of the commit is undone rather than corrected. There is no real area/timing saving anyway — `last` is a register with a feedback path either way, and the guard actually adds a 2-bit comparator on the `last` enable path while removing nothing. The companion cosmetic change (`gnt <= {4{1'b0}}` instead of `4'b0000`) is functionally identical and is left untouched. No other files are modified, so unrelated clusters (fifo full_r, mac saturation) are unaffected. Worth a quick look at whether any downstream consumer was written to tolerate the stuck-pointer behaviour; if so it will now see correct round-robin grants and should be re-checked.

```diff
--- a/rtl/arb.v
+++ b/rtl/arb.v
@@ -21,7 +21,7 @@
         idx = last + i[1:0];
         if (!found && req[idx]) begin
           gnt[idx] <= 1'b1;
-          if (idx != 2'd3) last <= idx;
+          last     <= idx;
           found     = 1'b1;
         end
       end
```

## #3 `a2cea5d4` mac: merge overflow detect into one xor, rename prod to mult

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

- Result: accepted from qwen4:35b-a3b on attempt 1 overall: all 12 cluster failures pass, no other job changed result
- Root cause: The culprit commit c808be13 was meant to make the TB reference model honour 'clear has priority over en' (as rtl/mac.v documents and implements: `if (rst || clear) acc <= 0; else if (en) ...`). The code it landed does the opposite. By gating the clear branch with `!dut.mac_en`, the cycle where clear and mac_en are both high now falls into the `else if (dut.mac_en)` branch, so the model accumulates the item that the DUT is simultaneously dropping and zeroing. The commit also deleted the `qh = qh + 1` that accounted for that dropped item, so the model's queue head no longer tracks the FIFO pop. Only mac_clear exercises this (it is the only test with clear_pct > 0), which is exactly the 12 failing seeds; every other test drives clear=0 and is bit-identical either way, consistent with the waveform evidence that the DUT is unchanged and only the checker moved.
- Why these tests fail: mac_clear drives drain_pct=100, so mac_en is high whenever the FIFO is non-empty, and clear_pct=rnd_t(3) makes clear&&mac_en occur regularly. Each such cycle the DUT zeroes acc/sat and consumes the item, while the model keeps accumulating -> 'acc mismatch: exp=... got=...' from the first clear-overlap onward.
- Model confidence: high
- For the reviewer: 1) This is a testbench-only change; there is no RTL, timing or area impact. 2) The commit's stated purpose ('model clear/enable priority') is preserved, not reverted blindly: the model again zeroes exp_acc/exp_sat on clear and consumes the in-flight item, which is what rtl/mac.v does. The mistake was the `&& !dut.mac_en` qualifier plus the removal of the qh increment, both of which inverted that priority. 3) Please confirm the spec really is 'clear consumes/drops the item being accumulated'. The TB now matches the RTL, but if the intent were that clear must not consume an item, the fix belongs in rtl/mac.v (out of scope here, and it would change DUT behaviour for other clusters). 4) Note the model samples clear/mac_en on the same posedge as the DUT, so the drop accounting is cycle-exact; if a future RTL change makes clear asynchronous or adds a clear latency, this model will need the same change. 5) No other test is affected: all other tests set clear_pct=0, so `clear` is never asserted and the two model variants are equivalent for them.

```diff
--- a/tb/tb.v
+++ b/tb/tb.v
@@ -78,8 +78,12 @@
       $display("ERROR @ %0t [SCB] dut consumed an item that was never pushed", $time);
       bump;
     end
-    if (clear && !dut.mac_en) begin
+    // clear has priority over en (see rtl/mac.v): the accumulator is zeroed
+    // and an item consumed in the same cycle is dropped, so the model must
+    // mirror both effects.
+    if (clear) begin
       exp_acc = 0; exp_sat = 0;
+      if (dut.mac_en) qh = qh + 1;   // item consumed and dropped: clear wins
     end else if (dut.mac_en) begin
       {ra, rb} = q[qh % 16384];
       qh = qh + 1;
```
