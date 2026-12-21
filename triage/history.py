"""Build a synthetic commit history on top of design/: benign commits, three RTL
bugs and one testbench bug. Writes build/repo (git), build/manifest.json and
build/ground_truth.json. The triage code never reads ground_truth.json."""
import json, os, shutil, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = Path(os.environ.get("TRIAGE_BUILD", ROOT / "build")).resolve()

# Each patch is (file, old_text, new_text); old_text must occur exactly once.
COMMITS = [
    dict(subject="top: add block overview comment", author="dev-c", kind="benign", patches=[
        ("rtl/top.v", "  wire        full, empty;\n",
         "  // u_fifo decouples the input stream from u_mac; u_arb is independent.\n  wire        full, empty;\n")]),
    dict(subject="fifo: register full flag to ease in_ready timing", author="dev-a", kind="rtl_bug", bug="fifo_full_lag",
         truth=("rtl/fifo.v", "full_r <= rst"), patches=[
        ("rtl/fifo.v", "  assign full  = (count == DEPTH);\n",
         "  // full is registered so in_ready no longer sits on the count compare path\n"
         "  reg full_r;\n"
         "  always @(posedge clk) full_r <= rst ? 1'b0 : (count == DEPTH);\n"
         "  assign full  = full_r;\n"),
        ("rtl/fifo.v", "  assign dout = mem[rptr];\n",
         "  wire [AW-1:0] raddr = rptr;\n  assign dout = mem[raddr];\n")]),
    dict(subject="tb: grow scoreboard queue to 16k entries", author="dv-a", kind="benign", patches=[
        ("tb/tb.v", "reg [15:0] q [0:8191];", "reg [15:0] q [0:16383];"),
        ("tb/tb.v", "{ra, rb} = q[qh % 8192];", "{ra, rb} = q[qh % 16384];"),
        ("tb/tb.v", "q[qt % 8192] = {in_a, in_b};", "q[qt % 16384] = {in_a, in_b};")]),
    dict(subject="mac: merge overflow detect into one xor, rename prod to mult", author="dev-b", kind="rtl_bug",
         bug="mac_neg_sat", truth=("rtl/mac.v", "acc   <= ovf ? MAXV"), patches=[
        ("rtl/mac.v", "  wire signed [15:0] prod = a * b;\n  wire signed [AW:0] sum  = acc + prod;\n",
         "  wire signed [15:0] mult = a * b;\n  wire signed [AW:0] sum  = acc + mult;\n"),
        ("rtl/mac.v", "  wire ovf_pos = !sum[AW] &&  sum[AW-1];\n  wire ovf_neg =  sum[AW] && !sum[AW-1];\n",
         "  wire ovf = sum[AW] ^ sum[AW-1];\n"),
        ("rtl/mac.v", "      acc   <= ovf_pos ? MAXV : ovf_neg ? MINV : sum[AW-1:0];\n      sat   <= ovf_pos || ovf_neg;\n",
         "      acc   <= ovf ? MAXV : sum[AW-1:0];\n      sat   <= ovf;\n")]),
    dict(subject="tb: model clear/enable priority per review comment", author="dv-b", kind="tb_bug", bug="tb_clear_priority",
         truth=("tb/tb.v", "if (clear && !dut.mac_en)"), patches=[
        ("tb/tb.v",
         "    if (clear) begin\n      exp_acc = 0; exp_sat = 0;\n"
         "      if (dut.mac_en) qh = qh + 1;        // item consumed and dropped: clear wins\n"
         "    end else if (dut.mac_en) begin\n",
         "    if (clear && !dut.mac_en) begin\n      exp_acc = 0; exp_sat = 0;\n"
         "    end else if (dut.mac_en) begin\n")]),
    dict(subject="fifo: explicit widths on pointer reset", author="dev-a", kind="benign", patches=[
        ("rtl/fifo.v", "      wptr  <= 0;\n      rptr  <= 0;\n",
         "      wptr  <= {AW{1'b0}};\n      rptr  <= {AW{1'b0}};\n")]),
    dict(subject="arb: hold pointer when top requester wins (saves a mux leg)", author="dev-c", kind="rtl_bug",
         bug="arb_pointer_stuck", truth=("rtl/arb.v", "if (idx != 2'd3) last <= idx;"), patches=[
        ("rtl/arb.v", "          last     <= idx;\n", "          if (idx != 2'd3) last <= idx;\n"),
        ("rtl/arb.v", "      gnt   <= 4'b0000;\n", "      gnt   <= {4{1'b0}};\n")]),
    dict(subject="top: tidy mac port connections", author="dev-b", kind="benign", patches=[
        ("rtl/top.v", "    .a(fifo_dout[15:8]), .b(fifo_dout[7:0]),\n",
         "    .a(fifo_dout[15:8]),\n    .b(fifo_dout[7:0]),\n")]),
]


def apply_patches(root, patches):
    """A patch is (file, old_text, new_text), or (file, function) to rewrite the whole file."""
    for rel, *change in patches:
        p = Path(root) / rel
        text = p.read_text()
        if len(change) == 1:
            new = change[0](text)
            assert new != text, f"rewrite of {rel} changed nothing"
        else:
            old, new_text = change
            assert text.count(old) == 1, f"patch anchor occurs {text.count(old)} times in {rel}: {old!r}"
            new = text.replace(old, new_text)
        p.write_text(new)


def git(repo, *args, env=None):
    cmd = ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout.strip()


def commit(repo, subject, author, n):
    stamp = f"2026-12-01T{9 + n // 4:02d}:{15 * (n % 4):02d}:00+00:00"
    env = dict(os.environ, GIT_AUTHOR_NAME=author, GIT_AUTHOR_EMAIL=f"{author}@example.invalid",
               GIT_COMMITTER_NAME=author, GIT_COMMITTER_EMAIL=f"{author}@example.invalid",
               GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", subject, env=env)
    return git(repo, "rev-parse", "HEAD")


def build(commits=COMMITS, design=ROOT / "design", build_dir=BUILD, quiet=False):
    """Commits flagged before_good=True land before the last good nightly."""
    repo = Path(build_dir) / "repo"
    shutil.rmtree(build_dir, ignore_errors=True)
    Path(build_dir).mkdir(parents=True)
    shutil.copytree(design, repo)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    sha = commit(repo, "baseline: pipeline with self-checking tb", "dev-a", 0)
    truth = {}
    early = [c for c in commits if c.get("before_good")]
    late = [c for c in commits if not c.get("before_good")]
    base = sha
    for n, c in enumerate(early + late, 1):
        apply_patches(repo, c["patches"])
        sha = commit(repo, c["subject"], c["author"], n)
        truth[sha] = {k: c.get(k) for k in ("subject", "kind", "bug", "truth")}
        if n == len(early):
            base = sha
    (Path(build_dir) / "manifest.json").write_text(json.dumps({"last_good": base, "head": sha}, indent=1))
    (Path(build_dir) / "ground_truth.json").write_text(json.dumps(truth, indent=1))
    if not quiet:
        print(f"built {repo}: {len(commits) + 1} commits, head {sha[:8]}")
    return truth


if __name__ == "__main__":
    build()
