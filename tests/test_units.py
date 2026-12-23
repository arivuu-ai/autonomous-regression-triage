"""Unit tests of the pieces that decide things: signatures, bisection, the gate's rules,
the edit guard and the waveform comparison. No simulator or model needed."""
import pytest
from pathlib import Path
import fix, sim, triage, vcd

PASS, FAIL = "x\nTEST PASSED\n", "ERROR @ 120 [CSR] read mismatch: addr=6 exp=0009 got=000a\n[EOT]\n"


def test_signature_normalises_numbers():
    a = triage.signature("ERROR @ 2350000 [CSR] read mismatch: addr=6 exp=9 got=10\n")
    b = triage.signature("ERROR @ 540000 [CSR] read mismatch: addr=3 exp=0 got=2\n")
    assert a == b and "<n>" in a
    assert triage.signature("nothing here") == "no error line"


def test_infra_only_when_no_verdict():
    assert triage.infra_kind("FATAL: simulator licence checkout failed\n") == "licence"
    assert triage.infra_kind("TERM_RUNLIMIT: killed\n") == "run limit"
    assert triage.infra_kind("ERROR x\n[EOT]\nTERM_RUNLIMIT\n") is None      # the sim reached its own verdict
    assert triage.infra_kind("ERROR @ 5 mismatch\n") is None


@pytest.mark.parametrize("first_bad", range(7))
def test_bisect_finds_first_bad(monkeypatch, first_bad):
    commits = [f"c{i}" for i in range(7)]
    monkeypatch.setattr(triage, "fails_at", lambda sha, t, s: sha != "good" and commits.index(sha) >= first_bad)
    culprit, steps = triage.bisect(commits, "good", "t", 1)
    assert culprit == commits[first_bad]
    assert len(steps) <= 4                                   # last good + log2(7) probes


def test_bisect_reports_preexisting(monkeypatch):
    monkeypatch.setattr(triage, "fails_at", lambda *a: True)
    assert triage.bisect(["c0", "c1"], "good", "t", 1)[0] is None


JOBS = [("a", 1), ("a", 2), ("b", 1), ("flaky", 1)]


@pytest.fixture
def gate_env(monkeypatch):
    monkeypatch.setattr(fix, "JOBS", JOBS)
    monkeypatch.setattr(fix, "FLAKY", {"flaky"})
    base = {("a", 1): False, ("a", 2): False, ("b", 1): True, ("flaky", 1): True}
    return [("a", 1), ("a", 2)], base


def logs(**over):
    d = {j: PASS for j in JOBS}
    d.update({(k.rsplit("_", 1)[0], int(k.rsplit("_", 1)[1])): v for k, v in over.items()})
    return d


def test_judge_accepts_only_a_clean_fix(gate_env):
    cluster, base = gate_env
    assert fix.judge(cluster, base, logs()) is None
    assert "still fail" in fix.judge(cluster, base, logs(a_2=FAIL))
    assert "outside this cluster changed" in fix.judge(cluster, base, logs(b_1=FAIL))


def test_judge_rejects_fixing_an_unrelated_failure(gate_env):
    cluster, base = gate_env
    base[("b", 1)] = False                                   # another bug's failure must keep failing
    assert "outside this cluster changed" in fix.judge(cluster, base, logs())


def test_flaky_test_noise_is_not_held_against_a_fix(gate_env):
    cluster, base = gate_env
    base[("flaky", 1)] = False                               # failed on the base by chance
    assert fix.judge(cluster, base, logs()) is None


def test_fix_that_breaks_a_flaky_test_is_rejected(gate_env, monkeypatch):
    cluster, base = gate_env
    monkeypatch.setattr(sim, "run_vvp", lambda *a, **k: FAIL)          # fails on every rerun
    l = logs(flaky_1=FAIL)
    fix.confirm_broken(cluster, base, l, "cand.vvp")
    assert "outside this cluster changed" in fix.judge(cluster, base, l)


def test_flaky_failure_on_candidate_is_cleared_by_a_passing_rerun(gate_env, monkeypatch):
    cluster, base = gate_env
    runs = iter([FAIL, FAIL, PASS])
    monkeypatch.setattr(sim, "run_vvp", lambda *a, **k: next(runs))
    l = logs(flaky_1=FAIL)
    fix.confirm_broken(cluster, base, l, "cand.vvp")
    assert fix.judge(cluster, base, l) is None


