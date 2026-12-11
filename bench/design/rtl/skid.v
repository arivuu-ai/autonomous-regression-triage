// Ready/valid register slice with a skid register: registered outputs, no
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
  reg [W-1:0] main, side;
  reg         main_v, side_v;

  assign in_ready  = !side_v;
  assign out_valid = main_v;
  assign out_data  = main;

  always @(posedge clk) begin
    if (rst) begin
      main_v <= 1'b0;
      side_v <= 1'b0;
    end else if (out_ready || !main_v) begin
      // main register is free or being read: refill from side first
      if (side_v) begin
        main   <= side;
        main_v <= 1'b1;
        side_v <= 1'b0;
      end else begin
        main   <= in_data;
        main_v <= in_valid;
      end
    end else if (in_valid && in_ready) begin
      // output stalled: park the incoming word
      side   <= in_data;
      side_v <= 1'b1;
    end
  end
endmodule
