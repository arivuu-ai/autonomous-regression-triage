"""Stage 3: an LLM agent proposes a fix per root-cause cluster and the fix is
accepted only if simulation agrees.

For each cluster from triage.json the model gets the stage 0-2 evidence
(culprit diff, ranked hunks, first diverging signals, the failing log) and the
source at HEAD, and returns a root-cause statement plus search/replace edits.
The edits are applied to a copy of HEAD and the whole nightly is rerun:

  accept  = every failure in the cluster now passes, and every other job has
            the same pass/fail result as at HEAD
  reject  = anything else; the model gets the compile error or failing jobs
            back and may try again (MAX_ATTEMPTS)

Clusters are fixed in rounds. A fix that is rejected only because jobs it
shares with another cluster still fail (two bugs on the same jobs, or one bug
hiding another) can pass once the other cluster is fixed: after each round
that accepts something, the rejected clusters are tried again on HEAD with the
accepted fixes applied, first by re-checking the proposals they already have,
then with a fresh conversation. Tests that triage found flaky count as failing
only if they fail eight runs in a row. For those tests only pass -> fail is held
against a fix, and only after the job has failed a further 16 runs in a row on
the candidate, so a fix that breaks a flaky test outright is still rejected.
Before the gate rejects a fix because unrelated jobs changed, it reruns those
jobs on both sides; a job that gives different answers on the same source
marks its test flaky, which catches a flaky test that happened not to fail in
the nightly itself.

Edits are confined to rtl/ for RTL clusters and tb/ for testbench clusters, so
an RTL bug cannot be "fixed" by weakening a checker. If the culprit commit
touched both sides ('mixed'), either side may be edited. Requiring unrelated
failures to keep failing guards against a testbench fix that stops checking.

Models are tried in tiers (--tiers, cheapest first). A tier gets MAX_ATTEMPTS
tries at a cluster; if the gate still rejects, the cluster escalates to the
next tier with a fresh conversation. A tier is either "claude" (the Claude API;
sends the design source off the machine, needs `ant auth login` or
ANTHROPIC_API_KEY) or the name of a model served by a local Ollama
(OLLAMA_HOST, default 127.0.0.1:11434; nothing leaves the machine).

    python3 fix.py --tiers qwen3.5:9b,claude     # local first, escalate
    python3 fix.py --tiers qwen3.5:9b            # frontier-off drill
    python3 fix.py --blind ...                   # withhold the culprit commit and waveforms

--route <policy.json> lets router.py drop a tier for a cluster before it is tried
(the prompt will not fit, or the tier has rarely fixed clusters like this one);
--frontier-off drops the Claude tier, so nothing leaves the machine.

Three more checks sit behind the gate. A fix that edits tb/ must not make the
testbench weaker: small known bugs are planted in the design, and a job that
caught one before (under the testbench without this fix, or at the culprit's
parent commit) must still catch it. A flaky test outside the cluster must not
fail more often with the fix than without it. And fixes accepted in the same
round, each gated alone, are gated together before the round counts.

When a round accepts nothing, clusters can be blocking each other: fix A cannot
pass until B is fixed, and B has no fix yet. The round then continues on a
provisional base (the best rejected fixes that changed nothing outside their
own cluster), and whatever passes there is accepted only if the whole set
passes the gate together on the real base.

--blind measures how much stages 1-2 help the model: it still gets one
cluster's failing jobs and the source, but not the first-bad commit, its diff,
the ranked hunks or the waveform comparison, and its failing log is from HEAD.
"""
import argparse, contextlib, difflib, json, os, re, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import List, Literal

import anthropic
from pydantic import BaseModel

import regress, router, sim

MODEL = "claude-opus-5-5"
OLLAMA = "http://" + os.environ.get("OLLAMA_HOST", "127.0.0.1:11434").removeprefix("http://")
LOCAL_CTX = int(os.environ.get("LOCAL_CTX", 16384))   # context window requested from Ollama
LOCAL_MAX_OUT = int(os.environ.get("LOCAL_MAX_OUT", 8192))      # output cap (includes thinking tokens): small models can run away inside a JSON string
LOCAL_FINISH = int(os.environ.get("LOCAL_FINISH", 0))      # output tokens for a finish turn after reasoning hits the cap; 0 = off
LOCAL_IDLE = int(os.environ.get("LOCAL_IDLE", 300))       # seconds without a streamed chunk (covers model load and prompt read)
LOCAL_TIMEOUT = int(os.environ.get("LOCAL_TIMEOUT", 1200))  # seconds for one whole reply
MAX_ATTEMPTS = 3
REPORT = sim.BUILD / "report"
FIXDIR = sim.BUILD / "fix"
JOBS = [(t, s) for t in regress.TESTS for s in regress.SEEDS]
FLAKY = set()          # from triage.json, plus tests the gate sees flip
RERUNS = 3
BROKEN_TRIES = 16      # extra reruns before a flaky test's pass -> fail is held against a fix
MAX_ROUNDS = 4
RATE_RUNS = 6          # runs per job when comparing how often a flaky test fails with and without a fix
RATE_P = 0.001         # a fix is rejected if a rise that large would happen by chance less often than this
MUTANTS = int(os.environ.get("TB_MUTANTS", 96))   # known bugs planted to check a testbench fix; 0 = off
MUTANT_TIMEOUT = int(os.environ.get("TB_MUTANT_TIMEOUT", 10))   # seconds; a planted bug can hang the design, and a hang is a caught bug
GUARD_SEEDS = int(os.environ.get("TB_GUARD_SEEDS", 0))          # seeds per test the planted bugs are run on; 0 = every job
POLICY, FRONTIER_OFF = None, False


class Edit(BaseModel):
    file: str
    old_text: str
    new_text: str


class Proposal(BaseModel):
    root_cause: str
    why_these_tests_fail: str
    confidence: Literal["low", "medium", "high"]
    edits: List[Edit]
    review_notes: str


