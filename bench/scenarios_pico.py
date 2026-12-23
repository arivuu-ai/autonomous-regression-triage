"""Bug catalogue on a real design: PicoRV32 (designs/picorv32, see its README).

Same fields as scenarios.py. The RTL is upstream's, unchanged: 3,049 lines in one file holding
eight modules. The bugs are seeded here; the commit subjects are written the way such a change
would be described by someone who believed it harmless.
"""
R = "rtl/picorv32.v"; TB = "tb/tb.v"
DESIGN = "designs/picorv32"

MUL_HEAD = ("\toutput reg        pcpi_ready\n);\n"
            "\treg instr_mul, instr_mulh, instr_mulhsu, instr_mulhu;\n"
            "\twire instr_any_mul = |{instr_mul, instr_mulh, instr_mulhsu, instr_mulhu};\n"
            "\twire instr_any_mulh = |{instr_mulh, instr_mulhsu, instr_mulhu};\n"
            "\twire instr_rs1_signed = |{instr_mulh, instr_mulhsu};\n")

BENIGN = [
    dict(subject="core: note what the timer counts", author="dev-c", patches=[
        (R, "\t\tif (ENABLE_IRQ && ENABLE_IRQ_TIMER && timer) begin\n",
         "\t\t// counts clock cycles, not instructions; zero means stopped\n\t\tif (ENABLE_IRQ && ENABLE_IRQ_TIMER && timer) begin\n")]),
    dict(subject="tb: stop after 25 errors instead of 20", author="dv-a", patches=[
        (TB, "    if (errors >= 20) finish;", "    if (errors >= 25) finish;")]),
    dict(subject="axi: explicit width on the ack reset", author="dev-a", patches=[
        (R, "\t\tif (!resetn) begin\n\t\t\tack_awvalid <= 0;\n", "\t\tif (!resetn) begin\n\t\t\tack_awvalid <= 1'b0;\n")]),
    dict(subject="tb: say which image was loaded", author="dv-b", patches=[
        (TB, '    $display("INFO @ %0t [CFG] test=%0s seed=%0d", $time, test, seed);',
         '    $display("INFO @ %0t [CFG] test=%0s seed=%0d image=%0s", $time, test, seed, image);')]),
    dict(subject="div: name the quotient mask reset value", author="dev-b", patches=[
        (R, "\t\t\tquotient_msk <= 1 << 31;\n", "\t\t\tquotient_msk <= 32'h8000_0000;\n")]),
    dict(subject="core: comment the three compare flavours", author="dev-c", patches=[
        (R, "\treg alu_eq, alu_ltu, alu_lts;\n", "\treg alu_eq, alu_ltu, alu_lts;      // equal, unsigned less-than, signed less-than\n")]),
]

