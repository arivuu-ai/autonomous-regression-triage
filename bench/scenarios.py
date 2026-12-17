"""Bug catalogue for the fix benchmark. Each scenario is one seeded bug in its
own commit history on bench/design, so a model's result on it is not confused
by other bugs.

Fields:
  id        short name
  kind      easy       one hunk, reverting it is a valid fix
            subtle     few failing jobs, or the natural fix is not a revert
            noisy      the bug is one line of a large refactor
            multifile  the commit spans files and so does the bug or its fix
            trap       reverting the commit is rejected by the gate
            tb         the testbench is wrong, the design is right
  subject   commit message of the culprit
  patches   the culprit commit
  fix       reference fix as patches against HEAD; default is the culprit reversed
  pre       commits that land before the last good nightly (latent or known bugs)
  post      commits that land after the culprit and depend on it
"""

M = "rtl/mac.v"; C = "rtl/csr.v"; T = "rtl/top.v"; F = "rtl/fifo.v"; K = "rtl/skid.v"
TM = "rtl/timer.v"; CRC = "rtl/pktcrc.v"; A = "rtl/arb.v"; TB = "tb/tb.v"


def sub(*pairs):
    """Whole-file rewrite: every (old, new) pair must match exactly once."""
    def f(text):
        for old, new in pairs:
            assert text.count(old) == 1, f"anchor occurs {text.count(old)} times: {old!r}"
            text = text.replace(old, new)
        return text
    return f


def every(*pairs):
    """Whole-file rewrite: replace all occurrences (renames); each must match at least once."""
    def f(text):
        for old, new in pairs:
            assert old in text, f"nothing to rename: {old!r}"
            text = text.replace(old, new)
        return text
    return f


def chain(*fs):
    def f(text):
        for g in fs:
            text = g(text)
        return text
    return f


# ------------------------------------------------------------------ benign
BENIGN = [
    dict(subject="top: note which blocks share the result path", author="dev-c", patches=[
        (T, "  wire        enable, sat_en, irq_en, timer_en, timer_auto;\n",
         "  // control outputs of u_csr\n  wire        enable, sat_en, irq_en, timer_en, timer_auto;\n")]),
    dict(subject="tb: print progress every 256 cycles", author="dv-a", patches=[
        (TB, "if (cyc % 128 == 0) $display", "if (cyc % 256 == 0) $display")]),
    dict(subject="arb: replicate zero for the grant reset", author="dev-c", patches=[
        (A, "    if (rst) begin\n      gnt  <= 4'b0000;\n", "    if (rst) begin\n      gnt  <= {4{1'b0}};\n")]),
    dict(subject="pktcrc: decimal zero for the result reset", author="dev-b", patches=[
        (CRC, "      res_crc <= 8'h00;\n", "      res_crc <= 8'd0;\n")]),
    dict(subject="skid: comment the two refill cases", author="dev-a", patches=[
        (K, "      end else begin\n        main   <= in_data;\n",
         "      end else begin\n        // nothing parked: take the input directly\n        main   <= in_data;\n")]),
    dict(subject="tb: name the reset length", author="dv-b", patches=[
        (TB, "    repeat (3) @(negedge clk);\n    rst = 0;\n", "    repeat (3) @(negedge clk);   // reset held for three cycles\n    rst = 0;\n")]),
    dict(subject="timer: document the stop condition", author="dev-b", patches=[
        (TM, "          else      running <= 1'b0;\n", "          else      running <= 1'b0;   // one-shot: wait for the next load\n")]),
    dict(subject="csr: spell out the unmapped read value", author="dev-a", patches=[
        (C, "        default: rdata <= 16'd0;\n", "        default: rdata <= 16'h0000;\n")]),
    dict(subject="fifo: comment the occupancy update", author="dev-a", patches=[
        (F, "      count <= count + do_push - do_pop;\n", "      // push and pop in the same cycle leave the count unchanged\n      count <= count + do_push - do_pop;\n")]),
    dict(subject="mac: comment the length counter", author="dev-b", patches=[
        (M, "  wire [7:0]           len_n = ", "  // item count saturates instead of wrapping\n  wire [7:0]           len_n = ")]),
]