SYSTEM = """You are the fix-proposal step of an automated regression triage pipeline for RTL \
(Verilog) designs. Earlier, deterministic stages have already clustered a nightly's failures by \
bisecting each one to its first-bad commit and compared waveforms between the last passing and \
first failing run. You receive that evidence for one cluster, plus the current source at HEAD.

Work out the root cause and propose a fix as exact search/replace edits against the HEAD source \
shown. Each old_text must appear exactly once in its file, so include enough surrounding text to \
be unique, and copy whitespace exactly.

The edits are applied to a copy of HEAD and the full regression is rerun. A fix is accepted only \
if every failing job in this cluster passes and no other job changes result, so a change that \
hides the symptom or alters unrelated behaviour will be rejected and returned to you with the \
simulator output.

HEAD contains later commits and other, unrelated bugs that other clusters are handling; fix only \
this cluster's cause. Where the culprit commit had a sound purpose (timing, area, cleanup), keep \
that purpose and correct the mistake rather than reverting wholesale; if the purpose itself \
conflicts with the intended behaviour, undo that part and say so in review_notes. A human engineer \
reviews every accepted fix, so use review_notes for anything they should check that simulation \
cannot show, such as timing or area impact."""


SYSTEM_BLIND = """You are the fix-proposal step of an automated regression triage pipeline for RTL \
(Verilog) designs. A nightly regression has failures that earlier stages grouped as one root cause. \
You receive the failing tests, their first error lines, one failing log, and the current source at HEAD. \
You are not told which change caused the failures.

Work out the root cause and propose a fix as exact search/replace edits against the HEAD source \
shown. Each old_text must appear exactly once in its file, so include enough surrounding text to \
be unique, and copy whitespace exactly.

The edits are applied to a copy of HEAD and the full regression is rerun. A fix is accepted only \
if every failing job in this group passes and no other job changes result, so a change that \
hides the symptom or alters unrelated behaviour will be rejected and returned to you with the \
simulator output.

HEAD may contain other, unrelated bugs that other groups are handling; fix only this group's cause. \
A human engineer reviews every accepted fix, so use review_notes for anything they should check \
that simulation cannot show, such as timing or area impact."""
BLIND = False


def first_error(log):
    m = re.search(r"^(?:ERROR|FATAL).*$", log, re.M)
    return m.group(0) if m else "(no error line; did not reach TEST PASSED)"


def allowed_dirs(c):
    """Where a cluster's fix may edit: the side its culprit commit touched. A commit that
    touched both rtl/ and tb/ ('mixed') may be fixed on either side."""
    return {"RTL": ("rtl",), "testbench": ("tb",)}.get(c["category"], ("rtl", "tb"))


def may_edit(allowed):
    return " or ".join(a + "/" for a in allowed)


def evidence(n, c, head_dir):
    allowed = allowed_dirs(c)
    rep = c["repro"]
    if BLIND:
        return allowed, evidence_blind(n, c, head_dir, allowed)
    log = sim.run(c["culprit"], rep["test"], rep["seed"])
    hunks = "\n".join(
        f"  {k}. {h['file']}:{h['start']}-{h['end']}  {h['evidence'] or 'no waveform evidence'}"
        for k, h in enumerate(c["hunks"], 1))
    first = "\n".join(f"  {s['signal']} ({s['kind']}) at {s['time_ps'] / 1000:g} ns" for s in c["waves"]["first"])
    files = sorted(p for p in head_dir.glob("rtl/*.v")) + ([head_dir / "tb" / "tb.v"] if "tb" in allowed else [])
    src = "\n".join(f"<file path=\"{p.relative_to(head_dir)}\">\n{p.read_text()}</file>" for p in files)
    return allowed, f"""Cluster {n}: {len(c['jobs'])} failing jobs, category {c['category']}.
Tests affected (count of failing seeds): {json.dumps(c['tests'])}
First-error signatures seen: {json.dumps(c['signatures'])}

First-bad commit {c['culprit'][:8]} by {c['author']}: "{c['subject']}"
<culprit_diff>
{sim.git('show', '--format=', c['culprit'])}</culprit_diff>

Waveform comparison, same test and seed on the parent commit (passes) and this commit (fails):
{c['waves']['diverging']} of {c['waves']['compared']} DUT signals differ before the failure.
{('Earliest to differ:' + chr(10) + first) if first else 'No DUT signal differs before the failure, so the design behaves identically and the checker changed.'}

Changed hunks, ranked by how early the signal they drive diverges:
{hunks}

Shortest failing run ({rep['test']} seed {rep['seed']}) on the first-bad commit:
<log>
{log}</log>

Source at HEAD. You may edit only files under {may_edit(allowed)}.
{src}"""


def evidence_blind(n, c, head_dir, allowed):
    rep = c["repro"]
    log = sim.run_vvp(head_dir / "sim.vvp", rep["test"], rep["seed"])
    files = sorted(p for p in head_dir.glob("rtl/*.v")) + ([head_dir / "tb" / "tb.v"] if "tb" in allowed else [])
    src = "\n".join(f"<file path=\"{p.relative_to(head_dir)}\">\n{p.read_text()}</file>" for p in files)
    where = {("rtl",): "the design (rtl/)", ("tb",): "the testbench (tb/); the design is believed correct"}.get(
        allowed, "the design (rtl/) or the testbench (tb/)")
    return f"""Group {n}: {len(c['jobs'])} failing jobs. The fault is in {where}.
Tests affected (count of failing seeds): {json.dumps(c['tests'])}
First-error signatures seen: {json.dumps(c['signatures'])}

One failing run ({rep['test']} seed {rep['seed']}) at HEAD:
<log>
{log}</log>

Source at HEAD. You may edit only files under {may_edit(allowed)}.
{src}"""


