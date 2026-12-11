// Synchronous FIFO, first-word fall-through read.
module fifo #(
  parameter W     = 16,
  parameter DEPTH = 8,
  parameter AW    = 3
) (
  input              clk,
  input              rst,
  input              push,
  input  [W-1:0]     din,
  output             full,
  input              pop,
  output [W-1:0]     dout,
  output             empty,
  output reg [AW:0]  count
);
  reg [W-1:0]  mem [0:DEPTH-1];
  reg [AW-1:0] wptr, rptr;

  assign full  = (count == DEPTH);
  assign empty = (count == 0);

  wire do_push = push && !full;
  wire do_pop  = pop  && !empty;

  assign dout = mem[rptr];

  always @(posedge clk) begin
    if (rst) begin
      wptr  <= 0;
      rptr  <= 0;
      count <= 0;
    end else begin
      if (do_push) begin
        mem[wptr] <= din;
        wptr      <= wptr + 1'b1;
      end
      if (do_pop) rptr <= rptr + 1'b1;
      count <= count + do_push - do_pop;
    end
  end
endmodule