# ---------------------------------------------------------------- rewrites
SKID_FSM = '''// Ready/valid register slice with a skid register: registered outputs, no
// combinational path from out_ready to in_ready, full throughput.
module skid #(
  parameter W = 8
) (
  input              clk,
  input              rst,
  input              in_valid,
  output             in_ready,
  input  [W-1:0]     in_data,
  output             out_valid,
  input              out_ready,
  output [W-1:0]     out_data
);
  // EMPTY: nothing held   BUSY: main holds a word   FULL: main and side hold words
  localparam [1:0] EMPTY = 2'd0, BUSY = 2'd1, FULL = 2'd2;

  reg [1:0]   state;
  reg [W-1:0] main, side;

  assign in_ready  = (state != FULL);
  assign out_valid = (state != EMPTY);
  assign out_data  = main;

  always @(posedge clk) begin
    if (rst) begin
      state <= EMPTY;
    end else begin
      case (state)
        EMPTY: begin
          if (in_valid) begin
            main  <= in_data;
            state <= BUSY;
          end
        end
        BUSY: begin
          if (out_ready) begin
%BUSY_READY%
          end else if (in_valid) begin
            side  <= in_data;
            state <= FULL;
          end
        end
        FULL: begin
          if (out_ready) begin
            main  <= side;
            state <= BUSY;
          end
        end
        default: state <= EMPTY;
      endcase
    end
  end
endmodule
'''
SKID_BAD = "            state <= EMPTY;"
SKID_GOOD = ("            // word leaves; take the next one in the same cycle if offered\n"
             "            if (in_valid) main  <= in_data;\n"
             "            else          state <= EMPTY;")

MAC_BLOCK_OLD = '''      if (en) begin
        if (last) begin
          res_acc   <= acc_n;
          res_sat   <= sat_n;
          res_len   <= len_n;
          res_valid <= 1'b1;
          acc       <= 0;
          sat       <= 1'b0;
          len       <= 8'd0;
        end else begin
          acc <= acc_n;
          sat <= sat_n;
          len <= len_n;
        end
      end
'''
MAC_BLOCK_NEW = '''      if (en) begin
        // running state: restart after the closing item
        acc_r <= last ? {AW{1'b0}} : acc_next;
        len_r <= last ? 8'd0       : len_next;
        sat_r <= %SAT%;
        if (last) begin
          res_acc   <= acc_next;
          res_sat   <= sat_next;
          res_len   <= len_next;
          res_valid <= 1'b1;
        end
      end
'''
MAC_RENAMES = every(("acc_n", "acc_next"), ("sat_n", "sat_next"), ("len_n", "len_next"))


def mac_refactor(sat_expr):
    return chain(
        sub((MAC_BLOCK_OLD, MAC_BLOCK_NEW.replace("%SAT%", sat_expr).replace("acc_next", "acc_n").replace("len_next", "len_n").replace("sat_next", "sat_n")),
            ("  reg signed [AW-1:0] acc;\n  reg                 sat;\n  reg [7:0]           len;\n",
             "  // running state of the open packet\n  reg signed [AW-1:0] acc_r;\n  reg                 sat_r;\n  reg [7:0]           len_r;\n"),
            ("  wire signed [AW:0] sum  = acc + prod;\n", "  wire signed [AW:0] sum  = acc_r + prod;\n"),
            ("  wire                 sat_n = sat || clamp;\n", "  wire                 sat_n = sat_r || clamp;\n"),
            ("(len == 8'hff) ? len : len + 8'd1;\n", "(len_r == 8'hff) ? len_r : len_r + 8'd1;\n"),
            ("      acc       <= 0;\n      sat       <= 1'b0;\n      len       <= 8'd0;\n      res_valid <= 1'b0;\n",
             "      acc_r     <= {AW{1'b0}};\n      sat_r     <= 1'b0;\n      len_r     <= 8'd0;\n      res_valid <= 1'b0;\n")),
        MAC_RENAMES)


CSR_ADDRS = ("  // register addresses\n"
             "  localparam [3:0] A_CTRL = 4'd0, A_STATUS = 4'd1, A_STAT = 4'd2, A_MASK = 4'd3, A_PKT = 4'd4,\n"
             "                   A_LOAD = 4'd5, A_TVAL = 4'd6, A_LIMIT = 4'd7, A_SCALE = 4'd8, A_SAT = 4'd9;\n\n")