def apply_and_run(n, attempt, proposal, allowed, head_dir):
    """Returns (status dict or None, feedback text if rejected, unified diff)."""
    d = FIXDIR / f"cluster{n}.try{attempt}"
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(head_dir, d, ignore=shutil.ignore_patterns("sim.vvp"))
    diff = []
    for e in proposal.edits:
        p = (d / e.file).resolve()     # resolved, so rtl/../tb/tb.v does not count as under rtl/
        if not any(p.is_relative_to((d / a).resolve()) for a in allowed) or not p.is_file():
            return None, f"Edit rejected: {e.file} is not an existing file under {may_edit(allowed)}.", ""
        text = p.read_text()
        if text.count(e.old_text) != 1:
            return None, (f"Edit rejected: old_text occurs {text.count(e.old_text)} times in {e.file} "
                          f"(must be exactly once):\n{e.old_text}"), ""
        new = text.replace(e.old_text, e.new_text)
        p.write_text(new)
        diff += difflib.unified_diff(text.splitlines(True), new.splitlines(True), f"a/{e.file}", f"b/{e.file}")
    diff = "".join(diff)
    if not proposal.edits:
        return None, "No edits were proposed.", diff
    srcs = sorted(str(p) for p in (d / "rtl").glob("*.v")) + [str(d / "tb" / "tb.v")]
    cc = subprocess.run([sim.tool("iverilog"), "-g2012", "-s", "tb", "-o", str(d / "sim.vvp"), *srcs],
                        capture_output=True, text=True)
    if cc.returncode:
        return None, f"The edited source does not compile:\n{cc.stderr}", diff
    return sim.run_jobs(d / "sim.vvp", JOBS, FLAKY), None, diff


def settle_flips(cluster_jobs, base_pass, logs, base_vvp, cand_vvp):
    """Rerun each unrelated job that changed result on both sides; one that gives different
    answers on the same source marks its test flaky, so the gate stops counting it."""
    changed = [j for j in JOBS if j not in cluster_jobs and j[0] not in FLAKY and sim.passed(logs[j]) != base_pass[j]]
    for t, s in changed:
        if t in FLAKY:
            continue
        b = {sim.passed(sim.run_vvp(base_vvp, t, s)) for _ in range(RERUNS)} | {base_pass[(t, s)]}
        c = {sim.passed(sim.run_vvp(cand_vvp, t, s)) for _ in range(RERUNS)} | {sim.passed(logs[(t, s)])}
        if len(b) > 1 or len(c) > 1:
            FLAKY.add(t)


def confirm_broken(cluster_jobs, base_pass, logs, cand_vvp):
    """A flaky test's job that passed on the base and now fails: rerun it BROKEN_TRIES more times
    on the candidate. If it passes once, that log replaces the failing one; if it never does, the
    fix broke the test and judge() will say so."""
    for j in JOBS:
        if j in cluster_jobs or j[0] not in FLAKY or not base_pass[j] or sim.passed(logs[j]):
            continue
        for _ in range(BROKEN_TRIES):
            log = sim.run_vvp(cand_vvp, *j)
            if sim.passed(log):
                logs[j] = log
                break


def gate(n, attempt, cluster_jobs, base_pass, logs, base_dir, free=(), cand=None):
    """`free` are jobs of other clusters whose fixes are provisionally in the base: they may go
    from failing to passing here, which is what unblocking them looks like."""
    cand = cand or FIXDIR / f"cluster{n}.try{attempt}" / "sim.vvp"
    if free:
        base_pass = dict(base_pass)
        base_pass.update({j: True for j in free if not base_pass[j] and sim.passed(logs[j])})
    why = judge(cluster_jobs, base_pass, logs)
    if why and "outside this cluster changed" in why:
        settle_flips(cluster_jobs, base_pass, logs, base_dir / "sim.vvp", cand)
        confirm_broken(cluster_jobs, base_pass, logs, cand)
        why = judge(cluster_jobs, base_pass, logs)
    return why or flaky_worse(cluster_jobs, base_dir / "sim.vvp", cand)


def p_fails_more(fa, na, fb, nb):
    """One-sided Fisher exact test: the chance of seeing fb or more of the fa + fb failures land
    in the nb runs with the fix, if the fix made no difference."""
    from math import comb
    k = fa + fb
    return sum(comb(nb, x) * comb(na, k - x) for x in range(fb, min(nb, k) + 1) if k - x <= na) / comb(na + nb, k)


_base_rate, _rate_lock = {}, threading.Lock()


def fail_count(vvp, test, cache=False):
    """(failures, runs) over RATE_RUNS runs of every seed of a test."""
    key = (str(vvp), test)
    with _rate_lock:
        if cache and key in _base_rate:
            return _base_rate[key]
    jobs = [j for j in JOBS if j[0] == test] * RATE_RUNS
    with ThreadPoolExecutor(sim.THREADS) as ex:
        got = sum(not sim.passed(l) for l in ex.map(lambda j: sim.run_vvp(vvp, *j), jobs)), len(jobs)
    if cache:
        with _rate_lock:
            _base_rate[key] = got
    return got


def flaky_worse(cluster_jobs, base_vvp, cand_vvp):
    """A flaky test cannot be judged job by job, so a fix that made it fail more often, without
    breaking it outright, would pass. Compare how often each flaky test outside the cluster
    fails on the base and on the candidate; None if no test got clearly worse."""
    mine = {t for t, _ in cluster_jobs}
    for t in sorted(FLAKY - mine):
        (fa, na), (fb, nb) = fail_count(base_vvp, t, cache=True), fail_count(cand_vvp, t)
        if fb * na > fa * nb and p_fails_more(fa, na, fb, nb) < RATE_P:
            return (f"1 flaky test outside this cluster fails more often with this fix: {t} failed {fb} of {nb} runs, "
                    f"against {fa} of {na} without it.")
    return None


MUTATIONS = [("==", "!="), ("!=", "=="), (" + ", " - "), (" - ", " + "), ("&&", "||"), ("||", "&&"),
             ("1'b1", "1'b0"), ("1'b0", "1'b1"), (" ^ ", " | "), (" & ", " | "), (" | ", " & "), ("8'hff", "8'h00")]


