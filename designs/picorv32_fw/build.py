"""Build one firmware image per test for the PicoRV32 testbench (designs/picorv32/tb/fw/*.hex)
and its test list. Needs a RISC-V GCC: .tools/dist/riscv/bin/riscv-none-elf-gcc (xPack), or set
RISCV_PREFIX. The images are checked in, so this only has to be run when the sources change.

    python3 designs/picorv32_fw/build.py
"""
import os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "designs" / "picorv32" / "tb" / "fw"
PREFIX = os.environ.get("RISCV_PREFIX", str(ROOT / ".tools" / "dist" / "riscv" / "bin" / "riscv-none-elf-"))
# the order the upstream image runs them in
ISA = """lui auipc j jal jalr beq bne blt bge bltu bgeu lb lh lw lbu lhu sb sh sw addi slti xori ori andi slli srli srai
add sub sll slt xor srl sra or and mulh mulhsu mulhu mul div divu rem remu simple""".split()
C_SRC = ["irq", "print", "hello", "sieve", "multest", "stats"]
WARN = "-Werror -Wall -Wextra -Wshadow -Wundef -Wpointer-arith -Wcast-qual -Wcast-align -Wwrite-strings".split()


def gcc(*args):
    subprocess.run([PREFIX + "gcc", "-mabi=ilp32", *map(str, args)], check=True)


def image(name, tmp, objs, *defines):
    start = tmp / f"start.{name}.o"
    gcc("-c", "-march=rv32imc_zicsr", *defines, "-o", start, HERE / "firmware" / "start.S")
    elf = tmp / f"{name}.elf"
    gcc("-Os", "-march=rv32imc_zicsr", "-ffreestanding", "-nostdlib", "-o", elf,
        f"-Wl,--build-id=none,-Bstatic,-T,{HERE / 'firmware' / 'sections.lds'},--strip-debug,--no-warn-rwx-segments", start, *objs, "-lgcc")
    subprocess.run([PREFIX + "objcopy", "-O", "binary", elf, tmp / f"{name}.bin"], check=True)
    data = (tmp / f"{name}.bin").read_bytes()
    data += b"\0" * (-len(data) % 4)
    assert len(data) < 96 * 1024, f"{name}: image too large"
    words = [int.from_bytes(data[i:i + 4], "little") for i in range(0, len(data), 4)]
    (OUT / f"{name}.hex").write_text("".join(f"{w:08x}\n" for w in words))
    return len(words)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.hex"):
        old.unlink()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        c = []
        for n in C_SRC:
            c.append(tmp / f"{n}.o")
            gcc("-c", "-march=rv32ic_zicsr", "-Os", "--std=c99", *WARN, "-ffreestanding", "-nostdlib", "-o", c[-1],
                HERE / "firmware" / f"{n}.c")
        t = {}
        for n in ISA:
            t[n] = tmp / f"t.{n}.o"
            gcc("-c", "-march=rv32im", f"-DTEST_FUNC_NAME={n}", f'-DTEST_FUNC_TXT="{n}"', f"-DTEST_FUNC_RET={n}_ret",
                "-o", t[n], HERE / "tests" / f"{n}.S")
        sizes = {n: image(n, tmp, c + [t[n]], f"-DONLY_TEST={n}") for n in ISA}
        sizes["c_sieve"] = image("c_sieve", tmp, c, "-DONLY_SIEVE")
        sizes["c_multest"] = image("c_multest", tmp, c, "-DONLY_MULTST")
        sizes["firmware"] = image("firmware", tmp, c + list(t.values()))
    (ROOT / "designs" / "picorv32" / "tests.list").write_text("\n".join(sizes) + "\n")
    print(f"{len(sizes)} images, {sum(sizes.values()) * 4 // 1024} KB of code in total -> {OUT}")


if __name__ == "__main__":
    sys.exit(main())
