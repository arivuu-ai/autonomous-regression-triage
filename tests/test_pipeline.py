"""End-to-end tests on the real simulator, with a scripted stand-in for the model.
About a minute in total. Each test builds into its own temporary directory."""
import json, os, subprocess, sys
import pytest
from conftest import ROOT, stage

import history


def reference_script(build):
    """{culprit sha: [proposal]} that undoes each seeded bug of the demo, in the replay format."""
    truth = json.loads((build / "ground_truth.json").read_text())
    by_bug = {c["bug"]: c for c in history.COMMITS if c.get("bug")}
    return {sha: [dict(root_cause="ref", why_these_tests_fail="ref", confidence="high", review_notes="",
                       edits=[dict(file=f, old_text=new, new_text=old) for f, old, new in reversed(by_bug[t["bug"]]["patches"])])]
            for sha, t in truth.items() if t["bug"]}


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    build = tmp_path_factory.mktemp("demo")
    stage(build, "history.py")
    stage(build, "regress.py")
    stage(build, "triage.py")
    return build


def test_demo_triage_finds_the_four_seeded_bugs(demo):
    tri = json.loads((demo / "report" / "triage.json").read_text())
    truth = json.loads((demo / "ground_truth.json").read_text())
    seeded = {sha for sha, t in truth.items() if t["bug"]}
    assert {c["culprit"] for c in tri["clusters"]} == seeded
    assert tri["flaky"] == [] and tri["flaky_tests"] == []
    transient = sum(i["retry"] == "pass" for i in tri["infra"])     # the rest hid a real failure
    assert 0 < transient < len(tri["infra"])
    assert tri["failed"] == transient + sum(len(c["jobs"]) for c in tri["clusters"])
    score = stage(demo, "score.py").stdout
    assert "WRONG" not in score and "0 false alarms" in score
    for line in score.splitlines():
        if "is in hunk ranked" in line:
            assert "ranked 1 of" in line, line


def test_demo_reference_fixes_pass_the_gate_and_clear_the_night(demo):
    script = demo / "ref.json"
    script.write_text(json.dumps(reference_script(demo)))
    r = stage(demo, "fix.py", "--tiers", f"replay:{script}", "--tag", "ref", check=False)
    fx = json.loads((demo / "report" / "fixes.ref.json").read_text())
    assert r.returncode == 0 and all(x["accepted"] and x["round"] == 1 for x in fx["results"])
    assert "0 of 260 jobs fail" in (demo / "report" / "fixes.ref.md").read_text()


def test_rejected_fix_is_retried_with_feedback(demo):
    """First answer edits nothing useful, second is right: the loop must reject, then accept."""
    tri = json.loads((demo / "report" / "triage.json").read_text())
    good = reference_script(demo)
    bad = dict(root_cause="x", why_these_tests_fail="x", confidence="low", review_notes="",
               edits=[dict(file="rtl/top.v", old_text="module top", new_text="module  top")])
    script = demo / "retry.json"
    script.write_text(json.dumps({sha: [bad] + props for sha, props in good.items()}))
    stage(demo, "fix.py", "--tiers", f"replay:{script}", "--tag", "retry", check=False)
    fx = json.loads((demo / "report" / "fixes.retry.json").read_text())["results"]
    rtl = [x for x in fx if x["category"] == "RTL"]
    assert rtl and all(x["accepted"] and len(x["attempts"]) == 2 for x in rtl)
    assert all("still fail" in x["attempts"][0]["rejected_because"] for x in rtl)
    tb = [x for x in fx if x["category"] == "testbench"]       # an RTL edit is not allowed for a testbench cluster
    assert all("not an existing file under tb/" in x["attempts"][0]["rejected_because"] for x in tb)
    assert len(tri["clusters"]) == len(fx)


def test_blind_prompt_withholds_the_culprit(demo, monkeypatch):
    monkeypatch.setenv("TRIAGE_BUILD", str(demo))
    code = ("import json, fix, sim; fix.BLIND = True; "
            "tri = json.loads((sim.BUILD / 'report' / 'triage.json').read_text()); c = tri['clusters'][0]; "
            "a, p = fix.evidence(1, c, sim.snapshot(tri['head'])); "
            "assert c['culprit'][:8] not in p and c['subject'] not in p and 'culprit_diff' not in p and 'differ' not in p; "
            "fix.BLIND = False; a, p = fix.evidence(1, c, sim.snapshot(tri['head'])); assert c['culprit'][:8] in p")
    stage(demo, "-c", code)


@pytest.mark.parametrize("sid,accepted_rounds", [("two_bugs_overlap", [1, 2]), ("flaky_alone", [])])
def test_harder_cases_resolve_with_a_perfect_model(tmp_path, sid, accepted_rounds):
    """Overlapping bugs need a second round; a flaky test with no bug must blame nothing."""
    env = dict(os.environ, BENCH_OUT=str(tmp_path))
    r = subprocess.run([sys.executable, str(ROOT / "bench" / "bench.py"), "build", "--hard", "--only", sid],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    v = json.loads((tmp_path / "validation.json").read_text())[0]
    assert v["problems"] == [] and v["triage_right"] and v["perfect_resolves"], v
    fx = json.loads((tmp_path / sid / "report" / "fixes.perfect.json").read_text())["results"]
    assert sorted(x["round"] for x in fx) == accepted_rounds