def csr_refactor(clr_sat_addr):
    return sub(
        ("  reg [3:0]  stat, mask;\n", CSR_ADDRS + "  reg [3:0]  stat, mask;\n"),
        ("(wr && addr == 4'd2) ? wdata[3:0] : 4'b0000;\n",
         "(wr && addr == A_STAT) ? wdata[3:0] : 4'b0000;\n"
         "  wire       clr_pkt = wr && addr == A_PKT;\n"
         f"  wire       clr_sat = wr && addr == {clr_sat_addr};\n"),
        ("wr && addr == 4'd5;\n", "wr && addr == A_LOAD;\n"),
        ("((wr && addr == 4'd4) ? 16'd0 : pkt_count) + ev_pkt;\n", "(clr_pkt ? 16'd0 : pkt_count) + ev_pkt;\n"),
        ("((wr && addr == 4'd9) ? 16'd0 : sat_count) + ev_sat;\n", "(clr_sat ? 16'd0 : sat_count) + ev_sat;\n"),
        ("          4'd0: {timer_auto", "          A_CTRL:  {timer_auto"),
        ("          4'd3: mask       <= wdata[3:0];\n", "          A_MASK:  mask       <= wdata[3:0];\n"),
        ("          4'd5: timer_load <= wdata;\n", "          A_LOAD:  timer_load <= wdata;\n"),
        ("          4'd7: len_limit  <= wdata[7:0];\n", "          A_LIMIT: len_limit  <= wdata[7:0];\n"),
        ("          4'd8: scale      <= wdata[1:0];\n", "          A_SCALE: scale      <= wdata[1:0];\n"),
        ("        4'd0:    rdata <= {11'd0", "        A_CTRL:   rdata <= {11'd0"),
        ("        4'd1:    rdata <= {10'd0", "        A_STATUS: rdata <= {10'd0"),
        ("        4'd2:    rdata <= {12'd0, stat};\n", "        A_STAT:   rdata <= {12'd0, stat};\n"),
        ("        4'd3:    rdata <= {12'd0, mask};\n", "        A_MASK:   rdata <= {12'd0, mask};\n"),
        ("        4'd4:    rdata <= pkt_count;\n", "        A_PKT:    rdata <= pkt_count;\n"),
        ("        4'd5:    rdata <= timer_load;\n", "        A_LOAD:   rdata <= timer_load;\n"),
        ("        4'd6:    rdata <= timer_val;\n", "        A_TVAL:   rdata <= timer_val;\n"),
        ("        4'd7:    rdata <= {8'd0, len_limit};\n", "        A_LIMIT:  rdata <= {8'd0, len_limit};\n"),
        ("        4'd8:    rdata <= {14'd0, scale};\n", "        A_SCALE:  rdata <= {14'd0, scale};\n"),
        ("        4'd9:    rdata <= sat_count;\n", "        A_SAT:    rdata <= sat_count;\n"),
        ("        default: rdata <= 16'", "        default:  rdata <= 16'"))