def mutation_sites(d):
    """(file, line, column, old, new) for every place in rtl/ a small bug can be planted. Only
    lines that occur once in their file, so the same line can be found at another commit."""
    sites = []
    for p in sorted((d / "rtl").glob("*.v")):
        lines = p.read_text().splitlines()
        for line in lines:
            code = line.split("//")[0]
            for a, b in MUTATIONS:
                if a in code and lines.count(line) == 1:
                    sites.append((p.name, line, code.find(a), a, b))
    return sites


def mutate(d, site, name):
    """A compiled copy of d with one planted bug, or None if the line is not there or it does not compile."""
    f, line, col, a, b = site
    src = d / "rtl" / f
    if not src.exists() or src.read_text().splitlines().count(line) != 1:
        return None
    m = FIXDIR / name
    shutil.rmtree(m, ignore_errors=True)
    shutil.copytree(d, m, ignore=shutil.ignore_patterns("sim.vvp"))
    (m / "rtl" / f).write_text(src.read_text().replace(line, line[:col] + b + line[col + len(a):]))
    try:
        sim.compile_dir(m)
    except subprocess.CalledProcessError:
        return None
    return m


def first_seeds(jobs, n):
    """The first n jobs of each test, in order; all of them when n is 0. On a design with slow
    tests the planted bugs are run on a few seeds of each test, not on every job."""
    seen = {}
    return [j for j in jobs if not n or seen.setdefault(j[0], []).append(j) or len(seen[j[0]]) <= n]


def tb_guard(n, c, cluster_jobs, cand_dir, base_dir, base_pass):
    """A testbench fix passes the gate if the failing jobs pass and nothing else changes, which a
    checker that stopped checking also does. So plant small bugs in the design and require that
    every job which caught one before still catches it: passing jobs outside the cluster are compared
    with the testbench as it was on the base, and the cluster's own jobs (which fail on the base
    whatever the design does) with the culprit's parent commit, where they last passed.
    Returns None, or why the fix is rejected."""
    if not MUTANTS:
        return None
    ref = FIXDIR / f"cluster{n}.guard.ref"          # the candidate's design under the base's testbench
    shutil.rmtree(ref, ignore_errors=True)
    shutil.copytree(cand_dir, ref, ignore=shutil.ignore_patterns("sim.vvp", "tb"))
    shutil.copytree(base_dir / "tb", ref / "tb")
    try:
        sim.compile_dir(ref)
        parent = sim.snapshot(sim.git("rev-parse", c["culprit"] + "^").strip())
    except subprocess.CalledProcessError:
        ref = parent = None
    mine = [j for j in cluster_jobs if j[0] not in FLAKY]
    others = [j for j in JOBS if j not in set(cluster_jobs) and j[0] not in FLAKY and base_pass[j]]   # a job failing anyway catches nothing
    mine, others = first_seeds(mine, GUARD_SEEDS), first_seeds(others, GUARD_SEEDS)
    sites = mutation_sites(cand_dir)
    lost, used = [], 0
    for site in sites[::max(1, len(sites) // MUTANTS)][:MUTANTS]:
        mc = mutate(cand_dir, site, f"cluster{n}.guard.cand")
        if mc is None or "did not finish" in sim.run_vvp(mc / "sim.vvp", *JOBS[0], timeout=MUTANT_TIMEOUT):
            continue        # does not compile, or hangs the design: every testbench catches that
        lc, gone = sim.run_jobs(mc / "sim.vvp", mine + others, timeout=MUTANT_TIMEOUT), []
        mr = ref and mutate(ref, site, f"cluster{n}.guard.base")
        if mr:
            lr = sim.run_jobs(mr / "sim.vvp", others, timeout=MUTANT_TIMEOUT)
            gone += [j for j in others if not sim.passed(lr[j]) and sim.passed(lc[j])]
        mp = parent and mutate(parent, site, f"cluster{n}.guard.parent")
        if mp:
            lp = sim.run_jobs(mp / "sim.vvp", mine, timeout=MUTANT_TIMEOUT)
            gone += [j for j in mine if not sim.passed(lp[j]) and sim.passed(lc[j])]
        used += bool(mr or mp)
        if gone:
            lost.append((site, gone))
    if not lost:
        return None
    L = [f"The failing jobs pass, but the edited testbench no longer catches {len(lost)} of {used} known bugs that it "
         "caught before this fix. The checker must stay as strict as it was. For example:"]
    for (f, line, col, a, b), gone in lost[:3]:
        L.append(f"  with `{a}` changed to `{b}` in rtl/{f} line `{line.strip()}`: {len(gone)} jobs that failed now pass, "
                 f"such as {gone[0][0]} seed {gone[0][1]}")
    return "\n".join(L)


def judge(cluster_jobs, head_pass, logs):
    """None if the fix is accepted, else why not. A job outside the cluster counts as changed if
    its result differs from the base; for a flaky test only pass -> fail counts (its failures on
    the base may be noise), and gate() has already rerun those to rule noise out."""
    still = [j for j in cluster_jobs if not sim.passed(logs[j])]
    changed = [j for j in JOBS if j not in cluster_jobs and sim.passed(logs[j]) != head_pass[j]
               and (j[0] not in FLAKY or head_pass[j])]
    if not still and not changed:
        return None
    lines = []
    if still:
        lines.append(f"{len(still)} of {len(cluster_jobs)} jobs in this cluster still fail, for example:")
        lines += [f"  {t} seed {s}: {first_error(logs[(t, s)])}" for t, s in still[:5]]
    if changed:
        lines.append(f"{len(changed)} jobs outside this cluster changed result, for example:")
        lines += [f"  {t} seed {s}: was {'pass' if head_pass[(t, s)] else 'fail'}, now "
                  f"{'pass' if sim.passed(logs[(t, s)]) else 'fail: ' + first_error(logs[(t, s)])}"
                  for t, s in changed[:5]]
    return "\n".join(lines)


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["root_cause", "why_these_tests_fail", "confidence", "edits", "review_notes"],
    "properties": {
        "root_cause": {"type": "string"},
        "why_these_tests_fail": {"type": "string"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "edits": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["file", "old_text", "new_text"],
            "properties": {"file": {"type": "string"}, "old_text": {"type": "string"},
                           "new_text": {"type": "string"}}}},
        "review_notes": {"type": "string"},
    },
}


