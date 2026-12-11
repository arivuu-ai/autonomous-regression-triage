// Per-packet signed dot product. One item (a, b) is taken each cycle en is
// high. The item with last=1 closes the packet: the result is presented on
// res_* and held until res_ready. With sat_en the running sum clamps at the
// signed limits and res_sat reports that any step of the packet clamped;
// without it the sum wraps and res_sat is 0.
module mac #(
  parameter AW = 18
) (
  input                      clk,
  input                      rst,
  input                      en,
  input                      last,
  input                      sat_en,
  input  signed [7:0]        a,
  input  signed [7:0]        b,
  output reg                 res_valid,
  input                      res_ready,
  output reg signed [AW-1:0] res_acc,
  output reg                 res_sat,
  output reg [7:0]           res_len,
  output                     stall
);
  localparam signed [AW-1:0] MAXV = {1'b0, {(AW-1){1'b1}}};
  localparam signed [AW-1:0] MINV = {1'b1, {(AW-1){1'b0}}};

  reg signed [AW-1:0] acc;
  reg                 sat;
  reg [7:0]           len;

  wire signed [15:0] prod = a * b;
  wire signed [AW:0] sum  = acc + prod;

  // sum has one guard bit: overflow when the top two bits disagree
  wire ovf_pos = !sum[AW] &&  sum[AW-1];
  wire ovf_neg =  sum[AW] && !sum[AW-1];
  wire clamp   = sat_en && (ovf_pos || ovf_neg);

  wire signed [AW-1:0] acc_n = !sat_en ? sum[AW-1:0] : ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];
  wire                 sat_n = sat || clamp;
  wire [7:0]           len_n = (len == 8'hff) ? len : len + 8'd1;

  // a pending result must not be overwritten: the caller holds en low on stall
  assign stall = res_valid && !res_ready;

  always @(posedge clk) begin
    if (rst) begin
      acc       <= 0;
      sat       <= 1'b0;
      len       <= 8'd0;
      res_valid <= 1'b0;
    end else begin
      if (res_ready) res_valid <= 1'b0;
      if (en) begin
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
    end
  end
endmodule