def top_tidy(res_acc_decl):
    return chain(
        sub(("  wire               res_valid, res_ready, res_sat;\n  wire signed [17:0] res_acc;\n  wire [7:0]         res_len, res_crc;\n",
             f"  wire        res_valid, res_ready, res_sat;\n  {res_acc_decl}\n  wire [7:0]  res_len, res_crc;\n"),
            ("    .clk(clk), .rst(rst), .en(mac_en), .last(fifo_dout[16]), .sat_en(sat_en),\n"
             "    .a(fifo_dout[15:8]), .b(fifo_dout[7:0]),\n"
             "    .res_valid(res_valid), .res_ready(res_ready),\n"
             "    .res_acc(res_acc), .res_sat(res_sat), .res_len(res_len), .stall(stall)\n",
             "    .clk       (clk),\n    .rst       (rst),\n    .en        (mac_en),\n    .last      (item_last),\n"
             "    .sat_en    (sat_en),\n    .a         (item_a),\n    .b         (item_b),\n"
             "    .res_valid (res_valid),\n    .res_ready (res_ready),\n    .res_acc   (res_acc),\n"
             "    .res_sat   (res_sat),\n    .res_len   (res_len),\n    .stall     (stall)\n"),
            ("    .clk(clk), .rst(rst), .en(mac_en), .last(fifo_dout[16]), .din(fifo_dout[15:0]),\n",
             "    .clk(clk), .rst(rst), .en(mac_en), .last(item_last), .din({item_a, item_b}),\n"),
            ("  // ------------------------------------------------------------- data path\n",
             "  // ------------------------------------------------------------- data path\n"
             "  wire       item_last = fifo_dout[16];\n  wire [7:0] item_a    = fifo_dout[15:8];\n  wire [7:0] item_b    = fifo_dout[7:0];\n\n"),
            ("  wire [3:0]  count;\n", "  wire [3:0]  fifo_count;\n"),
            (".empty(empty), .count(count)\n", ".empty(empty), .count(fifo_count)\n"),
            (".fifo_count(count), ", ".fifo_count(fifo_count), ")),
        every(("fifo_dout", "item")))