LOCAL_LOCK = threading.Lock()


class ModelError(Exception):
    """The tier could not produce a usable proposal; the cluster escalates. `partial` is what
    the model had written when it stopped, if anything; tokens are counted when known."""
    def __init__(self, msg, partial="", tin=0, tout=0):
        super().__init__(msg)
        self.partial, self.tin, self.tout = partial, tin, tout


def ask_claude(messages):
    """If the model declines, the request is rerun server-side on a fallback
    model (fallbacks="default")."""
    try:
        resp = anthropic.Anthropic().beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM_BLIND if BLIND else SYSTEM, messages=messages,
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"},
        )
    except anthropic.RateLimitError:
        raise ModelError("rate limited after retries")
    except anthropic.APIStatusError as e:
        raise ModelError(f"API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise ModelError("could not reach the API")
    if resp.stop_reason == "refusal":
        raise ModelError("the model declined this request")
    if resp.stop_reason != "end_turn":
        raise ModelError(f"no usable proposal (stop_reason={resp.stop_reason})")
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        raise ModelError("the reply had no text block")
    return text, resp.content, resp.usage.input_tokens, resp.usage.output_tokens


FINISH = """You ran out of room while reasoning, before giving an answer. Your reasoning so far is below. \
Do not reason any further: give your best answer now, in the required JSON format.

<reasoning>
{}
</reasoning>"""
LAST = threading.local()      # .finished: the last local reply came from a finish turn


def ask_ollama(tier, messages, finish=None):
    """Local model through Ollama, output constrained to SCHEMA by the decoder.

    With LOCAL_FINISH=<tokens> set, a reply that hits the length limit while the model is still
    reasoning gets one more turn: the reasoning is handed back and the model is asked to answer
    from it, with reasoning switched off and <tokens> of output. `finish` is that second turn.

    A tier is a model name, optionally `model@host:port` to use a server other than OLLAMA_HOST.
    The reply is streamed so a stalled server is noticed: the request is abandoned if no chunk
    arrives for LOCAL_IDLE seconds or the whole reply takes longer than LOCAL_TIMEOUT.
    """
    model, _, host = tier.partition("@")
    base = "http://" + host if host else OLLAMA
    LAST.finished = bool(finish)
    body = json.dumps({"model": model, "stream": True, "format": SCHEMA, **({"think": False} if finish else {}),
                       "messages": [{"role": "system", "content": SYSTEM_BLIND if BLIND else SYSTEM}] + messages
                       + ([{"role": "user", "content": FINISH.format(finish)}] if finish else []),
                       "options": {"temperature": 0, "num_ctx": LOCAL_CTX,
                                   "num_predict": LOCAL_FINISH if finish else LOCAL_MAX_OUT}}).encode()
    req = urllib.request.Request(base + "/api/chat", body, {"Content-Type": "application/json"})
    deadline, text, thinking, data = time.time() + LOCAL_TIMEOUT, [], [], {}

    def partial():
        t = "".join(thinking)
        return (f"<thinking>\n{t}\n</thinking>\n" if t else "") + "".join(text)
    try:
        with urllib.request.urlopen(req, timeout=LOCAL_IDLE) as r:
            for line in r:
                data = json.loads(line)
                if data.get("error"):
                    raise ModelError(f"Ollama error: {data['error'][:200]}")
                text.append(data.get("message", {}).get("content", ""))
                thinking.append(data.get("message", {}).get("thinking") or "")
                if data.get("done"):
                    break
                if time.time() > deadline:
                    raise ModelError(f"no complete reply within {LOCAL_TIMEOUT} s", partial())
            else:
                raise ModelError("Ollama closed the stream before finishing")
    except urllib.error.HTTPError as e:
        raise ModelError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:200]}")
    except TimeoutError:
        raise ModelError(f"Ollama at {base} sent nothing for {LOCAL_IDLE} s", partial())
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ModelError(f"could not reach Ollama at {base}: {e}")
    tin, tout = data.get("prompt_eval_count", 0), data.get("eval_count", 0)
    if data.get("done_reason") == "length" and LOCAL_FINISH and not finish and "".join(thinking).strip():
        try:
            text, _, tin2, tout2 = ask_ollama(tier, messages, finish="".join(thinking))
        except ModelError as e:
            raise ModelError(f"{e} (finish turn, after reasoning hit the {LOCAL_MAX_OUT}-token cap)",
                             partial() + "\n<finish_turn>\n" + e.partial, tin + e.tin, tout + e.tout)
        return text, text, tin + tin2, tout + tout2
    if data.get("done_reason") == "length":
        raise ModelError(f"stopped at the length limit ({LOCAL_MAX_OUT}-token output cap or {LOCAL_CTX}-token context) without finishing",
                         partial(), data.get("prompt_eval_count", 0), data.get("eval_count", 0))
    text = "".join(text)
    return text, text, data.get("prompt_eval_count", 0), data.get("eval_count", 0)


_replay_calls = {}


def ask_replay(tier, messages, key=None):
    """Scripted tier for testing the loop without a model: `replay:<file>` holds a JSON list of
    proposals and returns the next one on each turn of the conversation, or an object mapping a
    culprit sha to such a list (the benchmark's perfect model)."""
    script = json.loads(open(tier.partition(":")[2]).read())
    if isinstance(script, dict):
        script = script.get(key, [])
    if isinstance(script, dict):      # {"conversations": [[...], [...]]}: a different script each time the cluster is asked afresh
        with _rate_lock:
            _replay_calls[key] = _replay_calls.get(key, -1) + (len(messages) == 1)
            script = (script["conversations"] + [[]])[min(_replay_calls[key], len(script["conversations"]))]
    turn = len(messages) // 2
    if turn >= len(script):
        raise ModelError("replay script exhausted")
    text = json.dumps(script[turn])
    return text, text, 0, 0