def tree(tmp_path):
    for d, f, text in [("rtl", "a.v", "module a; wire x = 1; endmodule\n"), ("tb", "tb.v", "module tb; a u(); endmodule\n")]:
        (tmp_path / "head" / d).mkdir(parents=True, exist_ok=True)
        (tmp_path / "head" / d / f).write_text(text)
    return tmp_path / "head"


def prop(file, old, new):
    return fix.Proposal(root_cause="", why_these_tests_fail="", confidence="low", review_notes="",
                        edits=[fix.Edit(file=file, old_text=old, new_text=new)])


@pytest.mark.parametrize("file", ["tb/tb.v", "rtl/../tb/tb.v", "../outside.v", "rtl/missing.v"])
def test_rtl_fix_cannot_touch_the_testbench(tmp_path, monkeypatch, file):
    monkeypatch.setattr(fix, "FIXDIR", tmp_path / "fix")
    status, why, _ = fix.apply_and_run(1, 1, prop(file, "module tb;", "module tb; // weakened"), ("rtl",), tree(tmp_path))
    assert status is None and "not an existing file under rtl/" in why


def test_edit_must_match_exactly_once(tmp_path, monkeypatch):
    monkeypatch.setattr(fix, "FIXDIR", tmp_path / "fix")
    status, why, _ = fix.apply_and_run(1, 1, prop("rtl/a.v", "nope", "x"), ("rtl",), tree(tmp_path))
    assert status is None and "occurs 0 times" in why


def test_compile_error_goes_back_to_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(fix, "FIXDIR", tmp_path / "fix")
    status, why, diff = fix.apply_and_run(1, 1, prop("rtl/a.v", "wire x = 1;", "wire x = ;"), ("rtl",), tree(tmp_path))
    assert status is None and "does not compile" in why and "+module a; wire x = ;" in diff


def test_mixed_commit_may_be_fixed_on_either_side():
    assert fix.allowed_dirs(dict(category="RTL")) == ("rtl",)
    assert fix.allowed_dirs(dict(category="testbench")) == ("tb",)
    assert fix.allowed_dirs(dict(category="mixed")) == ("rtl", "tb")


def test_accepted_edits_follow_round_order():
    r = lambda n, rnd, name: dict(n=n, accepted=True, round=rnd, attempts=[dict(proposal=dict(edits=[name]))])
    out = fix.accepted_edits([r(1, 2, "late"), r(2, 1, "early"), dict(n=3, accepted=False, round=None, attempts=[])])
    assert out == ["early", "late"]


def test_hung_simulation_is_a_failed_job_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(sim, "SIM_TIMEOUT", 1)
    monkeypatch.setattr(sim, "tool", lambda name: "sleep")       # "sleep -n x +TEST.." fails fast; use a real hang:
    import subprocess
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: real(["sleep", "5"], **k))
    (tmp_path / "x.vvp").write_text("a compiled simulation would be here")
    log = sim.run_vvp(tmp_path / "x.vvp", "t", 1)
    assert "did not finish" in log and not sim.passed(log)


VCD = """$scope module tb $end
$scope module dut $end
$var reg 1 ! a $end
$var wire 4 " b [3:0] $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
0!
b0000 "
#10
1!
#20
b{b20} "
#30
{a30}!
#40
"""


def test_waveform_divergence(tmp_path):
    g, b = tmp_path / "g.vcd", tmp_path / "b.vcd"
    g.write_text(VCD.replace("{b20}", "0011").replace("{a30}", "0"))
    b.write_text(VCD.replace("{b20}", "0111").replace("{a30}", "1"))
    div, n, horizon = vcd.diverge(g, b)
    assert n == 2 and horizon == 40
    assert div == {"tb.dut.b": (20, "wire"), "tb.dut.a": (30, "reg")}
    assert vcd.diverge(g, b, until=25)[0] == {"tb.dut.b": (20, "wire")}       # nothing after the failure counts
    assert vcd.diverge(g, g)[0] == {}


def test_comparison_is_not_mistaken_for_an_assignment():
    lhs, every = triage.idents(["if (val <= 16'd1) begin", "  expire <= 1'b1;", "assign full = (count == DEPTH);"])
    assert lhs == {"expire", "full"} and {"val", "count", "DEPTH"} <= every


def test_bisect_with_no_commits_in_range(monkeypatch):
    monkeypatch.setattr(triage, "fails_at", lambda *a: False)
    assert triage.bisect([], "good", "t", 1)[0] is None


