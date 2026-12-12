#!/usr/bin/env python3
"""Generate assets/demo.svg (animated terminal simulation) and assets/architecture.svg.
Pure SMIL animation, no JavaScript, no external fonts: it animates inside a GitHub README <img>."""
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
W, H, T = 1000, 580, 34.0          # canvas and loop length in seconds
FONT = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
COL = dict(cyan="#22d3ee", green="#4ade80", yellow="#fbbf24", red="#f87171", magenta="#e879f9",
           blue="#60a5fa", gray="#94a3b8", white="#f1f5f9", bg="#0f172a")
LINE_H, Y0 = 19.5, 66


def window(t0, t1=None):
    """Opacity animation: visible from t0 to t1 (None = until the loop ends), looping every T seconds."""
    kt = [0.0, t0 / T]
    vals = [0, 1]
    if t1 is not None and t1 < T:
        kt.append(t1 / T)
        vals.append(0)
    if kt[-1] < 1.0:
        kt.append(1.0)
        vals.append(vals[-1])
    ks = ";".join(f"{k:.4f}" for k in kt)
    vs = ";".join(str(v) for v in vals)
    return (f'<animate attributeName="opacity" dur="{T}s" repeatCount="indefinite" calcMode="discrete" '
            f'keyTimes="{ks}" values="{vs}"/>')


def text(x, y, s, color="white", bold=False, size=12, anchor="start"):
    w = ' font-weight="700"' if bold else ""
    return (f'<text x="{x}" y="{y}" fill="{COL.get(color, color)}" font-size="{size}"{w} '
            f'text-anchor="{anchor}" xml:space="preserve">{escape(s)}</text>')


def group(inner, t0, t1=None):
    return f'<g opacity="0">{window(t0, t1)}{inner}</g>'


def bar(x, y, w, t0, t1, color="cyan"):
    ks = f"0;{t0 / T:.4f};{t1 / T:.4f};1"
    return (f'<rect x="{x}" y="{y - 9}" width="{w}" height="9" rx="2" fill="#1e293b"/>'
            f'<rect x="{x}" y="{y - 9}" width="0" height="9" rx="2" fill="{COL[color]}">'
            f'<animate attributeName="width" dur="{T}s" repeatCount="indefinite" keyTimes="{ks}" values="0;0;{w};{w}"/></rect>')


def spinner(x, y):
    return (f'<g transform="translate({x},{y - 4})"><circle r="4.5" fill="none" stroke="{COL["cyan"]}" stroke-width="1.8" '
            f'stroke-dasharray="9 20"><animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="0.8s" '
            f'repeatCount="indefinite"/></circle></g>')


def tag(kind):
    return {"ok": ("[ OK ]", "green"), "warn": ("[WARN]", "yellow"), "fail": ("[FAIL]", "red"),
            "run": ("[RUN ]", "cyan"), "info": ("[INFO]", "cyan")}[kind]


class Term:
    def __init__(self):
        self.parts, self.row = [], 0

    def y(self, row):
        return Y0 + row * LINE_H

    def stamp(self, row, clock, kind, label, detail="", t0=0, t1=None, label_color="white", detail_color="gray", detail_x=340):
        y = self.y(row)
        t, c = tag(kind)
        inner = text(14, y, f"[{clock}]", "blue") + text(92, y, t, c, True) + text(150, y, label, label_color)
        if detail:
            inner += text(detail_x, y, detail, detail_color)
        self.parts.append(group(inner, t0, t1))

    def running(self, row, clock, label, t0, t1, states, bar_color="cyan"):
        """states: list of (detail text) shown evenly across [t0, t1]."""
        y = self.y(row)
        base = text(14, y, f"[{clock}]", "blue") + text(92, y, "[RUN ]", "cyan", True) + spinner(142, y) + text(154, y, label, "white")
        self.parts.append(group(base + bar(330, y, 96, t0, t1), t0, t1))
        n = len(states)
        for i, (pct, det) in enumerate(states):
            a, b = t0 + (t1 - t0) * i / n, t0 + (t1 - t0) * (i + 1) / n
            inner = text(440, y, f"{pct:>3}%", "white", True) + text(478, y, det, "gray")
            self.parts.append(group(inner, a, b))


