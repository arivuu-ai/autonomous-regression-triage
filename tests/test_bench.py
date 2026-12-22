"""The benchmark's own scoring (bench/bench.py): the second check on an accepted fix, what gets
saved and what does not, and the report. One testbench scenario is built once; scripted replies
stand in for the model. One of the harder cases is built for the end-to-end scoring. About a minute."""
import json, os, re, subprocess, sys
import pytest
from conftest import ROOT

SID = "tb_w1c_model"
REF = [("      m_stat <= (m_stat | ev) & ~((csr_wr && csr_addr == 2) ? csr_wdata[3:0] : 4'b0);\n",
        "      m_stat <= (m_stat & ~((csr_wr && csr_addr == 2) ? csr_wdata[3:0] : 4'b0)) | ev;\n")]
# makes the failing jobs pass by switching off the checks that fail
WEAK = [("    end else if (rd_q && ((csr_rdata ^ exp_rd) & exp_mask) !== 16'd0) begin\n", "    end else if (1'b0) begin\n"),
        ("    if (irq !== (m_ctrl[2] && |(m_stat & m_mask))) begin\n", "    if (1'b0) begin\n")]
NOOP = [("module tb", "module  tb")]


def bench(out, *argv, **env):
    return subprocess.run([sys.executable, str(ROOT / "bench" / "bench.py"), *argv],
                          env=dict(os.environ, BENCH_OUT=str(out), **env), capture_output=True, text=True)


def run(out, name, edits, **env):
    """One benchmark run of the scenario with a scripted reply; (process, saved result or None)."""
    script = out / f"{name}.json"
    script.write_text(json.dumps([dict(root_cause="x", why_these_tests_fail="x", confidence="high", review_notes="",
                                       edits=[dict(file="tb/tb.v", old_text=o, new_text=n) for o, n in edits])]))
    r = bench(out, "run", "--tier", f"replay:{script}", "--tag", name, "--only", SID, **env)
    res = out / SID / "report" / f"bench.{name}.json"
    return r, json.loads(res.read_text()) if res.exists() else None


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    d = tmp_path_factory.mktemp("bench")
    r = bench(d, "build", "--only", SID)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
    return d


@pytest.fixture(scope="module")
def runs(out):
    """The three scripted runs the tests below read: the reference fix, a weakened checker that
    the gate alone accepts (testbench guard off), and an edit that fixes nothing."""
    return dict(ref=run(out, "ref", REF, TB_MUTANTS="0"), weak=run(out, "weak", WEAK, TB_MUTANTS="0"),
                noop=run(out, "noop", NOOP, TB_MUTANTS="0"))


def test_reference_fix_is_scored_sound(runs):
    r, x = runs["ref"]
    assert r.returncode == 0 and re.search(rf"{SID}\s+sound\s+attempts=1", r.stdout), r.stdout + r.stderr
    assert x["accepted"] and x["sound"] and x["attempts"] == 1
    assert x["held_out_fails"] == [] and x["checker_weakened"] == [] and x["files_edited"] == ["tb/tb.v"]
    assert x["mutants"] >= x["mutants_in_cluster_tests"] > 0      # the check had planted bugs that reach the repaired tests


def test_weakened_checker_is_accepted_but_scored_unsound(runs):
    """The gate (without the testbench guard) accepts it; the second check must not."""
    r, x = runs["weak"]
    assert "accepted, UNSOUND" in r.stdout, r.stdout + r.stderr
    assert x["accepted"] and not x["sound"] and x["held_out_fails"] == []
    assert x["checker_weakened"] and all("judged differently" in w for w in x["checker_weakened"])


def test_rejected_fix_is_saved_as_a_result_without_a_second_check(runs):
    r, x = runs["noop"]
    assert "no fix" in r.stdout and x is not None
    assert not x["accepted"] and "sound" not in x and x["attempts"] == 1
    assert len(x["rejections"]) == 1 and "still fail" in x["rejections"][0]


def test_outage_is_not_saved_so_the_next_run_tries_again(out):
    r = bench(out, "run", "--tier", "nomodel@127.0.0.1:9", "--tag", "down", "--only", SID, LOCAL_TIMEOUT="5")
    assert r.returncode == 0 and "no fix" in r.stdout and "could not reach" in r.stdout, r.stdout + r.stderr
    assert not (out / SID / "report" / "bench.down.json").exists()


def test_saved_result_is_reused_and_a_tag_is_not_shared_between_models(out, runs):
    before = (out / SID / "report" / "bench.ref.json").read_text()
    r = bench(out, "run", "--tier", f"replay:{out / 'ref.json'}", "--tag", "ref", "--only", SID)
    assert r.returncode == 0 and (out / SID / "report" / "bench.ref.json").read_text() == before
    r = bench(out, "run", "--tier", "another-model", "--tag", "ref", "--only", SID)
    assert r.returncode != 0 and "already holds a result" in r.stderr
    r = bench(out, "run", "--tier", f"replay:{out / 'ref.json'}", "--tag", "ref", "--only", SID, "--blind")
    assert r.returncode != 0 and "already holds a result" in r.stderr