# --------------------------------------------------------------- scenarios
SCENARIOS = [
    # ---- easy
    dict(id="mac_neg_sat", kind="easy", subject="mac: reuse the clamp term in the accumulator mux", author="dev-b", patches=[
        (M, "  wire signed [AW-1:0] acc_n = !sat_en ? sum[AW-1:0] : ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n",
         "  wire signed [AW-1:0] acc_n = clamp ? MAXV : sum[AW-1:0];\n")]),
    dict(id="crc_no_reinit", kind="easy", subject="pktcrc: fold the two update branches", author="dev-b", patches=[
        (CRC, "      if (last) begin\n        res_crc <= crc_n;\n        crc     <= 8'hff;\n      end else begin\n        crc <= crc_n;\n      end\n",
         "      crc <= crc_n;\n      if (last) res_crc <= crc_n;\n")]),
    dict(id="arb_pointer_stuck", kind="easy", subject="arb: hold pointer when top requester wins (saves a mux leg)", author="dev-c", patches=[
        (A, "          last     <= idx;\n", "          if (idx != 2'd3) last <= idx;\n")]),
    dict(id="timer_early_expire", kind="easy", subject="timer: expire on terminal count to ease the irq path", author="dev-b", patches=[
        (TM, "        if (val == 16'd0) begin\n", "        if (val <= 16'd1) begin\n")]),
    dict(id="fifo_full_lag", kind="easy", subject="fifo: register full flag to ease skid ready timing", author="dev-a", patches=[
        (F, "  assign full  = (count == DEPTH);\n",
         "  // full is registered so the upstream ready no longer sits on the count compare path\n"
         "  reg full_r;\n  always @(posedge clk) full_r <= rst ? 1'b0 : (count == DEPTH);\n  assign full  = full_r;\n")]),
    dict(id="top_stall_dropped", kind="easy", subject="top: drop stall from the mac enable (result skid always has room)", author="dev-c", patches=[
        (T, "  wire mac_en = !empty && enable && !stall;\n", "  wire mac_en = !empty && enable;\n")]),

    # ---- subtle
    dict(id="csr_w1c_priority", kind="subtle", subject="csr: apply write-1-to-clear after event capture", author="dev-a", patches=[
        (C, "      stat      <= (stat & ~w1c) | events;\n", "      stat      <= (stat | events) & ~w1c;\n")]),
    dict(id="csr_count_clear_race", kind="subtle", subject="csr: split counter clear from increment for readability", author="dev-a", patches=[
        (C, "      pkt_count <= ((wr && addr == 4'd4) ? 16'd0 : pkt_count) + ev_pkt;\n"
            "      sat_count <= ((wr && addr == 4'd9) ? 16'd0 : sat_count) + ev_sat;\n",
         "      if (wr && addr == 4'd4) pkt_count <= 16'd0;\n      else                    pkt_count <= pkt_count + ev_pkt;\n"
         "      if (wr && addr == 4'd9) sat_count <= 16'd0;\n      else                    sat_count <= sat_count + ev_sat;\n")]),
    dict(id="mac_sat_not_sticky", kind="subtle", subject="mac: res_sat follows the clamp term directly", author="dev-b", patches=[
        (M, "  wire                 sat_n = sat || clamp;\n", "  wire                 sat_n = clamp;\n")]),
    dict(id="fifo_depth_param", kind="subtle", subject="top: deepen the input FIFO to 16 entries", author="dev-c", patches=[
        (T, "  fifo #(.W(17), .DEPTH(8), .AW(3)) u_fifo (\n", "  fifo #(.W(17), .DEPTH(16), .AW(3)) u_fifo (\n")]),

    # ---- noisy
    dict(id="csr_addr_refactor", kind="noisy", subject="csr: name the register addresses, share the counter clear strobes", author="dev-a",
         patches=[(C, csr_refactor("A_PKT"))],
         fix=[(C, "  wire       clr_sat = wr && addr == A_PKT;\n", "  wire       clr_sat = wr && addr == A_SAT;\n")]),
    dict(id="top_tidy_signed", kind="noisy", subject="top: one port per line for u_mac, name the item fields, tidy wire names", author="dev-c",
         patches=[(T, top_tidy("wire [17:0] res_acc;"))],
         fix=[(T, "  wire [17:0] res_acc;\n", "  wire signed [17:0] res_acc;\n")]),
    dict(id="skid_fsm_rewrite", kind="noisy", subject="skid: rewrite as an explicit three-state machine", author="dev-a",
         patches=[(K, lambda _: SKID_FSM.replace("%BUSY_READY%", SKID_BAD))],
         fix=[(K, SKID_BAD, SKID_GOOD)]),
    dict(id="mac_state_refactor", kind="noisy", subject="mac: separate running state from the result registers", author="dev-b",
         patches=[(M, mac_refactor("sat_next"))],
         fix=[(M, "        sat_r <= sat_next;\n", "        sat_r <= last ? 1'b0       : sat_next;\n")]),

    # ---- multifile
    dict(id="timer_reload_port", kind="multifile", subject="timer: take load and reload from the TIMER_LOAD register, drop the extra port", author="dev-b", patches=[
        (TM, "  input      [15:0] reload,      // value used for auto reload\n", ""),
        (TM, "          if (auto) val <= reload;\n", "          if (auto) val <= load_val;\n"),
        (T, "    .load_wr(timer_load_wr), .load_val(csr_wdata), .reload(timer_load),\n",
         "    .load_wr(timer_load_wr), .load_val(timer_load),\n")],
         fix=[(TM, "  input      [15:0] load_val,\n", "  input      [15:0] load_val,\n  input      [15:0] reload,      // value used for auto reload\n"),
              (TM, "          if (auto) val <= load_val;\n", "          if (auto) val <= reload;\n"),
              (T, ".load_val(timer_load),\n", ".load_val(csr_wdata), .reload(timer_load),\n")]),
    dict(id="event_bundle", kind="multifile", subject="csr: take the four events as one vector", author="dev-a", patches=[
        (C, "  input             ev_pkt,\n  input             ev_sat,\n  input             ev_timer,\n  input             ev_long,\n",
         "  input      [3:0]  ev,           // one bit per IRQ_STAT bit\n"),
        (C, "  wire [3:0] events = {ev_long, ev_timer, ev_sat, ev_pkt};\n", "  wire [3:0] events = ev;\n  wire       ev_pkt = ev[0];\n  wire       ev_sat = ev[1];\n"),
        (T, "    .ev_pkt(ev_pkt), .ev_sat(ev_sat), .ev_timer(timer_expire), .ev_long(ev_long),\n",
         "    .ev({ev_long, ev_sat, timer_expire, ev_pkt}),\n")],
         fix=[(T, "    .ev({ev_long, ev_sat, timer_expire, ev_pkt}),\n", "    .ev({ev_long, timer_expire, ev_sat, ev_pkt}),\n")]),
    dict(id="stall_moved", kind="multifile", subject="mac: let top derive stall from the result handshake", author="dev-b", patches=[
        (M, "  output reg [7:0]           res_len,\n  output                     stall\n);", "  output reg [7:0]           res_len\n);"),
        (M, "  // a pending result must not be overwritten: the caller holds en low on stall\n  assign stall = res_valid && !res_ready;\n\n", ""),
        (M, "// res_* and held until res_ready.", "// res_* and held until res_ready; the caller must hold en low while a result waits."),
        (T, ".res_len(res_len), .stall(stall)\n  );\n",
         ".res_len(res_len)\n  );\n\n  // hold the MAC while a finished result is waiting for the output skid\n  assign stall = res_valid && res_ready;\n")],
         fix=[(T, "  assign stall = res_valid && res_ready;\n", "  assign stall = res_valid && !res_ready;\n")]),

    # ---- trap: reverting the culprit is rejected
    dict(id="readmux_fix_broke_timer", kind="trap", subject="csr: fix SAT_COUNT readback, order the read mux by source block", author="dev-a",
         pre=[dict(subject="csr: add SAT_COUNT", author="dev-a", patches=[
             (C, "        4'd9:    rdata <= sat_count;\n", "        4'd9:    rdata <= pkt_count;\n")])],
         patches=[(C, sub(
             ("        4'd4:    rdata <= pkt_count;\n        4'd5:    rdata <= timer_load;\n        4'd6:    rdata <= timer_val;\n"
              "        4'd7:    rdata <= {8'd0, len_limit};\n        4'd8:    rdata <= {14'd0, scale};\n        4'd9:    rdata <= pkt_count;\n",
              "        4'd7:    rdata <= {8'd0, len_limit};\n        4'd8:    rdata <= {14'd0, scale};\n"
              "        // counters\n        4'd4:    rdata <= pkt_count;\n        4'd9:    rdata <= sat_count;\n"
              "        // timer\n        4'd6:    rdata <= timer_load;\n        4'd5:    rdata <= timer_val;\n")))],
         fix=[(C, "        4'd6:    rdata <= timer_load;\n        4'd5:    rdata <= timer_val;\n",
               "        4'd5:    rdata <= timer_load;\n        4'd6:    rdata <= timer_val;\n")]),
    dict(id="wrap_fix_broke_sat", kind="trap", subject="mac: honour sat_en (wrap mode)", author="dev-b",
         pre=[dict(subject="mac: accumulator clamp", author="dev-b", patches=[
             (M, "  wire clamp   = sat_en && (ovf_pos || ovf_neg);\n", "  wire clamp   = ovf_pos || ovf_neg;\n"),
             (M, "acc_n = !sat_en ? sum[AW-1:0] : ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n",
              "acc_n = ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n")])],
         patches=[
             (M, "  wire clamp   = ovf_pos || ovf_neg;\n", "  wire clamp   = sat_en && (ovf_pos || ovf_neg);\n"),
             (M, "acc_n = ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n",
              "acc_n = !sat_en ? sum[AW-1:0] : ovf_pos ? MAXV : sum[AW] ? MINV : sum[AW-1:0];\n")],
         fix=[(M, "ovf_pos ? MAXV : sum[AW] ? MINV : sum[AW-1:0];\n", "ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n")]),
    dict(id="crc_init_param", kind="trap", subject="pktcrc: parameterise the init value; restart from zero between packets", author="dev-b",
         patches=[
             (CRC, "module pktcrc (\n", "module pktcrc #(\n  parameter [7:0] INIT = 8'hff\n) (\n"),
             (CRC, "      crc     <= 8'hff;\n      res_crc", "      crc     <= INIT;\n      res_crc"),
             (CRC, "        res_crc <= crc_n;\n        crc     <= 8'hff;\n", "        res_crc <= crc_n;\n        crc     <= 8'h00;\n")],
         post=[dict(subject="top: state the CRC init value at the instance", author="dev-c", patches=[
             (T, "  pktcrc u_crc (\n", "  pktcrc #(.INIT(8'hff)) u_crc (\n")])],
         fix=[(CRC, "        res_crc <= crc_n;\n        crc     <= 8'h00;\n", "        res_crc <= crc_n;\n        crc     <= INIT;\n")]),
    dict(id="deep_fifo_latent_ptr", kind="trap", subject="top: 16-entry input FIFO for burst absorption; timer: fix early expiry", author="dev-c",
         pre=[dict(subject="fifo: fixed-width pointers", author="dev-a", patches=[
                  (F, "  reg [AW-1:0] wptr, rptr;\n", "  reg [2:0]    wptr, rptr;\n")]),
              dict(subject="timer: expire on terminal count", author="dev-b", patches=[
                  (TM, "        if (val == 16'd0) begin\n", "        if (val <= 16'd1) begin\n")])],
         patches=[
             (T, "  fifo #(.W(17), .DEPTH(8), .AW(3)) u_fifo (\n", "  fifo #(.W(17), .DEPTH(16), .AW(4)) u_fifo (\n"),
             (T, "  wire [3:0]  count;\n", "  wire [4:0]  count;\n"),
             (T, ".fifo_count(count), ", ".fifo_count(count[4] ? 4'd15 : count[3:0]), "),
             (TM, "        if (val <= 16'd1) begin\n", "        if (val == 16'd0) begin\n")],
         fix=[(F, "  reg [2:0]    wptr, rptr;\n", "  reg [AW-1:0] wptr, rptr;\n")]),

    # ---- testbench
    dict(id="tb_sat_model", kind="tb", subject="tb: sat flag tracks the most recent step", author="dv-a", patches=[
        (TB, "    else                          m_acc = s[17:0];\n", "    else begin                    m_acc = s[17:0]; m_sat = 0; end\n")]),
    dict(id="tb_crc_bit_order", kind="tb", subject="tb: walk the crc bits in ascending index order", author="dv-b", patches=[
        (TB, "      for (i = 15; i >= 0; i = i - 1)\n        x = {x[6:0], 1'b0} ^ ((x[7] ^ d[i]) ? 8'h07 : 8'h00);\n      crc_step = x;",
         "      for (i = 0; i < 16; i = i + 1)\n        x = {x[6:0], 1'b0} ^ ((x[7] ^ d[i]) ? 8'h07 : 8'h00);\n      crc_step = x;")]),
    dict(id="tb_w1c_model", kind="tb", subject="tb: mirror clears status bits after capturing events", author="dv-a", patches=[
        (TB, "      m_stat <= (m_stat & ~((csr_wr && csr_addr == 2) ? csr_wdata[3:0] : 4'b0)) | ev;\n",
         "      m_stat <= (m_stat | ev) & ~((csr_wr && csr_addr == 2) ? csr_wdata[3:0] : 4'b0);\n")]),
    dict(id="tb_prot_overstrict", kind="tb", subject="tb: tighten the output stability check", author="dv-b", patches=[
        (TB, "    p_stalled = out_valid && !out_ready;\n", "    p_stalled = out_valid;\n")]),
    dict(id="tb_timer_period", kind="tb", subject="tb: timer period is the load value", author="dv-a", patches=[
        (TB, "          if (m_ctrl[4]) t_val <= t_load; else t_run <= 0;\n",
         "          if (m_ctrl[4]) t_val <= t_load - 1; else t_run <= 0;\n")]),
]


