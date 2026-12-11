"""Minimal VCD reader and a pass-vs-fail waveform comparison."""
import re


def parse(path):
    """Return ({full_name: (kind, [(time, value), ...])}, end_time)."""
    names, changes, scope, t = {}, {}, [], 0
    with open(path) as f:
        for line in f:
            tok = line.split()
            if not tok:
                continue
            if tok[0] == "$scope":
                scope.append(tok[2])
            elif tok[0] == "$upscope":
                scope.pop()
            elif tok[0] == "$var":
                names.setdefault(tok[3], []).append((".".join(scope + [tok[4]]), tok[1]))
                changes.setdefault(tok[3], [])
            elif tok[0][0] == "#":
                t = int(tok[0][1:])
            elif tok[0][0] in "01xzXZ" and len(tok) == 1:
                changes.get(tok[0][1:], []).append((t, tok[0][0]))
            elif tok[0][0] in "bB" and len(tok) == 2:
                changes.get(tok[1], []).append((t, tok[0][1:].lstrip("0") or "0"))
    sigs = {}
    for ident, aliases in names.items():
        for full, kind in aliases:
            sigs[full] = (kind, changes[ident])
    return sigs, t


def _first_divergence(a, b, tmax):
    """Earliest time <= tmax at which two change lists hold different values."""
    times = sorted({t for t, _ in a} | {t for t, _ in b})
    ia = ib = 0
    va = vb = None
    for t in times:
        if t > tmax:
            break
        while ia < len(a) and a[ia][0] <= t:
            va = a[ia][1]; ia += 1
        while ib < len(b) and b[ib][0] <= t:
            vb = b[ib][1]; ib += 1
        if va != vb:
            return t
    return None


def diverge(good_vcd, bad_vcd, until=None):
    """Compare two runs of the same test and seed. Returns
    ({signal: (time, kind)} for signals present in both that differ, n_common, horizon)."""
    good, tg = parse(good_vcd)
    bad, tb = parse(bad_vcd)
    horizon = min(tg, tb) if until is None else min(tg, tb, until)
    common = sorted(set(good) & set(bad))
    out = {}
    for name in common:
        t = _first_divergence(good[name][1], bad[name][1], horizon)
        if t is not None:
            out[name] = (t, bad[name][0])
    return out, len(common), horizon
