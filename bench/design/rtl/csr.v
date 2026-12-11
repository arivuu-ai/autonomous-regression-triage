// Control/status registers. One-cycle write; read data is registered and
// valid the cycle after rd. Unused bits and unmapped addresses read as 0.
//
//  0 CTRL       rw  [0] enable [1] sat_en [2] irq_en [3] timer_en [4] timer_auto   (reset 0x0003)
//  1 STATUS     ro  [3:0] fifo count [4] output pending [5] timer running
//  2 IRQ_STAT   w1c [0] packet done [1] saturated packet [2] timer expired [3] long packet
//  3 IRQ_MASK   rw  [3:0]
//  4 PKT_COUNT  ro  packets delivered; any write clears
//  5 TIMER_LOAD rw  writing also loads and starts the timer
//  6 TIMER_VAL  ro
//  7 LEN_LIMIT  rw  [7:0] a packet longer than this sets IRQ_STAT[3]            (reset 0x00ff)
//  8 SCALE      rw  [1:0] arithmetic right shift applied to the result
//  9 SAT_COUNT  ro  saturated packets delivered; any write clears
//
// An event arriving in the same cycle as the write that clears it wins: the
// status bit stays set, and a cleared counter restarts at 1.
module csr (
  input             clk,
  input             rst,
  input             wr,
  input             rd,
  input      [3:0]  addr,
  input      [15:0] wdata,
  output reg [15:0] rdata,
  output reg        rvalid,
  input      [3:0]  fifo_count,
  input             out_pending,
  input             timer_running,
  input      [15:0] timer_val,
  input             ev_pkt,
  input             ev_sat,
  input             ev_timer,
  input             ev_long,
  output reg        enable,
  output reg        sat_en,
  output reg        irq_en,
  output reg        timer_en,
  output reg        timer_auto,
  output reg [1:0]  scale,
  output reg [7:0]  len_limit,
  output reg [15:0] timer_load,
  output            timer_load_wr,
  output            irq
);
  reg [3:0]  stat, mask;
  reg [15:0] pkt_count, sat_count;

  wire [3:0] events = {ev_long, ev_timer, ev_sat, ev_pkt};
  wire [3:0] w1c    = (wr && addr == 4'd2) ? wdata[3:0] : 4'b0000;

  assign timer_load_wr = wr && addr == 4'd5;
  assign irq           = irq_en && |(stat & mask);

  always @(posedge clk) begin
    if (rst) begin
      enable     <= 1'b1;
      sat_en     <= 1'b1;
      irq_en     <= 1'b0;
      timer_en   <= 1'b0;
      timer_auto <= 1'b0;
      scale      <= 2'd0;
      len_limit  <= 8'hff;
      timer_load <= 16'd0;
      stat       <= 4'b0000;
      mask       <= 4'b0000;
      pkt_count  <= 16'd0;
      sat_count  <= 16'd0;
    end else begin
      stat      <= (stat & ~w1c) | events;
      pkt_count <= ((wr && addr == 4'd4) ? 16'd0 : pkt_count) + ev_pkt;
      sat_count <= ((wr && addr == 4'd9) ? 16'd0 : sat_count) + ev_sat;
      if (wr) begin
        case (addr)
          4'd0: {timer_auto, timer_en, irq_en, sat_en, enable} <= wdata[4:0];
          4'd3: mask       <= wdata[3:0];
          4'd5: timer_load <= wdata;
          4'd7: len_limit  <= wdata[7:0];
          4'd8: scale      <= wdata[1:0];
          default: ;
        endcase
      end
    end
  end

  always @(posedge clk) begin
    rvalid <= rd && !rst;
    if (rd) begin
      case (addr)
        4'd0:    rdata <= {11'd0, timer_auto, timer_en, irq_en, sat_en, enable};
        4'd1:    rdata <= {10'd0, timer_running, out_pending, fifo_count};
        4'd2:    rdata <= {12'd0, stat};
        4'd3:    rdata <= {12'd0, mask};
        4'd4:    rdata <= pkt_count;
        4'd5:    rdata <= timer_load;
        4'd6:    rdata <= timer_val;
        4'd7:    rdata <= {8'd0, len_limit};
        4'd8:    rdata <= {14'd0, scale};
        4'd9:    rdata <= sat_count;
        default: rdata <= 16'd0;
      endcase
    end
  end
endmodule
