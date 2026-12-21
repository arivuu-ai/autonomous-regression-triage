"""Unit tests of the pieces that decide things: signatures, bisection, the gate's rules,
the edit guard and the waveform comparison. No simulator or model needed."""
import pytest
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
