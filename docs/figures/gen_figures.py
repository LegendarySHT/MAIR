#!/usr/bin/env python3
"""Draw the two MAIR result figures as SVG (no third-party packages).

Reads evaluation/results/summary.csv (D5, five packages x three ASan tiers)
and the RE2 end-to-end log written by test-e2e/re2/run.sh (D4, RE2 under
ASan and TSan).

    python3 docs/figures/gen_figures.py

Writes docs/figures/d5-five-package.svg and docs/figures/d4-re2-e2e.svg.
The numbers are read from the committed artefacts. If the CSV or the log
changes, re-run this script so the pictures follow the table.
"""
import csv
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
CSV_PATH = os.path.join(REPO, "evaluation", "results", "summary.csv")
D4_LOG = os.path.join(REPO, "test-e2e", "re2", "build", "re2-e2e.log")

W, H = 860, 420
FONT = "Segoe UI, Arial, Helvetica, sans-serif"

# Tiers, in the order they are grouped.
TIER_COLORS = {
    "baseline": "#7f8c8d",
    "build": "#f39c12",
    "opt": "#2ecc71",
}
TIER_LABEL = {
    "baseline": "baseline (MAIR unset)",
    "build": "MAIR=build (graph only)",
    "opt": "MAIR=1 (full pipeline)",
}


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=12, fill="#222", anchor="middle", weight="normal"):
    return (
        "<text x=\"%.1f\" y=\"%.1f\" font-family=\"%s\" font-size=\"%s\" "
        "fill=\"%s\" text-anchor=\"%s\" font-weight=\"%s\">%s</text>"
        % (x, y, FONT, size, fill, anchor, weight, esc(s))
    )


def load_d5():
    rows = list(csv.DictReader(open(CSV_PATH)))
    pkg = {}
    for r in rows:
        m = r["mode"]
        if m == "asan-new":
            tier = "baseline"
        elif m == "asan-mair-build":
            tier = "build"
        elif m == "asan-mair-opt":
            tier = "opt"
        else:
            continue
        pkg.setdefault(r["package"], {})[tier] = {
            "mops": int(r["instrumented_mops"]),
            "text": int(r["text_bytes"]),
            "bin": int(r["binary_bytes"]),
        }
    return pkg


def load_d4():
    out = {}
    if not os.path.exists(D4_LOG):
        return out
    pat = re.compile(r"^(asan|tsan)/(baseline|mair-build|mair-opt)\s+instrumented_mops=(\d+)")
    for line in open(D4_LOG):
        m = pat.match(line)
        if m:
            out.setdefault(m.group(1), {})[m.group(2)] = int(m.group(3))
    return out


def y_axis(s, left, right, top_y, ph, ymax, step=8000):
    for i in range(0, ymax + 1, step):
        y = top_y + ph - ph * i / ymax
        s.append(
            "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"%s\" stroke-width=\"1\"/>"
            % (left, y, right, y, "#e6e6e6" if i else "#999")
        )
        s.append(text(left - 6, y + 4, "{:,}".format(i), 11, "#555", anchor="end"))


def header(s, title, sub):
    s.append("<rect width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>")
    s.append(text(W / 2, 24, title, 16, "#111", weight="bold"))
    s.append(text(W / 2, 42, sub, 11, "#555"))


def legend(s, keys, y=52, step=190):
    for i, k in enumerate(keys):
        lx = 78 + i * step
        s.append("<rect x=\"%.1f\" y=\"%d\" width=\"12\" height=\"12\" fill=\"%s\"/>" % (lx, y, TIER_COLORS[k]))
        s.append(text(lx + 18, y + 10, TIER_LABEL[k], 11, "#333", anchor="start"))


