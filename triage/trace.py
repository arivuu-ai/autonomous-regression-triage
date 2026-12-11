"""Render one self-contained HTML trace of a triage run: what was observed,
which experiments ran, what the model proposed, which checks gated it.
Reads build/report/triage.json and, if present, fixes.json. No API calls."""
import html, json
import fix, sim

REPORT = sim.BUILD / "report"
E = html.escape

# Hand-written wrong fixes for the MAC saturation bug, pushed through the same
# gate as model proposals to show what it rejects. Specific to this demo design.
BAD_FIXES = [
    ("Edits the testbench to fix an RTL bug", "tb/tb.v", "bump;\n    end else if (out_sat", "end else if (out_sat"),
    ("Does not compile", "rtl/mac.v", "sat   <= ovf;", "sat   <= ovf"),
    ("Plausible but wrong value (symmetric saturation)", "rtl/mac.v", "ovf ? MAXV :", "ovf ? (sum[AW] ? -MAXV : MAXV) :"),
    ("Fixes the cluster, breaks other tests", "rtl/mac.v", "ovf ? MAXV :", "ovf ? MINV :"),
]

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2330;--mute:#5d6878;--line:#d9dee6;--exp:#1d6fa5;--llm:#8a4fbf;
--gate:#17804d;--bad:#c0392b;--code:#f0f2f5;--add:#e3f6e8;--del:#fde7e5}
@media(prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1a2029;--ink:#e4e8ee;--mute:#98a3b3;--line:#2c3542;
--exp:#5db0e6;--llm:#c39bea;--gate:#4fc48a;--bad:#f0776a;--code:#232b36;--add:#173524;--del:#40201d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 20px 60px}h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:34px 0 10px}.sub{color:var(--mute);margin:0 0 20px}
code,pre{font:13px/1.45 ui-monospace,Menlo,Consolas,monospace}code{background:var(--code);padding:1px 5px;border-radius:4px}
pre{background:var(--code);padding:10px 12px;border-radius:6px;overflow-x:auto;margin:8px 0}
.funnel{display:flex;flex-wrap:wrap;gap:8px}.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:10px 14px;flex:1 1 120px}.tile b{display:block;font-size:24px}.tile span{color:var(--mute);font-size:13px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:14px 0;color:var(--mute);font-size:13px}
.tag{display:inline-block;font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;padding:2px 7px;
border-radius:4px;color:#fff;margin-right:6px}.tag.exp{background:var(--exp)}.tag.llm{background:var(--llm)}
.tag.gate{background:var(--gate)}.tag.in{background:var(--mute)}@media(prefers-color-scheme:dark){.tag{color:#10141a}}
details.cl{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:10px 0}
details.cl>summary{cursor:pointer;padding:12px 16px;font-weight:600}details.cl>summary small{font-weight:400;color:var(--mute)}
.steps{padding:0 16px 14px 30px;margin:0;list-style:none;border-top:1px solid var(--line)}
.steps>li{position:relative;padding:14px 0 0 18px;border-left:2px solid var(--line)}
.steps>li::before{content:"";position:absolute;left:-7px;top:19px;width:12px;height:12px;border-radius:50%;
background:var(--card);border:2px solid var(--mute)}.steps h3{font-size:15px;margin:0 0 4px}
.steps p{margin:4px 0}table{border-collapse:collapse;width:100%;margin:6px 0;font-size:14px}
td,th{text-align:left;padding:4px 10px 4px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:13px}.ok{color:var(--gate);font-weight:600}.no{color:var(--bad);font-weight:600}
.diff .a{background:var(--add);display:block}.diff .d{background:var(--del);display:block}.mute{color:var(--mute)}
"""


def diff_html(diff):
    out = []
    for line in diff.splitlines():
        cls = "a" if line.startswith("+") and not line.startswith("+++") else \
              "d" if line.startswith("-") and not line.startswith("---") else ""
        out.append(f'<span class="{cls}">{E(line)}</span>' if cls else E(line) + "\n")
    return f'<pre class="diff">{"".join(out)}</pre>'


def step(kind, label, title, body):
    return f'<li><h3><span class="tag {kind}">{label}</span>{E(title)}</h3>{body}</li>'


def checks_table(rows):
    body = "".join(f'<tr><td class="{"ok" if ok else "no"}">{"pass" if ok else "FAIL"}</td><td>{E(name)}</td>'
                   f'<td class="mute">{E(detail)}</td></tr>' for ok, name, detail in rows)
    return f"<table><tr><th>Result</th><th>Check</th><th>Detail</th></tr>{body}</table>"


def cluster_html(n, c, r, subjects):
    rep, w = c["repro"], c["waves"]
    area = "rtl/" if c["category"] == "RTL" else "tb/"
    sigs = "".join(f"<tr><td>{k}</td><td><code>{E(s)}</code></td></tr>" for s, k in c["signatures"].items())
    S = [step("in", "observed", f"{len(c['jobs'])} failing jobs across {len(c['tests'])} tests",
              f"<table><tr><th>Jobs</th><th>First-error signature</th></tr>{sigs}</table>"
              f"<p class='mute'>Tests: {E(', '.join(f'{t} ({k})' for t, k in sorted(c['tests'].items())))}</p>")]
    rows = "".join(f"<tr><td>{i}</td><td><code>{sha[:8]}</code> {E(subjects[sha])}</td>"
                   f"<td class='{'no' if bad else 'ok'}'>{'fails' if bad else 'passes'}</td></tr>"
                   for i, (sha, bad) in enumerate(rep["bisect"], 1))
    S.append(step("exp", "experiment", f"Bisect {rep['test']} seed {rep['seed']} over the commits since the last good nightly",
                  f"<table><tr><th>Run</th><th>Commit</th><th>Result</th></tr>{rows}</table>"
                  f"<p>First-bad commit: <code>{c['culprit'][:8]}</code> {E(c['subject'])} ({E(c['author'])}). "
                  f"It touches only <code>{area}</code>, so the category is {E(c['category'])}. "
                  f"Every other job in the cluster was bisected the same way and landed on this commit.</p>"))
    first = "".join(f"<tr><td><code>{E(s['signal'])}</code></td><td>{s['kind']}</td><td>{s['time_ps'] / 1000:g} ns</td></tr>"
                    for s in w["first"])
    hunks = "".join(f"<tr><td>{k if h['key'] else '-'}</td><td><code>{E(h['file'])}:{h['start']}</code></td>"
                    f"<td>{E(h['evidence'] or 'no waveform evidence')}</td></tr>" for k, h in enumerate(c["hunks"], 1))
    wave = (f"<table><tr><th>Earliest diverging signal</th><th>Kind</th><th>At</th></tr>{first}</table>" if first else
            "<p>No DUT signal differs before the failure: the design behaves identically, so the checker changed.</p>")
    S.append(step("exp", "experiment", "Waveform comparison: parent commit (passes) against first-bad commit (fails)",
                  f"<p>{w['diverging']} of {w['compared']} DUT signals differ before the failure at {rep['fail_ps'] / 1000:g} ns.</p>"
                  f"{wave}<table><tr><th>Rank</th><th>Changed hunk</th><th>Evidence</th></tr>{hunks}</table>"))
    if not r:
        return S, "no fix step run"
    for k, a in enumerate(r["attempts"], 1):
        p, last_ok = a["proposal"], r["accepted"] and k == len(r["attempts"])
        S.append(step("llm", "model", f"Fix proposal from {fix.MODEL if a['tier'] == 'claude' else a['tier'] + ' (local)'}, attempt {k} (confidence: {p['confidence']})",
                      f"<p><b>Root cause.</b> {E(p['root_cause'])}</p><p><b>For the reviewer.</b> {E(p['review_notes'])}</p>"
                      + (diff_html(a["diff"]) if a["diff"] else "")))
        if last_ok:
            body = checks_table([
                (True, f"Edits stay inside {area}", ", ".join(sorted({e["file"] for e in p["edits"]}))),
                (True, "Each edit matches the HEAD source exactly once", f"{len(p['edits'])} edit(s)"),
                (True, "Patched design compiles", "iverilog"),
                (True, "Every failure in this cluster now passes", f"{r['jobs']} of {r['jobs']}"),
                (True, "No job outside the cluster changed result", f"{len(fix.JOBS) - r['jobs']} jobs compared with HEAD")])
            S.append(step("gate", "gate", "Accepted as a candidate for human review", body))
        else:
            S.append(step("gate", "gate", "Rejected; result returned to the model, or escalated to the next tier",
                          f"<pre>{E(a['rejected_because'] or '')}</pre>"))
    for e in r["errors"]:
        S.append(step("llm", "model", "Tier produced no usable proposal", f"<p>{E(e)}</p>"))
    return S, ("fix accepted" if r["accepted"] else "no accepted fix")


def gate_selftest(tri, head_dir, head_pass):
    c = next((c for c in tri["clusters"] if "rtl/mac.v" in c.get("files", [])), None)
    if not c:
        return ""
    jobs, rows = [tuple(j) for j in c["jobs"]], []
    for name, file, old, new in BAD_FIXES:
        p = fix.Proposal(root_cause="", why_these_tests_fail="", confidence="low", review_notes="",
                         edits=[fix.Edit(file=file, old_text=old, new_text=new)])
        logs, why, _ = fix.apply_and_run("selftest", 0, p, "rtl", head_dir)
        why = why or fix.judge(jobs, head_pass, logs) or "ACCEPTED"
        rows.append(f"<tr><td>{E(name)}</td><td class='{'no' if why == 'ACCEPTED' else 'ok'}'>"
                    f"{'accepted' if why == 'ACCEPTED' else 'rejected'}</td><td><pre>{E(why[:330])}</pre></td></tr>")
    return ("<h2>Gate self-test</h2><p class='sub'>Four deliberately wrong fixes for the MAC saturation bug, written by "
            "hand and pushed through the same gate as the model's proposals. All four should be rejected.</p>"
            f"<table><tr><th>Wrong fix</th><th>Gate</th><th>Reason given back</th></tr>{''.join(rows)}</table>")


def main():
    tri = json.loads((REPORT / "triage.json").read_text())
    fx = REPORT / "fixes.json"
    fixes = {r["n"]: r for r in json.loads(fx.read_text())["results"]} if fx.exists() else {}
    fixes = {n: r for n, r in fixes.items()                      # ignore fixes from an older run
             if n <= len(tri["clusters"]) and tri["clusters"][n - 1]["culprit"] == r["culprit"]}
    head_dir = sim.snapshot(tri["head"])
    head_pass = {j: sim.passed(sim.run(tri["head"], *j)) for j in fix.JOBS}
    subjects = {l[:40]: l[41:] for l in sim.git("log", "--format=%H %s").splitlines()}
    causes = [c for c in tri["clusters"] if c["culprit"]]
    real = sum(len(c["jobs"]) for c in tri["clusters"])
    transient = sum(i["retry"] == "pass" for i in tri["infra"])
    tiles = [(tri["jobs"], "jobs in the nightly"), (tri["failed"], "reported failed"),
             (transient, "farm failures, pass on retry"), (real, "real failures"), (len(causes), "root-cause commits")]
    if fixes:
        local = sum(r["accepted"] and r["tier"] != "claude" for r in fixes.values())
        if any(a["tier"] != "claude" for r in fixes.values() for a in r["attempts"]) or local:
            tiles.append((local, "fixed by a local model"))
        left = fix.combined(list(fixes.values()), head_dir)
        tiles += [(sum(r["accepted"] for r in fixes.values()), "fixes passed the gate"),
                  ("n/a" if left is None else left, "failing with all fixes applied")]
    cards = []
    for n, c in enumerate(tri["clusters"], 1):
        if not c["culprit"]:
            continue
        steps, verdict = cluster_html(n, c, fixes.get(n), subjects)
        cards.append(f'<details class="cl"{" open" if n == 1 else ""}><summary>#{n} {E(c["subject"])} '
                     f'<small>&nbsp;{len(c["jobs"])} failures · {E(c["category"])} · {verdict}</small></summary>'
                     f'<ol class="steps">{"".join(steps)}</ol></details>')
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Triage trace {tri['head'][:8]}</title>
<style>{CSS}</style></head><body><main>
<h1>Regression triage trace</h1>
<p class="sub">Nightly at <code>{tri['head'][:8]}</code>, last good <code>{tri['last_good'][:8]}</code>,
{tri['commits_in_range']} commits in range. Synthetic design with seeded bugs.</p>
<div class="funnel">{"".join(f'<div class="tile"><b>{v}</b><span>{E(t)}</span></div>' for v, t in tiles)}</div>
<div class="legend"><span><span class="tag in">observed</span>from logs</span>
<span><span class="tag exp">experiment</span>deterministic rerun, no model</span>
<span><span class="tag llm">model</span>LLM output</span>
<span><span class="tag gate">gate</span>simulation decides</span></div>
<h2>Root causes</h2>{"".join(cards)}
{gate_selftest(tri, head_dir, head_pass) if fixes else ""}
<p class="sub" style="margin-top:30px">Stages 0-2 used {tri['extra_sims']} extra simulations in {tri['seconds']} s.
Each model proposal is checked by rerunning all {len(fix.JOBS)} jobs.</p>
</main></body></html>"""
    (REPORT / "trace.html").write_text(page)
    print(f"wrote {(REPORT / 'trace.html').relative_to(sim.ROOT)}")


if __name__ == "__main__":
    main()
