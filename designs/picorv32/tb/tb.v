// Testbench for picorv32_axi, used by the regression triage benchmark.
//
// Adapted from testbench.v of PicoRV32 (https://github.com/YosysHQ/picorv32), which is in the
// public domain. The AXI memory model, the interrupt sources and the pass/fail convention
// (firmware writes 123456789 to 0x2000_0000, then traps) are upstream's. Added here: one
// firmware image per test (+TEST), bus timing and interrupt phase drawn from +SEED, a console
// monitor, an AXI handshake monitor, and ERROR/INFO lines with a time stamp.
//
//   vvp sim.vvp +TEST=<name> +SEED=<n> [+DUMP=<file.vcd>]      (run from the directory above tb/)

`timescale 1ns/1ps

module tb;
  reg clk = 1;
  reg resetn = 0;
  always #5 clk = ~clk;

  reg [8*32-1:0]  test;
  reg [8*200-1:0] dumpfile;
  reg [8*64-1:0]  image;
  integer seed, max_cycles, fd;
  integer errors = 0;
  integer cycle = 0;

  wire trap;
  wire trace_valid;
  wire [35:0] trace_data;
  wire tests_passed;

  // ---- interrupt sources: a fast and a slow periodic interrupt, as upstream; the seed sets their phase
  reg [31:0] irq;
  reg [15:0] count_cycle = 0;
  always @(posedge clk) count_cycle <= resetn ? count_cycle + 1 : seed * 16'd2731;
  always @* begin
    irq = 0;
    irq[4] = &count_cycle[12:0];
    irq[5] = &count_cycle[15:0];
  end

  wire        mem_axi_awvalid, mem_axi_awready;
  wire [31:0] mem_axi_awaddr;
  wire [ 2:0] mem_axi_awprot;
  wire        mem_axi_wvalid, mem_axi_wready;
  wire [31:0] mem_axi_wdata;
  wire [ 3:0] mem_axi_wstrb;
  wire        mem_axi_bvalid, mem_axi_bready;
  wire        mem_axi_arvalid, mem_axi_arready;
  wire [31:0] mem_axi_araddr;
  wire [ 2:0] mem_axi_arprot;
  wire        mem_axi_rvalid, mem_axi_rready;
  wire [31:0] mem_axi_rdata;

  picorv32_axi #(
    .COMPRESSED_ISA(1),
    .ENABLE_MUL(1),
    .ENABLE_DIV(1),
    .ENABLE_IRQ(1),
    .ENABLE_TRACE(1)
  ) dut (
    .clk            (clk            ),
    .resetn         (resetn         ),
    .trap           (trap           ),
    .mem_axi_awvalid(mem_axi_awvalid),
    .mem_axi_awready(mem_axi_awready),
    .mem_axi_awaddr (mem_axi_awaddr ),
    .mem_axi_awprot (mem_axi_awprot ),
    .mem_axi_wvalid (mem_axi_wvalid ),
    .mem_axi_wready (mem_axi_wready ),
    .mem_axi_wdata  (mem_axi_wdata  ),
    .mem_axi_wstrb  (mem_axi_wstrb  ),
    .mem_axi_bvalid (mem_axi_bvalid ),
    .mem_axi_bready (mem_axi_bready ),
    .mem_axi_arvalid(mem_axi_arvalid),
    .mem_axi_arready(mem_axi_arready),
    .mem_axi_araddr (mem_axi_araddr ),
    .mem_axi_arprot (mem_axi_arprot ),
    .mem_axi_rvalid (mem_axi_rvalid ),
    .mem_axi_rready (mem_axi_rready ),
    .mem_axi_rdata  (mem_axi_rdata  ),
    .irq            (irq            ),
    .trace_valid    (trace_valid    ),
    .trace_data     (trace_data     )
  );

  // ---- memory model with randomised handshake timing (upstream's axi4_memory, seeded)
  localparam MEM_BYTES = 128*1024;
  reg [31:0] memory [0:MEM_BYTES/4-1];
  reg        mem_axi_awready_r = 0, mem_axi_wready_r = 0, mem_axi_bvalid_r = 0;
  reg        mem_axi_arready_r = 0, mem_axi_rvalid_r = 0;
  reg [31:0] mem_axi_rdata_r;
  reg        passed_r = 0;
  assign mem_axi_awready = mem_axi_awready_r;
  assign mem_axi_wready  = mem_axi_wready_r;
  assign mem_axi_bvalid  = mem_axi_bvalid_r;
  assign mem_axi_arready = mem_axi_arready_r;
  assign mem_axi_rvalid  = mem_axi_rvalid_r;
  assign mem_axi_rdata   = mem_axi_rdata_r;
  assign tests_passed    = passed_r;

  reg [63:0] xorshift64_state = 64'd88172645463325252;
  task xorshift64_next;
    begin
      // see page 4 of Marsaglia, George (July 2003). "Xorshift RNGs". Journal of Statistical Software 8 (14).
      xorshift64_state = xorshift64_state ^ (xorshift64_state << 13);
      xorshift64_state = xorshift64_state ^ (xorshift64_state >>  7);
      xorshift64_state = xorshift64_state ^ (xorshift64_state << 17);
    end
  endtask

  reg [2:0] fast_axi_transaction = ~0;
  reg [4:0] async_axi_transaction = ~0;
  reg [4:0] delay_axi_transaction = 0;
  always @(posedge clk) begin
    xorshift64_next;
    {fast_axi_transaction, async_axi_transaction, delay_axi_transaction} <= xorshift64_state;
  end

  reg latched_raddr_en = 0;
  reg latched_waddr_en = 0;
  reg latched_wdata_en = 0;
  reg fast_raddr = 0;
  reg fast_waddr = 0;
  reg fast_wdata = 0;
  reg [31:0] latched_raddr;
  reg [31:0] latched_waddr;
  reg [31:0] latched_wdata;
  reg [ 3:0] latched_wstrb;
  reg        latched_rinsn;

  // ---- console: the firmware prints by writing characters to 0x1000_0000
  reg [8*120-1:0] line = 0;
  integer line_len = 0;
  task console_char(input [7:0] ch);
    begin
      if (ch == 8'h0a) begin
        $display("INFO @ %0t [CON] %0s", $time, line);
        if (line[8*5-1:0] == "ERROR" && line_len <= 16) begin
          // a riscv-test reports failure this way; x28 holds the number of the check that failed
          $display("ERROR @ %0t [ISA] %0s: check %0d failed", $time, test, dut.picorv32_core.cpuregs[28]);
          errors = errors + 1;
        end else if (line_len >= 5 && has_error(line)) begin
          $display("ERROR @ %0t [FW] firmware reported an error: %0s", $time, line);
          errors = errors + 1;
        end
        line = 0; line_len = 0;
      end else if (line_len < 120) begin
        if (ch < 8'h20 || ch > 8'h7e) ch = "?";       // a broken cpu can print anything
        line = {line[8*119-1:0], ch};
        line_len = line_len + 1;
      end
    end
  endtask

  function has_error(input [8*120-1:0] l);
    integer i;
    begin
      has_error = 0;
      for (i = 0; i <= 115; i = i + 1)
        if (l[8*i +: 40] == "ERROR") has_error = 1;
    end
  endfunction

  task handle_axi_arvalid; begin
    mem_axi_arready_r <= 1;
    latched_raddr = mem_axi_araddr;
    latched_rinsn = mem_axi_arprot[2];
    latched_raddr_en = 1;
    fast_raddr <= 1;
  end endtask

  task handle_axi_awvalid; begin
    mem_axi_awready_r <= 1;
    latched_waddr = mem_axi_awaddr;
    latched_waddr_en = 1;
    fast_waddr <= 1;
  end endtask

  task handle_axi_wvalid; begin
    mem_axi_wready_r <= 1;
    latched_wdata = mem_axi_wdata;
    latched_wstrb = mem_axi_wstrb;
    latched_wdata_en = 1;
    fast_wdata <= 1;
  end endtask

  task handle_axi_rvalid; begin
    if (latched_raddr < MEM_BYTES) begin
      mem_axi_rdata_r <= memory[latched_raddr >> 2];
    end else begin
      $display("ERROR @ %0t [MEM] %0s read outside the memory: addr=%h", $time, latched_rinsn ? "instruction" : "data", latched_raddr);
      errors = errors + 1;
      mem_axi_rdata_r <= 32'h0000_0000;
    end
    mem_axi_rvalid_r <= 1;
    latched_raddr_en = 0;
  end endtask

  task handle_axi_bvalid; begin
    if (latched_waddr < MEM_BYTES) begin
      if (latched_wstrb[0]) memory[latched_waddr >> 2][ 7: 0] <= latched_wdata[ 7: 0];
      if (latched_wstrb[1]) memory[latched_waddr >> 2][15: 8] <= latched_wdata[15: 8];
      if (latched_wstrb[2]) memory[latched_waddr >> 2][23:16] <= latched_wdata[23:16];
      if (latched_wstrb[3]) memory[latched_waddr >> 2][31:24] <= latched_wdata[31:24];
    end else if (latched_waddr == 32'h1000_0000) begin
      console_char(latched_wdata[7:0]);
    end else if (latched_waddr == 32'h2000_0000) begin
      if (latched_wdata == 123456789)
        passed_r = 1;
    end else begin
      $display("ERROR @ %0t [MEM] write outside the memory: addr=%h data=%h", $time, latched_waddr, latched_wdata);
      errors = errors + 1;
    end
    mem_axi_bvalid_r <= 1;
    latched_waddr_en = 0;
    latched_wdata_en = 0;
  end endtask

  always @(negedge clk) begin
    if (mem_axi_arvalid && !(latched_raddr_en || fast_raddr) && async_axi_transaction[0]) handle_axi_arvalid;
    if (mem_axi_awvalid && !(latched_waddr_en || fast_waddr) && async_axi_transaction[1]) handle_axi_awvalid;
    if (mem_axi_wvalid  && !(latched_wdata_en || fast_wdata) && async_axi_transaction[2]) handle_axi_wvalid;
    if (!mem_axi_rvalid && latched_raddr_en && async_axi_transaction[3]) handle_axi_rvalid;
    if (!mem_axi_bvalid && latched_waddr_en && latched_wdata_en && async_axi_transaction[4]) handle_axi_bvalid;
  end

  always @(posedge clk) begin
    mem_axi_arready_r <= 0;
    mem_axi_awready_r <= 0;
    mem_axi_wready_r <= 0;

    fast_raddr <= 0;
    fast_waddr <= 0;
    fast_wdata <= 0;

    if (mem_axi_rvalid && mem_axi_rready) begin
      mem_axi_rvalid_r <= 0;
    end

    if (mem_axi_bvalid && mem_axi_bready) begin
      mem_axi_bvalid_r <= 0;
    end

    if (mem_axi_arvalid && mem_axi_arready && !fast_raddr) begin
      latched_raddr = mem_axi_araddr;
      latched_rinsn = mem_axi_arprot[2];
      latched_raddr_en = 1;
    end

    if (mem_axi_awvalid && mem_axi_awready && !fast_waddr) begin
      latched_waddr = mem_axi_awaddr;
      latched_waddr_en = 1;
    end

    if (mem_axi_wvalid && mem_axi_wready && !fast_wdata) begin
      latched_wdata = mem_axi_wdata;
      latched_wstrb = mem_axi_wstrb;
      latched_wdata_en = 1;
    end

    if (mem_axi_arvalid && !(latched_raddr_en || fast_raddr) && !delay_axi_transaction[0]) handle_axi_arvalid;
    if (mem_axi_awvalid && !(latched_waddr_en || fast_waddr) && !delay_axi_transaction[1]) handle_axi_awvalid;
    if (mem_axi_wvalid  && !(latched_wdata_en || fast_wdata) && !delay_axi_transaction[2]) handle_axi_wvalid;

    if (!mem_axi_rvalid && latched_raddr_en && !delay_axi_transaction[3]) handle_axi_rvalid;
    if (!mem_axi_bvalid && latched_waddr_en && latched_wdata_en && !delay_axi_transaction[4]) handle_axi_bvalid;
  end

  // ---- AXI handshake monitor: a master must hold valid and its payload until ready
  reg        p_ar = 0, p_aw = 0, p_w = 0;
  reg [31:0] p_araddr, p_awaddr, p_wdata;
  reg [ 3:0] p_wstrb;
  always @(posedge clk) begin
    if (resetn) begin
      if (p_ar && !mem_axi_arvalid) begin
        $display("ERROR @ %0t [AXI] arvalid dropped before arready", $time); errors = errors + 1;
      end else if (p_ar && mem_axi_araddr !== p_araddr) begin
        $display("ERROR @ %0t [AXI] araddr changed while waiting for arready: %h -> %h", $time, p_araddr, mem_axi_araddr); errors = errors + 1;
      end
      if (p_aw && !mem_axi_awvalid) begin
        $display("ERROR @ %0t [AXI] awvalid dropped before awready", $time); errors = errors + 1;
      end else if (p_aw && mem_axi_awaddr !== p_awaddr) begin
        $display("ERROR @ %0t [AXI] awaddr changed while waiting for awready: %h -> %h", $time, p_awaddr, mem_axi_awaddr); errors = errors + 1;
      end
      if (p_w && !mem_axi_wvalid) begin
        $display("ERROR @ %0t [AXI] wvalid dropped before wready", $time); errors = errors + 1;
      end else if (p_w && (mem_axi_wdata !== p_wdata || mem_axi_wstrb !== p_wstrb)) begin
        $display("ERROR @ %0t [AXI] write data changed while waiting for wready", $time); errors = errors + 1;
      end
      if (mem_axi_wvalid && mem_axi_wstrb == 4'b0000) begin
        $display("ERROR @ %0t [AXI] write with no byte strobes: addr=%h", $time, mem_axi_awaddr); errors = errors + 1;
      end
    end
    p_ar <= resetn && mem_axi_arvalid && !mem_axi_arready;
    p_aw <= resetn && mem_axi_awvalid && !mem_axi_awready;
    p_w  <= resetn && mem_axi_wvalid  && !mem_axi_wready;
    p_araddr <= mem_axi_araddr; p_awaddr <= mem_axi_awaddr;
    p_wdata <= mem_axi_wdata;   p_wstrb <= mem_axi_wstrb;
  end

  // ---- end of test
  task finish;
    begin
      if (errors == 0) $display("INFO @ %0t [EOT] TEST PASSED (%0d cycles)", $time, cycle);
      else             $display("INFO @ %0t [EOT] TEST FAILED: %0d error(s)", $time, errors);
      $finish;
    end
  endtask

  always @(posedge clk) begin
    cycle <= resetn ? cycle + 1 : 0;
    if (resetn && trap) begin
      repeat (10) @(posedge clk);
      if (!tests_passed) begin
        $display("ERROR @ %0t [TRAP] cpu stopped before the pass marker: pc=%h", $time, dut.picorv32_core.reg_pc);
        errors = errors + 1;
      end
      finish;
    end
    if (cycle == max_cycles) begin
      $display("ERROR @ %0t [TMO] no end of test after %0d cycles: pc=%h", $time, cycle, dut.picorv32_core.reg_pc);
      errors = errors + 1;
      finish;
    end
    if (errors >= 20) finish;
  end

  initial begin
    if (!$value$plusargs("TEST=%s", test)) test = "simple";
    if (!$value$plusargs("SEED=%d", seed)) seed = 1;
    if ($value$plusargs("DUMP=%s", dumpfile)) begin $dumpfile(dumpfile); $dumpvars(0, tb.dut); end
    max_cycles = 200000;                       // about four times what the longest passing run needs
    if (test == "c_sieve")   max_cycles = 500000;
    if (test == "c_multest") max_cycles = 1200000;
    if (test == "firmware")  max_cycles = 2000000;
    $sformat(image, "tb/fw/%0s.hex", test);
    fd = $fopen(image, "r");
    if (fd == 0) begin $display("FATAL @ %0t [CFG] unknown test %0s (no %0s)", $time, test, image); $finish; end
    $fclose(fd);
    $readmemh(image, memory);
    xorshift64_state = xorshift64_state ^ {seed[31:0] * 32'd2654435761, seed[31:0]};
    $display("INFO @ %0t [CFG] test=%0s seed=%0d", $time, test, seed);
    repeat (100) @(posedge clk);
    resetn <= 1;
  end
endmodule
