"""Build docs/regression-triage-explainer.pdf. Run: python3 docs/build_explainer.py"""
from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle,
                                PageBreak, CondPageBreak, Flowable, KeepTogether, NextPageTemplate, ListFlowable, ListItem)
from reportlab.platypus.tableofcontents import TableOfContents

OUT = Path(__file__).resolve().parent / "regression-triage-explainer.pdf"
F = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("Sans", F + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Bold", F + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("Sans-It", F + "DejaVuSans-Oblique.ttf"))
pdfmetrics.registerFont(TTFont("Mono", F + "DejaVuSansMono.ttf"))
pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans-It", boldItalic="Sans-Bold")

INK = colors.HexColor("#191919"); MUTE = colors.HexColor("#666666"); LINE = colors.HexColor("#d9dde3")
PANEL = colors.HexColor("#f4f6f8"); BLUE = colors.HexColor("#257de0"); ORANGE = colors.HexColor("#f47230")
GOOD = colors.HexColor("#17804d"); BAD = colors.HexColor("#c0392b"); VIOLET = colors.HexColor("#6a4ce2")
EXP = colors.HexColor("#1d6fa5")

ss = dict(
    body=ParagraphStyle("body", fontName="Sans", fontSize=9.6, leading=14, textColor=INK, spaceAfter=6, alignment=TA_LEFT),
    h1=ParagraphStyle("h1", fontName="Sans-Bold", fontSize=17, leading=22, textColor=INK, spaceBefore=4, spaceAfter=10),
    h2=ParagraphStyle("h2", fontName="Sans-Bold", fontSize=12, leading=16, textColor=INK, spaceBefore=10, spaceAfter=5, keepWithNext=1),
    small=ParagraphStyle("small", fontName="Sans", fontSize=8.2, leading=11.5, textColor=MUTE, spaceAfter=4),
    cell=ParagraphStyle("cell", fontName="Sans", fontSize=8.4, leading=11.2, textColor=INK),
    cellb=ParagraphStyle("cellb", fontName="Sans-Bold", fontSize=8.4, leading=11.2, textColor=INK),
    box=ParagraphStyle("box", fontName="Sans", fontSize=9.3, leading=13.5, textColor=INK, spaceAfter=3),
    caption=ParagraphStyle("cap", fontName="Sans-It", fontSize=8.2, leading=11, textColor=MUTE, spaceBefore=2, spaceAfter=10),
)
B = ss["body"]
W = A4[0] - 40 * mm


def P(t, s="body"): return Paragraph(t, ss[s])
def code(t): return f'<font name="Mono" size="8.6">{t}</font>'


def H1(t):
    p = Paragraph(t, ss["h1"]); p.toc = (0, t); return p


def H2(t):
    p = Paragraph(t, ss["h2"]); p.toc = (1, t); return p


def bullets(items, style="body"):
    return ListFlowable([ListItem(Paragraph(i, ss[style]), leftIndent=12, value="•") for i in items],
                        bulletType="bullet", start="•", leftIndent=12, bulletFontName="Sans", bulletFontSize=8)


def table(rows, widths, head=True, zebra=False):
    data = [[c if isinstance(c, Flowable) else Paragraph(str(c), ss["cellb" if head and r == 0 else "cell"])
             for c in row] for r, row in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if head else 0)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
          ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
          ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), PANEL), ("LINEBELOW", (0, 0), (-1, 0), 0.8, MUTE)]
    t.setStyle(TableStyle(st))
    return t