def test_finish_turn_answers_from_saved_reasoning(monkeypatch):
    """A reply cut off while reasoning gets one more turn, with reasoning off and the reasoning handed back."""
    import io, json, urllib.request
    answer = dict(root_cause="r", why_these_tests_fail="w", confidence="low", edits=[], review_notes="")
    replies = [dict(message=dict(content="", thinking="it is the timer model"), done=True, done_reason="length",
                    prompt_eval_count=100, eval_count=50),
               dict(message=dict(content=json.dumps(answer)), done=True, done_reason="stop", prompt_eval_count=160, eval_count=20)]
    sent = []

    def urlopen(req, timeout):
        sent.append(json.loads(req.data))
        return io.BytesIO(json.dumps(replies[len(sent) - 1]).encode() + b"\n")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fix, "LOCAL_FINISH", 0)
    with pytest.raises(fix.ModelError) as e:
        fix.ask_ollama("m", [{"role": "user", "content": "p"}])
    assert "length limit" in str(e.value) and "timer model" in e.value.partial and e.value.tout == 50
    sent.clear()
    monkeypatch.setattr(fix, "LOCAL_FINISH", 4096)
    prop, _, tin, tout = fix.ask("m", [{"role": "user", "content": "p"}])
    assert prop.root_cause == "r" and (tin, tout) == (260, 70) and fix.LAST.finished
    assert sent[1]["think"] is False and "it is the timer model" in sent[1]["messages"][-1]["content"]
    assert sent[1]["options"]["num_predict"] == 4096 and "think" not in sent[0]


# ---- checks added behind the gate

def test_flaky_rate_test_needs_a_clear_rise():
    assert fix.p_fails_more(20, 60, 22, 60) > 0.3            # about the same
    assert fix.p_fails_more(20, 60, 45, 60) < 0.001          # a third to three quarters
    assert fix.p_fails_more(0, 60, 0, 60) == 1


def test_fix_that_makes_a_flaky_test_fail_more_often_is_rejected(gate_env, monkeypatch):
    cluster, base = gate_env
    rates = {"base": (20, 60), "cand": (45, 60)}
    monkeypatch.setattr(fix, "fail_count", lambda vvp, t, cache=False: rates[str(vvp)])
    assert "fails more often" in fix.flaky_worse(cluster, "base", "cand")
    rates["cand"] = (23, 60)
    assert fix.flaky_worse(cluster, "base", "cand") is None
    assert fix.flaky_worse([("flaky", 1)], "base", "cand") is None      # the cluster's own flaky test is not compared


def rec(n, rnd=1, accepted=True, why=None):
    return dict(n=n, accepted=accepted, tier="t" if accepted else None, round=rnd if accepted else None, errors=[],
                attempts=[dict(tier="t", round=rnd, diff="", rejected_because=why,
                               proposal=dict(root_cause="", why_these_tests_fail="", confidence="low", review_notes="",
                                             edits=[dict(file=f"rtl/{n}.v", old_text="a", new_text="b")]))])


def test_fixes_accepted_in_one_round_are_gated_together(monkeypatch):
    """1 and 2 pass together, 3 breaks the set: only 3 loses its acceptance."""
    results = {n: rec(n) for n in (1, 2, 3)}
    monkeypatch.setattr(fix, "nightly_on", lambda base, edits, name: (Path("x"), sorted(e["file"] for e in edits)))
    monkeypatch.setattr(fix, "gate", lambda n, k, jobs, base_pass, files, base_dir, free=(), cand=None:
                        "2 jobs outside this cluster changed result" if "rtl/3.v" in files else None)
    fix.settle_round(1, results, {1: [], 2: [], 3: []}, None, {})
    assert [results[n]["accepted"] for n in (1, 2, 3)] == [True, True, False]
    assert "not together with the fix accepted in the same round for cluster 1, 2" in results[3]["attempts"][-1]["rejected_because"]


def test_partial_fix_is_the_best_rejection_that_touched_nothing_else():
    r = rec(1, accepted=False, why="12 of 29 jobs in this cluster still fail, for example:")
    r["attempts"].insert(0, dict(r["attempts"][0], rejected_because="3 of 29 jobs in this cluster still fail\n"
                                                                    "2 jobs outside this cluster changed result"))
    assert fix.partial_fix(r)[:2] == (12, 29)
    assert fix.partial_fix(rec(1, accepted=False, why="The edited source does not compile:")) is None