def ask(tier, messages, key=None):
    """One model turn. Returns (Proposal, assistant content for the history, tokens in, tokens out)."""
    if tier == "claude":
        text, reply, tin, tout = ask_claude(messages)
    elif tier.startswith("replay:"):
        text, reply, tin, tout = ask_replay(tier, messages, key)
    else:
        text, reply, tin, tout = ask_ollama(tier, messages)
    try:
        return Proposal.model_validate_json(text), reply, tin, tout
    except ValueError:
        raise ModelError("output did not match the proposal schema")


def trial(n, k, prop, allowed, c, cluster_jobs, base_dir, base_pass, free=()):
    """Apply one proposal on the base and put it through every check. Returns (why rejected or None, diff)."""
    logs, feedback, diff = apply_and_run(n, k, prop, allowed, base_dir)
    if logs is not None:
        feedback = gate(n, k, cluster_jobs, base_pass, logs, base_dir, free)
        if feedback is None and any(e.file.startswith("tb/") for e in prop.edits):
            feedback = tb_guard(n, c, cluster_jobs, FIXDIR / f"cluster{n}.try{k}", base_dir, base_pass)
    return feedback, diff


def fix_cluster(tiers, n, c, head_dir, head_pass, out=None, rnd=1, free=()):
    """head_dir/head_pass are the base for this round: HEAD plus fixes accepted in earlier rounds.
    `out` carries a cluster's record from earlier rounds; `free` is passed to gate()."""
    cluster_jobs = [tuple(j) for j in c["jobs"]]
    if out is None:
        out = dict(n=n, culprit=c["culprit"], subject=c["subject"], category=c["category"],
                   jobs=len(cluster_jobs), accepted=False, tier=None, round=None, attempts=[], errors=[],
                   usage={t: dict(tokens_in=0, tokens_out=0, seconds=0.0) for t in tiers})
    allowed = allowed_dirs(c)
    seen = []
    for a in list(out["attempts"]):   # proposals from earlier rounds may pass on the new base
        prop = Proposal(**a["proposal"])
        if prop in seen:
            continue
        seen.append(prop)
        k = len(out["attempts"]) + 1
        feedback, diff = trial(n, k, prop, allowed, c, cluster_jobs, head_dir, head_pass, free)
        out["attempts"].append(dict(tier=a["tier"], round=rnd, recheck=True, proposal=a["proposal"], diff=diff,
                                    rejected_because=feedback))
        if feedback is None:
            out["accepted"], out["tier"], out["round"] = True, a["tier"], rnd
            return out
    allowed, prompt = evidence(n, c, head_dir)
    order, out["route"] = router.route(c, tiers, POLICY, len(prompt) + len(SYSTEM), FRONTIER_OFF, LOCAL_CTX)
    for tier in order:
        messages = [{"role": "user", "content": prompt}]
        for _ in range(MAX_ATTEMPTS):
            # A local server answers one request at a time; take the lock before starting
            # the clock so the reported model time excludes time spent queued behind other clusters.
            with (LOCAL_LOCK if "replay:" not in tier and tier != "claude" else contextlib.nullcontext()):
                t0 = time.time()
                try:
                    LAST.finished = False
                    prop, reply, tin, tout = ask(tier, messages, c["culprit"])
                    fin = LAST.finished
                except ModelError as e:
                    out["errors"].append(f"{tier}: {e}")
                    u = out["usage"][tier]
                    u["tokens_in"] += e.tin; u["tokens_out"] += e.tout; u["seconds"] += time.time() - t0
                    if e.partial:      # kept so a stopped reply can be read: was it converging or looping?
                        FIXDIR.mkdir(parents=True, exist_ok=True)
                        f = FIXDIR / f"cluster{n}.round{rnd}.{len(out['errors'])}.partial.txt"
                        f.write_text(e.partial)
                        out["errors"][-1] += f" (partial output: {sim.rel(f)})"
                    break
                u = out["usage"][tier]
                u["tokens_in"] += tin; u["tokens_out"] += tout; u["seconds"] += time.time() - t0
            k = len(out["attempts"]) + 1
            feedback, diff = trial(n, k, prop, allowed, c, cluster_jobs, head_dir, head_pass, free)
            out["attempts"].append(dict(tier=tier, round=rnd, proposal=prop.model_dump(), diff=diff, rejected_because=feedback,
                                        **({"finish_turn": True} if fin else {})))
            if feedback is None:
                out["accepted"], out["tier"], out["round"] = True, tier, rnd
                return out
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "That fix was rejected by simulation.\n\n" + feedback +
                          "\n\nPropose a corrected fix as a full set of edits against the original HEAD source."}]
    return out


def accepted_edits(results):
    """Edits of every accepted fix, in the order they were accepted (each was made against
    HEAD plus the fixes accepted before it)."""
    return [e for r in sorted((r for r in results if r["accepted"]), key=lambda r: (r["round"], r.get("after", 0), r["n"]))
            for e in r["attempts"][-1]["proposal"]["edits"]]


def demote(r, why):
    """Take back an acceptance: the last attempt becomes a rejection, and the cluster is tried again."""
    r["attempts"][-1]["rejected_because"] = why
    r["accepted"], r["tier"], r["round"] = False, None, None
    r.pop("after", None)


def nightly_on(base_dir, edits, name):
    """Logs of the nightly on base_dir with edits applied, or a sentence saying why there are none."""
    try:
        d = with_edits(base_dir, edits, name)
    except subprocess.CalledProcessError:
        return "the fixes do not compile together"
    if d is None:
        return "the fixes do not apply together"
    return d, sim.run_jobs(d / "sim.vvp", JOBS, FLAKY)


