`timescale 1ns/1ps
// Self-checking testbench. +TEST=<name> +SEED=<n> [+DUMP=<file.vcd>]
// Stimulus changes on the falling clock edge; monitors and reference models
// sample on the rising edge, like the DUT.
module tb;
  localparam signed [17:0] MAXV = 18'sh1ffff;
  localparam signed [17:0] MINV = 18'sh20000;

  reg clk = 0, rst = 1;
  always #5 clk = ~clk;

  reg         in_valid = 0, in_last = 0;
  reg  [7:0]  in_a = 0, in_b = 0;
  wire        in_ready;
  wire        out_valid, out_sat;
  reg         out_ready = 0;
  wire signed [17:0] out_acc;
  wire [7:0]  out_crc, out_len;
  reg         csr_wr = 0, csr_rd = 0;
  reg  [3:0]  csr_addr = 0;
  reg  [15:0] csr_wdata = 0;
  wire [15:0] csr_rdata;
  wire        csr_rvalid, irq;
  reg  [3:0]  req = 0;
  wire [3:0]  gnt;

  top dut (
    .clk(clk), .rst(rst),
    .in_valid(in_valid), .in_ready(in_ready), .in_a(in_a), .in_b(in_b), .in_last(in_last),
    .out_valid(out_valid), .out_ready(out_ready), .out_acc(out_acc), .out_sat(out_sat),
    .out_crc(out_crc), .out_len(out_len),
    .csr_wr(csr_wr), .csr_rd(csr_rd), .csr_addr(csr_addr), .csr_wdata(csr_wdata),
    .csr_rdata(csr_rdata), .csr_rvalid(csr_rvalid), .irq(irq),
    .req(req), .gnt(gnt)
  );

  // ---------------------------------------------------------------- config
  reg [8*24-1:0] test;
  reg [8*512-1:0] dumpfile;
  integer seed, seed_t, seed_d, seed_a, seed_c;
  integer n_pkts = 0, len_min = 1, len_max = 8, push_pct = 60, ready_pct = 60, val_mode = 0;
  integer burst = 0, perf = 0, sat_cfg = 1, scale_cfg = 0, limit_cfg = 255;
  integer side = 0;        // what the main thread does while traffic runs
  integer arb_mode = 0, arb_keep = 0, min_cycles = 0;
  integer errors = 0;

  function integer rnd_t(input integer n); begin rnd_t = {$random(seed_t)} % n; end endfunction
  function integer rnd_d(input integer n); begin rnd_d = {$random(seed_d)} % n; end endfunction
  function integer rnd_a(input integer n); begin rnd_a = {$random(seed_a)} % n; end endfunction
  function integer rnd_c(input integer n); begin rnd_c = {$random(seed_c)} % n; end endfunction

  task configure; begin
    if      (test == "smoke")             begin n_pkts = 5;  len_max = 8;  push_pct = 50; ready_pct = 100; end
    else if (test == "pkt_basic")         begin n_pkts = 30; len_max = 16; push_pct = 40 + rnd_t(50); ready_pct = 40 + rnd_t(60); end
    else if (test == "pkt_single")        begin n_pkts = 60; len_max = 1;  push_pct = 80; ready_pct = 70; end
    else if (test == "pkt_long")          begin n_pkts = 6;  len_min = 40; len_max = 60; push_pct = 90; ready_pct = 90; end
    else if (test == "pkt_backpressure")  begin n_pkts = 30; len_max = 6;  push_pct = 100; ready_pct = 10 + rnd_t(30); end
    else if (test == "pkt_gaps")          begin n_pkts = 30; len_max = 10; push_pct = 15 + rnd_t(25); ready_pct = 100; end
    else if (test == "pkt_burst")         begin n_pkts = 40; len_max = 10; burst = 1; end
    else if (test == "pkt_stress")        begin n_pkts = 80; len_max = 12; burst = 2; end
    else if (test == "throughput")        begin n_pkts = 20; len_min = 8; len_max = 16; push_pct = 100; ready_pct = 100; perf = 1; end
    else if (test == "throughput_single") begin n_pkts = 100; len_max = 1; push_pct = 100; ready_pct = 100; perf = 1; end
    else if (test == "sat_pos")           begin n_pkts = 8;  len_min = 20; len_max = 40; push_pct = 80; ready_pct = 80; val_mode = 1; end
    else if (test == "sat_neg")           begin n_pkts = 8;  len_min = 20; len_max = 40; push_pct = 80; ready_pct = 80; val_mode = 2; end
    else if (test == "sat_mixed")         begin n_pkts = 10; len_min = 20; len_max = 50; push_pct = 80; ready_pct = 80; val_mode = 4; end
    else if (test == "wrap_mode")         begin n_pkts = 8;  len_min = 20; len_max = 40; push_pct = 80; ready_pct = 80; val_mode = 1 + rnd_t(2); sat_cfg = 0; end
    else if (test == "scale")             begin n_pkts = 30; len_max = 12; push_pct = 70; ready_pct = 70; scale_cfg = 1 + rnd_t(3); end
    else if (test == "len_limit")         begin n_pkts = 30; len_max = 12; push_pct = 70; ready_pct = 70; limit_cfg = 3 + rnd_t(6); val_mode = 3; end
    else if (test == "csr_rw")            begin side = 1; min_cycles = 400; end
    else if (test == "csr_irq")           begin n_pkts = 30; len_max = 24; push_pct = 60; ready_pct = 60; side = 2; val_mode = 5; end
    else if (test == "status_fill")       begin side = 3; n_pkts = 1; len_min = 1 + rnd_t(8); len_max = len_min; push_pct = 60; ready_pct = 100; end
    else if (test == "en_toggle")         begin n_pkts = 30; len_max = 10; push_pct = 80; ready_pct = 80; side = 4; end
    else if (test == "timer_oneshot")     begin side = 5; end
    else if (test == "timer_auto")        begin side = 6; end
    else if (test == "arb_order")         begin arb_mode = 1; min_cycles = 60; end
    else if (test == "arb_saturate")      begin arb_mode = 2; min_cycles = 100; end
    else if (test == "arb_random")        begin arb_mode = 3; min_cycles = 400; arb_keep = 25 + rnd_t(40); end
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

  // -------------------------------------------- packet reference model
  // Results are predicted when an item is accepted at the input and compared
  // when a result is accepted at the output, so pipeline latency is free.
  function [7:0] crc_step(input [7:0] c, input [15:0] d);
    integer   i;
    reg [7:0] x;
    begin
      x = c;
      for (i = 15; i >= 0; i = i - 1)
        x = {x[6:0], 1'b0} ^ ((x[7] ^ d[i]) ? 8'h07 : 8'h00);
      crc_step = x;
    end
  endfunction

  reg signed [17:0] e_acc [0:1023];
  reg               e_sat [0:1023];
  reg [7:0]         e_crc [0:1023];
  reg [7:0]         e_len [0:1023];
  integer et = 0, eh = 0, n_items = 0;
  integer first_in = -1, last_in = -1, last_out = -1, cyc = 0;

  reg signed [17:0] m_acc = 0;
  reg               m_sat = 0;
  reg [7:0]         m_crc = 8'hff;
  reg [7:0]         m_len = 0;
  reg signed [18:0] s;
  reg signed [7:0]  ra, rb;

  always @(posedge clk) if (!rst && in_valid && in_ready) begin
    ra = in_a; rb = in_b;
    s  = m_acc + ra * rb;
    if (sat_cfg && s > MAXV)      begin m_acc = MAXV; m_sat = 1; end
    else if (sat_cfg && s < MINV) begin m_acc = MINV; m_sat = 1; end
    else                          m_acc = s[17:0];
    m_crc = crc_step(m_crc, {in_a, in_b});
    if (m_len != 8'hff) m_len = m_len + 1;
    n_items = n_items + 1;
    if (first_in < 0) first_in = cyc;
    last_in = cyc;
    if (in_last) begin
      e_acc[et % 1024] = m_acc >>> scale_cfg;
      e_sat[et % 1024] = m_sat;
      e_crc[et % 1024] = m_crc;
      e_len[et % 1024] = m_len;
      et = et + 1;
      m_acc = 0; m_sat = 0; m_crc = 8'hff; m_len = 0;
    end
  end

  reg        p_stalled = 0;
  reg [34:0] p_data = 0;

  always @(posedge clk) if (!rst) begin
    // output protocol: once valid, hold valid and data until accepted
    if (p_stalled && !out_valid) begin
      $display("ERROR @ %0t [PROT] out_valid dropped before out_ready", $time);
      bump;
    end else if (p_stalled && {out_len, out_crc, out_sat, out_acc} !== p_data) begin
      $display("ERROR @ %0t [PROT] output changed while stalled", $time);
      bump;
    end
    p_stalled = out_valid && !out_ready;
    p_data    = {out_len, out_crc, out_sat, out_acc};

    if (out_valid && out_ready) begin
      last_out = cyc;
      if (eh == et) begin
        $display("ERROR @ %0t [SCB] unexpected result: no packet outstanding", $time);
        bump;
      end else begin
        if (out_acc !== e_acc[eh % 1024]) begin
          $display("ERROR @ %0t [SCB] acc mismatch: exp=%0d got=%0d (packet #%0d)", $time, e_acc[eh % 1024], out_acc, eh + 1);
          bump;
        end else if (out_sat !== e_sat[eh % 1024]) begin
          $display("ERROR @ %0t [SCB] sat flag mismatch: exp=%0d got=%0d (packet #%0d)", $time, e_sat[eh % 1024], out_sat, eh + 1);
          bump;
        end else if (out_len !== e_len[eh % 1024]) begin
          $display("ERROR @ %0t [SCB] length mismatch: exp=%0d got=%0d (packet #%0d)", $time, e_len[eh % 1024], out_len, eh + 1);
          bump;
        end else if (out_crc !== e_crc[eh % 1024]) begin
          $display("ERROR @ %0t [SCB] crc mismatch: exp=%h got=%h (packet #%0d)", $time, e_crc[eh % 1024], out_crc, eh + 1);
          bump;
        end
        eh = eh + 1;
      end
    end
  end

  // ------------------------------------------- CSR and timer reference model
  // Cycle-accurate mirror of the register map, driven by the same bus
  // activity and by the events visible at the output port.
  reg [4:0]  m_ctrl = 5'b00011;
  reg [3:0]  m_stat = 0, m_mask = 0;
  reg [15:0] m_pkt = 0, m_satc = 0;
  reg [7:0]  m_limit = 8'hff;
  reg [1:0]  m_scale = 0;
  reg [15:0] t_val = 0, t_load = 0;
  reg        t_run = 0, t_exp = 0;
  reg        fill_known = 0;
  reg [3:0]  m_fill = 0;

  wire       ev_pkt  = out_valid && out_ready;
  wire       ev_sat  = ev_pkt && out_sat;
  wire       ev_long = ev_pkt && (out_len > m_limit);
  wire [3:0] ev      = {ev_long, t_exp, ev_sat, ev_pkt};

  reg        rd_q = 0;
  reg [3:0]  rd_addr = 0;
  reg [15:0] exp_rd = 0, exp_mask = 0;

  always @(posedge clk) begin
    if (rst) begin
      m_ctrl <= 5'b00011; m_stat <= 0; m_mask <= 0; m_pkt <= 0; m_satc <= 0;
      m_limit <= 8'hff; m_scale <= 0;
      t_val <= 0; t_load <= 0; t_run <= 0; t_exp <= 0; rd_q <= 0;
    end else begin
      m_stat <= (m_stat & ~((csr_wr && csr_addr == 2) ? csr_wdata[3:0] : 4'b0)) | ev;
      m_pkt  <= ((csr_wr && csr_addr == 4) ? 16'd0 : m_pkt)  + ev_pkt;
      m_satc <= ((csr_wr && csr_addr == 9) ? 16'd0 : m_satc) + ev_sat;
      if (csr_wr) case (csr_addr)
        0: m_ctrl  <= csr_wdata[4:0];
        3: m_mask  <= csr_wdata[3:0];
        7: m_limit <= csr_wdata[7:0];
        8: m_scale <= csr_wdata[1:0];
      endcase
      // timer
      t_exp <= 0;
      if (csr_wr && csr_addr == 5) begin
        t_load <= csr_wdata; t_val <= csr_wdata; t_run <= 1;
      end else if (m_ctrl[3] && t_run) begin
        if (t_val == 0) begin
          t_exp <= 1;
          if (m_ctrl[4]) t_val <= t_load; else t_run <= 0;
        end else t_val <= t_val - 1;
      end
      // expected read data
      rd_q    <= csr_rd;
      rd_addr <= csr_addr;
      exp_mask <= 16'hffff;
      case (csr_addr)
        0: exp_rd <= m_ctrl;
        1: begin exp_rd <= {10'd0, t_run, out_valid, m_fill}; exp_mask <= fill_known ? 16'hffff : 16'hfff0; end
        2: exp_rd <= m_stat;
        3: exp_rd <= m_mask;
        4: exp_rd <= m_pkt;
        5: exp_rd <= t_load;
        6: exp_rd <= t_val;
        7: exp_rd <= m_limit;
        8: exp_rd <= m_scale;
        9: exp_rd <= m_satc;
        default: exp_rd <= 0;
      endcase
    end
  end

  always @(negedge clk) if (!rst) begin
    if (rd_q && !csr_rvalid) begin
      $display("ERROR @ %0t [CSR] no rvalid after read of addr %0d", $time, rd_addr);
      bump;
    end else if (rd_q && ((csr_rdata ^ exp_rd) & exp_mask) !== 16'd0) begin
      $display("ERROR @ %0t [CSR] read mismatch: addr=%0d exp=%h got=%h", $time, rd_addr, exp_rd & exp_mask, csr_rdata & exp_mask);
      bump;
    end else if (!rd_q && csr_rvalid) begin
      $display("ERROR @ %0t [CSR] rvalid without a read", $time);
      bump;
    end
    if (irq !== (m_ctrl[2] && |(m_stat & m_mask))) begin
      $display("ERROR @ %0t [IRQ] irq pin mismatch: exp=%0d got=%0d (stat=%b mask=%b)", $time,
               m_ctrl[2] && |(m_stat & m_mask), irq, m_stat, m_mask);
      bump;
    end
  end

  task csr_write(input [3:0] a, input [15:0] d); begin
    csr_wr = 1; csr_addr = a; csr_wdata = d;
    @(negedge clk);
    csr_wr = 0;
  end endtask

  task csr_read(input [3:0] a); begin
    csr_rd = 1; csr_addr = a;
    @(negedge clk);
    csr_rd = 0;
  end endtask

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
    if ((gnt & (gnt - 1)) != 0) begin
      $display("ERROR @ %0t [ARB] more than one grant: %b", $time, gnt);
      bump;
    end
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
  integer pp, rp, r_push, r_rdy, pend_idx, rem = 0, pk_sent = 0, n, w, op, v;
  reg pending = 0, traffic_on = 0;
  wire traffic_done = (pk_sent >= n_pkts) && !pending;

  task gen_item; begin
    case (val_mode)
      0:       begin in_a = rnd_d(256);      in_b = rnd_d(256); end
      1:       begin in_a = 64 + rnd_d(64);  in_b = 64 + rnd_d(64); end
      2:       begin in_a = 64 + rnd_d(64);  in_b = -(64 + rnd_d(64)); end
      3:       begin in_a = rnd_d(32) - 16;  in_b = rnd_d(32) - 16; end
      4:       begin in_a = 100 + rnd_d(28); in_b = ((n_items / 24) % 2) ? -(100 + rnd_d(28)) : 100 + rnd_d(28); end
      default: begin in_a = 90 + rnd_d(38);  in_b = rnd_d(2) ? rnd_d(16) : 90 + rnd_d(38); end
    endcase
    in_last = (rem == 1);
  end endtask

  always @(negedge clk) if (!rst) begin
    cyc = cyc + 1;
    r_push = rnd_t(100); r_rdy = rnd_t(100);
    if (burst == 1) begin
      if ((cyc / 24) % 2 == 0) begin pp = 100; rp = 15;  end
      else                     begin pp = 10;  rp = 100; end
    end else if (burst == 2) begin
      if (cyc % 32 == 1) begin push_pct = 10 + rnd_t(91); ready_pct = 10 + rnd_t(91); end
      pp = push_pct; rp = ready_pct;
    end else begin pp = push_pct; rp = ready_pct; end
    // valid/ready: hold the item until it is accepted
    if (pending && n_items > pend_idx) begin
      pending = 0; in_valid = 0; in_last = 0;
      rem = rem - 1;
      if (rem == 0) pk_sent = pk_sent + 1;
    end
    if (traffic_on && !pending && pk_sent < n_pkts && r_push < pp) begin
      if (rem == 0) rem = len_min + rnd_d(len_max - len_min + 1);
      gen_item; in_valid = 1; pending = 1; pend_idx = n_items;
    end
    out_ready = (r_rdy < rp);
    if (cyc % 128 == 0) $display("INFO @ %0t [PROG] items=%0d packets_in=%0d results=%0d", $time, n_items, et, eh);
  end

  // One step of whatever the main thread does alongside the traffic.
  task side_step; begin
    case (side)
      1: begin   // random register traffic, no packets
        op = rnd_c(12);
        case (op)
          0:       csr_write(0, {11'd0, rnd_c(32)} | 16'h0001);
          1:       csr_write(3, rnd_c(16));
          2:       csr_write(5, rnd_c(24));
          3:       csr_write(7, rnd_c(256));
          4:       csr_write(8, rnd_c(4));
          5:       csr_write(2, rnd_c(16));
          6:       csr_write(4 + 5 * rnd_c(2), rnd_c(65536));
          7:       csr_write(10 + rnd_c(6), rnd_c(65536));
          default: csr_read(rnd_c(16));
        endcase
        if (rnd_c(3) == 0) @(negedge clk);
      end
      2: begin   // interrupt bookkeeping while packets flow
        op = rnd_c(10);
        case (op)
          0:       csr_write(2, rnd_c(16));
          1:       csr_write(3, rnd_c(16));
          2:       csr_write(4 + 5 * rnd_c(2), 0);
          3:       csr_write(7, 2 + rnd_c(6));
          4:       csr_write(0, 16'h0003 | (rnd_c(2) << 2));
          5, 6, 7: csr_read(2 + rnd_c(3) + 5 * rnd_c(2));
          default: @(negedge clk);
        endcase
        repeat (rnd_c(3)) @(negedge clk);
      end
      4: begin   // pause and resume the data path
        repeat (4 + rnd_c(20)) @(negedge clk);
        csr_write(0, 16'h0002);
        repeat (1 + rnd_c(12)) @(negedge clk);
        csr_write(0, 16'h0003);
      end
      default: @(negedge clk);
    endcase
  end endtask

  initial begin
    if (!$value$plusargs("TEST=%s", test)) test = "smoke";
    if (!$value$plusargs("SEED=%d", seed)) seed = 1;
    if ($value$plusargs("DUMP=%s", dumpfile)) begin $dumpfile(dumpfile); $dumpvars(0, tb.dut); end
    seed_t = seed * 7919 + 13; seed_d = seed * 104729 + 7; seed_a = seed * 31337 + 3; seed_c = seed * 15485863 + 11;
    for (n = 0; n < 4; n = n + 1) begin idle[n] = 0; waitc[n] = 0; end
    configure;
    $display("INFO @ %0t [CFG] test=%0s seed=%0d n_pkts=%0d len=%0d..%0d push_pct=%0d ready_pct=%0d sat=%0d scale=%0d limit=%0d",
             $time, test, seed, n_pkts, len_min, len_max, push_pct, ready_pct, sat_cfg, scale_cfg, limit_cfg);
    repeat (3) @(negedge clk);
    rst = 0;
    @(negedge clk);

    // static configuration, written before any traffic
    if (!sat_cfg)         csr_write(0, 16'h0001);
    if (scale_cfg != 0)   csr_write(8, scale_cfg);
    if (limit_cfg != 255) begin csr_write(7, limit_cfg); csr_write(3, 16'h0008); csr_write(0, 16'h0007); end
    if (side == 2)        begin csr_write(3, 16'h000b); csr_write(0, 16'h0007); end

    if (side == 3) begin
      // fill level: hold the data path, push one short packet, read the count
      csr_write(0, 16'h0002);
      traffic_on = 1;
      w = 0;
      while (!traffic_done && w < 400) begin @(negedge clk); w = w + 1; end
      repeat (4) @(negedge clk);
      m_fill = len_min; fill_known = 1;
      csr_read(1);
      @(negedge clk);
      fill_known = 0;
      csr_write(0, 16'h0003);
    end else if (side == 5) begin
      // one-shot timer: load, watch it expire, acknowledge, repeat
      csr_write(3, 16'h0004);
      csr_write(0, 16'h000f);
      repeat (5) begin
        v = 2 + rnd_c(30);
        csr_write(5, v);
        repeat (rnd_c(v + 3)) @(negedge clk);
        csr_read(6);
        if (rnd_c(4) == 0) begin csr_write(0, 16'h0007); repeat (1 + rnd_c(5)) @(negedge clk); csr_write(0, 16'h000f); end
        repeat (v + 4 + rnd_c(8)) @(negedge clk);
        csr_read(1);
        csr_read(2);
        csr_write(2, 16'h0004);
        repeat (rnd_c(4)) @(negedge clk);
      end
    end else if (side == 6) begin
      // free-running timer with interrupts acknowledged at random
      csr_write(3, 16'h0004);
      csr_write(0, 16'h001f);
      csr_write(5, 1 + rnd_c(10));
      repeat (60) begin
        op = rnd_c(8);
        case (op)
          0:       csr_write(2, 16'h0004);
          1:       csr_read(6);
          2:       csr_read(2);
          3:       if (rnd_c(4) == 0) csr_write(5, rnd_c(12)); else csr_read(1);
          4:       if (rnd_c(4) == 0) begin csr_write(0, 16'h0017); repeat (rnd_c(4)) @(negedge clk); csr_write(0, 16'h001f); end
          default: repeat (1 + rnd_c(4)) @(negedge clk);
        endcase
      end
    end else begin
      traffic_on = 1;
      while ((!traffic_done || cyc < min_cycles) && cyc < 30000) side_step;
    end

    if (!traffic_done) begin
      $display("FATAL @ %0t [WDOG] stimulus timeout: sent %0d of %0d packets", $time, pk_sent, n_pkts);
      errors = errors + 1;
    end
    if (side == 4) csr_write(0, 16'h0003);
    w = 0;
    while (eh != et && w < 3000) begin @(negedge clk); w = w + 1; end
    if (eh != et) begin
      $display("FATAL @ %0t [WDOG] timeout waiting for results: %0d packet(s) stuck", $time, et - eh);
      errors = errors + 1;
    end
    repeat (4) @(negedge clk);
    if (perf && errors == 0) begin
      if (last_in - first_in + 1 > n_items + 2) begin
        $display("ERROR @ %0t [PERF] input throughput: %0d items took %0d cycles", $time, n_items, last_in - first_in + 1);
        errors = errors + 1;
      end else if (last_out - last_in > 8) begin
        $display("ERROR @ %0t [PERF] latency: last result %0d cycles after last item", $time, last_out - last_in);
        errors = errors + 1;
      end
    end
    // end-of-test register checks against the mirror
    if (n_pkts > 0) begin
      fill_known = 1; m_fill = 0;
      csr_read(1);
      fill_known = 0;
      csr_read(4);
      csr_read(9);
      csr_read(2);
      @(negedge clk);
    end
    finish_test;
  end
endmodule
