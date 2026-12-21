`timescale 1ns/1ps
// Self-checking testbench. +TEST=<name> +SEED=<n> [+DUMP=<file.vcd>]
module tb;
  localparam DEPTH = 8;
  localparam signed [17:0] MAXV = 18'sh1ffff;
  localparam signed [17:0] MINV = 18'sh20000;

  reg clk = 0, rst = 1;
  always #5 clk = ~clk;

  reg         in_valid = 0;
  reg  [7:0]  in_a = 0, in_b = 0;
  wire        in_ready;
  reg         drain = 0, clear = 0;
  reg  [3:0]  req = 0;
  wire [3:0]  gnt;
  wire        out_valid, out_sat;
  wire signed [17:0] out_acc;

  top dut (
    .clk(clk), .rst(rst), .in_valid(in_valid), .in_ready(in_ready), .in_a(in_a), .in_b(in_b),
    .drain(drain), .clear(clear), .out_valid(out_valid), .out_acc(out_acc), .out_sat(out_sat),
    .req(req), .gnt(gnt)
  );

  // ---------------------------------------------------------------- config
  reg [8*24-1:0] test;
  reg [8*512-1:0] dumpfile;
  integer seed, seed_t, seed_d, seed_a;
  integer n_items = 100, push_pct = 60, drain_pct = 60, clear_pct = 0, val_mode = 0;
  integer burst = 0, assert_en = 0, arb_mode = 0, arb_keep = 0, min_cycles = 0;
  integer errors = 0;

  function integer rnd_t(input integer n); begin rnd_t = {$random(seed_t)} % n; end endfunction
  function integer rnd_d(input integer n); begin rnd_d = {$random(seed_d)} % n; end endfunction
  function integer rnd_a(input integer n); begin rnd_a = {$random(seed_a)} % n; end endfunction

  task configure; begin
    if      (test == "smoke")             begin n_items = 20;  push_pct = 50;  drain_pct = 100; end
    else if (test == "fifo_fill_drain")   begin n_items = 40;  burst = 2; assert_en = 1; end
    else if (test == "fifo_backpressure") begin n_items = 150; push_pct = 90;  drain_pct = 78 + rnd_t(23); assert_en = 1; end
    else if (test == "pipe_e2e")          begin n_items = 200; push_pct = 40 + rnd_t(50); drain_pct = 25 + rnd_t(60); end
    else if (test == "pipe_burst")        begin n_items = 200; burst = 1; end
    else if (test == "pipe_throughput")   begin n_items = 300; push_pct = 100; drain_pct = 100; end
    else if (test == "mac_sat_pos")       begin n_items = 60;  push_pct = 80;  drain_pct = 100; val_mode = 1; end
    else if (test == "mac_sat_neg")       begin n_items = 60;  push_pct = 80;  drain_pct = 100; val_mode = 2; end
    else if (test == "mac_random")        begin n_items = 500; push_pct = 70;  drain_pct = 100; end
    else if (test == "mac_clear")         begin n_items = 150; push_pct = 70;  drain_pct = 100; val_mode = 3; clear_pct = rnd_t(3); end
    else if (test == "arb_order")         begin n_items = 10;  arb_mode = 1; min_cycles = 60; end
    else if (test == "arb_saturate")      begin n_items = 10;  arb_mode = 2; min_cycles = 100; end
    else if (test == "arb_random")        begin n_items = 10;  arb_mode = 3; min_cycles = 400; arb_keep = 25 + rnd_t(40); end
    else begin $display("FATAL @ %0t [CFG] unknown test", $time); $finish; end
  end endtask

  task finish_test; begin
    if (errors == 0) $display("INFO @ %0t [EOT] TEST PASSED", $time);
    else             $display("INFO @ %0t [EOT] TEST FAILED: %0d error(s)", $time, errors);
    $finish;
  end endtask

  task bump; begin
    errors = errors + 1;
    if (errors >= 3) finish_test;
  end endtask

  // ------------------------------------------------- scoreboard / monitors
  reg [15:0] q [0:8191];           // items accepted at the input, in order
  integer qh = 0, qt = 0;
  integer n_pushed = 0, n_exp = 0, n_out = 0;
  reg signed [17:0] exp_acc = 0;
  reg               exp_sat = 0;
  reg signed [18:0] s;
  reg signed [7:0]  ra, rb;

  always @(posedge clk) if (!rst) begin
    // reference model, sampled on the same edge as the DUT
    if (dut.mac_en && qh == qt) begin
      $display("ERROR @ %0t [SCB] dut consumed an item that was never pushed", $time);
      bump;
    end
    if (clear) begin
      exp_acc = 0; exp_sat = 0;
      if (dut.mac_en) qh = qh + 1;        // item consumed and dropped: clear wins
    end else if (dut.mac_en) begin
      {ra, rb} = q[qh % 8192];
      qh = qh + 1;
      s  = exp_acc + ra * rb;
      if      (s > MAXV) begin exp_acc = MAXV;    exp_sat = 1; end
      else if (s < MINV) begin exp_acc = MINV;    exp_sat = 1; end
      else               begin exp_acc = s[17:0]; exp_sat = 0; end
      n_exp = n_exp + 1;
    end
    // input monitor
    if (in_valid && in_ready) begin
      if (assert_en && dut.u_fifo.count == DEPTH) begin
        $display("ERROR @ %0t [ASSERT] fifo overflow: push accepted with count=%0d", $time, dut.u_fifo.count);
        bump;
      end
      q[qt % 8192] = {in_a, in_b};
      qt = qt + 1;
      n_pushed = n_pushed + 1;
    end
  end

  always @(negedge clk) if (!rst && out_valid) begin
    n_out = n_out + 1;
    if (out_acc !== exp_acc) begin
      $display("ERROR @ %0t [SCB] acc mismatch: exp=%0d got=%0d (output #%0d)", $time, exp_acc, out_acc, n_out);
      bump;
    end else if (out_sat !== exp_sat) begin
      $display("ERROR @ %0t [SCB] sat flag mismatch: exp=%0d got=%0d (output #%0d)", $time, exp_sat, out_sat, n_out);
      bump;
    end
  end

  // ------------------------------------------------------ arbiter stimulus
  integer k, j;
  integer idle [0:3];
  integer waitc [0:3];
  reg [3:0] exp_gnt = 4'b0001;

  always @(negedge clk) if (!rst) begin
    if (arb_mode == 1 || arb_mode == 2) req = 4'b1111;
    else if (arb_mode == 3) begin
      for (k = 0; k < 4; k = k + 1) begin
        if (gnt[k]) begin
          if (rnd_a(100) >= arb_keep) begin req[k] = 0; idle[k] = rnd_a(3); end
        end else if (!req[k]) begin
          if (idle[k] == 0) req[k] = 1; else idle[k] = idle[k] - 1;
        end
      end
    end
  end

  always @(posedge clk) if (!rst && arb_mode != 0) begin
    if (arb_mode == 1 && gnt != 0) begin
      if (gnt !== exp_gnt) begin
        $display("ERROR @ %0t [ARB] grant order mismatch: exp=%b got=%b", $time, exp_gnt, gnt);
        bump;
      end
      exp_gnt = {gnt[2:0], gnt[3]};
    end
    if (arb_mode != 1) for (j = 0; j < 4; j = j + 1) begin
      if (req[j] && !gnt[j]) waitc[j] = waitc[j] + 1; else waitc[j] = 0;
      if (waitc[j] == 9) begin
        $display("ERROR @ %0t [ARB] starvation: req[%0d] waited %0d cycles", $time, j, waitc[j]);
        bump;
      end
    end
  end

  // ------------------------------------------------------ stream stimulus
  integer cyc, w, pp, dp, r_push, r_drain, r_clear, pend_idx, n;
  reg pending = 0;

  task gen_item; begin
    case (val_mode)
      0:       begin in_a = rnd_d(256);     in_b = rnd_d(256); end
      1:       begin in_a = 64 + rnd_d(64); in_b = 64 + rnd_d(64); end
      2:       begin in_a = 64 + rnd_d(64); in_b = -(64 + rnd_d(64)); end
      default: begin in_a = rnd_d(32) - 16; in_b = rnd_d(32) - 16; end
    endcase
  end endtask

  initial begin
    if (!$value$plusargs("TEST=%s", test)) test = "smoke";
    if (!$value$plusargs("SEED=%d", seed)) seed = 1;
    if ($value$plusargs("DUMP=%s", dumpfile)) begin $dumpfile(dumpfile); $dumpvars(0, tb.dut); end
    seed_t = seed * 7919 + 13; seed_d = seed * 104729 + 7; seed_a = seed * 31337 + 3;
    for (n = 0; n < 4; n = n + 1) begin idle[n] = 0; waitc[n] = 0; end
    configure;
    $display("INFO @ %0t [CFG] test=%0s seed=%0d n_items=%0d push_pct=%0d drain_pct=%0d clear_pct=%0d arb_keep=%0d",
             $time, test, seed, n_items, push_pct, drain_pct, clear_pct, arb_keep);
    repeat (3) @(negedge clk);
    rst = 0;
    cyc = 0;
    while ((n_pushed < n_items || cyc < min_cycles) && cyc < 20000) begin
      @(negedge clk);
      cyc = cyc + 1;
      r_push = rnd_t(100); r_drain = rnd_t(100); r_clear = rnd_t(100);
      if (burst == 1) begin
        if ((cyc / 24) % 2 == 0) begin pp = 100; dp = 15;  end
        else                     begin pp = 10;  dp = 100; end
      end else if (burst == 2) begin
        if ((cyc / 16) % 2 == 0) begin pp = 100; dp = 0;   end
        else                     begin pp = 0;   dp = 100; end
      end else begin pp = push_pct; dp = drain_pct; end
      // valid/ready: hold the item until it is accepted
      if (pending && n_pushed > pend_idx) begin pending = 0; in_valid = 0; end
      if (!pending && n_pushed < n_items && r_push < pp) begin
        gen_item; in_valid = 1; pending = 1; pend_idx = n_pushed;
      end
      drain = (r_drain < dp);
      clear = (r_clear < clear_pct);
      if (cyc % 64 == 0) $display("INFO @ %0t [PROG] pushed=%0d outputs=%0d", $time, n_pushed, n_out);
    end
    if (n_pushed < n_items) begin
      $display("FATAL @ %0t [WDOG] stimulus timeout: pushed %0d of %0d items", $time, n_pushed, n_items);
      errors = errors + 1;
    end
    in_valid = 0; drain = 1; clear = 0; w = 0;
    while (qh != qt && w < 200) begin @(negedge clk); w = w + 1; end
    if (qh != qt) begin
      $display("FATAL @ %0t [WDOG] timeout waiting for outputs: %0d item(s) stuck", $time, qt - qh);
      errors = errors + 1;
    end
    repeat (3) @(negedge clk);
    if (n_out != n_exp) begin
      $display("ERROR @ %0t [EOT] output count mismatch: exp=%0d got=%0d", $time, n_exp, n_out);
      errors = errors + 1;
    end
    finish_test;
  end
endmodule