def test_blocked_fixes_are_accepted_as_a_set(monkeypatch):
    """Both clusters have a fix that cannot pass alone; together they pass: accept both."""
    results = {n: rec(n, accepted=False, why="5 of 9 jobs in this cluster still fail") for n in (1, 2)}
    monkeypatch.setattr(fix, "nightly_on", lambda base, edits, name: (Path("x"), {}))
    monkeypatch.setattr(fix, "gate", lambda *a, **k: None)
    assert fix.joint_round(1, ["t"], [(1, {}), (2, {})], results, {1: [], 2: []}, None, {})
    assert all(r["accepted"] and r["round"] == 1 and r["attempts"][-1]["joint"] for r in results.values())
    results = {n: rec(n, accepted=False, why="5 of 9 jobs in this cluster still fail") for n in (1,)}
    assert not fix.joint_round(1, ["t"], [(1, {})], results, {1: []}, None, {})      # one cluster cannot be blocked by another


def test_router_skips_only_with_a_reason():
    import router
    c = dict(category="testbench", files=["tb/tb.v"])
    past = [dict(id=str(i), keys=router.keys(c), sound=False, seconds=1) for i in range(router.MIN_N)]
    policy = dict(results={"small": past, "big": [dict(r, sound=True) for r in past]})
    order, notes = router.route(c, ["small", "big", "claude"], policy)
    assert order == ["big", "claude"] and notes[0][1] == "skip" and "track record" in notes[0][2]
    assert router.route(c, ["small", "big", "claude"], None)[0] == ["small", "big", "claude"]       # no policy, no skipping
    assert router.route(c, ["small", "claude"], policy, frontier_off=True)[0] == ["small"]           # last resort stays
    assert router.route(c, ["big@h:1", "claude"], policy, prompt_chars=300000, local_ctx=16384)[0] == ["claude"]
    assert router.route(dict(category="RTL", files=["rtl/a.v"]), ["small"], dict(results={"small": past[:2]}))[0] == ["small"]


def test_trace_page_escapes_model_text():
    import trace
    d = trace.diff_html("--- a/rtl/x.v\n+++ b/rtl/x.v\n-assign y = a<b;\n+assign y = a<=b && c>d;\n context <script>")
    assert "<script>" not in d and "a&lt;b" in d and d.count('class="a"') == 1 and d.count('class="d"') == 1
    s = trace.step("llm", "model", "cause: <b>bold</b>", "<p>ok</p>")
    assert "&lt;b&gt;bold" in s and "<p>ok</p>" in s
    t = trace.checks_table([(True, "compiles", "iverilog"), (False, "x<y", "1 & 2")])
    assert t.count('class="ok"') == 1 and t.count('class="no"') == 1 and "x&lt;y" in t and "1 &amp; 2" in t


def test_each_module_in_a_file_gets_its_own_instance_names(tmp_path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "soc.v").write_text(
        "module core (input clk);\nendmodule\n"                                   # lines 1-2
        "module mul #(parameter W = 8) (input clk);\nendmodule\n"                 # lines 3-4
        "module top (input clk);\n  core core0 (.clk(clk));\n"                    # lines 5-
        "  mul #(.W(16)) mul_a (.clk(clk));\n  mul mul_b (.clk(clk));\nendmodule\n")
    (tmp_path / "rtl" / "defs.v").write_text("`define W 8\n")
    insts = triage.instance_map(tmp_path)
    assert list(insts) == ["rtl/soc.v"]                                             # a file with no module has no entry
    assert triage.instances_at(insts, "rtl/soc.v", 1) == {"core0"}
    assert triage.instances_at(insts, "rtl/soc.v", 4) == {"mul_a", "mul_b"}
    assert triage.instances_at(insts, "rtl/soc.v", 7) == {"dut"}                    # nothing instantiates top: the testbench does
    assert triage.instances_at(insts, "rtl/defs.v", 1) == set()


def test_guard_can_be_limited_to_a_few_seeds_of_each_test():
    jobs = [(t, s) for s in (1, 2, 3) for t in ("a", "b")]
    assert fix.first_seeds(jobs, 0) == jobs
    assert fix.first_seeds(jobs, 2) == [("a", 1), ("b", 1), ("a", 2), ("b", 2)]


def test_console_bytes_that_are_not_text_do_not_crash_a_run(tmp_path, monkeypatch):
    monkeypatch.setattr(sim, "tool", lambda name: "printf")                         # "printf -n ..." prints its next argument
    import subprocess
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: real(["printf", r"ok \377\376 TEST PASSED\n"], **k))
    (tmp_path / "x.vvp").write_text("a compiled simulation would be here")
    assert sim.passed(sim.run_vvp(tmp_path / "x.vvp", "t", 1))
