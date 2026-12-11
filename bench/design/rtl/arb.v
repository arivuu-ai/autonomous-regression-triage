// 4-way round-robin arbiter, one registered grant per cycle.
module arb (
  input            clk,
  input            rst,
  input      [3:0] req,
  output reg [3:0] gnt
);
  reg [1:0] last;   // index of the most recent winner
  reg [1:0] idx;
  reg       found;
  integer   i;

  always @(posedge clk) begin
    if (rst) begin
      gnt  <= 4'b0000;
      last <= 2'd3;
    end else begin
      gnt   <= 4'b0000;
      found  = 1'b0;
      for (i = 1; i <= 4; i = i + 1) begin
        idx = last + i[1:0];
        if (!found && req[idx]) begin
          gnt[idx] <= 1'b1;
          last     <= idx;
          found     = 1'b1;
        end
      end
    end
  end
endmodule
