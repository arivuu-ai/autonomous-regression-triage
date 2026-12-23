# PicoRV32 as a triage target

A real open-source design for the regression triage pipeline to run on, in place of the small
synthetic one in `design/` and `bench/design/`.

| Path | What it is | Origin |
|---|---|---|
| `rtl/picorv32.v` | The CPU: 3,049 lines, eight modules in one file | PicoRV32 at commit `ef203c2`, unchanged. ISC licence (`LICENSE`). |
| `tb/tb.v` | Testbench | Adapted from upstream's `testbench.v` (public domain); see the header of the file for what was added. |
| `tb/fw/*.hex` | One firmware image per test | Built from `../picorv32_fw/` by `build.py` there. |
| `tests.list` | The 48 tests | 45 instruction tests from riscv-tests (as shipped with PicoRV32), two C programs, and `firmware`, which is upstream's whole image. |

Upstream: https://github.com/YosysHQ/picorv32

The core is configured as upstream's own testbench does: compressed instructions, multiply,
divide, interrupts and trace all on, behind the AXI4-Lite adapter.

## Running a test

    cd designs/picorv32
    iverilog -g2012 -s tb -o sim.vvp rtl/picorv32.v tb/tb.v
    vvp -n sim.vvp +TEST=mulh +SEED=3

A run passes when the firmware writes its pass marker and the testbench saw no error. The seed
sets the bus handshake timing and the phase of the two external interrupts, so the same test
exercises different interleavings on different seeds. A test takes about a second; `c_multest`
and `firmware` take 10 to 15 seconds.

## What the pipeline needed in order to run here

See "Porting to a real design" in the top-level README.
