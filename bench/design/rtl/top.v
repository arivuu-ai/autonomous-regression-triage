// Packet stream in -> skid -> FIFO -> MAC + CRC -> scale -> skid -> results out,
// with a CSR block, a timer and an independent 4-way arbiter.
module top (
  input                clk,
  input                rst,
  input                in_valid,
  output               in_ready,
  input  [7:0]         in_a,
  input  [7:0]         in_b,
  input                in_last,
  output               out_valid,
  input                out_ready,
  output signed [17:0] out_acc,
  output               out_sat,
  output [7:0]         out_crc,
  output [7:0]         out_len,
  input                csr_wr,
  input                csr_rd,
  input  [3:0]         csr_addr,
  input  [15:0]        csr_wdata,
  output [15:0]        csr_rdata,
  output               csr_rvalid,
  output               irq,
  input  [3:0]         req,
  output [3:0]         gnt
);
  wire        enable, sat_en, irq_en, timer_en, timer_auto;
  wire [1:0]  scale;
  wire [7:0]  len_limit;
  wire [15:0] timer_load, timer_val;
  wire        timer_load_wr, timer_running, timer_expire;

  // ------------------------------------------------------------ input side
  wire        s_valid, s_ready;
  wire [16:0] s_data;
  wire        full, empty;
  wire [16:0] fifo_dout;
  wire [3:0]  count;

  skid #(.W(17)) u_skid_in (
    .clk(clk), .rst(rst),
    .in_valid(in_valid), .in_ready(in_ready), .in_data({in_last, in_a, in_b}),
    .out_valid(s_valid), .out_ready(s_ready), .out_data(s_data)
  );

  assign s_ready = !full;

  wire stall;
  wire mac_en = !empty && enable && !stall;

  fifo #(.W(17), .DEPTH(8), .AW(3)) u_fifo (
    .clk(clk), .rst(rst),
    .push(s_valid), .din(s_data), .full(full),
    .pop(mac_en), .dout(fifo_dout), .empty(empty), .count(count)
  );

  // ------------------------------------------------------------- data path
  wire               res_valid, res_ready, res_sat;
  wire signed [17:0] res_acc;
  wire [7:0]         res_len, res_crc;

  mac #(.AW(18)) u_mac (
    .clk(clk), .rst(rst), .en(mac_en), .last(fifo_dout[16]), .sat_en(sat_en),
    .a(fifo_dout[15:8]), .b(fifo_dout[7:0]),
    .res_valid(res_valid), .res_ready(res_ready),
    .res_acc(res_acc), .res_sat(res_sat), .res_len(res_len), .stall(stall)
  );

  pktcrc u_crc (
    .clk(clk), .rst(rst), .en(mac_en), .last(fifo_dout[16]), .din(fifo_dout[15:0]),
    .res_crc(res_crc)
  );

  wire signed [17:0] res_scaled = res_acc >>> scale;

  skid #(.W(35)) u_skid_out (
    .clk(clk), .rst(rst),
    .in_valid(res_valid), .in_ready(res_ready), .in_data({res_len, res_crc, res_sat, res_scaled}),
    .out_valid(out_valid), .out_ready(out_ready), .out_data({out_len, out_crc, out_sat, out_acc})
  );

  // --------------------------------------------------------- control plane
  wire ev_pkt  = out_valid && out_ready;
  wire ev_sat  = ev_pkt && out_sat;
  wire ev_long = ev_pkt && (out_len > len_limit);

  csr u_csr (
    .clk(clk), .rst(rst),
    .wr(csr_wr), .rd(csr_rd), .addr(csr_addr), .wdata(csr_wdata),
    .rdata(csr_rdata), .rvalid(csr_rvalid),
    .fifo_count(count), .out_pending(out_valid),
    .timer_running(timer_running), .timer_val(timer_val),
    .ev_pkt(ev_pkt), .ev_sat(ev_sat), .ev_timer(timer_expire), .ev_long(ev_long),
    .enable(enable), .sat_en(sat_en), .irq_en(irq_en),
    .timer_en(timer_en), .timer_auto(timer_auto),
    .scale(scale), .len_limit(len_limit), .timer_load(timer_load),
    .timer_load_wr(timer_load_wr), .irq(irq)
  );

  timer u_timer (
    .clk(clk), .rst(rst), .en(timer_en), .auto(timer_auto),
    .load_wr(timer_load_wr), .load_val(csr_wdata), .reload(timer_load),
    .val(timer_val), .running(timer_running), .expire(timer_expire)
  );

  arb u_arb (.clk(clk), .rst(rst), .req(req), .gnt(gnt));
endmodule