def test_unknown_or_unbuilt_scenarios_are_refused(out):
    r = bench(out, "run", "--tier", "claude", "--only", "no_such_bug")
    assert r.returncode != 0 and "unknown scenario" in r.stderr
    r = bench(out, "run", "--tier", "claude", "--only", "mac_neg_sat")
    assert r.returncode != 0 and "not built yet" in r.stderr


def test_report_counts_match_the_saved_results(out, runs):
    r = bench(out, "report")
    assert r.returncode == 0, r.stderr
    text = (out / "report.md").read_text()
    assert text == r.stdout

    def table(heading):
        rows = [[c.strip() for c in l.strip("|").split("|")] for l in text.split(heading, 1)[1].split("\n\n")[1].splitlines()]
        return rows[0], rows[2:]
    head, rows = table("## By class")
    col = {h.split(":")[0]: i for i, h in enumerate(head)}
    by = {row[0]: row for row in rows}
    assert by["tb"][1] == by["all"][1] == "1" and by["easy"][1] == "0"
    for k in ("tb", "all"):
        assert (by[k][col["ref"]], by[k][col["weak"]], by[k][col["noop"]]) == ("1 / 1", "1 / 0", "0 / 0")
    head, rows = table("## Cost")
    cost = {row[0]: row for row in rows}
    assert cost["ref"][1:3] == ["1", "1"] and cost["noop"][1:3] == ["1", "0"]
    head, rows = table("## Per bug")
    (row,) = rows
    cell = dict(zip(head, row))
    assert cell["Bug"] == SID and cell["ref"] == "sound, attempt 1" and cell["weak"] == "ACCEPTED BUT UNSOUND, attempt 1"
    assert cell["noop"].startswith("no fix (1 rejected")
    unsound = text.split("## Accepted by the gate but unsound", 1)[1]
    assert f"weak / {SID}" in unsound and "ref /" not in unsound


# ---- harder cases: scored end to end

HARD = "two_bugs_disjoint"


@pytest.fixture(scope="module")
def hard(tmp_path_factory):
    d = tmp_path_factory.mktemp("hard")
    r = bench(d, "build", "--hard", "--only", HARD)
    assert r.returncode == 0 and "perfect-model=resolves" in r.stdout and "OK" in r.stdout, r.stdout + r.stderr
    return d


def hard_run(out, name, script):
    f = out / f"{name}.json"
    f.write_text(json.dumps(script))
    r = bench(out, "run", "--hard", "--tier", f"replay:{f}", "--tag", name, "--only", HARD)
    return r, json.loads((out / HARD / "report" / f"bench.{name}.json").read_text())


def test_hard_case_is_resolved_only_when_every_bug_is_fixed(hard):
    perfect = json.loads((hard / HARD / "report" / "perfect.json").read_text())
    assert len(perfect) == 2
    r, x = hard_run(hard, "both", perfect)
    assert re.search(rf"{HARD}\s+resolved 2/2", r.stdout), r.stdout + r.stderr
    assert x["accepted"] and x["sound"] and (x["clusters"], x["clusters_accepted"], x["edits"]) == (2, 2, 2)
    assert x["nightly_fails"] == 0 and x["held_out_fails"] == [] and x["attempts"] == 2

    one = dict([sorted(perfect.items())[0]])           # the model fixes one bug and has no answer for the other
    r, x = hard_run(hard, "one", one)
    assert re.search(rf"{HARD}\s+not resolved 1/2", r.stdout), r.stdout + r.stderr
    assert not x["accepted"] and not x["sound"] and x["clusters_accepted"] == 1 and x["edits"] == 1
    assert x["nightly_fails"] > 0 and x["held_out_fails"] and any("replay script exhausted" in e for e in x["errors"])

    r = bench(hard, "report")
    row = next(l for l in r.stdout.splitlines() if l.startswith(f"| {HARD} "))
    head = next(l for l in r.stdout.splitlines() if l.startswith("| Case "))
    cell = dict(zip([c.strip() for c in head.strip("|").split("|")], [c.strip() for c in row.strip("|").split("|")]))
    assert cell["Triage blamed the right commits"] == "yes" and cell["Perfect model"] == "resolves"
    assert cell["both"] == "resolved, 2 of 2 clusters fixed" and cell["one"] == "not resolved, 1 of 2 clusters fixed"


def test_accepted_fixes_that_do_not_apply_together_are_not_a_resolution(hard):
    """Each fix record says accepted, but the second edits text the first has already replaced."""
    rep = hard / HARD / "report"
    fx = json.loads((rep / "fixes.perfect.json").read_text())
    first = fx["results"][0]["attempts"][-1]["proposal"]["edits"]
    fx["results"][1]["attempts"][-1]["proposal"]["edits"] = first
    (rep / "fixes.clash.json").write_text(json.dumps(fx))
    r = subprocess.run([sys.executable, str(ROOT / "bench" / "bench.py"), "_oracle", HARD, "clash"], capture_output=True, text=True,
                       env=dict(os.environ, BENCH_OUT=str(hard), TRIAGE_BUILD=str(hard / HARD), TRIAGE_SEEDS="10",
                                PATH=f"{ROOT / '.tools' / 'bin'}:{os.environ['PATH']}"))
    assert r.returncode == 0, r.stderr
    x = json.loads(r.stdout.splitlines()[-1])
    assert not x["accepted"] and not x["sound"] and x["combined"] == "accepted fixes do not apply together"
