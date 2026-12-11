// Signed multiply-accumulate with saturation. clear has priority over en.
module mac #(
  parameter AW = 18
) (
  input                      clk,
  input                      rst,
  input                      en,
  input                      clear,
  input  signed [7:0]        a,
  input  signed [7:0]        b,
  output reg signed [AW-1:0] acc,
  output reg                 sat,
  output reg                 valid
);
  localparam signed [AW-1:0] MAXV = {1'b0, {(AW-1){1'b1}}};
  localparam signed [AW-1:0] MINV = {1'b1, {(AW-1){1'b0}}};

  wire signed [15:0] prod = a * b;
  wire signed [AW:0] sum  = acc + prod;

  // sum has one guard bit: overflow when the top two bits disagree
  wire ovf_pos = !sum[AW] &&  sum[AW-1];
  wire ovf_neg =  sum[AW] && !sum[AW-1];

  always @(posedge clk) begin
    valid <= 1'b0;
    if (rst || clear) begin
      acc <= 0;
      sat <= 1'b0;
    end else if (en) begin
      acc   <= ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];
      sat   <= ovf_pos || ovf_neg;
      valid <= 1'b1;
    end
  end
endmodule