def settle_round(rnd, results, jobs_of, base_dir, base_pass):
    """Fixes accepted in the same round were each gated alone, on the same base. Gate them
    together; if the set fails, add them one at a time in cluster order and take back the
    acceptance of any that fails on top of those already kept."""
    new = sorted((r for r in results.values() if r["accepted"] and r["round"] == rnd), key=lambda r: r["n"])
    if len(new) < 2:
        return

    def why_not(rs):
        got = nightly_on(base_dir, [e for r in rs for e in r["attempts"][-1]["proposal"]["edits"]], f"together{rnd}")
        if isinstance(got, str):
            return got
        return gate(0, 0, [j for r in rs for j in jobs_of[r["n"]]], base_pass, got[1], base_dir, cand=got[0] / "sim.vvp")
    if why_not(new) is None:
        return
    kept = [new[0]]
    for r in new[1:]:
        why = why_not(kept + [r])
        if why is None:
            kept.append(r)
        else:
            demote(r, f"Passes the gate alone, but not together with the fix accepted in the same round for cluster "
                      f"{', '.join(str(k['n']) for k in kept)}: " + why)


def partial_fix(r):
    """(jobs still failing, jobs, attempt) for a cluster's best rejected proposal that left every
    job outside the cluster alone: some of its own jobs still fail, which is what a right fix
    looks like while another bug blocks it."""
    best = None
    for a in r["attempts"]:
        m = re.match(r"(\d+) of (\d+) jobs in this cluster still fail", a["rejected_because"] or "")
        if m and "outside this cluster" not in a["rejected_because"] and (best is None or int(m[1]) <= best[0]):
            best = (int(m[1]), int(m[2]), a)
    return best


def joint_round(rnd, tiers, clusters, results, jobs_of, base_dir, base_pass):
    """A round accepted nothing. If clusters block each other, no fix can pass alone. Put the
    partial fixes in a provisional base, give the other clusters a turn on it, and accept the
    set only if it passes the gate together on the real base. True if anything was accepted."""
    stuck = [(n, c) for n, c in clusters if not results[n]["accepted"]]
    found = {n: p for n, _ in stuck if (p := partial_fix(results[n]))}
    if len(stuck) < 2 or not found:
        return False
    # provisional: the fixes that made some of their jobs pass; if none did, all of them
    part = {n: p[2] for n, p in found.items() if p[0] < p[1]} or {n: p[2] for n, p in found.items()}
    for _ in range(2):
        pedits = [e for n in sorted(part) for e in part[n]["proposal"]["edits"]]
        pjobs = [j for n in part for j in jobs_of[n]]
        got = nightly_on(base_dir, pedits, f"prov{rnd}")
        if isinstance(got, str):
            return False
        final, logs = got
        if gate(0, 0, pjobs, base_pass, logs, base_dir, cand=final / "sim.vvp") is None:
            targets = []        # every stuck cluster already had its fix; they only needed each other
            break
        todo = [(n, c) for n, c in stuck if n not in part]
        if not todo and len(part) > 1:      # all have a partial fix but the set fails: the least convincing one gets a new turn
            del part[max(part, key=lambda n: (found[n][0] / found[n][1], n))]
            continue
        if not todo:
            return False
        prov_pass = {j: sim.passed(l) for j, l in logs.items()}
        with ThreadPoolExecutor(len(todo)) as ex:
            got = list(ex.map(lambda nc: fix_cluster(tiers, *nc, final, prov_pass, results[nc[0]], rnd, pjobs), todo))
        results.update((r["n"], r) for r in got)
        targets = [r for r in got if r["accepted"]]
        if not targets:
            return False
        tedits = [e for r in targets for e in r["attempts"][-1]["proposal"]["edits"]]
        got = nightly_on(base_dir, pedits + tedits, f"joint{rnd}")
        why = got if isinstance(got, str) else gate(0, 0, pjobs + [j for r in targets for j in jobs_of[r["n"]]],
                                                     base_pass, got[1], base_dir, cand=got[0] / "sim.vvp")
        if why is None:
            final = got[0]
        break
    else:
        return False
    if targets and why is None:
        for n, c in stuck:      # a provisional testbench fix has not been through the testbench guard yet
            if n in part and any(e["file"].startswith("tb/") for e in part[n]["proposal"]["edits"]):
                why = why or tb_guard(n, c, jobs_of[n], final, base_dir, base_pass)
    elif not targets:
        why = None
        for n, c in stuck:
            if n in part and any(e["file"].startswith("tb/") for e in part[n]["proposal"]["edits"]):
                why = why or tb_guard(n, c, jobs_of[n], final, base_dir, base_pass)
    if why is not None:
        for r in targets:
            demote(r, f"Passes on top of the provisional fixes for cluster {', '.join(map(str, sorted(part)))}, "
                      "but the set is rejected together: " + why)
        return False
    for r in targets:
        r["after"] = 1
    for n, a in part.items():       # accepted as a set; record the proposal as this cluster's last attempt
        r = results[n]
        r["attempts"].append(dict(tier=a["tier"], round=rnd, recheck=True, joint=True, proposal=a["proposal"], diff=a["diff"],
                                  rejected_because=None))
        r["accepted"], r["tier"], r["round"] = True, a["tier"], rnd
    return True


def run_rounds(tiers, clusters, head_dir, head_pass):
    """Every cluster's record after up to MAX_ROUNDS rounds, in cluster order."""
    results, base_dir, base_pass = {}, head_dir, head_pass
    jobs_of = {n: [tuple(j) for j in c["jobs"]] for n, c in clusters}
    for rnd in range(1, MAX_ROUNDS + 1):
        todo = [(n, c) for n, c in clusters if not results.get(n, {}).get("accepted")]
        if not todo:
            break
        with ThreadPoolExecutor(max(1, len(todo))) as ex:
            got = list(ex.map(lambda nc: fix_cluster(tiers, *nc, base_dir, base_pass, results.get(nc[0]), rnd), todo))
        results.update((r["n"], r) for r in got)
        settle_round(rnd, results, jobs_of, base_dir, base_pass)
        if not any(r["accepted"] and r["round"] == rnd for r in results.values()) \
                and not joint_round(rnd, tiers, clusters, results, jobs_of, base_dir, base_pass):
            break
        if all(r["accepted"] for r in results.values()):
            break
        # the next round's base: HEAD with everything accepted so far
        try:
            base_dir = with_edits(head_dir, accepted_edits(results.values()), f"base{rnd + 1}")
        except subprocess.CalledProcessError:
            base_dir = None
        if base_dir is None:       # should not happen now that each round's fixes are gated together
            break
        base_pass = {j: sim.passed(l) for j, l in sim.run_jobs(base_dir / "sim.vvp", JOBS, FLAKY).items()}
    return [results[n] for n, _ in clusters]