PICO = [
    # ---- easy: one hunk; restoring it is a valid fix
    dict(id="pico_sra_coarse", kind="easy", author="dev-a",
         subject="shift: fold the arithmetic 4-bit step into the logical one",
         patches=[(R, "\t\t\t\t\t\tinstr_srli || instr_srl: reg_op1 <= reg_op1 >> 4;\n"
                      "\t\t\t\t\t\tinstr_srai || instr_sra: reg_op1 <= $signed(reg_op1) >>> 4;\n",
                   "\t\t\t\t\t\tinstr_srli || instr_srl || instr_sra: reg_op1 <= reg_op1 >> 4;\n"
                   "\t\t\t\t\t\tinstr_srai: reg_op1 <= $signed(reg_op1) >>> 4;\n")]),
    dict(id="pico_bltu_signed", kind="easy", author="dev-b",
         subject="decode: group the branch compares with the signed set",
         patches=[(R, "\t\tis_slti_blt_slt <= |{instr_slti, instr_blt, instr_slt};\n"
                      "\t\tis_sltiu_bltu_sltu <= |{instr_sltiu, instr_bltu, instr_sltu};\n",
                   "\t\tis_slti_blt_slt <= |{instr_slti, instr_blt, instr_bltu, instr_slt};\n"
                   "\t\tis_sltiu_bltu_sltu <= |{instr_sltiu, instr_sltu};\n")]),
    dict(id="pico_lb_sign", kind="easy", author="dev-c",
         subject="load: spell out the sign extension instead of $signed",
         patches=[(R, "\t\t\t\t\t\t\tlatched_is_lh: reg_out <= $signed(mem_rdata_word[15:0]);\n"
                      "\t\t\t\t\t\t\tlatched_is_lb: reg_out <= $signed(mem_rdata_word[7:0]);\n",
                   "\t\t\t\t\t\t\tlatched_is_lh: reg_out <= {{16{mem_rdata_word[15]}}, mem_rdata_word[15:0]};\n"
                   "\t\t\t\t\t\t\tlatched_is_lb: reg_out <= {{24{mem_rdata_word[15]}}, mem_rdata_word[7:0]};\n")]),
    dict(id="pico_rem_sign", kind="easy", author="dev-b",
         subject="div: take the remainder sign from the divisor path",
         patches=[(R, "|| (instr_rem && pcpi_rs1[31]);", "|| (instr_rem && pcpi_rs2[31]);")]),
    dict(id="pico_mulhsu_sign", kind="easy", author="dev-a",
         subject="mul: treat rs2 as signed for both signed high multiplies",
         patches=[(R, MUL_HEAD + "\twire instr_rs2_signed = |{instr_mulh};\n",
                   MUL_HEAD + "\twire instr_rs2_signed = |{instr_mulh, instr_mulhsu};\n")]),
    # ---- subtle: few failing jobs, or failures that depend on bus timing
    dict(id="pico_sh_strobe", kind="subtle", author="dev-c",
         subject="mem: index the halfword strobe like the byte strobe",
         patches=[(R, "\t\t\t\tmem_la_wstrb = reg_op1[1] ? 4'b1100 : 4'b0011;\n",
                   "\t\t\t\tmem_la_wstrb = reg_op1[0] ? 4'b1100 : 4'b0011;\n")]),
    dict(id="pico_axi_ack", kind="easy", author="dev-b",
         subject="axi: clear the handshake acks only when the transfer is done",
         patches=[(R, "\t\t\tif (xfer_done || !mem_valid) begin\n", "\t\t\tif (xfer_done) begin\n")]),
    dict(id="pico_prefetch_high", kind="subtle", author="dev-c",
         subject="fetch: keep the high half only when the low half is a compressed instruction",
         patches=[(R, "\t\t\t\t\t\t\t\tif (~&mem_rdata[1:0] || mem_la_secondword) begin\n",
                   "\t\t\t\t\t\t\t\tif (~&mem_rdata[1:0]) begin\n")]),
    # ---- noisy: one wrong line inside a larger change
    dict(id="pico_slt_le", kind="noisy", author="dev-a",
         subject="decode: regroup immediates, name the opcode fields, align the alu compare",
         patches=[(R, "\treg alu_eq, alu_ltu, alu_lts;\n", "\treg alu_eq;\n\treg alu_ltu;\n\treg alu_lts;\n"),
                  (R, "\t\t\talu_lts = $signed(reg_op1) < $signed(reg_op2);\n\t\t\talu_ltu = reg_op1 < reg_op2;\n\t\t\talu_shl = reg_op1 << reg_op2[4:0];\n",
                   "\t\t\talu_ltu = reg_op1 < reg_op2;\n\t\t\talu_lts = $signed(reg_op1) <= $signed(reg_op2);\n\t\t\talu_shl = reg_op1 << reg_op2[4:0];\n"),
                  (R, "\t\t\t{ decoded_imm_j[31:20], decoded_imm_j[10:1], decoded_imm_j[11], decoded_imm_j[19:12], decoded_imm_j[0] } <= $signed({mem_rdata_latched[31:12], 1'b0});\n",
                   "\t\t\t// J-type: imm[20|10:1|11|19:12] sits in bits 31:12\n"
                   "\t\t\t{ decoded_imm_j[31:20], decoded_imm_j[10:1], decoded_imm_j[11], decoded_imm_j[19:12], decoded_imm_j[0] }\n"
                   "\t\t\t\t<= $signed({mem_rdata_latched[31:12], 1'b0});\n"),
                  (R, "\t\t\tinstr_jalr    <= mem_rdata_latched[6:0] == 7'b1100111 && mem_rdata_latched[14:12] == 3'b000;\n",
                   "\t\t\tinstr_jalr    <= mem_rdata_latched[6:0] == 7'b1100111 && mem_rdata_latched[14:12] == 3'b000;   // funct3 must be 0\n"),
                  (R, "\t\t\t\t\tlatched_branch <= instr_jalr;\n\t\t\t\t\tlatched_store <= 1;\n\t\t\t\t\tlatched_stalu <= 1;\n",
                   "\t\t\t\t\tlatched_store <= 1;\n\t\t\t\t\tlatched_stalu <= 1;\n\t\t\t\t\tlatched_branch <= instr_jalr;\n")]),
    dict(id="pico_bgeu_swap", kind="noisy", author="dev-b",
         subject="alu: rewrite the compare select as one expression per result",
         patches=[(R, "\t\t\tinstr_bge:\n\t\t\t\talu_out_0 = !alu_lts;\n\t\t\tinstr_bgeu:\n\t\t\t\talu_out_0 = !alu_ltu;\n",
                   "\t\t\tinstr_bge || instr_bgeu:\n\t\t\t\talu_out_0 = instr_bge ? !alu_ltu : !alu_lts;\n"),
                  (R, "\t\t\tinstr_beq:\n\t\t\t\talu_out_0 = alu_eq;\n\t\t\tinstr_bne:\n\t\t\t\talu_out_0 = !alu_eq;\n",
                   "\t\t\tinstr_beq || instr_bne:\n\t\t\t\talu_out_0 = instr_beq ? alu_eq : !alu_eq;\n"),
                  (R, "\t\t\talu_eq = reg_op1 == reg_op2;\n", "\t\t\talu_eq = (reg_op1 == reg_op2);\n")]),
    # ---- trap: a later commit builds on the culprit, so reverting it does not apply
    dict(id="pico_lbu_lane", kind="trap", author="dev-c",
         subject="mem: name the byte lanes of the read mux",
         patches=[(R, "\t\t\t\t\t2'b00: mem_rdata_word = {24'b0, mem_rdata[ 7: 0]};\n"
                      "\t\t\t\t\t2'b01: mem_rdata_word = {24'b0, mem_rdata[15: 8]};\n"
                      "\t\t\t\t\t2'b10: mem_rdata_word = {24'b0, mem_rdata[23:16]};\n"
                      "\t\t\t\t\t2'b11: mem_rdata_word = {24'b0, mem_rdata[31:24]};\n",
                   "\t\t\t\t\t2'b00: mem_rdata_word = {24'b0, rd_lane0};\n"
                   "\t\t\t\t\t2'b01: mem_rdata_word = {24'b0, rd_lane1};\n"
                   "\t\t\t\t\t2'b10: mem_rdata_word = {24'b0, rd_lane2};\n"
                   "\t\t\t\t\t2'b11: mem_rdata_word = {24'b0, rd_lane3};\n"),
                  (R, "\talways @* begin\n\t\t(* full_case *)\n\t\tcase (mem_wordsize)\n",
                   "\twire [7:0] rd_lane0 = mem_rdata[ 7: 0];\n\twire [7:0] rd_lane1 = mem_rdata[15: 8];\n"
                   "\twire [7:0] rd_lane2 = mem_rdata[23:16];\n\twire [7:0] rd_lane3 = mem_rdata[23:16];\n\n"
                   "\talways @* begin\n\t\t(* full_case *)\n\t\tcase (mem_wordsize)\n")],
         post=[dict(subject="mem: build the halfword read from the byte lanes", author="dev-c", patches=[
             (R, "\t\t\t\t\t1'b0: mem_rdata_word = {16'b0, mem_rdata[15: 0]};\n"
                 "\t\t\t\t\t1'b1: mem_rdata_word = {16'b0, mem_rdata[31:16]};\n",
              "\t\t\t\t\t1'b0: mem_rdata_word = {16'b0, rd_lane1, rd_lane0};\n"
              "\t\t\t\t\t1'b1: mem_rdata_word = {16'b0, mem_rdata[31:24], rd_lane2};\n")])],
         fix=[(R, "\twire [7:0] rd_lane3 = mem_rdata[23:16];\n", "\twire [7:0] rd_lane3 = mem_rdata[31:24];\n")]),
    # ---- tb: the testbench is wrong, the design is right
    dict(id="pico_tb_wstrb", kind="tb", author="dv-a",
         subject="tb: tidy the memory write",
         patches=[(TB, "      if (latched_wstrb[2]) memory[latched_waddr >> 2][23:16] <= latched_wdata[23:16];\n",
                   "      if (latched_wstrb[2]) memory[latched_waddr >> 2][23:16] <= latched_wdata[31:24];\n")]),
    dict(id="pico_tb_budget", kind="tb", author="dv-b",
         subject="tb: tighten the cycle budgets so hangs are caught sooner",
         patches=[(TB, '    if (test == "c_multest") max_cycles = 1200000;\n', '    if (test == "c_multest") max_cycles = 405000;\n'),
                  (TB, '    if (test == "c_sieve")   max_cycles = 500000;\n', '    if (test == "c_sieve")   max_cycles = 300000;\n')]),
    dict(id="pico_tb_axi_mon", kind="tb", author="dv-a",
         subject="tb: simplify the read-address hold check",
         patches=[(TB, "    p_ar <= resetn && mem_axi_arvalid && !mem_axi_arready;\n", "    p_ar <= resetn && mem_axi_arvalid;\n")]),
    dict(id="pico_tb_mem_size", kind="tb", author="dv-b",
         subject="tb: flag reads above the image area",
         patches=[(TB, "    if (latched_raddr < MEM_BYTES) begin\n", "    if (latched_raddr < 96*1024) begin\n")]),
]
