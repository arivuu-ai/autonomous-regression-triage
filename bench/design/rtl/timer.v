// 16-bit down counter. Writing the load value starts it. While en is high it
// counts down once per cycle; the cycle after it sits at zero, expire pulses
// and the counter either reloads (auto) or stops.
module timer (
  input             clk,
  input             rst,
  input             en,
  input             auto,
  input             load_wr,     // load_val is being written this cycle
  input      [15:0] load_val,
  input      [15:0] reload,      // value used for auto reload
  output reg [15:0] val,
  output reg        running,
  output reg        expire
);
  always @(posedge clk) begin
    if (rst) begin
      val     <= 16'd0;
      running <= 1'b0;
      expire  <= 1'b0;
    end else begin
      expire <= 1'b0;
      if (load_wr) begin
        val     <= load_val;
        running <= 1'b1;
      end else if (en && running) begin
        if (val == 16'd0) begin
          expire <= 1'b1;
          if (auto) val <= reload;
          else      running <= 1'b0;
        end else begin
          val <= val - 16'd1;
        end
      end
    end
  end
endmodule