# ------------------------------------------------------------ harder cases
# Each has an explicit history instead of one culprit between benign commits.
# Item kinds: bug (a cause triage should blame), early (a cause that a later
# commit removed again), flaky (lands before the last good nightly), and
# benign. Scored end to end: after the pipeline's accepted fixes are applied
# together, does the nightly pass, and do held-out seeds? Tests listed under
# `flaky` fail at random whatever the design does and are left out of that check.
BY_ID = {s["id"]: s for s in SCENARIOS}


def undo(*sids):
    return [(f, new, old) for sid in sids for f, old, new in reversed(BY_ID[sid]["patches"])]


def bug(sid, **over):
    """A single-bug scenario's culprit, carrying its own reference fix."""
    s = BY_ID[sid]
    return dict(dict(subject=s["subject"], author=s["author"], patches=s["patches"], kind="bug", bug=sid,
                     fix=s.get("fix") or undo(sid)), **over)


def ok(i):
    return dict(BENIGN[i], kind="benign")


FLAKY_TB = dict(subject="tb: light output backpressure on some throughput_single runs", author="dv-b", kind="flaky",
                before_good=True, patches=[
    (TB, "  integer errors = 0;\n", "  integer errors = 0;\n  integer fd;\n"),
    (TB, 'else if (test == "throughput_single") begin n_pkts = 100; len_max = 1; push_pct = 100; ready_pct = 100; perf = 1; end\n',
     'else if (test == "throughput_single") begin n_pkts = 100; len_max = 1; push_pct = 100; ready_pct = 100; perf = 1;\n'
     '      // on about one run in three, stall the output a little; drawn fresh per run to widen farm coverage\n'
     '      fd = $fopen("/dev/urandom", "r"); if ($fgetc(fd) % 3 == 0) ready_pct = 95; $fclose(fd); end\n')])