def build_demo() -> str:
    t = Term()
    P = t.parts
    # ---- terminal window chrome
    P.append(f'<rect x="8" y="8" width="704" height="{H - 16}" rx="12" fill="{COL["bg"]}" stroke="#334155"/>'
             f'<rect x="8" y="8" width="704" height="30" rx="12" fill="#1e293b"/><rect x="8" y="26" width="704" height="12" fill="#1e293b"/>'
             '<circle cx="28" cy="23" r="6" fill="#ef4444"/><circle cx="48" cy="23" r="6" fill="#f59e0b"/><circle cx="68" cy="23" r="6" fill="#22c55e"/>'
             + text(356, 27, "premanterminal-performancetest", "gray", size=12, anchor="middle"))
    # ---- scene 1 (0-3s): typing the command
    cmd = "$ premanterminal-performancetest --mode crawl --target https://example.com --yes"
    y = t.y(0)
    P.append(text(14, y, "$", "green", True) + f'<clipPath id="typed"><rect x="26" y="{y - 14}" width="0" height="20">'
             f'<animate attributeName="width" dur="{T}s" repeatCount="indefinite" keyTimes="0;0.0147;0.0735;1" values="0;0;660;660"/></rect></clipPath>'
             f'<g clip-path="url(#typed)">{text(26, y, cmd[2:], "white")}</g>'
             f'<rect x="26" y="{y - 12}" width="7" height="15" fill="{COL["white"]}"><animate attributeName="opacity" dur="1s" repeatCount="indefinite" values="1;1;0;0"/>'
             f'<animate attributeName="x" dur="{T}s" repeatCount="indefinite" keyTimes="0;0.0147;0.0735;0.0736;1" values="26;26;686;686;686"/></rect>')
    # ---- scene 2 (2.4-3.4s): banner
    top, bot = t.y(2) - 15, t.y(5) - 2
    P.append(group(f'<rect x="12" y="{top}" width="400" height="{bot - top}" rx="6" fill="none" stroke="{COL["cyan"]}" stroke-width="1.6"/>'
                   f'<rect x="16" y="{top + 4}" width="392" height="{bot - top - 8}" rx="4" fill="none" stroke="{COL["magenta"]}" stroke-width=".8" opacity=".7"/>'
                   + text(28, t.y(3) - 2, "P R E M A N T E R M I N A L", "cyan", True, 13)
                   + text(28, t.y(4) + 2, "PERFORMANCE TEST · k6 orchestrator · v1.0.0", "magenta", True, 11.5), 2.6))
    t.stamp(7, "10:42:07", "info", "Authorised testing confirmed (--yes)", t0=3.4)
    t.stamp(8, "10:42:07", "ok", "Checking k6", "k6 v1.4.0", t0=3.7)
    # ---- crawl
    t.running(9, "10:42:08", "Crawling example.com", 4.0, 6.2,
              [(10, "14 URLs found"), (35, "49 URLs found"), (60, "86 URLs found"), (85, "121 URLs found"), (99, "142 URLs found")])
    t.stamp(9, "10:42:10", "ok", "Crawling example.com", "142 URLs · 6 forms · 11 APIs  (00:02)", 6.2, label_color="white", detail_color="green")
    t.running(10, "10:42:10", "Seeding POST data", 6.3, 7.3, [(40, "400/1000 records"), (80, "800/1000 records")])
    t.stamp(10, "10:42:11", "ok", "Seeding POST data", "2 datasets × 1000 records  (00:01)", 7.3, detail_color="green")
    # ---- four tests
    tests = [("baseline", "1/4", 7.7, 11.4, "ok", "p95 212ms · err 0.2% · 118 rps", "10:42:11",
              [(25, "5 VUs · 118 rps · p95 205ms"), (60, "5 VUs · 120 rps · p95 211ms"), (95, "5 VUs · 118 rps · p95 212ms")]),
             ("spike", "2/4", 11.6, 15.3, "warn", "p95 1840ms · err 3.1% · 940 rps", "10:42:15",
              [(25, "60 VUs · 380 rps · p95 640ms"), (60, "200 VUs · 940 rps · p95 2.3s"), (95, "10 VUs · 210 rps · p95 420ms")]),
             ("soak", "3/4", 15.5, 19.2, "ok", "p95 398ms · err 0.1% · 301 rps", "10:42:19",
              [(25, "50 VUs · 300 rps · p95 330ms"), (60, "50 VUs · 301 rps · p95 361ms"), (95, "50 VUs · 301 rps · p95 398ms")]),
             ("stress", "4/4", 19.4, 23.1, "fail", "p95 3420ms · err 9.8% · 612 rps", "10:42:23",
              [(25, "100 VUs · 400 rps · p95 520ms"), (60, "260 VUs · 590 rps · p95 1.4s"), (95, "400 VUs · 612 rps · p95 3.4s")])]
    for i, (name, idx, a, b, kind, det, clk, states) in enumerate(tests):
        row = 12 + i
        t.running(row, clk, f"Test {idx} {name}", a, b, states, bar_color="cyan")
        t.stamp(row, clk, kind, f"Test {idx} {name}", det, b, detail_color={"ok": "green", "warn": "yellow", "fail": "red"}[kind])
    # ---- report
    t.stamp(17, "10:42:27", "ok", "HTML report", "…_summary.html", 23.6, detail_color="gray")
    t.stamp(18, "10:42:28", "ok", "PDF report", "…_summary.pdf", 24.4, detail_color="gray")
    P.append(group(f'<rect x="12" y="{t.y(20) - 15}" width="400" height="{LINE_H * 4 - 4}" rx="8" fill="none" stroke="{COL["magenta"]}" stroke-width="1.4"/>'
                   + text(26, t.y(21) - 4, "Results", "white", True) + text(26, t.y(22) - 4, "Folder : result/example.com-2026-12-December", "gray")
                   + text(26, t.y(23) - 4, "HTML + PDF : …_summary.html / .pdf", "gray"), 25.2))
    P.append(group(text(14, t.y(25), " OVERALL VERDICT: ", "white", True) + text(168, t.y(25), " FAIL ", "red", True, 13)
                   + text(232, t.y(25), "stress test crossed thresholds · exit code 1", "gray"), 26.4))
    # ---- dashboard (right)
    d = [f'<rect x="724" y="8" width="268" height="{H - 16}" rx="12" fill="#111c33" stroke="#334155"/>',
         text(740, 34, "LIVE DASHBOARD", "magenta", True, 12), text(740, 52, "p95 latency (ms)", "gray", size=10.5)]
    # synthetic p95 series across 4 tests
    series = [(0.00, .06, 212), (.06, .24, 212), (.24, .27, 640), (.27, .33, 2300), (.33, .41, 2300), (.41, .45, 420), (.45, .47, 330),
              (.47, .70, 330), (.70, .71, 330), (.71, .76, 520), (.76, .84, 1400), (.84, .92, 2600), (.92, 1.0, 3420)]
    pts = []
    for a, b, v in series:
        for u in (a, b):
            pts.append((u, v))
    cx0, cx1, cy0, cy1, vmax = 740, 976, 200, 68, 3600.0
    poly = " ".join(f"{cx0 + (cx1 - cx0) * u:.1f},{cy0 - (cy0 - cy1) * min(v, vmax) / vmax:.1f}" for u, v in pts)
    lim_y = cy0 - (cy0 - cy1) * 1500 / vmax
    d.append(f'<line x1="{cx0}" y1="{cy0}" x2="{cx1}" y2="{cy0}" stroke="#334155"/><line x1="{cx0}" y1="{lim_y:.1f}" x2="{cx1}" y2="{lim_y:.1f}" '
             f'stroke="{COL["red"]}" stroke-dasharray="4 4" opacity=".7"/>' + text(cx1, lim_y - 4, "limit 1500", "red", size=9, anchor="end"))
    d.append(f'<clipPath id="reveal"><rect x="{cx0}" y="60" width="0" height="150"><animate attributeName="width" dur="{T}s" repeatCount="indefinite" '
             f'keyTimes="0;{7.7 / T:.4f};{23.1 / T:.4f};1" values="0;0;{cx1 - cx0};{cx1 - cx0}"/></rect></clipPath>'
             f'<polyline clip-path="url(#reveal)" points="{poly}" fill="none" stroke="{COL["cyan"]}" stroke-width="2.2" stroke-linejoin="round"/>')
    for name, a, b, colr in (("baseline", 7.7, 11.6, "green"), ("spike", 11.6, 15.5, "yellow"), ("soak", 15.5, 19.4, "green"), ("stress", 19.4, 23.6, "red")):
        d.append(group(text(740, 226, name.upper(), colr, True, 15), a, b))
    kp = [("baseline", 7.7, 11.6, ["5", "118", "212 ms", "0.2%"]), ("spike", 11.6, 15.5, ["200", "940", "1840 ms", "3.1%"]),
          ("soak", 15.5, 19.4, ["50", "301", "398 ms", "0.1%"]), ("stress", 19.4, 23.6, ["400", "612", "3420 ms", "9.8%"])]
    labels = ["Max VUs", "Requests / s", "p95", "Error rate"]
    for name, a, b, vals in kp:
        inner = "".join(text(740, 258 + i * 40, labels[i], "gray", size=10.5) + text(740, 276 + i * 40, v, "white", True, 17) for i, v in enumerate(vals))
        d.append(group(inner, a, b))
    d.append(group(text(740, 440, "Verdict", "gray", size=10.5) + f'<rect x="740" y="448" width="120" height="34" rx="8" fill="{COL["red"]}"/>'
                   + text(800, 471, "FAIL", "white", True, 17, "middle"), 26.4))
    d.append(text(740, 540, "SAMPLE ANIMATION · not real data", "gray", size=9.5))
    P.extend(d)
    body = "\n".join(P)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}" role="img" '
            f'aria-label="Animated terminal simulation of premanterminal-performancetest running crawl, seeding, four k6 tests and report generation">\n'
            f'<!-- Timeline (loop {T}s): 0-3 typing | 2.6 banner | 4-6 crawl | 6.3 seed | 7.7-23.1 baseline, spike, soak, stress | 23.6 reports | 26.4 verdict -->\n'
            f'<rect width="{W}" height="{H}" fill="#020617"/>\n{body}\n</svg>\n')


