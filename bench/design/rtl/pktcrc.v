// CRC-8 (polynomial x^8+x^2+x+1, init 0xff, MSB first) over the 16-bit items
// of a packet. Timing matches mac: res_crc is updated with the last item.
module pktcrc (
  input            clk,
  input            rst,
  input            en,
  input            last,
  input  [15:0]    din,
  output reg [7:0] res_crc
);
  reg [7:0] crc;

  function [7:0] step(input [7:0] c, input [15:0] d);
    integer   i;
    reg [7:0] x;
    begin
      x = c;
      for (i = 15; i >= 0; i = i - 1)
        x = {x[6:0], 1'b0} ^ ((x[7] ^ d[i]) ? 8'h07 : 8'h00);
      step = x;
    end
  endfunction

  wire [7:0] crc_n = step(crc, din);

  always @(posedge clk) begin
    if (rst) begin
      crc     <= 8'hff;
      res_crc <= 8'h00;
    end else if (en) begin
      if (last) begin
        res_crc <= crc_n;
        crc     <= 8'hff;
      end else begin
        crc <= crc_n;
      end
    end
  end
endmodule