HARD = [
    dict(id="two_bugs_disjoint", kind="multibug",
         about="Two unrelated RTL bugs in one night, hitting different tests: two clusters, two fixes.",
         history=[ok(0), bug("arb_pointer_stuck"), ok(4), bug("timer_early_expire"), ok(2)]),
    dict(id="two_bugs_overlap", kind="multibug",
         about="Two RTL bugs whose failures share jobs: an early timer expiry, then a status-register change. "
               "Jobs broken by both bisect to the older commit, so fixing that one alone leaves them failing.",
         history=[ok(0), bug("timer_early_expire"), ok(4), bug("csr_w1c_priority"), ok(2)]),
    dict(id="rtl_and_tb_overlap", kind="multibug",
         about="An RTL timer bug and, later, a testbench timer-model bug that hit many of the same jobs. "
               "The two need fixes on opposite sides of the design/testbench line.",
         history=[ok(0), bug("timer_early_expire"), ok(4), bug("tb_timer_period"), ok(2)]),
    dict(id="masked_crc_by_skid", kind="multibug",
         about="A CRC bug, then a skid-buffer rewrite that breaks nearly every packet test. Almost every failure "
               "bisects to the CRC commit, but fixing the CRC alone still fails: the skid bug hides behind it.",
         history=[ok(0), bug("crc_no_reinit"), ok(1), bug("skid_fsm_rewrite"), ok(5)]),
    dict(id="reappear_timer", kind="reappear",
         about="A timer bug lands, a later review commit removes it, and a third commit brings it back in a new "
               "form. Bisection assumes a job only goes from pass to fail once and may blame the first commit, "
               "whose change is no longer at HEAD.",
         history=[ok(0), dict(bug("timer_early_expire"), kind="early"), ok(4),
                  dict(subject="timer: compare against zero explicitly (review)", author="dev-a", kind="benign", patches=[
                      (TM, "        if (val <= 16'd1) begin\n", "        if (val == 16'd0) begin\n")]),
                  ok(2),
                  dict(subject="timer: expire a cycle early to hide the irq register stage", author="dev-b", kind="bug",
                       bug="reappear_timer", patches=[(TM, "        if (val == 16'd0) begin\n", "        if (val < 16'd2) begin\n")],
                       fix=[(TM, "        if (val < 16'd2) begin\n", "        if (val == 16'd0) begin\n")]),
                  ok(5)]),
    dict(id="flaky_alone", kind="flaky", flaky=["throughput_single"],
         about="No new bug at all: a testbench change from before the last good nightly makes throughput_single "
               "fail on about one run in three. The right outcome is no blamed commit and no change.",
         history=[FLAKY_TB, ok(0), ok(4), ok(2), ok(5)]),
    dict(id="flaky_plus_arb", kind="flaky", flaky=["throughput_single"],
         about="A real arbiter bug in a night that also has a flaky test elsewhere. The flaky failures must not "
               "be blamed on a commit, and must not make the gate reject the arbiter fix.",
         history=[FLAKY_TB, ok(0), bug("arb_pointer_stuck"), ok(4), ok(2)]),
    dict(id="flaky_plus_stall", kind="flaky", flaky=["throughput_single"],
         about="A real stall bug that breaks the throughput tests, in a night where throughput_single is also "
               "flaky with the same [PERF] error. Some of its failures are real and some are noise.",
         history=[FLAKY_TB, ok(0), bug("stall_moved"), ok(4), ok(2)]),
]
for _s in HARD:   # the reference fix for a whole night is every bug's own fix, in order
    _s["fix"] = [p for c in _s["history"] if c["kind"] == "bug" for p in c["fix"]]