def build_arch() -> str:
    boxes = [("Target / endpoint files", "URL · endpoints_get.txt · endpoints_post.txt", 30, "#0ea5e9"),
             ("Crawler  ·  Config parser", "links, forms, JS APIs, sitemap, robots", 30, "#8b5cf6"),
             ("Seeder", "dummy POST data (faker / built-in)", 30, "#f59e0b"),
             ("k6 script generator", "baseline · spike · soak · stress", 30, "#10b981"),
             ("k6 runner", "live VUs · req/s · p95 · ETA", 30, "#ef4444"),
             ("result/ folder", "target-YYYY-MM-Month/ · json · log · js", 30, "#0ea5e9"),
             ("HTML + PDF report", "verdicts · charts · findings", 30, "#8b5cf6")]
    w, h, gap, x0, y0 = 200, 74, 30, 24, 70
    parts = []
    for i, (a, b, _, c) in enumerate(boxes):
        x = x0 + i * (w + gap) // 1
        x = x0 + (i % 4) * (w + gap + 12)
        y = y0 + (i // 4) * 150
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#111c33" stroke="{c}" stroke-width="2"/>'
                     + text(x + w / 2, y + 30, a, "white", True, 13, "middle") + text(x + w / 2, y + 52, b, "gray", size=9.5, anchor="middle"))
        parts.append(group("", 0))  # placeholder keeps ids stable
        boxes[i] = (a, b, x, y, c)
    arrows = []
    for i in range(len(boxes) - 1):
        _, _, xa, ya, _ = boxes[i]
        _, _, xb, yb, _ = boxes[i + 1]
        if ya == yb:
            arrows.append(f'<path d="M{xa + w} {ya + h / 2} L{xb - 4} {yb + h / 2}" stroke="{COL["cyan"]}" stroke-width="2" fill="none" marker-end="url(#ah)">'
                          f'<animate attributeName="stroke-dasharray" values="0 12;6 6;12 0" dur="1.6s" repeatCount="indefinite"/></path>')
        else:
            arrows.append(f'<path d="M{xa + w / 2} {ya + h} C{xa + w / 2} {ya + 100} {xb + w / 2} {yb - 50} {xb + w / 2} {yb - 4}" stroke="{COL["cyan"]}" stroke-width="2" fill="none" marker-end="url(#ah)"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 330" width="960" height="330" font-family="{FONT}" role="img" aria-label="Architecture flow">'
            f'<defs><marker id="ah" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="{COL["cyan"]}"/></marker></defs>'
            f'<rect width="960" height="330" fill="#020617" rx="14"/>' + text(24, 36, "premanterminal-performancetest: data flow", "magenta", True, 15)
            + "".join(p for p in parts if "<g opacity" not in p) + "".join(arrows)
            + text(24, 316, "Exit codes: 0 OK · 1 thresholds failed · 2 usage/config error · 3 k6 missing · 130 interrupted", "gray", size=10.5) + "</svg>\n")


if __name__ == "__main__":
    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "assets" / "demo.svg").write_text(build_demo(), encoding="utf-8")
    (ROOT / "assets" / "architecture.svg").write_text(build_arch(), encoding="utf-8")
    for n in ("demo.svg", "architecture.svg"):
        print(n, (ROOT / "assets" / n).stat().st_size // 1024, "KB")