def d5_svg(pkg):
    order = ["re2", "sqlite3", "zlib", "lua", "libpng"]
    order = [p for p in order if p in pkg] + [p for p in sorted(pkg) if p not in order]
    tiers = ["baseline", "build", "opt"]
    ymax = 40000
    left, right, top_y, bottom = 78, 20, 76, 64
    pw = W - left - right
    ph = H - top_y - bottom
    slot = pw / len(order)
    bar = slot / 4.4
    gap = 6
    s = ["<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"%d\" height=\"%d\" viewBox=\"0 0 %d %d\">" % (W, H, W, H)]
    header(
        s,
        "D5 five-package sweep (ASan): instrumented check sites",
        "mair-trunk 934f1812, repeats=3, exit_status=0; lower is better",
    )
    y_axis(s, left, W - right, top_y, ph, ymax)
    legend(s, tiers)
    for pi, p in enumerate(order):
        cx = left + slot * pi + slot / 2
        start = cx - (3 * bar + 2 * gap) / 2
        for ti, t in enumerate(tiers):
            v = pkg[p][t]["mops"]
            h = ph * v / ymax
            bx = start + ti * (bar + gap)
            by = top_y + ph - h
            s.append("<rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"%.1f\" fill=\"%s\"/>" % (bx, by, bar, h, TIER_COLORS[t]))
            s.append(text(bx + bar / 2, by - 3, "{:,}".format(v), 9.5, "#333"))
        base = pkg[p]["baseline"]["mops"]
        opt = pkg[p]["opt"]["mops"]
        s.append(text(cx, top_y + ph + 18, p, 12, "#222", weight="bold"))
        s.append(text(cx, top_y + ph + 34, "MAIR=1: %+.1f%%" % ((opt / base - 1) * 100), 10.5, "#2e7d32"))
    s.append("</svg>")
    return "\n".join(s) + "\n"


def d4_svg(d4):
    s = ["<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"%d\" height=\"%d\" viewBox=\"0 0 %d %d\">" % (W, H, W, H)]
    header(
        s,
        "D4 RE2 end to end: instrumented check sites per sanitizer",
        "RUNS=1000, repeats=5, mair-trunk 934f1812; ASan and TSan each three tiers",
    )
    if not d4:
        s.append(text(W / 2, H / 2, "re2-e2e.log not found", 14, "#900"))
        s.append("</svg>")
        return "\n".join(s) + "\n"
    left, right, top_y, bottom = 78, 20, 76, 64
    pw = W - left - right
    ph = H - top_y - bottom
    ymax = 40000
    tiers = [("baseline", "baseline"), ("mair-build", "mair-build"), ("mair-opt", "mair-opt")]
    y_axis(s, left, W - right, top_y, ph, ymax)
    legend(s, ["baseline", "build", "opt"])
    bar = 54
    gap = 14
    for gi, (san, label) in enumerate([("asan", "ASan"), ("tsan", "TSan")]):
        data = d4.get(san, {})
        cx = left + pw * (gi * 2 + 1) / 4
        start = cx - (3 * bar + 2 * gap) / 2
        for ti, (k, _) in enumerate(tiers):
            if k not in data:
                continue
            v = data[k]
            h = ph * v / ymax
            bx = start + ti * (bar + gap)
            by = top_y + ph - h
            colour = TIER_COLORS[{"baseline": "baseline", "mair-build": "build", "mair-opt": "opt"}[k]]
            s.append("<rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"%.1f\" fill=\"%s\"/>" % (bx, by, bar, h, colour))
            s.append(text(bx + bar / 2, by - 4, "{:,}".format(v), 10, "#333"))
        base = data.get("baseline")
        opt = data.get("mair-opt")
        lbl = label
        if base and opt:
            lbl += "   (MAIR=1 vs baseline: %+.1f%%)" % ((opt / base - 1) * 100)
        s.append(text(cx, top_y + ph + 20, lbl, 12, "#222", weight="bold"))
    s.append("</svg>")
    return "\n".join(s) + "\n"


def main():
    pkg = load_d5()
    d4 = load_d4()
    os.makedirs(HERE, exist_ok=True)
    out1 = os.path.join(HERE, "d5-five-package.svg")
    out2 = os.path.join(HERE, "d4-re2-e2e.svg")
    open(out1, "w").write(d5_svg(pkg))
    open(out2, "w").write(d4_svg(d4))
    print("wrote", out1)
    print("wrote", out2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
