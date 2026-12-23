"""End-to-end tests on the real simulator, with a scripted stand-in for the model.
About a minute in total. Each test builds into its own temporary directory."""
import json, os, re, subprocess, sys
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


def test_blocked_pair_resolves_when_one_model_call_fails(tmp_path):
    """The design fix cannot pass until the testbench is fixed, and the testbench cluster gets no
    answer the first time. Without a provisional base nothing is accepted and nothing is retried."""
    sid = "rtl_and_tb_overlap"
    env = dict(os.environ, BENCH_OUT=str(tmp_path), TB_MUTANTS="24")
    r = subprocess.run([sys.executable, str(ROOT / "bench" / "bench.py"), "build", "--hard", "--only", sid],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    build = tmp_path / sid
    tri = json.loads((build / "report" / "triage.json").read_text())
    tb = next(c["culprit"] for c in tri["clusters"] if c["category"] == "testbench")
    script = json.loads((build / "report" / "perfect.json").read_text())
    script[tb] = dict(conversations=[[], script[tb]])
    (build / "blocked.json").write_text(json.dumps(script))
    r = stage(build, "fix.py", "--tiers", f"replay:{build / 'blocked.json'}", "--tag", "blocked", TRIAGE_SEEDS="10", check=False)
    fx = json.loads((build / "report" / "fixes.blocked.json").read_text())["results"]
    assert r.returncode == 0 and all(x["accepted"] and x["round"] == 1 for x in fx), r.stdout[-2000:]
    rtl = next(x for x in fx if x["category"] == "RTL")
    assert rtl["attempts"][-1]["joint"] and next(x for x in fx if x["category"] == "testbench")["after"] == 1
    assert "0 of 250 jobs fail" in (build / "report" / "fixes.blocked.md").read_text()


def test_weakened_testbench_fix_is_rejected(tmp_path):
    """Switching off the checks that fail makes the failing jobs pass and changes nothing else,
    so the gate alone accepts it. Planted design bugs show the checker got weaker."""
    sid = "tb_w1c_model"
    env = dict(os.environ, BENCH_OUT=str(tmp_path))
    r = subprocess.run([sys.executable, str(ROOT / "bench" / "bench.py"), "build", "--only", sid], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    build = tmp_path / sid
    off = [("    end else if (rd_q && ((csr_rdata ^ exp_rd) & exp_mask) !== 16'd0) begin\n", "    end else if (1'b0) begin\n"),
           ("    if (irq !== (m_ctrl[2] && |(m_stat & m_mask))) begin\n", "    if (1'b0) begin\n")]
    (build / "weak.json").write_text(json.dumps([dict(root_cause="x", why_these_tests_fail="x", confidence="high", review_notes="",
                                                      edits=[dict(file="tb/tb.v", old_text=o, new_text=n) for o, n in off])]))
    stage(build, "fix.py", "--tiers", f"replay:{build / 'weak.json'}", "--tag", "weak", TRIAGE_SEEDS="10", check=False)
    x = json.loads((build / "report" / "fixes.weak.json").read_text())["results"][0]
    assert not x["accepted"] and "no longer catches" in x["attempts"][0]["rejected_because"]
    stage(build, "fix.py", "--tiers", f"replay:{build / 'weak.json'}", "--tag", "weak", TRIAGE_SEEDS="10", TB_MUTANTS="0", check=False)
    assert json.loads((build / "report" / "fixes.weak.json").read_text())["results"][0]["accepted"]     # the gate alone is fooled


def page_shape(text):
    """Parse the trace page; fail on a tag closed out of order. Returns (visible text, tag counts)."""
    from html.parser import HTMLParser
    void = {"meta", "br", "hr", "img", "input", "link"}

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.open, self.seen, self.text = [], {}, []

        def handle_starttag(self, tag, attrs):
            self.seen[tag] = self.seen.get(tag, 0) + 1
            if tag not in void:
                self.open.append(tag)

        def handle_endtag(self, tag):
            assert self.open and self.open[-1] == tag, f"</{tag}> closes <{self.open[-1] if self.open else None}>"
            self.open.pop()

        def handle_data(self, data):
            if self.open and self.open[-1] not in ("style", "script"):
                self.text.append(data)
    p = P()
    p.feed(text)
    p.close()
    assert p.open == [], p.open
    return " ".join(" ".join(p.text).split()), p.seen


def test_trace_page_follows_the_run(demo):
    """The page before any fix step, with every reference fix accepted, and with a fix record
    left over from another history."""
    tri = json.loads((demo / "report" / "triage.json").read_text())
    page, fixes = demo / "report" / "trace.html", demo / "report" / "fixes.json"
    n = len(tri["clusters"])
    fixes.unlink(missing_ok=True)
    stage(demo, "trace.py")
    text, seen = page_shape(page.read_text())
    assert seen["details"] == n and text.count("no fix step run") == n and "Gate self-test" not in text
    for c in tri["clusters"]:
        assert c["subject"] in text and c["culprit"][:8] in text
    assert f"{tri['jobs']} jobs in the nightly" in text and f"{tri['failed']} reported failed" in text
    assert f"{sum(len(c['jobs']) for c in tri['clusters'])} real failures" in text and f"{n} root-cause commits" in text

    script = demo / "ref.json"
    script.write_text(json.dumps(reference_script(demo)))
    stage(demo, "fix.py", "--tiers", f"replay:{script}")
    stage(demo, "trace.py")
    text, seen = page_shape(page.read_text())
    assert seen["details"] == n and text.count("· fix accepted") == n and "no fix step run" not in text
    assert text.count("Accepted as a candidate for human review") == n
    assert f"{n} fixes passed the gate" in text and "0 failing with all fixes applied" in text
    selftest = text.split("Gate self-test", 1)[1]
    assert selftest.count("rejected") >= 4 and "accepted ACCEPTED" not in selftest and "ACCEPTED" not in selftest
    for why in ("not an existing file under rtl/", "does not compile", "still fail", "outside this cluster"):
        assert why in selftest, why

    fx = json.loads(fixes.read_text())
    fx["results"][0]["culprit"] = "0" * 40                # as if triage had since blamed another commit
    fixes.write_text(json.dumps(fx))
    stage(demo, "trace.py")
    text, _ = page_shape(page.read_text())
    assert text.count("no fix step run") == 1 and text.count("· fix accepted") == n - 1
    fixes.unlink()


def test_picorv32_runs_under_the_layout_contract(tmp_path):
    """The open-source design compiles as rtl/*.v + tb/tb.v, loads its firmware image from beside
    the testbench, and reports a pass and a seeded failure in the log format the stages read."""
    import shutil, sim
    d = tmp_path / "pico"
    shutil.copytree(ROOT / "designs" / "picorv32", d)
    vvp = sim.compile_dir(d)
    assert sim.passed(sim.run_vvp(vvp, "lb", 1))
    assert sim.passed(sim.run_vvp(vvp, "c_sieve", 2))
    rtl = d / "rtl" / "picorv32.v"
    old = "latched_is_lb: reg_out <= $signed(mem_rdata_word[7:0]);"
    assert rtl.read_text().count(old) == 1
    rtl.write_text(rtl.read_text().replace(old, "latched_is_lb: reg_out <= mem_rdata_word[7:0];"))
    log = sim.run_vvp(sim.compile_dir(d), "lb", 1)
    assert not sim.passed(log) and re.search(r"ERROR @ \d+ \[ISA\] lb: check \d+ failed", log), log
