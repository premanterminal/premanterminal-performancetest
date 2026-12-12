#!/usr/bin/env python3
"""Generate README screenshots (HTML report, PDF pages, terminal run) from SAMPLE data.

Requires:  pip install playwright pymupdf   and   playwright install chromium
(pypdfium2 is used instead of pymupdf when only that is installed.)
"""
import html, importlib.util, io, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"


def load_tool():
    # The file name has hyphens, so load it by path. It must be registered in sys.modules
    # first, otherwise @dataclass fails.
    spec = importlib.util.spec_from_file_location("ptperf_main", ROOT / "premanterminal-performancetest.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ptperf_main"] = mod
    spec.loader.exec_module(mod)
    return mod


ANSI = re.compile(r"\x1b\[([0-9;]*)m")
CLS = {"1": "b", "2": "d", "31": "red", "32": "green", "33": "yellow", "34": "blue", "35": "magenta",
       "36": "cyan", "90": "gray", "97": "white"}


def ansi_to_html(text):
    out, open_spans, pos = [], 0, 0
    for m in ANSI.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        pos = m.end()
        for code in (m.group(1) or "0").split(";"):
            if code in ("0", ""):
                out.append("</span>" * open_spans)
                open_spans = 0
            elif code in CLS:
                out.append(f'<span class="{CLS[code]}">')
                open_spans += 1
    out.append(html.escape(text[pos:]) + "</span>" * open_spans)
    return "".join(out)


TERM_PAGE = """<html><body style="margin:0;background:#0b1020"><div style="margin:18px;border-radius:12px;background:#0f172a;
box-shadow:0 10px 40px #000a;overflow:hidden;width:1060px"><div style="background:#1e293b;padding:9px 14px;display:flex;gap:7px;align-items:center">
<i style="width:12px;height:12px;border-radius:50%;background:#ef4444"></i><i style="width:12px;height:12px;border-radius:50%;background:#f59e0b"></i>
<i style="width:12px;height:12px;border-radius:50%;background:#22c55e"></i><span style="color:#94a3b8;font:12px monospace;margin-left:10px">
premanterminal-performancetest --ui-demo</span></div><pre style="margin:0;padding:16px 18px;color:#e2e8f0;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre">@@TERM@@</pre></div>
<style>.b{font-weight:700}.d{opacity:.6}.red{color:#f87171}.green{color:#4ade80}.yellow{color:#fbbf24}.blue{color:#60a5fa}.magenta{color:#e879f9}.cyan{color:#22d3ee}.gray{color:#94a3b8}.white{color:#fff}</style></body></html>"""


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Missing playwright. Run: pip install playwright pymupdf && playwright install chromium")
    OUT.mkdir(parents=True, exist_ok=True)
    mod = load_tool()
    data = mod.ReportBuilder.build_demo_data()
    tmp = Path(tempfile.mkdtemp(prefix="ptperf-shots-"))
    builder = mod.ReportBuilder()
    html_path = builder.build_html(data, tmp / "demo_summary.html")
    pdf_path = builder.build_pdf(data, tmp / "demo_summary.pdf")
    env = dict(os.environ, PTPERF_FORCE_COLOR="1")
    term = subprocess.run([sys.executable, str(ROOT / "premanterminal-performancetest.py"), "--ui-demo"],
                          capture_output=True, text=True, env=env, encoding="utf-8").stdout
    term_html = tmp / "terminal.html"
    term_html.write_text(TERM_PAGE.replace("@@TERM@@", ansi_to_html(term)), encoding="utf-8")
    created = []
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            sys.exit(f"Chromium not available ({exc}). Run: playwright install chromium")
        for scheme, name, full in (("light", "report-html-full.png", True), ("light", "report-html-summary.png", False),
                                   ("dark", "report-html-dark.png", False)):
            page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2, color_scheme=scheme)
            page.goto(html_path.as_uri())
            page.screenshot(path=str(OUT / name), full_page=full)
            created.append(OUT / name)
            page.close()
        page = browser.new_page(viewport={"width": 1100, "height": 700}, device_scale_factor=2)
        page.goto(term_html.as_uri())
        page.locator("div").first.screenshot(path=str(OUT / "terminal-run.png"))
        created.append(OUT / "terminal-run.png")
        browser.close()
    if pdf_path:
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(str(pdf_path))
            for i in (0, 1):
                doc[i].get_pixmap(dpi=150).save(str(OUT / f"report-pdf-page-{i + 1}.png"))
                created.append(OUT / f"report-pdf-page-{i + 1}.png")
        except ImportError:
            try:
                import pypdfium2 as pdfium
                pdf = pdfium.PdfDocument(str(pdf_path))
                for i in (0, 1):
                    pdf[i].render(scale=150 / 72).to_pil().save(OUT / f"report-pdf-page-{i + 1}.png")
                    created.append(OUT / f"report-pdf-page-{i + 1}.png")
            except ImportError:
                print("Skipping PDF screenshots: pip install pymupdf")
    else:
        print("Skipping PDF screenshots: pip install reportlab")
    for p in created:
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