def with_edits(head_dir, edits, name):
    """A compiled copy of HEAD with edits applied, or None if they do not apply."""
    d = FIXDIR / name
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(head_dir, d, ignore=shutil.ignore_patterns("sim.vvp"))
    for e in edits:
        p = d / e["file"]
        text = p.read_text()
        if text.count(e["old_text"]) != 1:
            return None
        p.write_text(text.replace(e["old_text"], e["new_text"]))
    sim.compile_dir(d)
    return d


def combined(results, head_dir):
    """Apply every accepted fix to one copy of HEAD and rerun the nightly."""
    try:
        d = with_edits(head_dir, accepted_edits(results), "combined")
    except subprocess.CalledProcessError:      # each fix compiled on its own base; together they do not
        d = None
    if d is None:
        return None
    return sum(not sim.passed(l) for l in sim.run_jobs(d / "sim.vvp", JOBS, FLAKY).values())


def render(results, left, head_fail, tiers):
    L = ["# Stage 3: fix candidates", "",
         f"{sum(r['accepted'] for r in results)} of {len(results)} clusters have a fix that passed simulation. "
         + (f"With all accepted fixes applied together, {left} of {len(JOBS)} jobs fail "
            f"(was {head_fail} at HEAD, farm failures excluded)." if left is not None
            else "The accepted fixes could not be applied together."),
         "", "Every fix below is a candidate for human review, not a merge.", "",
         "| Tier | Model | Clusters tried | Fixes accepted | Attempts | Tokens in / out | Model time |",
         "|---|---|---|---|---|---|---|"]
    for k, t in enumerate(tiers, 1):
        tried = [r for r in results if any(a["tier"] == t for a in r["attempts"]) or any(e.startswith(t + ":") for e in r["errors"])]
        L.append(f"| {k} | {MODEL if t == 'claude' else t} ({'Claude API' if t == 'claude' else 'local'}) | {len(tried)} | "
                 f"{sum(r['tier'] == t for r in results)} | {sum(a['tier'] == t for r in results for a in r['attempts'])} | "
                 f"{sum(r['usage'][t]['tokens_in'] for r in results)} / {sum(r['usage'][t]['tokens_out'] for r in results)} | "
                 f"{sum(r['usage'][t]['seconds'] for r in results):.0f} s |")
    L.append("")
    for r in results:
        L += [f"## #{r['n']} `{r['culprit'][:8]}` {r['subject']}", ""]
        for t, what, why in r.get("route", []):
            if what == "skip":
                L.append(f"- Router skipped {t}: {why}")
        for e in r["errors"]:
            L.append(f"- Tier error: {e}")
        if not r["attempts"]:
            L += ["- No proposal from any tier.", ""]
            continue
        a = r["attempts"][-1]
        p = a["proposal"]
        verdict = (f"accepted from {r['tier']} on attempt {len(r['attempts'])} overall: all {r['jobs']} cluster "
                   "failures pass, no other job changed result"
                   + (" (accepted as a set with the other clusters of this round: it cannot pass alone)" if a.get("joint") else "")
                   if r["accepted"] else
                   f"not accepted after {len(r['attempts'])} attempt(s) across {len(tiers)} tier(s)")
        L += [f"- Result: {verdict}", f"- Root cause: {p['root_cause']}",
              f"- Why these tests fail: {p['why_these_tests_fail']}",
              f"- Model confidence: {p['confidence']}", f"- For the reviewer: {p['review_notes']}", "",
              "```diff", a["diff"].rstrip(), "```", ""]
        for k, a in enumerate(r["attempts"][:-1] if r["accepted"] else r["attempts"], 1):
            L += [f"Attempt {k} ({a['tier']}) was rejected:", "", "```", a["rejected_because"], "```", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiers", default="claude", help="comma-separated, cheapest first; 'claude' or an Ollama model name")
    ap.add_argument("--tag", default="", help="suffix for the output files, so runs with different tiers can sit side by side")
    ap.add_argument("--blind", action="store_true", help="withhold the culprit commit, its diff, the ranked hunks and the waveforms")
    ap.add_argument("--route", help="routing policy from `router.py learn`; tiers with a poor record on a kind of cluster are skipped")
    ap.add_argument("--frontier-off", action="store_true", help="never call the Claude API, even if it is in --tiers")
    args = ap.parse_args()
    tiers = args.tiers.split(",")
    global FIXDIR, BLIND, POLICY, FRONTIER_OFF
    BLIND, FRONTIER_OFF = args.blind, args.frontier_off
    POLICY = json.loads(open(args.route).read()) if args.route else None
    tag = "." + args.tag if args.tag else ""
    FIXDIR = sim.BUILD / ("fix" + tag)
    tri = json.loads((REPORT / "triage.json").read_text())
    FLAKY.update(tri.get("flaky_tests", []))
    head_dir = sim.snapshot(tri["head"])
    head_pass = {j: sim.passed(l) for j, l in sim.run_jobs(head_dir / "sim.vvp", JOBS, FLAKY).items()}
    clusters = [(n, c) for n, c in enumerate(tri["clusters"], 1) if c["culprit"]]
    results = run_rounds(tiers, clusters, head_dir, head_pass)
    left = combined(results, head_dir)
    (REPORT / f"fixes{tag}.json").write_text(json.dumps(dict(tiers=tiers, flaky_tests=sorted(FLAKY), results=results), indent=1))
    for r in results:
        if r["accepted"]:
            (REPORT / f"fix_cluster{r['n']}{tag}.patch").write_text(r["attempts"][-1]["diff"])
    text = render(results, left, sum(not v for v in head_pass.values()), tiers)
    (REPORT / f"fixes{tag}.md").write_text(text)
    print(text)
    return 0 if all(r["accepted"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