def callout(title, paras, color=BLUE):
    inner = [Paragraph(f"<b>{title}</b>", ss["box"])] + [Paragraph(p, ss["box"]) for p in paras]
    t = Table([[inner]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PANEL), ("LINEBEFORE", (0, 0), (0, -1), 3, color),
                           ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                           ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return KeepTogether([t, Spacer(1, 8)])


# ------------------------------------------------------------------ figures
class Fig(Flowable):
    def __init__(self, h, draw):
        super().__init__(); self.h, self.draw_fn = h, draw

    def wrap(self, aw, ah): return W, self.h

    def draw(self): self.draw_fn(self.canv)


def box(c, x, y, w, h, title, sub="", fill=PANEL, stroke=MUTE, tcol=INK, size=8.6):
    c.setFillColor(fill); c.setStrokeColor(stroke); c.setLineWidth(0.8)
    c.roundRect(x, y, w, h, 4, fill=1, stroke=1)
    c.setFillColor(tcol); c.setFont("Sans-Bold", size)
    c.drawCentredString(x + w / 2, y + h - 13, title)
    c.setFont("Sans", 7.4); c.setFillColor(MUTE if tcol == INK else tcol)
    for i, line in enumerate(sub.split("\n") if sub else []):
        c.drawCentredString(x + w / 2, y + h - 25 - i * 9.5, line)


def arrow(c, x1, y1, x2, y2, col=MUTE):
    import math
    c.setStrokeColor(col); c.setFillColor(col); c.setLineWidth(1.1)
    c.line(x1, y1, x2, y2)
    a = math.atan2(y2 - y1, x2 - x1); s = 5
    p = c.beginPath(); p.moveTo(x2, y2)
    p.lineTo(x2 - s * math.cos(a - 0.45), y2 - s * math.sin(a - 0.45))
    p.lineTo(x2 - s * math.cos(a + 0.45), y2 - s * math.sin(a + 0.45)); p.close()
    c.drawPath(p, fill=1, stroke=0)


def fig_nightly(c):
    xs = [0, 99, 198, 297, 398]; w, h, y = 84, 62, 8
    items = [("Engineers", "commit changes\nduring the day"), ("Nightly run", "all tests x seeds\non the newest code"),
             ("Results", "pass / fail per job\n+ one log each"), ("Triage", "what matters,\nwhy, who, what fix"),
             ("Fix", "change merged;\nnext nightly checks")]
    for i, (x, (t, s)) in enumerate(zip(xs, items)):
        box(c, x, y, w, h, t, s, fill=colors.HexColor("#fdf0e9") if t == "Triage" else PANEL,
            stroke=ORANGE if t == "Triage" else MUTE)
        if i < 4:
            arrow(c, x + w + 2, y + h / 2, xs[i + 1] - 2, y + h / 2)
    c.setFont("Sans-It", 7.4); c.setFillColor(ORANGE)
    c.drawCentredString(xs[3] + w / 2, y - 1 - 7, "this project")


def fig_pipeline(c):
    w, h, y = 86, 84, 22
    xs = [0, 99, 198, 297, 396]
    stages = [("Stage 0", "Real or farm?", "log patterns +\nretry once", EXP),
              ("Stage 1", "How many causes?", "bisect each failure\nover the commits", EXP),
              ("Stage 2", "Which line?", "compare waveforms\nrank changed hunks", EXP),
              ("Stage 3", "What fix?", "a model proposes\nsearch/replace edits", VIOLET),
              ("Gate", "Keep the fix?", "rerun every job;\nsimulation decides", GOOD)]
    for i, (x, (s, q, d, col)) in enumerate(zip(xs, stages)):
        c.setFillColor(colors.white); c.setStrokeColor(col); c.setLineWidth(1.2)
        c.roundRect(x, y, w, h, 4, fill=1, stroke=1)
        c.setFillColor(col); c.roundRect(x, y + h - 17, w, 17, 4, fill=1, stroke=0)
        c.rect(x, y + h - 17, w, 6, fill=1, stroke=0)
        c.setFillColor(colors.white); c.setFont("Sans-Bold", 8.4); c.drawCentredString(x + w / 2, y + h - 12.5, s)
        c.setFillColor(INK); c.setFont("Sans-Bold", 7.8); c.drawCentredString(x + w / 2, y + h - 32, q)
        c.setFont("Sans", 7.4); c.setFillColor(MUTE)
        for k, line in enumerate(d.split("\n")):
            c.drawCentredString(x + w / 2, y + h - 48 - k * 10, line)
        if i < 4:
            arrow(c, x + w + 1, y + h / 2, xs[i + 1] - 1, y + h / 2)
    # retry loop from gate back to stage 3
    c.setStrokeColor(BAD); c.setLineWidth(1); c.setDash(3, 2)
    c.line(xs[4] + w / 2, y, xs[4] + w / 2, y - 12); c.line(xs[4] + w / 2, y - 12, xs[3] + w / 2, y - 12)
    c.setDash()
    arrow(c, xs[3] + w / 2, y - 12, xs[3] + w / 2, y - 1, BAD)
    c.setFont("Sans", 7.2); c.setFillColor(BAD)
    c.drawRightString(xs[4] + w, y - 21, "rejected: reason goes back to the model; 3 tries, then the next model")
    c.setFillColor(MUTE); c.setFont("Sans-It", 7.2)
    c.drawString(0, y + h + 8, "blue: deterministic experiments, no AI     violet: language model     green: simulation decides")


def fig_bisect(c):
    shas = ["last good", "c1", "c2", "c3", "c4", "c5", "c6", "c7", "HEAD"]
    bad_from = 4
    x0, dx, y = 12, 56, 70
    for i, s in enumerate(shas):
        x = x0 + i * dx
        if i:
            c.setStrokeColor(LINE); c.setLineWidth(2); c.line(x - dx + 9, y, x - 9, y)
        bad = i >= bad_from
        c.setFillColor(BAD if bad else GOOD); c.circle(x, y, 8, fill=1, stroke=0)
        c.setFillColor(colors.white); c.setFont("Sans-Bold", 7.4)
        c.drawCentredString(x, y - 2.6, "F" if bad else "P")
        c.setFillColor(INK); c.setFont("Sans", 7.4); c.drawCentredString(x, y + 14, s)
    order = [(0, "1"), (4, "2"), (2, "3"), (3, "4")]
    for idx, n in order:
        x = x0 + idx * dx
        c.setStrokeColor(VIOLET); c.setLineWidth(1); c.circle(x, y, 11, fill=0, stroke=1)
        c.setFillColor(VIOLET); c.setFont("Sans-Bold", 7.4); c.drawCentredString(x, y - 26, f"run {n}")
    c.setFillColor(INK); c.setFont("Sans", 7.6)
    c.drawString(x0 - 6, 18, "HEAD is known to fail. Run 1 confirms the last good commit passes; runs 2-4 halve the range each time.")
    c.drawString(x0 - 6, 6, "Result: c4 is the first-bad commit. 8 commits need about 3 runs; 1,000 commits would need about 10.")
    x = x0 + bad_from * dx
    c.setStrokeColor(BAD); c.setDash(2, 2); c.line(x - dx / 2, y - 34, x - dx / 2, y + 26); c.setDash()


def fig_gate(c):
    # model -> apply -> compile -> rerun -> judge ; reject loop
    y, h, w = 50, 44, 84
    xs = [0, 99, 198, 297, 398]
    items = [("Model", "root cause +\nedits", VIOLET), ("Apply edits", "to a copy;\nonly rtl/ or tb/", MUTE),
             ("Compile", "does it build?", MUTE), ("Rerun all jobs", "250-260 jobs", MUTE), ("Judge", "two rules\n(below)", GOOD)]
    for i, (x, (t, s, col)) in enumerate(zip(xs, items)):
        box(c, x, y, w, h, t, s, fill=colors.white, stroke=col)
        if i < 4:
            arrow(c, x + w + 1, y + h / 2, xs[i + 1] - 1, y + h / 2)
    c.setStrokeColor(BAD); c.setDash(3, 2); c.setLineWidth(1)
    c.line(xs[4] + w / 2, y + h, xs[4] + w / 2, y + h + 14); c.line(xs[4] + w / 2, y + h + 14, w / 2, y + h + 14)
    c.setDash(); arrow(c, w / 2, y + h + 14, w / 2, y + h + 1, BAD)
    c.setFont("Sans", 7.2); c.setFillColor(BAD)
    c.drawCentredString(241, y + h + 18, "reject: compile error or failing jobs are sent back as feedback")
    c.setFillColor(GOOD); c.setFont("Sans-Bold", 7.6)
    c.drawString(0, 30, "Accept only if:  (1) every failing job in this cluster now passes,")
    c.drawString(64, 19, "(2) every other job gives the same pass/fail result as before the fix.")
    c.setFillColor(MUTE); c.setFont("Sans-It", 7.2)
    c.drawString(0, 4, "An accepted fix is a candidate for a human reviewer, never an automatic merge.")


def fig_funnel(c):
    rows = [(260, "jobs in the nightly"), (156, "reported failed"), (146, "real failures after stage 0"),
            (4, "root-cause commits after stage 1"), (4, "fixes accepted by the gate"), (0, "jobs failing with all 4 fixes applied")]
    lx, bx, bw = 0, 175, 260
    for i, (v, t) in enumerate(rows):
        y = 112 - i * 20
        c.setFillColor(INK); c.setFont("Sans", 8); c.drawString(lx, y + 3, t)
        wv = max(2, bw * v / 260)
        c.setFillColor(BLUE); c.roundRect(bx, y, wv, 12, 2, fill=1, stroke=0)
        c.setFillColor(INK); c.setFont("Sans-Bold", 8); c.drawString(bx + wv + 5, y + 3, str(v))


def fig_bench(c):
    classes = [("easy", 6, 5, 6), ("subtle", 4, 3, 4), ("noisy", 4, 3, 4), ("multifile", 3, 1, 3),
               ("trap", 4, 3, 4), ("testbench", 5, 2, 5)]
    c.translate(0, 26)
    lx, bx, unit = 0, 95, 46
    top = 178
    c.setFont("Sans", 7.4); c.setFillColor(MUTE)
    for k in range(0, 7):
        x = bx + k * unit
        c.setStrokeColor(LINE); c.setLineWidth(0.4); c.line(x, 6, x, top + 6)
        c.drawCentredString(x, -4, str(k))
    c.drawCentredString(bx + 3 * unit, -16, "bugs fixed (accepted and sound)")
    for i, (name, n, small, big) in enumerate(classes):
        y = top - i * 29
        c.setFillColor(INK); c.setFont("Sans-Bold", 8); c.drawString(lx, y - 4, name)
        c.setFont("Sans", 7.2); c.setFillColor(MUTE); c.drawString(lx, y - 14, f"{n} bugs")
        c.setStrokeColor(MUTE); c.setDash(2, 2); c.setLineWidth(0.8)
        c.line(bx + n * unit, y - 17, bx + n * unit, y + 6); c.setDash()
        for j, (v, col) in enumerate([(big, BLUE), (small, ORANGE)]):
            yy = y - j * 11
            c.setFillColor(col); c.roundRect(bx, yy - 5, max(2, v * unit) - 1, 9, 2, fill=1, stroke=0)
            c.setFillColor(INK); c.setFont("Sans", 7.2); c.drawString(bx + v * unit + 3, yy - 3, str(v))
    lgx = bx
    for j, (t, col) in enumerate([("Qwen 4 35B-A3B (26 of 26)", BLUE), ("qwen3.5 9B (17 of 26)", ORANGE)]):
        c.setFillColor(col); c.roundRect(lgx + j * 150, top + 22, 10, 8, 2, fill=1, stroke=0)
        c.setFillColor(INK); c.setFont("Sans", 7.6); c.drawString(lgx + j * 150 + 14, top + 23, t)
    c.setFillColor(MUTE); c.setFont("Sans-It", 7.2); c.drawString(lgx + 290, top + 23, "dashed line: class size")


def fig_evidence(c):
    w, h = 112, 52
    ev = [("Culprit diff", "the change that broke it"), ("Ranked hunks", "with waveform evidence"),
          ("Earliest diverging", "signals and times"), ("Failing log", "shortest repro"), ("Source at HEAD", "editable area only")]
    for i, (t, s) in enumerate(ev):
        x = (i % 3) * 122; y = 64 - (i // 3) * 58
        box(c, x, y, w, h, t, s, fill=PANEL, stroke=EXP)
    box(c, 382, 34, 82, 82, "Model", "returns:\nroot cause\nwhy tests fail\nconfidence\nedits\nreview notes",
        fill=colors.white, stroke=VIOLET)
    arrow(c, 362, 75, 380, 75)


# ------------------------------------------------------------------ document
class Doc(BaseDocTemplate):
    def __init__(self, path):
        super().__init__(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm,
                         bottomMargin=18 * mm, title="Autonomous Regression Triage: an explainer",
                         author="", subject="What the project is for, how it works, what it has shown")
        fr = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f")
        self.addPageTemplates([PageTemplate("cover", [fr], onPage=lambda c, d: None),
                               PageTemplate("body", [fr], onPage=self.decor)])

    def decor(self, c, d):
        c.saveState(); c.setFont("Sans", 7.5); c.setFillColor(MUTE)
        c.drawString(20 * mm, 10 * mm, "Autonomous Regression Triage: an explainer")
        c.drawRightString(A4[0] - 20 * mm, 10 * mm, str(d.page)); c.restoreState()

    def afterFlowable(self, f):
        if hasattr(f, "toc"):
            lvl, text = f.toc
            key = f"h{id(f)}"
            self.canv.bookmarkPage(key); self.canv.addOutlineEntry(text, key, level=lvl)
            self.notify("TOCEntry", (lvl, text, self.page, key))


S = []
# ---------------- cover
S += [Spacer(1, 50 * mm),
      Paragraph("Autonomous Regression Triage", ParagraphStyle("t", fontName="Sans-Bold", fontSize=26, leading=32, textColor=INK)),
      Spacer(1, 6),
      Paragraph("What the problem is, how the prototype attacks it, and what it has and has not shown yet",
                ParagraphStyle("st", fontName="Sans", fontSize=13, leading=18, textColor=MUTE)),
      Spacer(1, 18),
      Paragraph("An explainer written for readers who are new to chip verification. It starts from the basics "
                "(what a design, a test and a bug are), builds up to the morning-after problem every chip team "
                "has, and then walks through the approach one stage at a time, with the numbers from the runs "
                "made so far and an honest list of what is still unproven.", B),
      Spacer(1, 60 * mm),
      Paragraph("Status as of 22 December 2026. All results are from deliberately planted bugs, on two synthetic designs and one open-source processor core.", ss["small"]),
      NextPageTemplate("body"), PageBreak()]

toc = TableOfContents()
toc.levelStyles = [ParagraphStyle("t0", fontName="Sans-Bold", fontSize=10, leading=16, leftIndent=0),
                   ParagraphStyle("t1", fontName="Sans", fontSize=9, leading=13, leftIndent=14, textColor=MUTE)]
S += [Paragraph("Contents", ss["h1"]), toc, PageBreak()]

# ---------------- 1
S += [H1("1. The short version"),
      P("Every night, a chip design team reruns thousands of automated tests against the newest version of its design. "
        "In the morning some of those tests have failed. Before anyone can fix anything, somebody has to work out which "
        "failures are real, how many separate mistakes they represent, which change caused each one, which line is wrong, "
        "and how to fix it. That job is called <b>triage</b>. Today it is done mostly by hand, by experienced engineers, "
        "and it eats a large part of their morning, every morning."),
      P("This project builds a pipeline that does triage automatically. It is organised around one idea: <b>answer every "
        "question with an experiment whose result can be checked</b>. The first three questions (is the failure real, "
        "which change caused it, which line) are answered by rerunning tests in controlled ways, with no AI involved. "
        "Only the last question, what the fix should be, is handed to a language model, and the model's answer is never "
        "trusted on its own: the fix is applied to a copy of the design and every test is rerun. The fix is kept only if "
        "the tests agree."),
      P("The model step is designed to try small models running on the team's own machines first, and to call a large "
        "commercial model only when the small one fails. That keeps the design source on-site and makes the team less "
        "dependent on any one AI vendor."),
      callout("Where it stands", [
          "On a small demonstration design with four planted bugs, the pipeline turned 156 failed tests into 4 root causes, "
          "pointed at the right line for the 3 design bugs and at the checker for the fourth, and produced 4 fixes that the tests accepted, all from a model running on a "
          "local computer.",
          "On a harder benchmark of 26 planted bugs, a 35-billion-parameter open model running locally fixed all 26; a "
          "9-billion-parameter model fixed 17. Every fix the gate accepted also passed a second, stricter check it had "
          "never seen.",
          "On 8 harder cases (overlapping bugs, a bug that comes back, flaky tests) the same local model resolved all 8, the last "
          "only when given a second turn to answer. Without the triage evidence it fixed 22 of the 26.",
          "The frontier model (Claude) fixed all 26 and resolved all 8 as well, about seventy times faster. On these bugs "
          "the local model matches it on fixes; the benchmark is too easy to show how far apart they are.",
          "Ported to PicoRV32, an open-source processor core of 3,049 lines, the pipeline blamed the right change and line for all 15 "
          "planted bugs, and the same local model fixed all 15 at the first attempt (8.8).",
          "None of this has yet been run on a customer's design, a commercial simulator or a real compute farm. Section 9 "
          "lists what the results do not show."]),
      PageBreak()]

# ---------------- 2
S += [H1("2. Background: how a chip design is checked"),
      P("This section introduces the handful of ideas the rest of the document depends on. Readers who already work in "
        "verification can skip to Section 4."),
      H2("2.1 The design is code"),
      P("Modern digital chips are not drawn by hand. Engineers describe the hardware's behaviour in a <b>hardware "
        "description language</b>, most often Verilog or SystemVerilog. This description is called <b>RTL</b> "
        "(register-transfer level): it says what values are held in storage elements (registers) and how they are "
        "computed from one clock tick to the next. Tools later turn RTL into actual transistors."),
      P("A design is built from <b>modules</b>, each a block with inputs and outputs. The demonstration design used here "
        "has three under one top level: a <b>FIFO</b> (a first-in, first-out queue that buffers data between two parts of the chip), a "
        "<b>MAC</b> (multiply-accumulate unit, the basic arithmetic block of AI accelerators) and an <b>arbiter</b> "
        "(which decides, when several requesters want a shared resource at once, whose turn it is). The design being "
        "tested is called the <b>DUT</b>, the design under test."),
      H2("2.2 Simulation and the testbench"),
      P("Because building a chip costs millions and takes months, the RTL is exercised in software first. A "
        "<b>simulator</b> runs the RTL clock tick by clock tick, computing every signal's value. Commercial simulators "
        "include Synopsys VCS, Cadence Xcelium and Siemens Questa; this project uses the open-source Icarus Verilog."),
      P("The design does not test itself. Around it sits a <b>testbench</b>: more code that feeds the design inputs and "
        "checks its outputs. A testbench typically has:"),
      bullets(["<b>Stimulus</b>: the inputs, often random within rules (random packet lengths, random gaps between "
               "requests) so that many situations are covered without writing each one by hand.",
               "<b>A reference model</b>: a simple, obviously-correct description of what the design should do.",
               "<b>A scoreboard</b>: compares each output of the design with what the reference model predicts, and "
               "reports a mismatch as an error.",
               "<b>Assertions</b>: rules that must always hold, checked every cycle, for example 'the FIFO never "
               "accepts data when it is full'."]),
      P("A test run ends with a verdict printed in its log: TEST PASSED, or an ERROR line describing the first thing that "
        "went wrong and when."),
      H2("2.3 Tests, seeds and the nightly regression"),
      P("A <b>test</b> is one scenario, for example 'fill the FIFO and drain it' or 'hammer the arbiter with requests from "
        "all four requesters'. Because the stimulus is random, each test is run with several <b>seeds</b>. A seed fixes "
        "the random choices, so the same test with the same seed always does exactly the same thing. That makes every "
        "failure reproducible, which the whole approach depends on. Different seeds explore different situations."),
      P("Running every test with every seed is a <b>regression</b>; each (test, seed) pair is one <b>job</b>. Teams run "
        "a full regression every night on the newest code: the <b>nightly</b>. The demonstration design has 13 tests "
        "x 20 seeds = 260 jobs; the benchmark design has 25 tests x 10 seeds = 250. A real project runs tens of thousands "
        "of jobs for hours on a shared compute cluster (the <b>farm</b>)."),
      H2("2.4 Version history"),
      P("All design and testbench code lives in a version control system (git). Each change an engineer saves is a "
        "<b>commit</b>, with an author and a message. The commit that last produced a fully passing nightly is the "
        "<b>last good</b> commit; the newest is <b>HEAD</b>. If tonight's nightly fails and last night's passed, the "
        "cause must be in one of the commits in between. Those commits are the suspects."),
      H2("2.5 Waveforms"),
      P("A simulator can record every signal's value over time into a file called a <b>waveform</b> (here in VCD format). "
        "Engineers debug by opening two waveforms side by side and looking for the moment where the design started "
        "behaving differently from what it should. It is slow, skilled work."),
      Spacer(1, 4), Fig(80, fig_nightly),
      P("Figure 1. The daily loop. Triage is the step between the nightly's results and a fix.", "caption"),
      PageBreak()]

# ---------------- 3
S += [H1("3. What can go wrong: kinds of failure"),
      P("A failed job does not necessarily mean the design is broken. Triage has to tell these apart, because each needs a "
        "different response and a different person."),
      table([["Kind", "What it means", "Who fixes it", "Handled here?"],
             ["Farm (infrastructure) failure", "The job never really ran: the simulator licence server did not answer, or the "
              "farm killed the job for running too long. Nothing to do with the design.", "Nobody; rerun it", "Yes (stage 0)"],
             ["RTL bug", "The design is wrong: it does something the specification does not allow.", "Design engineer", "Yes"],
             ["Testbench bug", "The design is right but the checker is wrong: it expects the wrong thing.", "Verification engineer", "Yes"],
             ["Flaky failure", "Fails on some runs and not others with the same inputs (timing races, shared resources).", "Either", "Partly (8.6)"],
             ["Pre-existing failure", "Already failing at the last good nightly.", "Either", "Reported, not analysed"]],
            [34 * mm, 80 * mm, 30 * mm, 26 * mm]),
      Spacer(1, 10),
      H2("3.1 The four planted bugs in the demonstration"),
      P("Each bug was written to look like an ordinary, well-meant change, because that is what real bugs look like. The "
        "commit message states the engineer's intent; the bug is a side effect."),
      table([["Commit message", "What actually went wrong", "Kind"],
             ["fifo: register full flag to ease in_ready timing",
              "To make the chip run faster, the 'FIFO is full' signal was delayed by one clock cycle. For that one cycle the FIFO "
              "still says it has room, so it accepts data while full and loses it.", "RTL"],
             ["arb: hold pointer when top requester wins (saves a mux leg)",
              "A small area saving. The arbiter remembers who went last so it can be fair; after this change it stops updating "
              "that memory when requester 3 wins, so the turn order breaks and some requesters starve.", "RTL"],
             ["mac: merge overflow detect into one xor, rename prod to mult",
              "A tidy-up. When a running sum gets too big the MAC should stick at its largest value (saturate), and at its most "
              "negative value when it gets too small. The merged check saturates to the largest positive value in both cases.", "RTL"],
             ["tb: model clear/enable priority per review comment",
              "A change to the testbench's reference model about what should happen when 'clear' and 'enable' arrive together. "
              "The design was right; the new expectation is wrong.", "Testbench"]],
            [52 * mm, 98 * mm, 20 * mm]),
      Spacer(1, 8),
      callout("Why these are realistic", [
          "None of these changes is obviously wrong when read. Each fails only in particular situations (a full FIFO, "
          "requester 3 winning, a negative overflow), which is why random tests with many seeds are needed to catch them, "
          "and why the resulting failures are scattered across many tests and seeds."], ORANGE),
      PageBreak()]

# ---------------- 4
S += [H1("4. The problem: the morning after"),
      P("Here is what the demonstration nightly looked like when it finished, before any triage:"),
      bullets(["<b>156 of 260 jobs failed.</b>",
               "23 of the failures carried farm error messages (licence or run-limit). Some of those jobs would have passed; "
               "others were hiding a real design failure behind the farm error.",
               "The remaining failures were spread over 11 of the 13 tests, many seeds, and four different error messages.",
               "Eight commits had landed since the last good nightly, from five authors."]),
      P("Triage has to turn that into a short list of actions. It amounts to four questions:"),
      table([["#", "Question", "Why it is hard by hand"],
             ["0", "Is this failure real, or did the farm fail?", "Farm errors and design errors can appear in the same log; a job "
              "killed by the farm may also have been about to fail for real."],
             ["1", "How many separate causes are there, and which commit caused each?", "Hundreds of failures, a handful of "
              "causes. Rerunning each failure on each suspect commit by hand is too slow, so engineers guess from error text."],
             ["2", "Which line in that commit is wrong?", "A commit can change many lines; the failure may appear long after, "
              "and far from, the faulty line."],
             ["3", "What is the fix, and is it really correct?", "A plausible fix can make the failing tests pass while breaking "
              "something else, or by weakening the checker."]],
            [8 * mm, 62 * mm, 100 * mm]),
      Spacer(1, 10),
      H2("4.1 Why the usual shortcut fails"),
      P("The common shortcut is to group failures by their error message: same message, same cause. The demonstration "
        "shows why that is unreliable. The table compares error messages (rows) with the true causes (columns) found later."),
      table([["First error message", "FIFO bug", "Arbiter bug", "MAC bug", "Testbench bug"],
             [code("fifo overflow: push accepted"), "30", "", "", ""],
             [code("acc mismatch: exp=.. got=.."), "32", "", "24", "12"],
             [code("grant order mismatch"), "", "20", "", ""],
             [code("starvation: req[..] waited"), "", "28", "", ""]],
            [70 * mm, 25 * mm, 25 * mm, 25 * mm, 25 * mm]),
      Spacer(1, 6),
      P("One message, 'acc mismatch', covers three different causes; one cause, the FIFO bug, shows up under two different "
        "messages. 68 of the 146 real failures sit in a message group that mixes causes. Grouping by message would have "
        "merged three bugs into one and split two others in two. The reason is simple: an error message reports where the "
        "damage was <i>noticed</i>, usually at the scoreboard at the end of the pipeline, not where it was <i>caused</i>."),
      callout("The core difficulty", [
          "Symptoms are cheap to see and misleading. Causes are expensive to find. Triage is the work of getting from one "
          "to the other, and it is done under time pressure every morning, by the people whose time is scarcest."], BAD),
      PageBreak()]

# ---------------- 5
S += [H1("5. The approach in five principles"),
      table([["Principle", "What it means in practice"],
             ["1. Run experiments, do not guess from text",
              "Every answer comes from rerunning simulations in a controlled way: retry a farm failure, rerun a test on an older "
              "commit, record and compare waveforms. Each answer can be checked by rerunning the same command."],
             ["2. Deterministic first, model last",
              "Stages 0 to 2 use no AI at all. Their answers are exact and repeatable. A language model is used only where "
              "judgment is genuinely needed: writing the fix."],
             ["3. Simulation is the judge",
              "The model's fix is a proposal. It is accepted only if a full rerun of the nightly agrees, under rules written so "
              "that hiding the symptom does not pass (Section 6.5)."],
             ["4. A human still decides",
              "An accepted fix arrives as a candidate with its evidence, the model's explanation and notes on what simulation "
              "cannot check (timing, chip area). It is never merged automatically."],
             ["5. Smallest capable model first",
              "Try a small open model running on the team's own computer first; escalate to a larger or commercial model only "
              "if the gate rejects. Most of the work stays on-site, and no single vendor is essential."]],
            [52 * mm, 118 * mm]),
      Spacer(1, 12),
      Fig(150, fig_pipeline),
      P("Figure 2. The pipeline. Four questions, four stages, and a gate that decides whether a proposed fix is kept.", "caption"),
      PageBreak()]

# ---------------- 6
S += [H1("6. How each stage works"),
      H2("6.1 Stage 0: real failure or farm failure?"),
      P("A simulation that runs to completion always prints its own end marker, whatever its verdict. A log with no end "
        "marker that matches a known farm pattern (licence checkout failure, run-limit kill) is classed as a farm failure. "
        "Each one is retried once. If the retry passes, the failure was purely the farm's. If it fails, the farm error was "
        "hiding a real failure, which goes on to stage 1 like any other."),
      P("<b>In the demonstration:</b> all 23 injected farm failures were found, with no false alarms. 10 passed on retry. "
        "The other 13 turned out to be real design failures that a person might have dismissed as farm noise."),
      H2("6.2 Stage 1: how many causes, and which commit?"),
      P("For each real failure, the pipeline asks: on which commit did this exact test and seed first start failing? Since "
        "a test with a fixed seed is reproducible, this can be answered by <b>bisection</b>, the same idea as finding a word "
        "in a dictionary by opening it in the middle. Run the failing job on the commit halfway between last good and HEAD. "
        "If it fails there, the cause is in the first half; if it passes, the second. Repeat."),
      Fig(108, fig_bisect),
      P("Figure 3. Bisection over eight suspect commits. P = the job passes on that commit, F = it fails.", "caption"),
      P("Failures that land on the same first-bad commit form one <b>cluster</b>: one cause. The commit's files then give "
        "the category: changes only under the design folder make it an RTL cluster; only under the testbench folder, a "
        "testbench cluster."),
      P("<b>In the demonstration:</b> 146 real failures became 4 clusters (62, 48, 24 and 12 failures), one per planted bug, "
        "each with the right category. As a check built independently of the history, each bug was also applied alone "
        "to the clean design and every failing job rerun: all 146 failures were attributed to a bug that really causes them."),
      H2("6.3 Stage 2: which line?"),
      P("The culprit commit is now known, but it may change several places. Stage 2 takes the shortest failing job in the "
        "cluster and runs it twice with waveform recording on: once on the culprit commit, once on the commit just before "
        "it (which passes). It then compares every design signal between the two runs and finds the ones that differ "
        "<i>earliest</i>. The cause must come before its effects, so the earliest differences are closest to the bug."),
      P("Each changed block of the commit (a <b>hunk</b>) is then ranked by whether it assigns or reads one of those "
        "early-diverging signals, and how early. The hunk that drives the earliest difference is ranked first."),
      P("<b>Example (arbiter bug):</b> of 59 design signals compared, 4 differ before the failure. The first is "
        f"{code('u_arb.last')}, the arbiter's memory of who went last, at 65 ns; the test fails at 85 ns. The hunk that "
        f"assigns {code('last')} is ranked first. It is the buggy line."),
      P("<b>Testbench bugs show up here too:</b> for the testbench cluster, no design signal differs at all between the two "
        "runs. The design behaved identically and only the verdict changed, so the checker is what changed."),
      P("<b>In the demonstration:</b> the buggy line was in the first-ranked hunk for all 3 design-bug clusters. For the "
        "testbench bug no design signal differed, which correctly says the checker changed; its 2 hunks are left unranked."),
      H2("6.4 Stage 3: proposing a fix"),
      P("For each cluster, a language model receives an evidence packet assembled by the earlier stages, plus the current "
        "source of the files it is allowed to change. It must reply in a fixed structure: what the root cause is, why these "
        "tests fail, how confident it is, exact search-and-replace edits, and notes for the human reviewer."),
      Fig(126, fig_evidence),
      P("Figure 4. What the model sees and what it must return.", "caption"),
      P("The instructions ask the model to keep the purpose of the culprit commit where possible (if it was a timing "
        "improvement, correct the mistake rather than throw the improvement away) and to say in its review notes anything "
        "simulation cannot check, such as effects on timing or chip area."),
      H2("6.5 The gate: deciding whether to keep a fix"),
      Fig(124, fig_gate),
      P("Figure 5. The gate. Rejected fixes go back to the model with the reason.", "caption"),
      P("The two acceptance rules close the obvious ways to cheat:"),
      bullets(["<b>Every failure in the cluster must pass.</b> A fix that helps some seeds but not others is rejected.",
               "<b>No other job may change result.</b> A fix that breaks something else is rejected. So is a fix that "
               "accidentally hides a different bug's failures: jobs that were failing for other reasons must keep failing.",
               "<b>Edits are confined by category.</b> For an RTL bug, only design files may change; for a testbench bug, only "
               "testbench files. A design bug cannot be 'fixed' by loosening the checker that caught it."]),
      P("If the gate rejects, the compile error or a sample of the failing jobs is sent back to the model, which gets "
        "three attempts in total. If all three are rejected, the cluster moves to the next, more capable model, which starts "
        "with a fresh conversation."),
      P("Four further checks sit behind those rules, each added after an audit found a way round them:"),
      bullets(["<b>A testbench fix must not check less.</b> Small bugs are planted in the design one at a time. Any test that "
               "caught one before the fix must still catch it. Four hand-written fixes that simply switched off the failing "
               "check passed the gate's two rules; all four are rejected by this one.",
               "<b>A flaky test must not get worse.</b> A test that fails at random cannot be judged run by run, so its failure "
               "rate is measured with and without the fix.",
               "<b>Fixes accepted side by side are tested together.</b> Two fixes can each pass alone and still clash.",
               "<b>Bugs that block each other are fixed as a set.</b> If fix A cannot pass until B is fixed and B has no fix "
               "yet, A is applied provisionally, B is attempted on top, and the pair is kept only if it passes together."]),
      callout("Testing the gate itself", [
          "A gate that accepts wrong fixes is worse than none, so it was tested with four deliberately wrong fixes for the "
          "MAC bug, written by hand. All four were rejected, each for the right reason:",
          "Editing the testbench to silence an RTL bug: rejected, edit outside the allowed folder. "
          "A fix with a syntax error: rejected, does not compile. "
          "A plausible but wrong saturation value: rejected, 24 of 24 cluster failures still fail. "
          "A fix that solves the cluster but breaks other behaviour: rejected, 29 other jobs changed result."], GOOD),
      PageBreak()]

# ---------------- 7
S += [H1("7. Which model writes the fix"),
      P("A <b>language model</b> is the kind of AI behind chat assistants. Two kinds matter here:"),
      bullets(["<b>Frontier models</b> (for example Anthropic's Claude) are the most capable. They run in the vendor's data "
               "centre: using one means sending the design source over the internet and paying per use.",
               "<b>Open-weight models</b> can be downloaded and run on the team's own hardware. Nothing leaves the building "
               "and there is no per-use fee, but they are smaller and generally less capable. Their size is measured in "
               "<b>parameters</b> (billions, written B)."]),
      P("The pipeline is built to use them in <b>tiers</b>, cheapest first:"),
      table([["Tier", "Model", "Where it runs", "Role"],
             ["1", "qwen3.5 9B (9 billion parameters)", "Local computer", "Small and fast; first try"],
             ["2", "Qwen 4 35B-A3B (35 billion parameters, about 3 billion active per word)", "Local computer", "Mid-size; tried if tier 1 is rejected"],
             ["3", "Claude Opus 5.5", "Anthropic's API", "Frontier; only if both local tiers are rejected"]],
            [12 * mm, 70 * mm, 32 * mm, 56 * mm]),
      Spacer(1, 8),
      P("The question this design is meant to answer is the one that matters for cost and independence: <b>how much of "
        "the work actually needs the frontier model?</b> If small local models can handle most clusters, with the gate "
        "guaranteeing that whatever they produce is checked, the expensive external model is needed only for the "
        "residue, and the flow keeps working if the external service is unavailable."),
      P("A <b>router</b> can also drop a tier before it is tried: when frontier models are switched off, when the question "
        "will not fit in a local model's context window, or when that model has rarely fixed bugs of this kind before. "
        "Replayed on the 26 benchmark bugs, the last rule saved nothing: 26 bugs are too few to learn which ones the small "
        "model will miss. The simple rule, try the cheapest and escalate on rejection, did as well."),
      P("A model's answer is measured in <b>tokens</b> (roughly, word pieces). Two limits matter later: the <b>context "
        "window</b> (how much text the model can hold at once, question and answer together) and the <b>output budget</b> "
        "(how many tokens it may write). The Qwen models used here 'think' before answering, and the thinking counts "
        "against both."),
      PageBreak()]

# ---------------- 8
S += [H1("8. The evidence so far"),
      H2("8.1 The demonstration design"),
      Fig(124, fig_funnel),
      P("Figure 6. The demonstration nightly from raw results to fixes.", "caption"),
      P("Stages 0 to 2 needed 615 extra simulations and under 2 seconds on this small design (1,491 simulations since the "
        "flaky-test reruns of section 8.6 were added). Stage 3 was run twice with "
        "different tiers:"),
      table([["Tiers", "Result"],
             ["Qwen 4 35B, then Claude", "Qwen 4 fixed all 4 clusters on the first attempt; Claude was never called. With all four "
              "fixes applied together, 0 of 260 jobs fail. About 20 minutes on a CPU."],
             ["qwen3.5 9B, then Qwen 4 35B, then Claude", "The 9B model fixed 1, Qwen 4 fixed 2, Claude fixed the last 1 (after the "
              "local server stalled). With all four together, 0 of 260 jobs fail."]],
            [52 * mm, 118 * mm]),
      Spacer(1, 6),
      P("The demonstration proved the pipeline works end to end, but it is too easy to tell models apart: a mid-size "
        "local model solved everything on its first try. A harder test was needed."),
      H2("8.2 A harder benchmark"),
      P("The benchmark design is larger: a packet-processing pipeline with buffers, a FIFO, a per-packet MAC, a checksum "
        "(CRC) unit, a register block with interrupts and counters, a timer and an arbiter: 8 modules, about 470 lines, "
        "with a testbench of 25 tests and cycle-accurate reference models. 26 bugs were written for it, each planted in "
        "its own version history surrounded by harmless commits, so that one bug's result is never confused by another's."),
      table([["Class", "Bugs", "What makes it hard", "Example"],
             ["easy", "6", "One changed block; undoing the commit works.", "CRC unit stops resetting between packets."],
             ["subtle", "4", "As few as 3 of 250 jobs fail, or the right fix is not simply undoing the commit.", "Clearing an interrupt in the same cycle as a new one loses the new one."],
             ["noisy", "4", "One wrong line hidden inside a 4-7 block refactor.", "A buffer rewritten as a three-state machine, with one wrong line among the changes."],
             ["multifile", "3", "The bug or its fix spans two files.", "The timer's reload value moved from a port to a register; the change spans two files."],
             ["trap", "4", "Undoing the commit is rejected (it also fixed something), does not compile (later work depends on it), or the real bug is outside the commit.", "A commit fixes a register readback and breaks the timer; reverting brings the readback bug back."],
             ["testbench", "5", "The checker is wrong; the design is right.", "Reference model computes the CRC in the wrong bit order."]],
            [20 * mm, 13 * mm, 72 * mm, 65 * mm]),
      Spacer(1, 6),
      P("Before any model was run, every bug was validated: the triage stages blame the planted commit, a hand-written "
        "reference fix passes the gate, and for every trap bug a plain revert really does fail."),
      H2("8.3 Accepted is not the same as correct"),
      P("A gate that runs 250 jobs can be passed by a fix that only fits those 250 jobs, in the same way that a student can "
        "memorise the answers to a practice exam. So every accepted fix is checked a second time on things the gate never "
        "saw, and only then counted as <b>sound</b>:"),
      bullets(["It must pass 250 <b>held-out</b> jobs: the same tests with ten seeds the gate never used.",
               "For testbench fixes, the repaired checker must still catch real design bugs. Every known design bug that applies (18 of them) is planted "
               "under it, and it must judge every job exactly as the reference testbench does. A checker 'fixed' by making it "
               "more lenient fails this."]),
      H2("8.4 Results"),
      Fig(240, fig_bench),
      P("Figure 7. Fixes accepted by the gate and confirmed sound, by bug class. Both models ran on a local computer.", "caption"),
      table([["", "Claude Opus 5.5 (frontier)", "Qwen 4 35B-A3B (local)", "qwen3.5 9B (local)"],
             ["Bugs fixed (of 26)", "26", "26", "17"],
             ["Fixes accepted but not sound", "0", "0", "0"],
             ["Fixed on the first attempt", "26 of 26", "26 of 26", "16 of 17"],
             ["Main failure mode", "none", "none left after the context fix (8.5)", "ran out of room before finishing an answer"],
             ["Model time for a full run", "4 minutes (vendor's servers)", "about 5.8 hours (CPU)", "about 5.3 hours (CPU)"]],
            [42 * mm, 40 * mm, 44 * mm, 44 * mm]),
      Spacer(1, 6),
      P("What the results say:"),
      bullets(["<b>The gate and the stricter check agreed every time.</b> No fix that the gate accepted turned out to be unsound. "
               "That is the property that makes it safe to let a cheaper model try first.",
               "<b>Size matters most on the hard classes.</b> On easy, subtle, noisy and trap bugs the two models are close. On "
               "multi-file bugs (1 vs 3) and testbench bugs (2 vs 5) the larger model is clearly better.",
               "<b>The larger local model handled every class,</b> including the traps where simply undoing the culprit is wrong.",
               "<b>With the triage evidence, the local model matches the frontier model on fixes.</b> The frontier model's "
               "advantage here is speed: about 9 seconds a bug against 10 minutes on this CPU. Both are at the ceiling, so "
               "these 26 bugs cannot show how far apart the two are on harder work."]),
      CondPageBreak(70 * mm), H2("8.5 What was learned along the way"), bullets(["<b>The context window was the real limit.</b> Qwen 4 first fixed 23 of 26. The other three either stopped "
               "at the length limit or timed out. Raising only the context window, from 16k to 32k tokens, fixed all three on the "
               "first attempt. A misleading error message had pointed at the output budget instead; it has been corrected.",
               "<b>The small model's failures are genuine.</b> The same context increase did not rescue the 9B model: in a rerun "
               "of its nine unfixed bugs, it fixed none: four still ran out of room, one had all three fixes rejected, and four "
               "gave no complete answer within the hour.",
               "<b>Infrastructure details change results.</b> The same 9B model on an older version of the model server did "
               "noticeably worse. Comparisons must hold the serving software fixed.",
               "<b>Local hardware is the bottleneck.</b> On the CPU a full 26-bug run takes 5 to 6 hours. On the graphics card "
               "it is roughly ten times faster, but the card was crashing under load until it was reseated; it has since held "
               "for about 50 minutes of load, and the newer model server still needs a driver upgrade to use it."]),
      CondPageBreak(90 * mm), H2("8.6 Harder nights"),
      P("The 26 bugs each get a history of their own. Real nights are messier, so eight more cases were built, each breaking "
        "one assumption the pipeline made. They are scored end to end: with every accepted fix applied together, do the "
        "nightly and the held-out seeds pass?"),
      table([["Case", "What goes wrong", "Qwen 4"],
             ["Two bugs, separate tests", "Nothing: a control case.", "resolved"],
             ["Two bugs breaking the same jobs", "Fixing one leaves jobs failing because of the other.", "resolved"],
             ["A design bug and a testbench bug in the same jobs", "As above, with fixes on opposite sides.", "resolved, only with a finish turn (8.7)"],
             ["A later bug hidden behind an earlier one", "Fixing the earlier bug leaves nearly every job failing.", "resolved"],
             ["A bug removed, then brought back", "Bisection blames the first commit, whose change is gone.", "resolved"],
             ["A flaky test and no bug", "A harmless commit gets blamed.", "nothing blamed (no model call)"],
             ["A flaky test plus a real bug (2 cases)", "Random results make the gate reject a right fix.", "both resolved"]],
            [56 * mm, 76 * mm, 38 * mm]),
      Spacer(1, 6),
      P("At first only the control case could be solved, even by a scripted model that always gave the right answer: the limit was "
        "the pipeline. Three changes made all eight solvable:"),
      bullets(["<b>Fixes in rounds.</b> Once one fix is accepted, rejected groups are tried again on top of it.",
               "<b>Bugs that come back.</b> If the blamed change is no longer in the newest code, the search restarts from the "
               "commit that removed it.",
               "<b>Flaky tests.</b> Failures are rerun, and a flaky test counts as failing only after eight failures in a row. "
               "The price is about three times as many simulations. A fix that breaks a flaky test outright is rejected, and so "
               "is one that makes it fail clearly more often (6.5)."]),
      P("In the design-plus-testbench case Qwen 4 first found the design fix, which cannot pass alone, but ran out of output on "
        "the testbench bug, even with double the output limit. A rerun with the finish turn of section 8.7 resolved it. "
        "Rerun with the further checks of 6.5 in place, the result was the same: unresolved without the finish turn, resolved with it. "
        "With the evidence and the finish turn switched on, one run of the 26 bugs fixed all 26 at the first attempt."),
      P("Claude resolved 7 of the 8 at first. In the eighth, two fixes were accepted side by side that could not be applied "
        "together, which is what the 'tested together' check of section 6.5 was then added to catch. With the checks in place "
        "Claude resolved all 8."),
      CondPageBreak(80 * mm), H2("8.7 What the triage evidence is worth"),
      P("In a <b>blind</b> run the model is told only which tests failed, their errors, one log and the source. It does not get the "
        "guilty commit, its changes, the ranked lines or the waveforms."),
      table([["Qwen 4 on the 26 bugs", "With triage evidence", "Blind"],
             ["Bugs fixed, 8,192-token output limit", "26 (3 after the context fix in 8.5)", "11"],
             ["Bugs fixed after rerunning failures at 16,384", "not needed", "13"],
             ["Bugs fixed after a further rerun with a finish turn", "not needed", "22"],
             ["Wrong proposals the gate had to reject", "0", "15"],
             ["Output tokens on 13 fixed both ways, no finish turn", "about 24,000", "about 85,000"]],
            [70 * mm, 60 * mm, 40 * mm]),
      Spacer(1, 6),
      P("Without help, every blind failure ran out of room without proposing a fix. The model reasons before it answers, and that "
        "reasoning counts against the limit: in these cases the reasoning never ended. In one saved case the model had named the "
        "right line early, then kept re-checking other suspects until it was cut off."),
      P("A <b>finish turn</b> tests that reading: when the model runs out of room while reasoning, it is handed its reasoning back, "
        "told to stop reasoning, and asked for its answer. Rerunning the 13 failures with it fixed 9 more, 8 of them through a finish "
        "turn. Of the 4 still unfixed, 3 used all their attempts on wrong fixes that the gate rejected, and 1 ran out of room even in "
        "the finish turn."),
      P("So the gap in bugs fixed is 26 against 22, not 26 against 13: most of the earlier gap was a model that would not stop "
        "deliberating. What the evidence still buys here is the last four bugs, no wrong proposals instead of fifteen, and under a "
        "third of the output. The blind figure is the best of three runs, which flatters it slightly."),
      CondPageBreak(80 * mm), H2("8.8 On a real open-source design"),
      P("Everything above runs on designs of a few hundred lines written for this project. To see what breaks on a real one, the "
        "pipeline was pointed at <b>PicoRV32</b>, a widely used open-source RISC-V processor: 3,049 lines, eight modules, running real "
        "programs. The nightly is 48 tests on 10 seeds each (45 instruction tests, two C programs and a full firmware image); the "
        "seed changes the timing of the memory bus and of interrupts. A test takes about a second, a thousand times longer than on "
        "the small designs."),
      P("The processor's source was used unchanged. Its testbench had to be adapted (about 350 lines) so that it takes a test name "
        "and a seed and reports errors in the form the pipeline reads. The pipeline itself needed four small changes, none of "
        "them to the method: finding signals when several modules share one file, letting a simulation load program images, "
        "tolerating garbage printed by a broken processor, and settings for how many simulations run at once."),
      table([["Step", "Result on 15 planted bugs"],
             ["Stages 0 to 2", "All 15: farm failures set aside, the right change blamed, the right line ranked first (once among "
              "seven changed places). 4 to 12 minutes each; about an hour for each of the 3 bugs that fail every job."],
             ["Stage 3, hand-written fix", "All 15 accepted and correct on 480 unseen jobs. Checking a design fix takes about 4 "
              "minutes; a testbench fix 30 to 40, nearly all of it the planted-bug check."],
             ["Stage 3, Qwen 4 on this machine", "All 15 fixed at the first attempt, all correct on the unseen jobs, no wrong "
              "proposals. 3.0 hours of model time; nothing left the machine."],
             ["Stage 3, Claude", "Not run on these bugs."]],
            [50 * mm, 120 * mm]),
      Spacer(1, 6),
      P("What the real design showed that the small ones could not:"),
      bullets(["<b>Reading, not writing, is now the cost.</b> The whole design is sent with every request: about 39,000 tokens, "
               "more than the window the local model used before, so the window was doubled. A bug takes 7 to 26 minutes of "
               "model time, almost all spent reading. A design ten times larger will not fit at all; the request must be cut "
               "down to the modules around the suspect line, which is not built.",
               "<b>Bugs in a processor fail on every seed.</b> A search over 233 one-word changes found none that failed on some "
               "seeds only without also breaking nearly everything. Varying bus timing does not make such bugs intermittent.",
               "<b>Some bugs are invisible.</b> Four of the first candidate bugs failed no test. The pipeline cannot triage what "
               "the tests do not catch.",
               "<b>A testbench bug can change the design's behaviour.</b> On the small designs, 'no design signal differs' "
               "marked a checker bug. Here a bug in the testbench's memory changes 189 of 421 design signals.",
               "<b>The planted-bug check is the expensive one.</b> At the earlier settings it would take hours per fix; it was cut "
               "to 32 planted bugs on two seeds per test."]),
      P("This is still a kind test: one bug per history, bugs planted by the project, and the model is shown the culprit change. "
        "It shows the method and a local model carry over to a real core of this size, not how they do on a customer's block."),
      PageBreak()]

# ---------------- 9
S += [H1("9. What this does not show yet"),
      P("The results are encouraging but come from a setting built to be tractable. These are the gaps, roughly in order "
        "of importance."),
      table([["Gap", "Why it matters"],
             ["Planted bugs, small designs", "Every bug was planted for this project, by the same author who wrote the "
              "checks. The one real design is a 3,049-line open-source core; production blocks are orders of magnitude larger, "
              "and real bugs were not designed to be findable."],
             ["The whole design is sent to the model", "It fits for PicoRV32 only with a doubled window. Larger designs need the "
              "request cut down to the relevant modules. Not built."],
             ["The model is handed the culprit", "Stage 3 starts with the exact commit and ranked lines. That is the point of the "
              "pipeline, but it also makes the fix step easier than open-ended debugging: without it Qwen 4 fixed 22 of 26, and only with a second turn that forces an answer (8.7)."],
             ["The benchmark does not separate the models", "Claude and the larger local model both fix all 26 bugs and resolve "
              "all 8 harder cases, and Claude does so even without the triage evidence. 'How much needs the frontier model?' "
              "is answered 'nothing' here only because the bugs are easy for it."],
             ["Recovery from a rejection is rare so far", "Both models have fixed bugs after simulation rejected an earlier "
              "attempt, but only in the harder settings (blind runs, overlapping bugs). With evidence, every fix on the 26 "
              "was a first attempt, so the retry loop is lightly exercised."],
             ["The testbench check uses simple planted bugs", "One operator or constant changed on one line. A checker loosened "
              "in a way none of them exercises would still pass."],
             ["Mostly simple histories", "Masking and reappearing bugs are covered by only a handful of cases (8.6). Merge commits and "
              "nights with many bugs at once are not covered."],
             ["Only one kind of flaky test", "The handling in 8.6 was tested on one test that fails at random on about a quarter of its runs. "
              "Rarer flips could still mislead bisection."],
             ["Cost at scale", "Bisecting every failure cost 615 short simulations on the demonstration, 1,491 with flaky-test reruns. With hour-long real simulations, only a "
              "representative per group would be bisected and the rest confirmed with two runs each. Not built yet."],
             ["Localisation looks only inside the commit", "If a commit exposes a bug that lives elsewhere, stage 2 cannot point "
              "at it. One trap bug is built this way: a deeper FIFO exposes an old pointer-width bug elsewhere. The larger model fixed it; the smaller did not."],
             ["Passing simulation is not sign-off", "An accepted fix is consistent with the jobs that were run. It says nothing "
              "about timing, area, power or behaviour the tests do not exercise. A human review remains essential."],
             ["Tests use stand-ins for the model", "79 automated tests cover triage, the fix loop, the router, the gate's rules, the benchmark's scoring, "
              "the trace page and the model clients. The clients are tested against a fake server, so a change in a real "
              "server's behaviour would show only in a real run."],
             ["Open-source simulator, fake farm", "Icarus Verilog instead of a commercial simulator; farm failures are injected by "
              "a script, not observed on a real cluster."]],
            [50 * mm, 120 * mm]),
      PageBreak()]

# ---------------- 10
S += [H1("10. What comes next"),
      table([["Step", "What it would establish"],
             ["Harder benchmark bugs", "Bugs that the frontier model fixes and the local model does not, or that neither fixes: "
              "without them the benchmark cannot say what the frontier model is needed for."],
             ["Upgrade the GPU driver and rerun on the graphics card", "Full benchmark runs in under an hour instead of five, "
              "so more models and settings can be compared."],
             ["Give the router more history", "The router exists, but its track-record rule needs far more than 26 bugs before "
              "it can skip a model safely."],
             ["Claude on the PicoRV32 bugs, and harder ones", "The frontier baseline on the real core, and bugs there that need the "
              "design understood, not only the changed line read."],
             ["A pilot on a real design", "A slice of a real block with its own testbench and history, run against a commercial "
              "simulator: the first measurement that means something outside this project."],
             ["Head-to-head on held-out tasks", "Compare the tiered pipeline, with frontier models switched off, against the "
              "team's current workflow on tasks neither side has seen."]],
            [62 * mm, 108 * mm]),
      Spacer(1, 12),
      callout("The essence, in one paragraph", [
          "Triage is a search for causes hidden behind misleading symptoms. The project's bet is that most of that search can "
          "be done by cheap, exact experiments (retry, bisect, compare waveforms), that a language model is useful for the "
          "one step that needs judgment (writing the fix), and that the model can be a small local one most of the time, "
          "provided a simulation gate checks every fix before a human sees it. On synthetic designs and one open-source core the bet has held up. "
          "Whether it holds on real designs is the next thing to find out."]),
      PageBreak()]

# ---------------- appendix
gl = [("Arbiter", "Circuit that decides which of several requesters gets a shared resource next."),
      ("Assertion", "A rule checked every clock cycle during simulation; a violation is reported as an error."),
      ("Bisection", "Finding the first bad commit by repeatedly testing the midpoint of the suspect range."),
      ("Cluster", "A group of failures that share the same first-bad commit, and so the same cause."),
      ("Commit", "One saved change in version control, with an author and a message."),
      ("Context window", "How much text a language model can hold at once, prompt and answer together."),
      ("CRC", "A checksum computed over a packet so corrupted data can be detected."),
      ("DUT", "Design under test: the RTL being simulated."),
      ("FIFO", "First-in, first-out queue that buffers data between two parts of a design."),
      ("Farm", "The shared compute cluster that runs regression jobs."),
      ("Frontier model", "The most capable commercial language models, used through the vendor's service."),
      ("Gate", "The rerun-everything check that decides whether a proposed fix is accepted."),
      ("HEAD", "The newest commit; the one the nightly ran on."),
      ("Held-out jobs", "Tests with seeds the gate never used; a second check against fixes that only fit the gate's jobs."),
      ("Hunk", "One contiguous block of changed lines within a commit."),
      ("Job", "One test run with one seed."),
      ("Last good", "The most recent commit whose nightly passed."),
      ("MAC", "Multiply-accumulate unit: multiplies two numbers and adds the result to a running sum."),
      ("Nightly", "The full regression run every night on the newest code."),
      ("Open-weight model", "A language model whose weights can be downloaded and run on one's own hardware."),
      ("Regression", "Running every test with every seed to check nothing has broken."),
      ("RTL", "Register-transfer level: the code description of a chip's logic, written in Verilog or similar."),
      ("Saturation", "Clamping a value at its maximum or minimum instead of letting it wrap around."),
      ("Scoreboard", "Testbench part that compares the design's outputs with the reference model's predictions."),
      ("Seed", "Number that fixes a test's random choices, making a run exactly reproducible."),
      ("Sound", "Accepted by the gate and also passing the held-out jobs (and, for testbench fixes, the checker-strength test)."),
      ("Testbench", "The code around the design that drives inputs and checks outputs."),
      ("Token", "A word piece; the unit language models read and write in."),
      ("Waveform (VCD)", "A recording of every signal's value over time during a simulation.")]
S += [H1("Appendix A. Glossary"), table([["Term", "Meaning"]] + [[f"<b>{a}</b>", b] for a, b in gl], [36 * mm, 134 * mm]),
      PageBreak(),
      H1("Appendix B. Where things are in the project"),
      table([["Path", "What it is"],
             [code("design/"), "Demonstration design (FIFO, MAC, arbiter) and its testbench."],
             [code("triage/history.py"), "Builds the demonstration's version history with the four planted bugs."],
             [code("triage/regress.py"), "Runs the nightly and injects farm failures."],
             [code("triage/triage.py"), "Stages 0-2."],
             [code("triage/fix.py"), "Stage 3, the gate and the checks behind it; model tiers."],
             [code("triage/router.py"), "Decides which model tiers a cluster is sent to."],
             [code("triage/score.py"), "Checks the triage output against the truth for the demonstration."],
             [code("triage/trace.py"), "Writes a single HTML page tracing one run, including the gate self-test."],
             [code("bench/design/"), "Benchmark design and its 25-test testbench."],
             [code("bench/scenarios.py"), "The 26 benchmark bugs, the 8 harder cases and their reference fixes."],
             [code("bench/bench.py"), "Builds, runs and reports the benchmark."],
             [code("tests/"), "Automated tests of the pipeline; no model needed."],
             [code("run_demo.sh"), "Runs the demonstration end to end."]],
            [48 * mm, 122 * mm]),
      Spacer(1, 8),
      P("Typical commands:", "body"),
      P(code("./run_demo.sh --fix") + "  demonstration, stages 0-3", "small"),
      P(code("python3 triage/fix.py --tiers qwen4:35b-a3b,claude") + "  local model first, frontier only on rejection", "small"),
      P(code("python3 bench/bench.py run --tier qwen4:35b-a3b") + "  one model against all 26 benchmark bugs", "small"),
      P(code("python3 -m pytest tests") + "  the automated tests, about 4 minutes", "small"),
      P(code("python3 bench/bench.py report") + "  writes bench/build/report.md", "small")]

doc = Doc(OUT)
doc.multiBuild(S)
print("wrote", OUT)
