// Stream in -> FIFO -> MAC -> accumulator out, plus a 4-way arbiter.
module top (
  input                clk,
  input                rst,
  input                in_valid,
  output               in_ready,
  input  [7:0]         in_a,
  input  [7:0]         in_b,
  input                drain,
  input                clear,
  output               out_valid,
  output signed [17:0] out_acc,
  output               out_sat,
  input  [3:0]         req,
  output [3:0]         gnt
);
  wire        full, empty;
  wire [15:0] fifo_dout;
  wire [3:0]  count;

  assign in_ready = !full;
  wire   mac_en   = !empty && drain;

  fifo #(.W(16), .DEPTH(8), .AW(3)) u_fifo (
    .clk(clk), .rst(rst),
    .push(in_valid), .din({in_a, in_b}), .full(full),
    .pop(mac_en), .dout(fifo_dout), .empty(empty), .count(count)
  );

  mac #(.AW(18)) u_mac (
    .clk(clk), .rst(rst), .en(mac_en), .clear(clear),
    .a(fifo_dout[15:8]), .b(fifo_dout[7:0]),
    .acc(out_acc), .sat(out_sat), .valid(out_valid)
  );

  arb u_arb (.clk(clk), .rst(rst), .req(req), .gnt(gnt));
endmodule
