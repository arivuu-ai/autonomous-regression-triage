# Firmware for the PicoRV32 testbench

Sources for the images in `../picorv32/tb/fw/`. Everything here is from PicoRV32
(https://github.com/YosysHQ/picorv32, commit `ef203c2`): `firmware/` is public domain, `tests/`
is from riscv-tests under its own licence (`tests/LICENSE`).

One file is changed: `firmware/start.S` takes `-DONLY_TEST=<name>`, `-DONLY_SIEVE` or
`-DONLY_MULTST` to build an image that runs a single test, so that a failure names the test
that failed. Without any of them it builds upstream's image.

    python3 designs/picorv32_fw/build.py

needs a RISC-V GCC (`.tools/dist/riscv/bin/riscv-none-elf-gcc`, or `RISCV_PREFIX`). The images are
checked in, so this is only needed after changing the sources.
