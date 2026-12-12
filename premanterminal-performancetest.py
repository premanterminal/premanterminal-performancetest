#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
#
# PremanTerminal PerformanceTest
# Copyright (C) 2026 PremanTerminal
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
PremanTerminal PerformanceTest
==============================
Cross-platform CLI that orchestrates performance tests (baseline, spike, soak, stress)
with k6: crawl a target or use your own GET/POST endpoint lists, seed dummy POST data,
run the tests with a RapidScan-style live UI and build one HTML + PDF report.

Only test systems you own or have written permission to test.
License: GPL-3.0-or-later (see LICENSE)
"""
from __future__ import annotations

import argparse
import configparser
import contextlib
import datetime as dt
import gzip
import html as htmllib
import io
import json
import logging
import math
import os
import platform
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import uuid
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# =============================================================================
# 1. Constants & Version
# =============================================================================
APP_NAME = "PremanTerminal PerformanceTest"
CMD = "premanterminal-performancetest"
VERSION = "1.0.0"
AUTHOR = "PremanTerminal"
LOG = logging.getLogger("ptperf")
TEST_TYPES = ("baseline", "spike", "soak", "stress")
MODES = ("crawl", "get", "post")
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
ASSET_EXT = {
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp", ".avif", ".css",
    ".woff", ".woff2", ".ttf", ".eot", ".otf", ".pdf", ".zip", ".gz", ".tar", ".rar",
    ".7z", ".mp3", ".mp4", ".webm", ".avi", ".mov", ".map", ".exe", ".dmg", ".iso",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
}
EXIT_OK, EXIT_THRESHOLD, EXIT_USAGE, EXIT_NO_K6, EXIT_INTERRUPTED = 0, 1, 2, 3, 130

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def visible_len(text: str) -> int:
    """Length of text without ANSI escape sequences."""
    return len(ANSI_RE.sub("", text))


def clip_ansi(text: str, width: int) -> str:
    """Clip text to a visible width while keeping ANSI codes intact."""
    if width <= 0:
        return ""
    if visible_len(text) <= width:
        return text
    out, vis, i = [], 0, 0
    while i < len(text) and vis < width - 1:
        m = ANSI_RE.match(text, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        out.append(text[i])
        vis += 1
        i += 1
    return "".join(out) + "~\033[0m"


def fmt_dur(seconds: float) -> str:
    """Format seconds as mm:ss or h:mm:ss."""
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_num(value: float, digits: int = 0) -> str:
    """Locale independent number formatting with thousands separators."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    return f"{value:,.{digits}f}"


def fmt_bytes(n: float) -> str:
    """Human readable byte size."""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def enable_windows_ansi() -> None:
    """Turn on ANSI escape processing for the Windows console."""
    if os.name != "nt":
        return
    try:
        os.system("")
        import ctypes
        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:  # pragma: no cover - best effort only
        pass


# =============================================================================
# 2. TerminalUI  (RapidScan-style output)
# =============================================================================
class C:
    """ANSI colour codes. Semantics: cyan=info, green=ok, yellow=warn, red=fail,
    magenta=section, blue=timestamps/ETA, gray=secondary."""
    RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
    RED, GREEN, YELLOW = "\033[31m", "\033[32m", "\033[33m"
    BLUE, MAGENTA, CYAN = "\033[34m", "\033[35m", "\033[36m"
    GRAY, WHITE = "\033[90m", "\033[97m"


TAGS = {
    "ok": ("[ OK ]", C.GREEN), "warn": ("[WARN]", C.YELLOW), "fail": ("[FAIL]", C.RED),
    "skip": ("[SKIP]", C.GRAY), "run": ("[RUN ]", C.CYAN), "info": ("[INFO]", C.CYAN),
}


class StepHandle:
    """Handle returned by TerminalUI.step() to update and finish one process line."""

    def __init__(self, ui: "TerminalUI", label: str, total: Optional[int]):
        self.ui, self.label, self.total = ui, label, total
        self.start = time.time()
        self.percent: Optional[float] = None
        self.message = ""
        self.done = False
        self._last_print = 0.0
        self._last_pct_print = -100.0

    def update(self, percent: Optional[float] = None, message: str = "") -> None:
        if percent is not None:
            self.percent = max(0.0, min(100.0, float(percent)))
        if message:
            self.message = message
        self.ui._on_update(self)

    def ok(self, msg: str = "") -> None:
        self._finish("ok", msg)

    def warn(self, msg: str = "") -> None:
        self._finish("warn", msg)

    def fail(self, msg: str = "") -> None:
        self._finish("fail", msg)

    def skip(self, msg: str = "") -> None:
        self._finish("skip", msg)

    def _finish(self, status: str, msg: str) -> None:
        if self.done:
            return
        self.done = True
        self.ui._finish(self, status, msg or "")


class TerminalUI:
    """Colourful console output with live spinner, progress bar, elapsed time and ETA."""

    def __init__(self, color: bool = True, quiet: bool = False, verbose: bool = False,
                 assume_yes: bool = False, stream: Any = None):
        enable_windows_ansi()
        self.out = stream or sys.stdout
        self.tty = bool(getattr(self.out, "isatty", lambda: False)())
        force = bool(os.environ.get("FORCE_COLOR") or os.environ.get("PTPERF_FORCE_COLOR"))
        self.color = (color and not os.environ.get("NO_COLOR") and (self.tty or force))
        enc = (getattr(self.out, "encoding", None) or "").lower()
        self.unicode = "utf" in enc
        self.quiet, self.verbose, self.assume_yes = quiet, verbose, assume_yes
        self._lock = threading.RLock()
        self._stack: List[StepHandle] = []
        self._results: List[Tuple[str, str, float, str]] = []
        self._overall: Optional[Tuple[int, int, str]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._live = False
        self.t0 = time.time()
        self.frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if self.unicode else "|/-\\"
        self.full, self.empty = ("█", "░") if self.unicode else ("#", "-")

    # ------------------------------------------------------------------ basics
    def paint(self, text: str, color: str = "", bold: bool = False) -> str:
        if not self.color:
            return text
        return f"{C.BOLD if bold else ''}{color}{text}{C.RESET}"

    @property
    def width(self) -> int:
        return max(40, shutil.get_terminal_size((100, 24)).columns)

    def _write(self, text: str, newline: bool = True) -> None:
        try:
            self.out.write(text + ("\n" if newline else ""))
            self.out.flush()
        except (UnicodeEncodeError, ValueError):
            safe = text.encode("ascii", "replace").decode("ascii")
            self.out.write(safe + ("\n" if newline else ""))
            self.out.flush()

    def _emit(self, text: str, force: bool = False) -> None:
        if self.quiet and not force:
            return
        with self._lock:
            if self._live and self.tty:
                self._write("\r\033[2K", newline=False)
                self._live = False
            self._write(text)

    def _stamp(self) -> str:
        return self.paint(f"[{time.strftime('%H:%M:%S')}]", C.BLUE)

    def _tag(self, kind: str) -> str:
        text, col = TAGS[kind]
        return self.paint(text, col, bold=True)

    def bar(self, percent: float, width: int = 24) -> str:
        percent = max(0.0, min(100.0, percent))
        n = int(round(width * percent / 100.0))
        col = C.GREEN if percent >= 100 else C.CYAN
        return self.paint(self.full * n, col) + self.paint(self.empty * (width - n), C.GRAY)

    # ------------------------------------------------------------------ lines
    def info(self, msg: str) -> None:
        self._emit(f"{self._stamp()} {self._tag('info')} {msg}")

    def success(self, msg: str) -> None:
        self._emit(f"{self._stamp()} {self._tag('ok')} {self.paint(msg, C.GREEN)}")

    def warn(self, msg: str) -> None:
        self._emit(f"{self._stamp()} {self._tag('warn')} {self.paint(msg, C.YELLOW)}", force=True)

    def error(self, msg: str) -> None:
        self._emit(f"{self._stamp()} {self._tag('fail')} {self.paint(msg, C.RED)}", force=True)

    def debug(self, msg: str) -> None:
        if self.verbose:
            self._emit(f"{self._stamp()} {self.paint('[DBUG]', C.GRAY)} {self.paint(msg, C.GRAY)}")

    def raw(self, text: str = "", force: bool = False) -> None:
        self._emit(text, force=force)

    def banner(self) -> None:
        if self.quiet:
            return
        grad = [C.CYAN, C.CYAN, C.BLUE, C.MAGENTA, C.MAGENTA]
        rows = ["  P R E M A N T E R M I N A L", "  " + ("─" if self.unicode else "-") * 47,
                f"  PERFORMANCE TEST  ·  k6 orchestrator  ·  v{VERSION}"]
        if not self.unicode:
            rows[2] = rows[2].replace("·", "-")
        tl, tr, bl, br, hh, vv = (("╔", "╗", "╚", "╝", "═", "║") if self.unicode else ("+", "+", "+", "+", "-", "|"))
        art = [tl + hh * 58 + tr] + [vv + r.ljust(58) + vv for r in rows] + [bl + hh * 58 + br]
        self._emit("")
        for i, line in enumerate(art):
            self._emit(self.paint(line, grad[i % len(grad)], bold=True))
        self._emit(self.paint("  Authorised testing only: use it on systems you own or have written "
                              "permission to test.", C.GRAY))
        self._emit("")

    def section(self, title: str) -> None:
        line = f"{'=' * 3} {title.upper()} " + "=" * max(3, 60 - len(title))
        self._emit("")
        self._emit(self.paint(line, C.MAGENTA, bold=True))

    def legend(self) -> None:
        if self.quiet:
            return
        items = [("[ OK ]", C.GREEN, "passed / success"), ("[WARN]", C.YELLOW, "slow or degraded"),
                 ("[FAIL]", C.RED, "failed / threshold crossed"), ("[RUN ]", C.CYAN, "in progress"),
                 ("[SKIP]", C.GRAY, "skipped")]
        self._emit(self.paint("Legend: ", C.WHITE, True) + "   ".join(
            self.paint(t, c, True) + " " + self.paint(d, C.GRAY) for t, c, d in items))
        self._emit(self.paint("Colours: ", C.WHITE, True) + self.paint("cyan", C.CYAN) + "=info  "
                   + self.paint("magenta", C.MAGENTA) + "=section  " + self.paint("blue", C.BLUE)
                   + "=time/ETA  " + self.paint("gray", C.GRAY) + "=details")

    # ------------------------------------------------------------------ tables
    def table(self, headers: List[str], rows: List[List[str]], title: str = "") -> None:
        if self.quiet:
            return
        cols = len(headers)
        widths = [visible_len(str(h)) for h in headers]
        for r in rows:
            for i in range(cols):
                widths[i] = max(widths[i], visible_len(str(r[i])) if i < len(r) else 0)
        h, v, tl, tr, bl, br, tm, bm, lm, rm, cr = (
            ("─", "│", "┌", "┐", "└", "┘", "┬", "┴", "├", "┤", "┼") if self.unicode
            else ("-", "|", "+", "+", "+", "+", "+", "+", "+", "+", "+"))

        def line(l: str, m: str, r: str) -> str:
            return self.paint(l + m.join(h * (w + 2) for w in widths) + r, C.GRAY)

        def row(cells: List[str], head: bool = False) -> str:
            parts = []
            for i in range(cols):
                c = str(cells[i]) if i < len(cells) else ""
                pad = " " * (widths[i] - visible_len(c))
                parts.append(" " + (self.paint(c, C.WHITE, True) if head else c) + pad + " ")
            sep = self.paint(v, C.GRAY)
            return sep + sep.join(parts) + sep

        if title:
            self._emit(self.paint(title, C.MAGENTA, True))
        self._emit(line(tl, tm, tr))
        self._emit(row(headers, True))
        self._emit(line(lm, cr, rm))
        for r in rows:
            self._emit(row(r))
        self._emit(line(bl, bm, br))

    def summary_box(self, title: str, rows: List[Tuple[str, str]]) -> None:
        if self.quiet:
            return
        kw = max([len(k) for k, _ in rows] + [4])
        inner = max([kw + 3 + visible_len(str(v)) for _, v in rows] + [len(title) + 2]) + 2
        tl, tr, bl, br, hh, vv = (("╭", "╮", "╰", "╯", "─", "│") if self.unicode
                                  else ("+", "+", "+", "+", "-", "|"))
        self._emit(self.paint(tl + hh * inner + tr, C.MAGENTA))
        self._emit(self.paint(vv, C.MAGENTA) + " " + self.paint(title.ljust(inner - 1), C.WHITE, True)
                   + self.paint(vv, C.MAGENTA))
        for k, val in rows:
            text = f" {k.ljust(kw)} : {val}"
            pad = " " * (inner - visible_len(text))
            self._emit(self.paint(vv, C.MAGENTA) + text + pad + self.paint(vv, C.MAGENTA))
        self._emit(self.paint(bl + hh * inner + br, C.MAGENTA))

    def verdict_box(self, passed: bool, detail: str = "") -> None:
        word = "  PASS  " if passed else "  FAIL  "
        col = C.GREEN if passed else C.RED
        self._emit("", force=True)
        self._emit(self.paint(f" OVERALL VERDICT: {word}", col, True) + "  " + self.paint(detail, C.GRAY),
                   force=True)

    def steps_summary(self) -> None:
        """Coloured table with every finished step, its duration and status."""
        if self.quiet or not self._results:
            return
        rows = []
        for label, status, dur, msg in self._results:
            text, col = TAGS[status]
            rows.append([self.paint(text, col, True), label, fmt_dur(dur), self.paint(msg, C.GRAY)])
        self.table(["Status", "Step", "Time", "Details"], rows, "Run summary")
        self._emit(self.paint(f"Total elapsed: {fmt_dur(time.time() - self.t0)}", C.BLUE, True))

    # ------------------------------------------------------------------ overall
    def overall(self, current: int, total: int, label: str) -> None:
        self._overall = (current, total, label)
        pct = (current - 1) / max(total, 1) * 100
        self._emit("")
        self._emit(f"{self._stamp()} " + self.paint(f"Test {current}/{total}: {label.upper()}", C.MAGENTA, True)
                   + "  " + self.bar(pct, 20) + self.paint(f" {pct:3.0f}%", C.WHITE)
                   + self.paint(f"  total elapsed {fmt_dur(time.time() - self.t0)}", C.BLUE))

    # ------------------------------------------------------------------ steps
    @contextlib.contextmanager
    def step(self, label: str, total: Optional[int] = None):
        handle = StepHandle(self, label, total)
        self._begin(handle)
        try:
            yield handle
        except KeyboardInterrupt:
            handle.fail("interrupted")
            raise
        except Exception as exc:
            handle.fail(str(exc))
            raise
        else:
            if not handle.done:
                handle.ok()

    def _begin(self, h: StepHandle) -> None:
        with self._lock:
            self._stack.append(h)
        if self.tty and not self.quiet:
            self._ensure_thread()
        elif not self.quiet:
            self._emit(f"{self._stamp()} {self._tag('run')} {h.label}")

    def _ensure_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._stack and self.tty and not self.quiet:
                    self._draw(self._stack[-1])
            time.sleep(0.1)

    def _draw(self, h: StepHandle) -> None:
        elapsed = time.time() - h.start
        spin = self.frames[int(time.time() * 10) % len(self.frames)]
        counter = ""
        if self._overall:
            counter = self.paint(f"[{self._overall[0]:>2}/{self._overall[1]}] ", C.MAGENTA)
        head = f"{self._stamp()} {self._tag('run')} {counter}{self.paint(spin, C.CYAN, True)} {h.label}"
        tail = ""
        if h.percent is not None:
            eta = elapsed * (100 - h.percent) / h.percent if h.percent > 1 else 0
            tail += f"  {self.bar(h.percent, 16)} {self.paint(f'{h.percent:3.0f}%', C.WHITE, True)}"
            tail += self.paint(f"  elapsed {fmt_dur(elapsed)}", C.BLUE)
            if h.percent > 1:
                tail += self.paint(f"  ETA {fmt_dur(eta)}", C.BLUE)
        else:
            tail += self.paint(f"  elapsed {fmt_dur(elapsed)}", C.BLUE)
        if h.message:
            tail += "  " + h.message
        line = clip_ansi(head + tail, self.width - 1)
        self._write("\r\033[2K" + line, newline=False)
        self._live = True

    def _on_update(self, h: StepHandle) -> None:
        if self.tty or self.quiet:
            return
        now = time.time()
        pct = h.percent if h.percent is not None else 0.0
        if pct - h._last_pct_print >= 20 or (now - h._last_print) >= 15:
            h._last_print, h._last_pct_print = now, pct
            msg = h.message
            self._emit(f"{self._stamp()} {self._tag('run')} {h.label}  {self.bar(pct, 16)} "
                       f"{self.paint(f'{pct:3.0f}%', C.WHITE, True)}"
                       f"{self.paint('  elapsed ' + fmt_dur(now - h.start), C.BLUE)}"
                       f"{('  ' + msg) if msg else ''}")

    def _finish(self, h: StepHandle, status: str, msg: str) -> None:
        dur = time.time() - h.start
        with self._lock:
            if h in self._stack:
                self._stack.remove(h)
            if self._live and self.tty:
                self._write("\r\033[2K", newline=False)
                self._live = False
            self._results.append((h.label, status, dur, msg))
            if not self.quiet or status in ("fail", "warn"):
                col = {"ok": C.GREEN, "warn": C.YELLOW, "fail": C.RED}.get(status, C.GRAY)
                self._write(f"{self._stamp()} {self._tag(status)} {h.label}  "
                            f"{self.paint('(' + fmt_dur(dur) + ')', C.BLUE)}"
                            f"{('  ' + self.paint(msg, col)) if msg else ''}")

    def close(self) -> None:
        """Stop the spinner thread and restore the cursor."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if self.tty and self.color:
            self._write("\033[?25h", newline=False)

    # ------------------------------------------------------------------ input
    def confirm(self, question: str) -> bool:
        if self.assume_yes:
            self._emit(f"{self._stamp()} {self._tag('info')} {question} {self.paint('-> yes (--yes)', C.GRAY)}",
                       force=True)
            return True
        if not sys.stdin or not sys.stdin.isatty():
            self.error("Confirmation required but no interactive terminal. Re-run with --yes to confirm.")
            return False
        try:
            ans = input(f"{self._stamp()} {self.paint('[ ?? ]', C.YELLOW, True)} {question} "
                        f"{self.paint('[y/N]', C.GRAY)} ")
        except EOFError:
            return False
        return ans.strip().lower() in ("y", "yes", "ya")

    def ask(self, question: str, default: str = "") -> str:
        if not sys.stdin or not sys.stdin.isatty():
            return default
        try:
            ans = input(f"{self._stamp()} {self.paint('[ ?? ]', C.YELLOW, True)} {question} ")
        except EOFError:
            return default
        return ans.strip() or default


def _ui_demo(ui: TerminalUI) -> None:
    """Simulated full run with fake timings to preview the look (--ui-demo)."""
    ui.banner()
    ui.legend()
    ui.section("Preparation")
    with ui.step("Checking k6") as s:
        time.sleep(0.4)
        s.ok("k6 v0.54.0")
    with ui.step("Crawling https://example.com") as s:
        for i in range(1, 11):
            s.update(i * 10, f"{i * 14} URLs found")
            time.sleep(0.12)
        s.ok("142 URLs, 6 forms, 11 API endpoints")
    with ui.step("Seeding POST datasets") as s:
        for i in range(1, 6):
            s.update(i * 20, f"{i * 400}/2000 records")
            time.sleep(0.08)
        s.ok("2 datasets x 1000 records")
    plan = [("baseline", "ok", 5, 118, 212, 0.2), ("spike", "warn", 200, 940, 1840, 3.1),
            ("soak", "ok", 50, 301, 398, 0.1), ("stress", "fail", 400, 612, 3420, 9.8)]
    for i, (name, st, vus, rps, p95, err) in enumerate(plan, 1):
        ui.overall(i, 4, name)
        with ui.step(f"k6 {name} test") as s:
            for k in range(1, 11):
                col = C.GREEN if p95 < 800 else (C.YELLOW if p95 < 2000 else C.RED)
                s.update(k * 10, f"VUs {int(vus * k / 10)}/{vus} | {rps} req/s | err {err}% | "
                                 f"p95 {ui.paint(str(p95) + 'ms', col)}")
                time.sleep(0.15)
            getattr(s, st)(f"p95={p95}ms err={err}%")
    ui.section("Report")
    with ui.step("Building HTML + PDF report") as s:
        time.sleep(0.4)
        s.ok("summary.html, summary.pdf")
    ui.steps_summary()
    ui.verdict_box(False, "stress test crossed thresholds")
    ui.close()


# =============================================================================
# 3. Config
# =============================================================================
DEFAULT_CONFIG: Dict[str, Dict[str, str]] = {
    "general": {"max_vus": "500", "records": "1000", "body_format": "json", "timeout": "30s",
                "user_agent": f"{CMD}/{VERSION}", "sleep_min": "0.2", "sleep_max": "1.0",
                "result_dir": "result", "data_dir": "data"},
    "headers": {},
    "crawler": {"max_depth": "3", "max_pages": "300", "concurrency": "8", "timeout": "15",
                "delay": "0.0", "retries": "2", "respect_robots": "true",
                "include_subdomains": "false", "cookies": "", "include_regex": "", "exclude_regex": "",
                "parse_js": "true", "use_sitemap": "true"},
    "baseline": {"vus": "5", "duration": "1m", "ramp": "10s",
                 "p95_ms": "800", "p99_ms": "1500", "error_rate": "0.01"},
    "spike": {"stages": "10s:10,10s:10,10s:200,1m:200,10s:10,1m:10,10s:0",
              "p95_ms": "2000", "p99_ms": "4000", "error_rate": "0.05"},
    "soak": {"vus": "50", "duration": "30m", "ramp": "2m",
             "p95_ms": "1000", "p99_ms": "2000", "error_rate": "0.01"},
    "stress": {"stages": "1m:50,2m:100,2m:200,2m:400,1m:0",
               "p95_ms": "1500", "p99_ms": "3000", "error_rate": "0.05"},
    "report": {"title": "Performance Test Report", "author": "", "logo_path": ""},
}


class ConfigError(Exception):
    """Raised for invalid configuration or endpoint files (exit code 2)."""


@dataclass
class Config:
    """Parsed configuration. Missing keys fall back to DEFAULT_CONFIG."""
    raw: Dict[str, Dict[str, str]]
    config_dir: Path
    base_dir: Path
    source: Optional[Path] = None

    def get(self, section: str, key: str, default: str = "") -> str:
        return self.raw.get(section, {}).get(key, DEFAULT_CONFIG.get(section, {}).get(key, default))

    def getint(self, section: str, key: str, default: int = 0) -> int:
        try:
            return int(float(self.get(section, key, str(default))))
        except ValueError:
            return default

    def getfloat(self, section: str, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(section, key, str(default)))
        except ValueError:
            return default

    def getbool(self, section: str, key: str, default: bool = False) -> bool:
        return self.get(section, key, str(default)).strip().lower() in ("1", "true", "yes", "on")

    @property
    def headers(self) -> Dict[str, str]:
        return dict(self.raw.get("headers", {}))

    @property
    def max_vus(self) -> int:
        return max(1, self.getint("general", "max_vus", 500))

    @property
    def records(self) -> int:
        return max(1, self.getint("general", "records", 1000))

    @property
    def body_format(self) -> str:
        v = self.get("general", "body_format", "json").lower()
        return v if v in ("json", "form") else "json"

    @property
    def data_dir(self) -> Path:
        return self.base_dir / self.get("general", "data_dir", "data")

    @property
    def result_dir(self) -> Path:
        env = os.environ.get("PTPERF_RESULT_DIR")
        return Path(env) if env else self.base_dir / self.get("general", "result_dir", "result")


def script_dir() -> Path:
    return Path(__file__).resolve().parent


def find_base_dir() -> Path:
    """Project base: current dir if it has ./config, else the script's own folder."""
    cwd = Path.cwd()
    return cwd if (cwd / "config").is_dir() else script_dir()


def load_config(path: Optional[str] = None) -> Config:
    """Load config.ini from a directory or file path (default ./config)."""
    base = find_base_dir()
    p = Path(path).expanduser() if path else base / "config"
    cfg_dir = p if p.is_dir() else p.parent
    ini = p / "config.ini" if p.is_dir() else p
    data = {k: dict(v) for k, v in DEFAULT_CONFIG.items()}
    source = None
    if ini.is_file():
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # keep header name case
        try:
            parser.read(ini, encoding="utf-8")
        except configparser.Error as exc:
            raise ConfigError(f"Invalid config file {ini}: {exc}")
        for sec in parser.sections():
            data.setdefault(sec, {})
            if sec == "headers":
                data[sec].update(dict(parser.items(sec)))
            else:
                data[sec].update({k.lower(): v.split(" #")[0].strip() for k, v in parser.items(sec)})
        source = ini
    elif path:
        raise ConfigError(f"Config file not found: {ini}")
    return Config(raw=data, config_dir=cfg_dir, base_dir=base if not path else cfg_dir.parent, source=source)


_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h)")


def duration_seconds(text: str) -> float:
    """Parse k6 style durations such as 1m30s, 45s, 2h, 500ms."""
    total = 0.0
    for num, unit in _DUR_RE.findall(str(text).lower()):
        total += float(num) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    if total == 0 and str(text).strip().replace(".", "", 1).isdigit():
        total = float(text)
    return total


def seconds_to_k6(seconds: float) -> str:
    seconds = max(1, int(round(seconds)))
    return f"{seconds}s"


def test_plan(test: str, cfg: Config) -> List[Tuple[str, int]]:
    """Return k6 stages [(duration, target_vus)] for a test, capped by max_vus."""
    cap = cfg.max_vus
    if test in ("baseline", "soak"):
        vus = min(cfg.getint(test, "vus", 5), cap)
        ramp = cfg.get(test, "ramp", "10s")
        hold = cfg.get(test, "duration", "1m")
        return [(ramp, vus), (hold, vus), (ramp, 0)]
    stages = []
    for item in cfg.get(test, "stages").split(","):
        item = item.strip()
        if ":" not in item:
            continue
        dur, target = item.rsplit(":", 1)
        try:
            stages.append((dur.strip(), min(int(target), cap)))
        except ValueError:
            raise ConfigError(f"[{test}] invalid stage '{item}' (use duration:vus, e.g. 1m:50)")
    if not stages:
        raise ConfigError(f"[{test}] has no valid stages")
    return stages


def test_total_seconds(test: str, cfg: Config) -> float:
    return sum(duration_seconds(d) for d, _ in test_plan(test, cfg))


# =============================================================================
# 4. ResultPaths
# =============================================================================
def sanitize_name(text: str) -> str:
    """Filesystem safe name from a URL or host."""
    text = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", text.strip())
    text = text.split("/")[0] if "/" in text and "." in text.split("/")[0] else text
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")
    return text[:80] or "target"


class ResultPaths:
    """Builds result/<target>-<YYYY>-<MM>-<MonthName>/ and file names."""

    def __init__(self, result_root: Path, target: str, now: Optional[dt.datetime] = None):
        now = now or dt.datetime.now()
        self.now = now
        self.target = sanitize_name(target)
        self.ts = now.strftime("%Y%m%d-%H%M%S")
        self.folder = result_root / f"{self.target}-{now.year}-{now.month:02d}-{MONTHS[now.month - 1]}"

    def ensure(self) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        return self.folder

    def file(self, test: str, ext: str, suffix: str = "") -> Path:
        return self.folder / f"{self.target}_{self.ts}_{test}{suffix}.{ext}"

    def summary_file(self, ext: str) -> Path:
        return self.folder / f"{self.target}_{self.ts}_summary.{ext}"


# =============================================================================
# 6. Seeder  (endpoint files + dummy data)
# =============================================================================
@dataclass
class GetEndpoint:
    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    line: int = 0

    @property
    def name(self) -> str:
        return urllib.parse.urlsplit(self.url).path or "/"


@dataclass
class PostEndpoint:
    url: str
    fields: List[Tuple[str, str]]  # (field name, type spec)
    line: int = 0

    @property
    def name(self) -> str:
        return urllib.parse.urlsplit(self.url).path or "/"

    @property
    def key(self) -> str:
        return "post_" + re.sub(r"[^A-Za-z0-9]+", "_", self.name).strip("_").lower()


FIRST = ["Budi", "Siti", "Agus", "Dewi", "Rizky", "Putri", "Andi", "Nur", "Fajar", "Maya", "John",
         "Emma", "Liam", "Olivia", "Noah", "Ava", "Lucas", "Mia", "Ethan", "Sofia"]
LAST = ["Santoso", "Wijaya", "Pratama", "Lestari", "Hidayat", "Saputra", "Nasution", "Siregar",
        "Smith", "Brown", "Johnson", "Garcia", "Miller", "Davis", "Wilson", "Moore", "Taylor", "Clark"]
WORDS = ("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt "
         "ut labore et dolore magna aliqua performance load test request response latency "
         "throughput cache server client data").split()
STREETS = ["Jl. Sudirman", "Jl. Diponegoro", "Jl. Merdeka", "Main St", "Oak Ave", "Maple Rd", "Park Lane"]
CITIES = ["Pekanbaru", "Jakarta", "Bandung", "Medan", "Surabaya", "Denver", "Austin", "Leeds"]
SUPPORTED_TYPES = ("string", "text", "int", "float", "bool", "email", "phone", "uuid", "date",
                   "datetime", "url", "name", "address", "password", "enum", "list")
_TYPE_RE = re.compile(r"^([a-z]+)\s*(?:\((.*)\))?$")


def guess_type(name: str, html_type: str = "") -> str:
    """Guess a seeder field type from an HTML form field name/type."""
    n, t = name.lower(), (html_type or "").lower()
    if t == "email" or "email" in n:
        return "email"
    if t == "password" or "pass" in n:
        return "password"
    if t in ("tel",) or "phone" in n or n in ("tel", "hp"):
        return "phone"
    if t in ("number", "range") or n in ("age", "qty", "quantity", "amount", "id") or n.endswith("_id"):
        return "int(1-100)"
    if t == "checkbox":
        return "bool"
    if t == "date":
        return "date"
    if t in ("datetime-local",):
        return "datetime"
    if t == "url" or "url" in n or "website" in n:
        return "url"
    if t == "textarea" or n in ("message", "comment", "description", "note", "body"):
        return "text"
    if "name" in n:
        return "name"
    if "address" in n:
        return "address"
    return "string"


class Seeder:
    """Parses endpoint files and generates reproducible dummy payloads."""

    def __init__(self) -> None:
        self.errors: List[str] = []
        try:
            from faker import Faker  # type: ignore
            self._faker_cls = Faker
        except ImportError:
            self._faker_cls = None

    @property
    def uses_faker(self) -> bool:
        return self._faker_cls is not None

    # ---------------------------------------------------------------- parsing
    @staticmethod
    def _join(base: str, path: str) -> str:
        if re.match(r"^https?://", path, re.I):
            return path
        if not base:
            raise ConfigError(f"relative endpoint '{path}' needs --target")
        return base.rstrip("/") + "/" + path.lstrip("/")

    def parse_get_file(self, path: Path, base: str = "") -> List[GetEndpoint]:
        """Format: `<url-or-path> [| header:K=V; query:a=b]`. # comments, blank lines ignored."""
        out: List[GetEndpoint] = []
        if not path.is_file():
            self.errors.append(f"{path}: file not found")
            return out
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            target, _, opts = line.partition("|")
            headers: Dict[str, str] = {}
            query: List[str] = []
            for tok in [t.strip() for t in opts.split(";") if t.strip()]:
                kind, _, val = tok.partition(":")
                kind = kind.strip().lower()
                if kind == "header" and "=" in val:
                    k, v = val.split("=", 1)
                    headers[k.strip()] = v.strip()
                elif kind == "query" and "=" in val:
                    query.append(val.strip())
                else:
                    self.errors.append(f"{path.name}:{no}: unknown option '{tok}'")
            try:
                url = self._join(base, target.strip())
            except ConfigError as exc:
                self.errors.append(f"{path.name}:{no}: {exc}")
                continue
            if query:
                url += ("&" if "?" in url else "?") + "&".join(query)
            out.append(GetEndpoint(url=url, headers=headers, line=no))
        return out

    @staticmethod
    def _split_fields(text: str) -> List[str]:
        parts, depth, cur = [], 0, ""
        for ch in text:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        return [p.strip() for p in parts if p.strip()]

    def parse_post_file(self, path: Path, base: str = "") -> List[PostEndpoint]:
        """Format: `/api/users | name:name, email:email, age:int(18-60), role:enum(a|b|c)`."""
        out: List[PostEndpoint] = []
        if not path.is_file():
            self.errors.append(f"{path}: file not found")
            return out
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "|" not in line:
                self.errors.append(f"{path.name}:{no}: expected '<endpoint> | field:type, ...'")
                continue
            target, _, spec = line.partition("|")
            fields: List[Tuple[str, str]] = []
            bad = False
            for item in self._split_fields(spec):
                if ":" not in item:
                    self.errors.append(f"{path.name}:{no}: field '{item}' needs 'name:type'")
                    bad = True
                    continue
                fname, ftype = [x.strip() for x in item.split(":", 1)]
                m = _TYPE_RE.match(ftype.lower())
                if not fname or not m or m.group(1) not in SUPPORTED_TYPES:
                    self.errors.append(f"{path.name}:{no}: unsupported type '{ftype}' for field '{fname}'")
                    bad = True
                    continue
                fields.append((fname, ftype))
            if bad or not fields:
                continue
            try:
                url = self._join(base, target.strip())
            except ConfigError as exc:
                self.errors.append(f"{path.name}:{no}: {exc}")
                continue
            out.append(PostEndpoint(url=url, fields=fields, line=no))
        return out

    # ------------------------------------------------------------- generation
    def _value(self, rng: random.Random, fk: Any, ftype: str, idx: int) -> Any:
        m = _TYPE_RE.match(ftype.lower())
        kind, arg = (m.group(1), m.group(2)) if m else ("string", None)
        if kind == "int":
            lo, hi = 0, 1000000
            if arg and "-" in arg:
                a, b = arg.split("-", 1)
                lo, hi = int(a or 0), int(b or 1000000)
            return rng.randint(lo, hi)
        if kind == "float":
            lo, hi = 0.0, 1000.0
            if arg and "-" in arg:
                a, b = arg.split("-", 1)
                lo, hi = float(a or 0), float(b or 1000)
            return round(rng.uniform(lo, hi), 2)
        if kind == "bool":
            return rng.random() < 0.5
        if kind == "enum":
            opts = [o.strip() for o in (arg or "a|b").split("|") if o.strip()]
            return rng.choice(opts)
        if kind == "uuid":
            return str(uuid.UUID(int=rng.getrandbits(128), version=4))
        if kind == "email":
            base = fk.email() if fk else f"{rng.choice(FIRST)}.{rng.choice(LAST)}@example.test".lower()
            return base.replace("@", f"{idx}@", 1)
        if kind == "phone":
            return fk.phone_number() if fk else f"+62812{rng.randint(1000000, 9999999)}"
        if kind == "name":
            return fk.name() if fk else f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if kind == "address":
            return fk.address().replace("\n", ", ") if fk else (
                f"{rng.choice(STREETS)} No. {rng.randint(1, 200)}, {rng.choice(CITIES)}")
        if kind == "password":
            chars = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$"
            return "".join(rng.choice(chars) for _ in range(12))
        if kind == "url":
            return f"https://example.test/{rng.choice(WORDS)}/{idx}"
        if kind == "date":
            d = dt.date(2020, 1, 1) + dt.timedelta(days=rng.randint(0, 2500))
            return d.isoformat()
        if kind == "datetime":
            d = dt.datetime(2020, 1, 1) + dt.timedelta(seconds=rng.randint(0, 200_000_000))
            return d.strftime("%Y-%m-%dT%H:%M:%SZ")
        if kind == "text":
            return fk.text(max_nb_chars=160) if fk else " ".join(rng.choice(WORDS) for _ in range(rng.randint(8, 20))).capitalize() + "."
        if kind == "list":
            return [rng.choice(WORDS) for _ in range(rng.randint(1, 4))]
        return fk.word() + f"-{idx}" if fk else f"{rng.choice(WORDS)}-{idx}"

    def generate(self, endpoint: PostEndpoint, count: int, seed: Optional[int] = None) -> List[Dict[str, Any]]:
        rng = random.Random(seed if seed is not None else random.SystemRandom().randint(0, 2**31))
        fk = None
        if self._faker_cls:
            fk = self._faker_cls()
            if seed is not None:
                self._faker_cls.seed(seed)
        return [{name: self._value(rng, fk, ftype, i) for name, ftype in endpoint.fields}
                for i in range(count)]

    def write_datasets(self, endpoints: List[PostEndpoint], count: int, seed: Optional[int],
                       out_dir: Path, progress: Optional[Callable[[float, str], None]] = None) -> Dict[str, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        result: Dict[str, Path] = {}
        for i, ep in enumerate(endpoints, 1):
            rows = self.generate(ep, count, None if seed is None else seed + i)
            path = out_dir / f"{ep.key}.json"
            path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            result[ep.key] = path
            if progress:
                progress(i / len(endpoints) * 100, f"{ep.name}: {count} records")
        return result


# =============================================================================
# 5. Crawler
# =============================================================================
TRACKING_PARAMS = re.compile(r"^(utm_.*|fbclid|gclid|msclkid|mc_cid|mc_eid|_ga|ref_src)$", re.I)
SESSION_PARAMS = re.compile(r"^(sid|sessionid|session_id|phpsessid|jsessionid|aspsessionid|token)$", re.I)
JS_PATTERNS = [
    re.compile(r"""fetch\(\s*([`'"])(.+?)\1""", re.S),
    re.compile(r"""axios\s*\.\s*(?:get|post|put|delete|patch|request)\(\s*([`'"])(.+?)\1""", re.S),
    re.compile(r"""\.ajax\(\s*\{[^}]*?url\s*:\s*([`'"])(.+?)\1""", re.S),
    re.compile(r"""\.open\(\s*['"](?:GET|POST|PUT|DELETE|PATCH)['"]\s*,\s*([`'"])(.+?)\1""", re.I | re.S),
    re.compile(r"""([`'"])(/(?:api|v\d+|graphql|rest|wp-json)(?:/[A-Za-z0-9_\-.{}$/]*)?)\1"""),
]


def normalize_url(url: str, base: Optional[str] = None) -> Optional[str]:
    """Resolve, strip fragment, lowercase host, drop tracking/session params, sort query."""
    try:
        url = url.strip()
        if not url or url.startswith(("javascript:", "mailto:", "tel:", "data:", "#", "blob:", "sms:")):
            return None
        absolute = urllib.parse.urljoin(base, url) if base else url
        parts = urllib.parse.urlsplit(absolute)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        host = parts.hostname.lower()
        port = parts.port
        netloc = host if port in (None, 80, 443) or (port == 80 and parts.scheme == "http") else f"{host}:{port}"
        if (port == 80 and parts.scheme == "https") or (port == 443 and parts.scheme == "http"):
            netloc = f"{host}:{port}"
        query = sorted((k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
                       if not TRACKING_PARAMS.match(k) and not SESSION_PARAMS.match(k))
        path = re.sub(r"/{2,}", "/", parts.path) or "/"
        return urllib.parse.urlunsplit((parts.scheme, netloc, path, urllib.parse.urlencode(query), ""))
    except (ValueError, UnicodeError):
        return None


def is_asset(url: str) -> bool:
    return Path(urllib.parse.urlsplit(url).path.lower()).suffix in ASSET_EXT


def path_pattern(url: str) -> str:
    """Collapse numbers/uuids/dates so similar URLs share one pattern (trap detection)."""
    p = urllib.parse.urlsplit(url).path
    p = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "{uuid}", p, flags=re.I)
    return re.sub(r"\d+", "#", p)


@dataclass
class UrlInfo:
    url: str
    status: int = 0
    final_url: str = ""
    redirects: List[str] = field(default_factory=list)
    content_type: str = ""
    size: int = 0
    elapsed_ms: float = 0.0
    depth: int = 0
    parent: str = ""
    kind: str = "page"  # page | api
    error: str = ""


@dataclass
class FormInfo:
    page: str
    action: str
    method: str
    fields: List[Dict[str, str]]


@dataclass
class CrawlOptions:
    max_depth: int = 3
    max_pages: int = 300
    concurrency: int = 8
    timeout: float = 15.0
    delay: float = 0.0
    retries: int = 2
    respect_robots: bool = True
    include_subdomains: bool = False
    use_sitemap: bool = True
    parse_js: bool = True
    user_agent: str = f"{CMD}/{VERSION}"
    headers: Dict[str, str] = field(default_factory=dict)
    cookies: str = ""
    include_regex: str = ""
    exclude_regex: str = ""
    max_per_pattern: int = 40
    max_query_variants: int = 15

    @staticmethod
    def from_config(cfg: Config) -> "CrawlOptions":
        g = lambda k, d="": cfg.get("crawler", k, d)  # noqa: E731
        return CrawlOptions(
            max_depth=cfg.getint("crawler", "max_depth", 3), max_pages=cfg.getint("crawler", "max_pages", 300),
            concurrency=max(1, cfg.getint("crawler", "concurrency", 8)),
            timeout=cfg.getfloat("crawler", "timeout", 15), delay=cfg.getfloat("crawler", "delay", 0),
            retries=cfg.getint("crawler", "retries", 2), respect_robots=cfg.getbool("crawler", "respect_robots", True),
            include_subdomains=cfg.getbool("crawler", "include_subdomains", False),
            use_sitemap=cfg.getbool("crawler", "use_sitemap", True), parse_js=cfg.getbool("crawler", "parse_js", True),
            user_agent=cfg.get("general", "user_agent"), headers=cfg.headers, cookies=g("cookies"),
            include_regex=g("include_regex"), exclude_regex=g("exclude_regex"))


@dataclass
class CrawlResult:
    urls: List[UrlInfo] = field(default_factory=list)
    assets: List[str] = field(default_factory=list)
    forms: List[FormInfo] = field(default_factory=list)
    api_endpoints: List[str] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)


class _LinkParser(HTMLParser):
    """Collects links, forms, inline scripts and meta refresh from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[str] = []
        self.scripts: List[str] = []
        self.inline_js: List[str] = []
        self.forms: List[Dict[str, Any]] = []
        self._form: Optional[Dict[str, Any]] = None
        self._in_script = False
        self._buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "link" and a.get("href") and a.get("rel", "").lower() in ("canonical", "next", "prev", "alternate"):
            self.links.append(a["href"])
        elif tag == "script":
            if a.get("src"):
                self.scripts.append(a["src"])
            else:
                self._in_script = True
                self._buf = []
        elif tag in ("iframe", "frame") and a.get("src"):
            self.links.append(a["src"])
        elif tag == "img":
            if a.get("src"):
                self.links.append(a["src"])
            for part in a.get("srcset", "").split(","):
                if part.strip():
                    self.links.append(part.strip().split()[0])
        elif tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            m = re.search(r"url\s*=\s*['\"]?([^'\";]+)", a.get("content", ""), re.I)
            if m:
                self.links.append(m.group(1).strip())
        elif tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").upper(), "fields": []}
            self.forms.append(self._form)
        elif tag in ("input", "textarea", "select") and self._form is not None and a.get("name"):
            self._form["fields"].append({"name": a["name"], "type": a.get("type", "textarea" if tag == "textarea" else tag)})

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            self.inline_js.append("".join(self._buf))
            self._in_script = False
        elif tag == "form":
            self._form = None

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._buf.append(data)


class Crawler:
    """Multi-threaded, polite, trap-aware crawler (stdlib first, requests/bs4 optional)."""

    def __init__(self, options: Optional[CrawlOptions] = None,
                 on_progress: Optional[Callable[[int, int, int, int, str], None]] = None):
        self.opt = options or CrawlOptions()
        self.on_progress = on_progress
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._robots: Optional[urllib.robotparser.RobotFileParser] = None
        self._crawl_delay = 0.0
        try:
            import requests  # type: ignore
            self._requests = requests
            self._session = requests.Session()
        except ImportError:
            self._requests, self._session = None, None
        try:
            from bs4 import BeautifulSoup  # type: ignore
            self._bs4 = BeautifulSoup
        except ImportError:
            self._bs4 = None

    # ------------------------------------------------------------------ http
    def _headers(self) -> Dict[str, str]:
        h = {"User-Agent": self.opt.user_agent, "Accept": "text/html,application/xhtml+xml,application/xml,*/*;q=0.8",
             "Accept-Encoding": "gzip"}
        h.update(self.opt.headers)
        if self.opt.cookies:
            h["Cookie"] = self.opt.cookies
        return h

    def _fetch(self, url: str, want_body: bool = True) -> Dict[str, Any]:
        """GET with retries + exponential backoff + jitter. Returns dict with status/body/etc."""
        last_err = ""
        for attempt in range(self.opt.retries + 1):
            if self._stop.is_set():
                break
            t0 = time.time()
            try:
                if self._requests is not None:
                    r = self._session.get(url, headers=self._headers(), timeout=self.opt.timeout,
                                          allow_redirects=True, stream=True)
                    body = r.raw.read(2_000_000, decode_content=True) if want_body else b""
                    r.close()
                    return {"status": r.status_code, "final": r.url, "chain": [h.url for h in r.history],
                            "ctype": r.headers.get("Content-Type", ""), "body": body,
                            "ms": (time.time() - t0) * 1000, "error": ""}
                chain: List[str] = []

                class _H(urllib.request.HTTPRedirectHandler):
                    def redirect_request(s, req, fp, code, msg, headers, newurl):  # noqa: N805
                        chain.append(req.full_url)
                        return super().redirect_request(req, fp, code, msg, headers, newurl)

                opener = urllib.request.build_opener(_H)
                req = urllib.request.Request(url, headers=self._headers())
                try:
                    resp = opener.open(req, timeout=self.opt.timeout)
                except urllib.error.HTTPError as err:
                    resp = err
                body = resp.read(2_000_000) if want_body else b""
                if body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
                return {"status": getattr(resp, "status", None) or resp.getcode(), "final": resp.geturl(),
                        "chain": chain, "ctype": resp.headers.get("Content-Type", ""), "body": body,
                        "ms": (time.time() - t0) * 1000, "error": ""}
            except Exception as exc:  # network errors, timeouts, SSL ...
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < self.opt.retries:
                    time.sleep(min(8, 0.5 * (2 ** attempt)) + random.random() * 0.3)
        return {"status": 0, "final": url, "chain": [], "ctype": "", "body": b"", "ms": 0.0, "error": last_err}

    # ----------------------------------------------------------------- scope
    def _in_scope(self, url: str, root_host: str) -> bool:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
        host, root = strip(host), strip(root_host)
        ok = host == root or (self.opt.include_subdomains and host.endswith("." + root))
        if not ok:
            return False
        if self.opt.include_regex and not re.search(self.opt.include_regex, url):
            return False
        if self.opt.exclude_regex and re.search(self.opt.exclude_regex, url):
            return False
        return True

    @staticmethod
    def _is_trap(url: str) -> bool:
        path = urllib.parse.urlsplit(url).path
        segs = [s for s in path.split("/") if s]
        if len(segs) > 12 or len(url) > 600:
            return True
        for size in (1, 2, 3):  # repeating path chunks: /a/b/a/b/a/b
            for i in range(len(segs) - size * 3 + 1):
                if segs[i:i + size] == segs[i + size:i + 2 * size] == segs[i + 2 * size:i + 3 * size]:
                    return True
        return False

    # ---------------------------------------------------------------- robots/sitemap
    def _load_robots(self, base: str) -> List[str]:
        sitemaps: List[str] = []
        res = self._fetch(urllib.parse.urljoin(base, "/robots.txt"))
        if res["status"] == 200 and res["body"]:
            text = res["body"].decode("utf-8", "replace")
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(text.splitlines())
            self._robots = rp
            delay = rp.crawl_delay(self.opt.user_agent) or rp.crawl_delay("*")
            self._crawl_delay = float(delay or 0)
            sitemaps = [ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.lower().startswith("sitemap:")]
        return sitemaps

    def _read_sitemaps(self, seeds: List[str], limit: int = 40) -> List[str]:
        found: List[str] = []
        queue, seen = list(seeds), set()
        while queue and len(seen) < limit and not self._stop.is_set():
            sm = queue.pop(0)
            if sm in seen:
                continue
            seen.add(sm)
            res = self._fetch(sm)
            body = res["body"]
            if res["status"] != 200 or not body:
                continue
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except OSError:
                    continue
            try:
                root = ET.fromstring(body)
            except ET.ParseError:
                continue
            tag = root.tag.split("}")[-1]
            locs = [e.text.strip() for e in root.iter() if e.tag.split("}")[-1] == "loc" and e.text]
            (queue if tag == "sitemapindex" else found).extend(locs)
        return found

    # ---------------------------------------------------------------- extraction
    def _extract(self, body: str, base: str) -> Tuple[List[str], List[str], List[Dict[str, Any]], List[str]]:
        """Return (links, script_urls, forms, inline_js_chunks)."""
        if self._bs4 is not None:
            soup = self._bs4(body, "html.parser")
            links = [t.get("href") for t in soup.find_all(["a", "link"]) if t.get("href")]
            links += [t.get("src") for t in soup.find_all(["iframe", "frame", "img"]) if t.get("src")]
            scripts = [t.get("src") for t in soup.find_all("script") if t.get("src")]
            inline = [t.string for t in soup.find_all("script") if not t.get("src") and t.string]
            forms = [{"action": f.get("action", ""), "method": (f.get("method") or "get").upper(),
                      "fields": [{"name": i.get("name"), "type": i.get("type", i.name)}
                                 for i in f.find_all(["input", "textarea", "select"]) if i.get("name")]}
                     for f in soup.find_all("form")]
            for m in soup.find_all("meta", attrs={"http-equiv": re.compile("refresh", re.I)}):
                mm = re.search(r"url\s*=\s*['\"]?([^'\";]+)", m.get("content", ""), re.I)
                if mm:
                    links.append(mm.group(1))
            return links, scripts, forms, inline
        p = _LinkParser()
        try:
            p.feed(body)
        except Exception:  # malformed markup
            pass
        return p.links, p.scripts, p.forms, p.inline_js

    @staticmethod
    def _js_endpoints(js: str, base: str) -> List[str]:
        out = []
        for rx in JS_PATTERNS:
            for m in rx.finditer(js):
                raw = m.group(m.lastindex)
                raw = re.sub(r"\$\{[^}]*\}", "1", raw)
                if len(raw) > 200 or re.search(r"[\s<>\"'`(){}]", raw):
                    continue
                if raw.startswith(("http", "/")) or re.match(r"^[\w\-./]+$", raw):
                    out.append(urllib.parse.urljoin(base, raw))
        return out

    # ---------------------------------------------------------------- main
    def crawl(self, target: str, options: Optional[CrawlOptions] = None) -> CrawlResult:
        """Crawl `target` breadth-first and return discovered URLs, assets, forms and APIs."""
        if options:
            self.opt = options
        start = normalize_url(target if "://" in target else "https://" + target)
        if not start:
            raise ConfigError(f"Invalid target URL: {target}")
        root_host = urllib.parse.urlsplit(start).hostname or ""
        base_origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(start))
        result = CrawlResult()
        seen, infos = {start}, {}
        assets, apis, forms_seen = set(), set(), set()
        patterns: Counter = Counter()
        query_variants: Counter = Counter()
        counters = {"visited": 0, "errors": 0, "skipped_robots": 0, "skipped_trap": 0}
        t0 = time.time()
        sitemaps = self._load_robots(base_origin) if self.opt.respect_robots else []
        level: List[Tuple[str, int, str]] = [(start, 0, "")]
        if self.opt.use_sitemap:
            for u in self._read_sitemaps(sitemaps or [base_origin + "/sitemap.xml"]):
                n = normalize_url(u)
                if n and n not in seen and self._in_scope(n, root_host) and not is_asset(n):
                    seen.add(n)
                    level.append((n, 1, "sitemap"))
        delay = max(self.opt.delay, self._crawl_delay)

        def accept(link: str, base: str, depth: int, parent: str, nxt: List[Tuple[str, int, str]],
                   kind_hint: str = "") -> None:
            n = normalize_url(link, base)
            if not n:
                return
            with self._lock:
                if n in seen:
                    return
                if is_asset(n):
                    assets.add(n)
                    seen.add(n)
                    return
                if not self._in_scope(n, root_host):
                    return
                if self._is_trap(n):
                    counters["skipped_trap"] += 1
                    return
                pat = path_pattern(n)
                qkey = urllib.parse.urlsplit(n).path
                if patterns[pat] >= self.opt.max_per_pattern or query_variants[qkey] >= self.opt.max_query_variants:
                    counters["skipped_trap"] += 1
                    return
                patterns[pat] += 1
                query_variants[qkey] += 1
                seen.add(n)
                if kind_hint == "api":
                    apis.add(n)
                nxt.append((n, depth, parent))

        def work(item: Tuple[str, int, str]) -> Tuple[UrlInfo, List[Tuple[str, int, str]]]:
            url, depth, parent = item
            nxt: List[Tuple[str, int, str]] = []
            if self._stop.is_set():
                return UrlInfo(url=url, depth=depth, parent=parent, error="stopped"), nxt
            if self._robots and not self._robots.can_fetch(self.opt.user_agent, url):
                counters["skipped_robots"] += 1
                return UrlInfo(url=url, depth=depth, parent=parent, error="blocked by robots.txt"), nxt
            if delay:
                time.sleep(delay)
            res = self._fetch(url)
            ctype = res["ctype"].lower()
            info = UrlInfo(url=url, status=res["status"], final_url=res["final"], redirects=res["chain"],
                           content_type=ctype.split(";")[0], size=len(res["body"]), elapsed_ms=round(res["ms"], 1),
                           depth=depth, parent=parent, error=res["error"],
                           kind="api" if ("json" in ctype or url in apis) else "page")
            body = res["body"].decode("utf-8", "replace") if res["body"] else ""
            if res["status"] and res["status"] < 400 and depth < self.opt.max_depth:
                if "html" in ctype or ((not ctype or "octet-stream" in ctype or "text/plain" in ctype)
                                       and re.search(r"<(!doctype|html|a )", body[:800], re.I)):
                    links, scripts, forms, inline = self._extract(body, res["final"])
                    for ln in links:
                        accept(ln, res["final"], depth + 1, url, nxt)
                    for f in forms:
                        action = normalize_url(f["action"] or res["final"], res["final"])
                        if action and self._in_scope(action, root_host):
                            key = (action, f["method"], tuple(sorted(x["name"] for x in f["fields"])))
                            with self._lock:
                                if key not in forms_seen:
                                    forms_seen.add(key)
                                    result.forms.append(FormInfo(url, action, f["method"], f["fields"]))
                            if f["method"] == "GET":
                                accept(action, res["final"], depth + 1, url, nxt)
                    if self.opt.parse_js:
                        chunks = list(inline)
                        for s in scripts[:15]:
                            sn = normalize_url(s, res["final"])
                            if sn and self._in_scope(sn, root_host):
                                js = self._fetch(sn)
                                if js["status"] == 200:
                                    chunks.append(js["body"].decode("utf-8", "replace"))
                        for chunk in chunks:
                            for ep in self._js_endpoints(chunk, res["final"]):
                                accept(ep, res["final"], depth + 1, url, nxt, "api")
                elif "json" in ctype:
                    for m in re.finditer(r'"(https?://[^"\s]+|/[A-Za-z0-9_\-./]+)"', body[:200000]):
                        accept(m.group(1), res["final"], depth + 1, url, nxt, "api")
            return info, nxt

        try:
            with ThreadPoolExecutor(max_workers=self.opt.concurrency) as pool:
                depth_now = 0
                while level and not self._stop.is_set():
                    level = level[: max(0, self.opt.max_pages - counters["visited"])]
                    if not level:
                        break
                    next_level: List[Tuple[str, int, str]] = []
                    futures = [pool.submit(work, it) for it in level]
                    for fut in futures:
                        info, nxt = fut.result()
                        counters["visited"] += 1
                        if info.status == 0 or info.status >= 500:
                            counters["errors"] += 1
                        infos[info.url] = info
                        next_level.extend(nxt)
                        if self.on_progress:
                            self.on_progress(counters["visited"], len(next_level), len(seen), counters["errors"], info.url)
                    level = next_level
                    depth_now += 1
        except KeyboardInterrupt:
            self._stop.set()
        ok_infos = [i for i in infos.values() if i.status and i.error != "stopped"]
        result.urls = sorted(ok_infos, key=lambda i: (i.depth, i.url))
        result.assets = sorted(assets)
        result.api_endpoints = sorted(apis | {i.url for i in ok_infos if i.kind == "api"})
        result.stats = {"visited": counters["visited"], "errors": counters["errors"], "found": len(seen),
                        "assets": len(assets), "forms": len(result.forms), "apis": len(result.api_endpoints),
                        "robots_blocked": counters["skipped_robots"], "traps_skipped": counters["skipped_trap"],
                        "seconds": round(time.time() - t0, 1), "interrupted": self._stop.is_set()}
        return result

    def stop(self) -> None:
        self._stop.set()

    # ---------------------------------------------------------------- output
    @staticmethod
    def save(result: CrawlResult, paths: ResultPaths) -> List[Path]:
        """Write discovered_urls.txt, discovered_forms.json and discovered_assets.txt."""
        folder = paths.ensure()
        urls = folder / "discovered_urls.txt"
        lines = [f"# {APP_NAME} - discovered URLs ({len(result.urls)})", "# status | kind | url"]
        lines += [f"{u.url}" for u in result.urls if u.status and u.status < 400]
        urls.write_text("\n".join(lines) + "\n", encoding="utf-8")
        forms = folder / "discovered_forms.json"
        forms.write_text(json.dumps([f.__dict__ for f in result.forms], indent=2), encoding="utf-8")
        assets = folder / "discovered_assets.txt"
        assets.write_text("\n".join(result.assets) + "\n", encoding="utf-8")
        return [urls, forms, assets]

    @staticmethod
    def review_and_confirm(result: CrawlResult, ui: "TerminalUI") -> Optional[List[UrlInfo]]:
        """Show a coloured table and let the user exclude URLs by regex. None = aborted."""
        good = [u for u in result.urls if u.status and u.status < 400]
        while True:
            kinds = Counter(u.kind for u in good)
            by_status = Counter(f"{u.status // 100}xx" for u in result.urls)
            slow = sorted(good, key=lambda u: -u.elapsed_ms)[:5]
            rows = [[ui.paint(str(len(good)), C.GREEN, True), str(kinds.get("page", 0)), str(kinds.get("api", 0)),
                     str(len(result.forms)), str(len(result.assets)),
                     ", ".join(f"{k}:{v}" for k, v in sorted(by_status.items()))]]
            ui.table(["URLs", "Pages", "APIs", "Forms", "Assets", "Status"], rows, "Crawl review")
            ui.table(["ms", "Slowest URLs"], [[ui.paint(f"{u.elapsed_ms:.0f}", C.YELLOW), u.url[:90]] for u in slow])
            if ui.assume_yes or not sys.stdin or not sys.stdin.isatty():
                return good
            ans = ui.ask("Enter = accept | x:<regex> = exclude matching | q = abort >")
            if ans == "":
                return good
            if ans.lower() == "q":
                return None
            if ans.lower().startswith("x:"):
                try:
                    rx = re.compile(ans[2:])
                except re.error as exc:
                    ui.error(f"bad regex: {exc}")
                    continue
                before = len(good)
                good = [u for u in good if not rx.search(u.url)]
                ui.info(f"excluded {before - len(good)} URLs, {len(good)} remain")


def crawl_to_endpoints(urls: List[UrlInfo], forms: List[FormInfo], limit: int = 60
                       ) -> Tuple[List[GetEndpoint], List[PostEndpoint]]:
    """Convert crawl output into GET/POST endpoint lists for the test scripts."""
    gets = [GetEndpoint(url=u.url) for u in urls[:limit]]
    posts: List[PostEndpoint] = []
    for f in forms:
        if f.method == "POST" and f.fields:
            fields = [(x["name"], guess_type(x["name"], x.get("type", ""))) for x in f.fields
                      if x.get("type") not in ("submit", "button", "hidden", "file", "image")]
            if fields:
                posts.append(PostEndpoint(url=f.action, fields=fields))
    return gets, posts


# =============================================================================
# 7. K6ScriptGenerator
# =============================================================================
class K6ScriptGenerator:
    """Renders one self-contained k6 JavaScript file per test type."""

    DESCRIPTIONS = {
        "baseline": "Low constant load to measure normal performance.",
        "spike": "Sudden traffic burst, then recovery.",
        "soak": "Moderate load for a long time to expose leaks and degradation.",
        "stress": "Ramp up in steps until the breaking point.",
    }

    def render(self, test_type: str, get_endpoints: List[GetEndpoint], post_endpoints: List[PostEndpoint],
               cfg: Config, datasets: Dict[str, Path]) -> str:
        if test_type not in TEST_TYPES:
            raise ConfigError(f"Unknown test type: {test_type}")
        stages = [{"duration": d, "target": t} for d, t in test_plan(test_type, cfg)]
        p95, p99 = cfg.getfloat(test_type, "p95_ms", 1000), cfg.getfloat(test_type, "p99_ms", 2000)
        err = cfg.getfloat(test_type, "error_rate", 0.05)
        gets = [{"name": e.name, "url": e.url, "headers": e.headers} for e in get_endpoints]
        posts = [{"name": e.name, "url": e.url, "ds": e.key} for e in post_endpoints if e.key in datasets]
        if not gets and not posts:
            raise ConfigError("No endpoints to test (GET list and POST list are both empty)")
        ds_lines = "\n".join(
            f"DATASETS[{json.dumps(k)}] = new SharedArray({json.dumps(k)}, function () "
            f"{{ return JSON.parse(open({json.dumps(Path(p).resolve().as_posix())})); }});"
            for k, p in datasets.items() if any(x["ds"] == k for x in posts))
        js = f"""// Generated by {CMD} v{VERSION} - {test_type.upper()} test
// {self.DESCRIPTIONS[test_type]}
import http from 'k6/http';
import {{ check, sleep }} from 'k6';
import {{ SharedArray }} from 'k6/data';

const HEADERS = {json.dumps(cfg.headers)};
const GETS = {json.dumps(gets, indent=1)};
const POSTS = {json.dumps(posts, indent=1)};
const BODY_FORMAT = {json.dumps(cfg.body_format)};
const SLEEP_MIN = {cfg.getfloat('general', 'sleep_min', 0.2)};
const SLEEP_MAX = {cfg.getfloat('general', 'sleep_max', 1.0)};
const P95_MS = {p95};
const DATASETS = {{}};
{ds_lines}

export const options = {{
  scenarios: {{
    ptperf_{test_type}: {{
      executor: 'ramping-vus',
      startVUs: 0,
      stages: {json.dumps(stages)},
      gracefulRampDown: '15s',
      gracefulStop: '20s',
    }},
  }},
  thresholds: {{
    http_req_failed: ['rate<{err}'],
    http_req_duration: ['p(95)<{p95:g}', 'p(99)<{p99:g}'],
    checks: ['rate>0.95'],
  }},
  userAgent: {json.dumps(cfg.get('general', 'user_agent'))},
  discardResponseBodies: true,
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
  tags: {{ ptperf_test: '{test_type}' }},
}};

function verify(res, name) {{
  check(res, {{
    'status is 2xx/3xx': (r) => r.status >= 200 && r.status < 400,
    'duration < p95 limit': (r) => r.timings.duration < P95_MS,
  }}, {{ name: name }});
}}

export default function () {{
  const total = GETS.length + POSTS.length;
  const i = Math.floor(Math.random() * total);
  if (i < GETS.length) {{
    const e = GETS[i];
    const res = http.get(e.url, {{ headers: Object.assign({{}}, HEADERS, e.headers), tags: {{ name: e.name, method: 'GET' }} }});
    verify(res, e.name);
  }} else {{
    const e = POSTS[i - GETS.length];
    const ds = DATASETS[e.ds];
    const row = ds[Math.floor(Math.random() * ds.length)];
    const headers = Object.assign({{}}, HEADERS);
    let body;
    if (BODY_FORMAT === 'json') {{
      body = JSON.stringify(row);
      headers['Content-Type'] = 'application/json';
    }} else {{
      body = {{}};
      Object.keys(row).forEach(function (k) {{ body[k] = (typeof row[k] === 'object') ? JSON.stringify(row[k]) : String(row[k]); }});
    }}
    const res = http.post(e.url, body, {{ headers: headers, tags: {{ name: e.name, method: 'POST' }} }});
    verify(res, e.name);
  }}
  sleep(SLEEP_MIN + Math.random() * Math.max(0, SLEEP_MAX - SLEEP_MIN));
}}

export function handleSummary(data) {{
  const m = data.metrics;
  const v = (k, f) => (m[k] && m[k].values && m[k].values[f] !== undefined) ? m[k].values[f] : 0;
  const text = [
    '',
    '  ptperf {test_type}: ' + v('http_reqs', 'count') + ' requests, ' + v('http_reqs', 'rate').toFixed(1) + ' req/s',
    '  failed: ' + (v('http_req_failed', 'rate') * 100).toFixed(2) + '%   p95: ' + v('http_req_duration', 'p(95)').toFixed(0) + 'ms   p99: ' + v('http_req_duration', 'p(99)').toFixed(0) + 'ms',
    '',
  ].join('\\n');
  const out = {{ stdout: text }};
  if (__ENV.PTPERF_HS) {{ out[__ENV.PTPERF_HS] = JSON.stringify(data); }}
  return out;
}}
"""
        return js

    def write(self, test_type: str, paths: ResultPaths, get_endpoints: List[GetEndpoint],
              post_endpoints: List[PostEndpoint], cfg: Config, datasets: Dict[str, Path]) -> Path:
        script = paths.file(test_type, "js")
        script.write_text(self.render(test_type, get_endpoints, post_endpoints, cfg, datasets), encoding="utf-8")
        return script


# =============================================================================
# 8. K6Runner
# =============================================================================
def k6_binary() -> Optional[str]:
    return os.environ.get("PTPERF_K6_BIN") or shutil.which("k6")


def k6_install_help() -> str:
    system = platform.system()
    lines = ["k6 was not found in PATH. Install it, then run this command again:", ""]
    if system == "Windows":
        lines += ["  winget install k6 --source winget", "  choco install k6"]
    elif system == "Darwin":
        lines += ["  brew install k6"]
    else:
        lines += ["  Debian/Ubuntu: see https://grafana.com/docs/k6/latest/set-up/install-k6/ (apt repo)",
                  "  Fedora/RHEL  : sudo dnf install https://dl.k6.io/rpm/repo.rpm && sudo dnf install k6",
                  "  Snap         : sudo snap install k6"]
    lines += ["", "  Docker fallback: docker run --rm -i grafana/k6 run - < script.js",
              "  Other: https://grafana.com/docs/k6/latest/set-up/install-k6/"]
    return "\n".join(lines)


@dataclass
class RunResult:
    test: str
    exit_code: int
    duration_s: float
    summary_path: Path
    raw_path: Path
    log_path: Path
    passed: bool
    interrupted: bool = False
    hs_path: Optional[Path] = None

    @property
    def status(self) -> str:
        if self.interrupted:
            return "interrupted"
        if self.exit_code == 0:
            return "pass"
        return "threshold" if self.exit_code == 99 else "error"


class _RawTail:
    """Incrementally reads k6's --out json file for live RPS / p95 / error rate / VUs."""

    def __init__(self, path: Path):
        self.path, self.pos, self.buf = path, 0, b""
        self.reqs = self.fails = self.iters = 0
        self.vus = 0
        self.recent: List[float] = []
        self.marks: List[Tuple[float, int]] = []

    def poll(self) -> None:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read(16 * 1024 * 1024)
        except OSError:
            return
        if not chunk:
            return
        self.pos += len(chunk)
        data = self.buf + chunk
        lines = data.split(b"\n")
        self.buf = lines.pop()
        for ln in lines[-60000:]:
            if b'"type":"Point"' not in ln:
                continue
            try:
                if b'"metric":"http_req_duration"' in ln:
                    self.reqs += 1
                    self.recent.append(float(json.loads(ln)["data"]["value"]))
                elif b'"metric":"http_req_failed"' in ln:
                    self.fails += int(json.loads(ln)["data"]["value"] >= 1)
                elif b'"metric":"vus"' in ln:
                    self.vus = int(json.loads(ln)["data"]["value"])
                elif b'"metric":"iterations"' in ln:
                    self.iters += 1
            except (ValueError, KeyError):
                continue
        self.recent = self.recent[-4000:]
        self.marks.append((time.time(), self.reqs))
        self.marks = [m for m in self.marks if m[0] > time.time() - 10]

    def rps(self) -> float:
        if len(self.marks) < 2:
            return 0.0
        (t0, r0), (t1, r1) = self.marks[0], self.marks[-1]
        return (r1 - r0) / (t1 - t0) if t1 > t0 else 0.0

    def p95(self) -> float:
        if not self.recent:
            return 0.0
        s = sorted(self.recent)
        return s[min(len(s) - 1, int(len(s) * 0.95))]


class K6Runner:
    """Runs k6, streams output to a log file and feeds a live status line to the UI."""

    def __init__(self, cfg: Optional[Config] = None):
        self.cfg = cfg

    @staticmethod
    def check_k6() -> Optional[str]:
        """Return the k6 version string, or None when k6 is not installed."""
        binary = k6_binary()
        if not binary:
            return None
        try:
            out = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=15)
            m = re.search(r"k6\s+v?([\w.\-+]+)", out.stdout + out.stderr)
            return m.group(1) if m else (out.stdout.strip() or "unknown")
        except (OSError, subprocess.SubprocessError):
            return None

    @staticmethod
    def build_command(script: Path, paths: ResultPaths, test: str) -> List[str]:
        return [k6_binary() or "k6", "run", "--no-color",
                "--summary-export", str(paths.file(test, "json")),
                "--out", f"json={paths.file(test, 'json', '_raw')}",
                "-e", f"PTPERF_HS={paths.file(test, 'json', '_hs')}", str(script)]

    def run(self, script_path: Path, paths: ResultPaths, test_type: str, ui: TerminalUI,
            handle: Optional[StepHandle] = None) -> RunResult:
        cmd = self.build_command(script_path, paths, test_type)
        summary, raw = paths.file(test_type, "json"), paths.file(test_type, "json", "_raw")
        hs, log = paths.file(test_type, "json", "_hs"), paths.file(test_type, "log")
        expected = test_total_seconds(test_type, self.cfg) + 5 if self.cfg else 60
        lim_p95 = self.cfg.getfloat(test_type, "p95_ms", 1000) if self.cfg else 1000
        lim_err = self.cfg.getfloat(test_type, "error_rate", 0.05) * 100 if self.cfg else 5
        env = dict(os.environ, K6_NO_USAGE_REPORT="true")
        tail = _RawTail(raw)
        start, stop = time.time(), threading.Event()
        state = {"pct": None}

        def colour(val: float, limit: float) -> str:
            return C.GREEN if val < limit else (C.YELLOW if val < limit * 1.5 else C.RED)

        def monitor() -> None:
            while not stop.is_set():
                tail.poll()
                if handle:
                    pct = state["pct"] if state["pct"] is not None else min(99.0, (time.time() - start) / expected * 100)
                    err = (tail.fails / tail.reqs * 100) if tail.reqs else 0.0
                    p95 = tail.p95()
                    msg = (f"VUs {tail.vus} | {tail.rps():.0f} req/s | it {tail.iters:,} | "
                           f"err {ui.paint(f'{err:.1f}%', colour(err, max(lim_err, 0.01)))} | "
                           f"p95 {ui.paint(f'{p95:.0f}ms', colour(p95, lim_p95))}")
                    handle.update(pct, msg)
                stop.wait(0.5)

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", bufsize=1, env=env)
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        interrupted = False
        pct_re = re.compile(r"\[\s*(\d+)%\s*\]")
        try:
            with open(log, "w", encoding="utf-8") as logfh:
                assert proc.stdout is not None
                for line in proc.stdout:
                    logfh.write(line)
                    m = pct_re.search(line)
                    if m:
                        state["pct"] = float(m.group(1))
                    ui.debug(line.rstrip())
            proc.wait()
        except KeyboardInterrupt:
            interrupted = True
            ui.warn("Ctrl+C received: stopping k6 and keeping partial results ...")
            try:
                proc.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)
                proc.wait(timeout=20)
            except (subprocess.TimeoutExpired, OSError):
                proc.kill()
        finally:
            stop.set()
            thread.join(timeout=2)
            tail.poll()
        code = proc.returncode if proc.returncode is not None else 1
        return RunResult(test=test_type, exit_code=code, duration_s=time.time() - start, summary_path=summary,
                         raw_path=raw, log_path=log, passed=(code == 0 and not interrupted),
                         interrupted=interrupted, hs_path=hs)


# =============================================================================
# 9. ReportBuilder  (HTML + PDF)
# =============================================================================
STATUS_LABEL = {"pass": "PASS", "threshold": "FAIL", "error": "ERROR", "interrupted": "PARTIAL", "skipped": "N/A"}
STATUS_COLOR = {"pass": "#16a34a", "threshold": "#dc2626", "error": "#dc2626", "interrupted": "#d97706",
                "skipped": "#6b7280"}
TEST_COLORS = {"baseline": "#0ea5e9", "spike": "#f59e0b", "soak": "#10b981", "stress": "#ef4444"}


@dataclass
class TestStats:
    name: str
    status: str = "skipped"
    requests: float = 0
    rps: float = 0.0
    error_rate: float = 0.0
    avg: float = 0.0
    min: float = 0.0
    med: float = 0.0
    max: float = 0.0
    p90: float = 0.0
    p95: float = 0.0
    p99: float = 0.0
    sent: float = 0.0
    received: float = 0.0
    vus_max: float = 0.0
    iterations: float = 0.0
    duration_s: float = 0.0
    thresholds: Dict[str, bool] = field(default_factory=dict)  # expression -> ok
    endpoints: List[Dict[str, Any]] = field(default_factory=list)
    timeline: List[Dict[str, float]] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return self.status != "skipped"


@dataclass
class Finding:
    severity: str  # ok | info | warn | fail
    title: str
    detail: str = ""


@dataclass
class ReportData:
    title: str = "Performance Test Report"
    target: str = ""
    mode: str = ""
    started: str = ""
    k6_version: str = ""
    machine: str = ""
    author: str = ""
    tests: Dict[str, TestStats] = field(default_factory=dict)
    files: List[str] = field(default_factory=list)
    sample: bool = False
    findings: List[Finding] = field(default_factory=list)

    @property
    def overall_pass(self) -> bool:
        ran = [t for t in self.tests.values() if t.has_data]
        return bool(ran) and all(t.status == "pass" for t in ran)


def _vals(metric: Dict[str, Any]) -> Dict[str, Any]:
    """k6 summary-export is flat, handleSummary data nests under 'values'."""
    return metric.get("values", metric) if isinstance(metric, dict) else {}


def _percentile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * q))]


def parse_raw_json(path: Path, bucket_s: int = 10, max_points: int = 120
                   ) -> Tuple[List[Dict[str, Any]], List[Dict[str, float]]]:
    """Stream k6 --out json: per-endpoint stats and a VU/latency timeline."""
    eps: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"n": 0, "fail": 0, "sum": 0.0, "vals": []})
    buckets: Dict[int, Dict[str, Any]] = {}
    base: Optional[int] = None
    last = offset = 0
    rng = random.Random(1)
    if not path.is_file():
        return [], []
    with open(path, "rb") as fh:
        for ln in fh:
            d, f, v = (b'"metric":"http_req_duration"' in ln, b'"metric":"http_req_failed"' in ln,
                       b'"metric":"vus"' in ln)
            if not (d or f or v) or b'"type":"Point"' not in ln:
                continue
            try:
                data = json.loads(ln)["data"]
                ts = data["time"]
                sec = int(ts[11:13]) * 3600 + int(ts[14:16]) * 60 + int(ts[17:19])
            except (ValueError, KeyError, IndexError):
                continue
            if sec + offset < last - 43200:
                offset += 86400
            sec += offset
            last = sec
            base = sec if base is None else base
            b = buckets.setdefault((sec - base) // bucket_s, {"vus": 0, "vals": [], "n": 0})
            name = (data.get("tags") or {}).get("name") or "(unnamed)"
            if d:
                val = float(data["value"])
                e = eps[name]
                e["n"] += 1
                e["sum"] += val
                if len(e["vals"]) < 20000:
                    e["vals"].append(val)
                elif rng.random() < 0.1:
                    e["vals"][rng.randrange(20000)] = val
                b["n"] += 1
                if len(b["vals"]) < 1500:
                    b["vals"].append(val)
            elif f:
                if data["value"] >= 1:
                    eps[name]["fail"] += 1
            else:
                b["vus"] = max(b["vus"], int(data["value"]))
    endpoints = []
    for name, e in eps.items():
        vals = sorted(e["vals"])
        endpoints.append({"name": name, "count": e["n"], "avg": e["sum"] / e["n"] if e["n"] else 0,
                          "p95": _percentile(vals, 0.95), "max": vals[-1] if vals else 0,
                          "errors": e["fail"], "error_rate": e["fail"] / e["n"] if e["n"] else 0})
    idxs = sorted(buckets)
    group = max(1, math.ceil(len(idxs) / max_points))
    timeline: List[Dict[str, float]] = []
    for i in range(0, len(idxs), group):
        chunk = [buckets[k] for k in idxs[i:i + group]]
        vals = sorted(x for c in chunk for x in c["vals"])
        span = bucket_s * len(chunk)
        timeline.append({"t": float(idxs[i] * bucket_s), "vus": float(max(c["vus"] for c in chunk)),
                         "p95": _percentile(vals, 0.95), "rps": sum(c["n"] for c in chunk) / span})
    return endpoints, timeline


def parse_summary(name: str, summary: Optional[Path], hs: Optional[Path], run: Optional[RunResult]) -> TestStats:
    """Build TestStats from k6 summary JSON (summary-export preferred, handleSummary as fallback)."""
    ts = TestStats(name=name)
    src = None
    for p in (summary, hs):
        if p and p.is_file() and p.stat().st_size > 2:
            try:
                src = json.loads(p.read_text(encoding="utf-8"))
                break
            except ValueError:
                continue
    if src is None:
        return ts
    m = src.get("metrics", {})
    g = lambda metric, key, default=0.0: float(_vals(m.get(metric, {})).get(key, default) or 0)  # noqa: E731
    ts.requests, ts.rps = g("http_reqs", "count"), g("http_reqs", "rate")
    failed = _vals(m.get("http_req_failed", {}))
    ts.error_rate = float(failed.get("rate", failed.get("value", 0)) or 0)
    for key, attr in (("avg", "avg"), ("min", "min"), ("med", "med"), ("max", "max"),
                      ("p(90)", "p90"), ("p(95)", "p95"), ("p(99)", "p99")):
        setattr(ts, attr, g("http_req_duration", key))
    ts.sent, ts.received = g("data_sent", "count"), g("data_received", "count")
    vm = _vals(m.get("vus_max", {}))
    ts.vus_max = float(vm.get("max", vm.get("value", 0)) or 0)
    ts.iterations = g("iterations", "count")
    ts.duration_s = float(src.get("state", {}).get("testRunDurationMs", 0)) / 1000 or (run.duration_s if run else 0)
    # thresholds: handleSummary gives {"ok": bool}; legacy summary-export gives a bool "failed" flag.
    for metric_name, metric in m.items():
        for expr, val in (metric.get("thresholds") or {}).items():
            ok = bool(val.get("ok")) if isinstance(val, dict) else (not val)
            ts.thresholds[f"{metric_name}: {expr}"] = ok
    if run is not None:
        ts.status = run.status
        if run.status == "pass":
            ts.thresholds = {k: True for k in ts.thresholds}
    else:
        ts.status = "pass" if all(ts.thresholds.values()) else "threshold"
    return ts


def analyse(data: ReportData) -> List[Finding]:
    """Rule based findings and recommendations."""
    out: List[Finding] = []
    ran = {k: t for k, t in data.tests.items() if t.has_data}
    if not ran:
        return [Finding("warn", "No test results", "No k6 summary files were found.")]
    for name, t in ran.items():
        bad = [k for k, ok in t.thresholds.items() if not ok]
        if t.status == "interrupted":
            out.append(Finding("warn", f"{name.title()} test was interrupted", "Results are partial; re-run for a full picture."))
        if bad:
            out.append(Finding("fail", f"{name.title()}: {len(bad)} threshold(s) crossed", "; ".join(bad[:4])))
        if t.error_rate > 0.05:
            out.append(Finding("fail", f"{name.title()}: high error rate {t.error_rate * 100:.1f}%",
                               "Check server logs, rate limiting, connection limits and timeouts."))
        elif t.error_rate > 0.01:
            out.append(Finding("warn", f"{name.title()}: error rate {t.error_rate * 100:.1f}%", "Above 1%: investigate failing endpoints."))
        if t.p95 > 1000:
            out.append(Finding("warn", f"{name.title()}: p95 latency {t.p95:,.0f} ms", "Above 1 s. Profile slow endpoints, add caching or indexes."))
    st = ran.get("stress")
    if st and st.timeline:
        for pt in st.timeline:
            if pt["p95"] > 1000 and pt["vus"] > 0:
                out.append(Finding("fail", f"Stress: p95 exceeded 1 s at ~{pt['vus']:.0f} VUs",
                                   f"First seen {fmt_dur(pt['t'])} into the test: this is the approximate capacity limit."))
                break
    base, spike = ran.get("baseline"), ran.get("spike")
    if base and spike and base.p95 > 0 and spike.p95 / base.p95 > 3:
        out.append(Finding("warn", f"Spike degrades p95 by {spike.p95 / base.p95:.1f}x vs baseline",
                           "Consider autoscaling, connection pooling, queues or request throttling."))
    soak = ran.get("soak")
    if soak and len(soak.timeline) >= 6:
        n = len(soak.timeline) // 3
        first = [p["p95"] for p in soak.timeline[:n] if p["p95"]]
        last = [p["p95"] for p in soak.timeline[-n:] if p["p95"]]
        if first and last and (sum(last) / len(last)) > 1.25 * (sum(first) / len(first)):
            out.append(Finding("warn", "Soak: latency drifts upward over time",
                               "Last third is >25% slower than the first third: possible memory leak or resource exhaustion."))
    slow = sorted((e for t in ran.values() for e in t.endpoints), key=lambda e: -e["p95"])[:1]
    if slow and slow[0]["p95"] > 500:
        out.append(Finding("info", f"Slowest endpoint: {slow[0]['name']}", f"p95 {slow[0]['p95']:,.0f} ms over {slow[0]['count']:,} requests."))
    if not any(f.severity in ("warn", "fail") for f in out):
        out.append(Finding("ok", "All executed tests are within thresholds", "No degradation signals were detected."))
    return out


# ------------------------------------------------------------------ SVG chart helpers (HTML)
def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def svg_bars(labels: List[str], series: List[Tuple[str, List[float], str]], unit: str = "", w: int = 520, h: int = 250) -> str:
    pl, pr, pt, pb = 54, 10, 22, 36
    top = _nice_max(max([v for _, vs, _ in series for v in vs] + [0]) * 1.05)
    iw, ih = w - pl - pr, h - pt - pb
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" class="chart">']
    for i in range(5):
        y = pt + ih - ih * i / 4
        parts.append(f'<line x1="{pl}" y1="{y:.1f}" x2="{w - pr}" y2="{y:.1f}" class="grid"/>'
                     f'<text x="{pl - 6}" y="{y + 3:.1f}" text-anchor="end" class="ax">{top * i / 4:g}</text>')
    gw = iw / max(len(labels), 1)
    bw = gw * 0.72 / max(len(series), 1)
    for gi, lab in enumerate(labels):
        x0 = pl + gi * gw + gw * 0.14
        for si, (_, vs, col) in enumerate(series):
            val = vs[gi] if gi < len(vs) else 0
            bh = ih * val / top
            parts.append(f'<rect x="{x0 + si * bw:.1f}" y="{pt + ih - bh:.1f}" width="{bw - 2:.1f}" height="{bh:.1f}" rx="2" fill="{col}"><title>{htmllib.escape(lab)}: {val:g}{unit}</title></rect>')
        parts.append(f'<text x="{pl + gi * gw + gw / 2:.1f}" y="{h - 14}" text-anchor="middle" class="ax">{htmllib.escape(lab)}</text>')
    lx = pl
    for name, _, col in series:
        parts.append(f'<rect x="{lx}" y="4" width="9" height="9" rx="2" fill="{col}"/><text x="{lx + 13}" y="12" class="ax">{htmllib.escape(name)}</text>')
        lx += 22 + len(name) * 6
    if unit:
        parts.append(f'<text x="{w - pr}" y="12" text-anchor="end" class="ax">{htmllib.escape(unit)}</text>')
    return "".join(parts) + "</svg>"


def svg_timeline(ts: TestStats, w: int = 520, h: int = 200) -> str:
    pts = ts.timeline
    if len(pts) < 2:
        return '<p class="muted">No timeline data (raw k6 output not available).</p>'
    pl, pr, pt, pb = 48, 44, 16, 28
    iw, ih = w - pl - pr, h - pt - pb
    tmax = max(p["t"] for p in pts) or 1
    vmax = _nice_max(max(p["vus"] for p in pts))
    lmax = _nice_max(max(p["p95"] for p in pts))
    x = lambda t: pl + iw * t / tmax  # noqa: E731
    area = " ".join(f"{x(p['t']):.1f},{pt + ih - ih * p['vus'] / vmax:.1f}" for p in pts)
    line = " ".join(f"{x(p['t']):.1f},{pt + ih - ih * p['p95'] / lmax:.1f}" for p in pts)
    col = TEST_COLORS.get(ts.name, "#0ea5e9")
    g = "".join(f'<line x1="{pl}" y1="{pt + ih - ih * i / 4:.1f}" x2="{w - pr}" y2="{pt + ih - ih * i / 4:.1f}" class="grid"/>'
                f'<text x="{pl - 5}" y="{pt + ih - ih * i / 4 + 3:.1f}" text-anchor="end" class="ax">{lmax * i / 4:g}</text>'
                f'<text x="{w - pr + 5}" y="{pt + ih - ih * i / 4 + 3:.1f}" class="ax">{vmax * i / 4:g}</text>' for i in range(5))
    return (f'<svg viewBox="0 0 {w} {h}" class="chart" role="img">{g}'
            f'<polygon points="{pl},{pt + ih} {area} {x(pts[-1]["t"]):.1f},{pt + ih}" fill="{col}" opacity=".15"/>'
            f'<polyline points="{line}" fill="none" stroke="{col}" stroke-width="2"/>'
            f'<text x="{pl}" y="11" class="ax">p95 ms (line, left)  /  VUs (area, right)</text>'
            f'<text x="{pl}" y="{h - 8}" class="ax">0</text><text x="{w - pr}" y="{h - 8}" text-anchor="end" class="ax">{fmt_dur(tmax)}</text></svg>')


class ReportBuilder:
    """Collects k6 results and renders the HTML and PDF reports."""

    METRIC_ROWS = [("Verdict", None, ""), ("Requests", "requests", "n0"), ("Requests / s", "rps", "n1"),
                   ("Error rate", "error_rate", "pct"), ("Avg (ms)", "avg", "n1"), ("Min (ms)", "min", "n1"),
                   ("Median (ms)", "med", "n1"), ("Max (ms)", "max", "n0"), ("p90 (ms)", "p90", "n1"),
                   ("p95 (ms)", "p95", "n1"), ("p99 (ms)", "p99", "n1"), ("Data sent", "sent", "bytes"),
                   ("Data received", "received", "bytes"), ("Max VUs", "vus_max", "n0"),
                   ("Iterations", "iterations", "n0"), ("Duration", "duration_s", "dur")]

    # ------------------------------------------------------------------ collect
    def collect(self, paths: ResultPaths, meta: Optional[Dict[str, Any]] = None,
                runs: Optional[Dict[str, RunResult]] = None, cfg: Optional[Config] = None) -> ReportData:
        meta, runs = meta or {}, runs or {}
        data = ReportData(
            title=(cfg.get("report", "title") if cfg else "") or "Performance Test Report",
            author=(cfg.get("report", "author") if cfg else ""), target=meta.get("target", paths.target),
            mode=meta.get("mode", ""), started=paths.now.strftime("%Y-%m-%d %H:%M:%S"),
            k6_version=meta.get("k6_version", ""),
            machine=f"{platform.system()} {platform.release()} / Python {platform.python_version()} / {os.cpu_count()} CPU")
        for name in TEST_TYPES:
            summary, hs = paths.file(name, "json"), paths.file(name, "json", "_hs")
            ts = parse_summary(name, summary, hs, runs.get(name))
            if ts.has_data:
                ts.endpoints, ts.timeline = parse_raw_json(paths.file(name, "json", "_raw"))
            data.tests[name] = ts
        data.files = sorted(p.name for p in paths.folder.glob(f"{paths.target}_{paths.ts}*") if p.is_file())
        data.findings = analyse(data)
        return data

    # ------------------------------------------------------------------ formatting
    @staticmethod
    def _fmt(ts: TestStats, key: Optional[str], kind: str) -> str:
        if key is None:
            return STATUS_LABEL.get(ts.status, ts.status.upper())
        if not ts.has_data:
            return "-"
        v = getattr(ts, key)
        return {"n0": fmt_num(v, 0), "n1": fmt_num(v, 1), "pct": f"{v * 100:.2f}%", "bytes": fmt_bytes(v),
                "dur": fmt_dur(v)}[kind]

    # ------------------------------------------------------------------ HTML
    def build_html(self, data: ReportData, out: Path) -> Path:
        esc = htmllib.escape
        ran = [t for t in data.tests.values() if t.has_data]
        tot_req = sum(t.requests for t in ran)
        tot_err = (sum(t.requests * t.error_rate for t in ran) / tot_req) if tot_req else 0
        worst = max([t.p95 for t in ran] + [0])
        passed = sum(1 for t in ran if t.status == "pass")
        verdict = "PASS" if data.overall_pass else "FAIL"
        vcls = "pass" if data.overall_pass else "fail"
        labels = [t.title() for t in data.tests if data.tests[t].has_data]
        names = [t for t in data.tests if data.tests[t].has_data]

        def col(key: str) -> List[float]:
            return [getattr(data.tests[n], key) for n in names]

        head = "".join(f"<th>{esc(n.title())}</th>" for n in data.tests)
        rows = ""
        for label, key, kind in self.METRIC_ROWS:
            cells = ""
            for ts in data.tests.values():
                txt = self._fmt(ts, key, kind)
                cls = f' class="badge {ts.status}"' if key is None else ""
                cells += f"<td><span{cls}>{esc(txt)}</span></td>" if key is None else f"<td>{esc(txt)}</td>"
            rows += f"<tr><th>{label}</th>{cells}</tr>"
        findings = "".join(f'<li class="f-{f.severity}"><b>{esc(f.title)}</b><span>{esc(f.detail)}</span></li>' for f in data.findings)
        thr = ""
        for n, ts in data.tests.items():
            for expr, ok in ts.thresholds.items():
                thr += (f"<tr><td>{esc(n.title())}</td><td><code>{esc(expr)}</code></td>"
                        f'<td><span class="badge {"pass" if ok else "threshold"}">{"PASS" if ok else "FAIL"}</span></td></tr>')
        timelines = "".join(f'<div class="card"><h3>{esc(n.title())} timeline</h3>{svg_timeline(data.tests[n])}</div>' for n in names)
        eps = ""
        for n in names:
            lst = sorted(data.tests[n].endpoints, key=lambda e: -e["p95"])[:10]
            if lst:
                body = "".join(f"<tr><td>{esc(e['name'])}</td><td>{e['count']:,}</td><td>{e['avg']:.0f}</td><td>{e['p95']:.0f}</td>"
                               f"<td>{e['max']:.0f}</td><td>{e['errors']:,} ({e['error_rate'] * 100:.1f}%)</td></tr>" for e in lst)
                eps += (f'<h3>{esc(n.title())}: slowest endpoints</h3><div class="scroll"><table><tr><th>Endpoint</th><th>Requests</th>'
                        f"<th>Avg ms</th><th>p95 ms</th><th>Max ms</th><th>Errors</th></tr>{body}</table></div>")
        sample = '<div class="sample">SAMPLE DATA - synthetic numbers generated for documentation, not a real test.</div>' if data.sample else ""
        charts = ""
        if names:
            charts = (f'<div class="grid2"><div class="card"><h3>Latency per test (ms)</h3>{svg_bars(labels, [("median", col("med"), "#38bdf8"), ("p95", col("p95"), "#f59e0b"), ("p99", col("p99"), "#ef4444")], " ms")}</div>'
                      f'<div class="card"><h3>Requests per second</h3>{svg_bars(labels, [("req/s", [round(v, 1) for v in col("rps")], "#10b981")])}</div>'
                      f'<div class="card"><h3>Error rate (%)</h3>{svg_bars(labels, [("errors", [round(v * 100, 2) for v in col("error_rate")], "#ef4444")], " %")}</div>'
                      f'<div class="card"><h3>Max VUs</h3>{svg_bars(labels, [("VUs", col("vus_max"), "#8b5cf6")])}</div></div>')
        files = "".join(f"<li><code>{esc(f)}</code></li>" for f in data.files)
        css = """
:root{--bg:#f6f7f9;--card:#fff;--text:#0f172a;--muted:#64748b;--line:#e2e8f0;--accent:#0ea5e9;--pass:#16a34a;--fail:#dc2626;--warn:#d97706}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--card:#111a2e;--text:#e5e7eb;--muted:#94a3b8;--line:#243049;--accent:#38bdf8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 18px 60px}header{display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;align-items:flex-end;border-bottom:2px solid var(--accent);padding-bottom:14px}
h1{margin:0;font-size:28px}h2{margin:34px 0 10px;font-size:20px}h3{margin:14px 0 8px;font-size:15px}.muted,.ax{color:var(--muted);fill:var(--muted)}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:4px 18px;margin:12px 0;font-size:13px}.meta b{color:var(--muted);font-weight:600}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:18px 0}.kpi,.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi b{display:block;font-size:26px}.kpi span{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.05em}
.verdict{font-size:30px;font-weight:800;padding:6px 20px;border-radius:10px;color:#fff}.verdict.pass{background:var(--pass)}.verdict.fail{background:var(--fail)}
.badge{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:700;color:#fff;background:#6b7280}.badge.pass{background:var(--pass)}.badge.threshold,.badge.error{background:var(--fail)}.badge.interrupted{background:var(--warn)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:13.5px}th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left}tbody tr:nth-child(even),table tr:nth-child(even) td{background:rgba(127,127,127,.05)}
.scroll{overflow-x:auto}.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px}.chart{width:100%;height:auto}.grid{stroke:var(--line)}.ax{font-size:10px}
ul.find{list-style:none;padding:0;display:grid;gap:8px}ul.find li{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--accent);border-radius:8px;padding:9px 13px}ul.find li span{display:block;color:var(--muted);font-size:13px}
.f-fail{border-left-color:var(--fail)!important}.f-warn{border-left-color:var(--warn)!important}.f-ok{border-left-color:var(--pass)!important}
.sample{background:#fef3c7;color:#92400e;border:1px dashed #d97706;padding:8px 12px;border-radius:8px;margin:14px 0;font-weight:600}code{font-size:12.5px}footer{margin-top:40px;color:var(--muted);font-size:12px}
@media print{body{background:#fff}.card,.kpi{break-inside:avoid}}
"""
        doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(data.title)} - {esc(data.target)}</title><style>{css}</style></head><body><main>
<header><div><h1>{esc(data.title)}</h1><div class="muted">{esc(data.target)}</div></div><div class="verdict {vcls}">{verdict}</div></header>
{sample}
<div class="meta"><div><b>Target</b> {esc(data.target)}</div><div><b>Date</b> {esc(data.started)}</div><div><b>Mode</b> {esc(data.mode or '-')}</div>
<div><b>k6</b> {esc(data.k6_version or '-')}</div><div><b>Tool</b> {esc(APP_NAME)} v{VERSION}</div><div><b>Machine</b> {esc(data.machine)}</div></div>
<div class="kpis"><div class="kpi"><span>Tests passed</span><b>{passed}/{len(ran)}</b></div><div class="kpi"><span>Total requests</span><b>{fmt_num(tot_req)}</b></div>
<div class="kpi"><span>Overall error rate</span><b>{tot_err * 100:.2f}%</b></div><div class="kpi"><span>Worst p95</span><b>{worst:,.0f} ms</b></div></div>
<h2>Executive summary</h2><ul class="find">{findings}</ul>
<h2>Results per test</h2><div class="scroll"><table><tr><th></th>{head}</tr>{rows}</table></div>
<h2>Charts</h2>{charts}<div class="grid2">{timelines}</div>
<h2>Endpoint breakdown</h2>{eps or '<p class="muted">No per-endpoint data (raw k6 output not available).</p>'}
<h2>Thresholds</h2><div class="scroll"><table><tr><th>Test</th><th>Threshold</th><th>Result</th></tr>{thr or '<tr><td colspan="3">No thresholds recorded</td></tr>'}</table></div>
<h2>Generated files</h2><ul>{files}</ul>
<footer>Generated by {esc(APP_NAME)} v{VERSION}. Only test systems you own or are authorised to test.</footer></main></body></html>"""
        out.write_text(doc, encoding="utf-8")
        return out

    # ------------------------------------------------------------------ PDF
    def _mpl_charts(self, data: ReportData) -> Dict[str, bytes]:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            return {}
        names = [n for n, t in data.tests.items() if t.has_data]
        if not names:
            return {}
        out: Dict[str, bytes] = {}

        def save(fig: Any, key: str) -> None:
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
            plt.close(fig)
            out[key] = buf.getvalue()

        fig, ax = plt.subplots(figsize=(7.2, 3.0))
        w = 0.26
        for i, (key, lab, c) in enumerate((("med", "median", "#38bdf8"), ("p95", "p95", "#f59e0b"), ("p99", "p99", "#ef4444"))):
            ax.bar([x + (i - 1) * w for x in range(len(names))], [getattr(data.tests[n], key) for n in names], w, label=lab, color=c)
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels([n.title() for n in names])
        ax.set_ylabel("ms")
        ax.set_title("Response time per test")
        ax.legend(frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        save(fig, "latency")
        fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.8))
        axes[0].bar([n.title() for n in names], [data.tests[n].rps for n in names], color="#10b981")
        axes[0].set_title("Requests per second")
        axes[1].bar([n.title() for n in names], [data.tests[n].error_rate * 100 for n in names], color="#ef4444")
        axes[1].set_title("Error rate (%)")
        for a in axes:
            a.spines[["top", "right"]].set_visible(False)
        save(fig, "rps_err")
        tl = [n for n in names if len(data.tests[n].timeline) > 1]
        if tl:
            fig, axes = plt.subplots(2, 2, figsize=(7.2, 4.6))
            for a, n in zip(axes.flat, tl):
                pts = data.tests[n].timeline
                a2 = a.twinx()
                a2.fill_between([p["t"] for p in pts], [p["vus"] for p in pts], color=TEST_COLORS[n], alpha=.15)
                a.plot([p["t"] for p in pts], [p["p95"] for p in pts], color=TEST_COLORS[n], lw=1.6)
                a.set_title(f"{n.title()}: p95 (ms) vs VUs", fontsize=9)
                a.tick_params(labelsize=7)
                a2.tick_params(labelsize=7)
            for a in list(axes.flat)[len(tl):]:
                a.axis("off")
            fig.tight_layout()
            save(fig, "timeline")
        return out

    def build_pdf(self, data: ReportData, out: Path) -> Optional[Path]:
        """Build the PDF with reportlab. Returns None when reportlab is not installed."""
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate,
                                            Spacer, Table, TableStyle)
        except ImportError:
            return None
        esc = htmllib.escape
        ss = getSampleStyleSheet()
        body = ParagraphStyle("b", parent=ss["Normal"], fontSize=9, leading=12)
        small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#64748b"))
        h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=17, textColor=colors.HexColor("#0f172a"), spaceBefore=6)
        h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12.5, textColor=colors.HexColor("#0369a1"), spaceBefore=10)
        names = [n for n, t in data.tests.items() if t.has_data]

        def draw_page(canvas: Any, doc: Any) -> None:
            canvas.saveState()
            w, h = A4
            if data.sample:
                canvas.setFont("Helvetica-Bold", 70)
                canvas.setFillColorRGB(0.9, 0.2, 0.2, alpha=0.08)
                canvas.translate(w / 2, h / 2)
                canvas.rotate(35)
                canvas.drawCentredString(0, 0, "SAMPLE DATA")
                canvas.rotate(-35)
                canvas.translate(-w / 2, -h / 2)
            canvas.setFillColor(colors.HexColor("#64748b"))
            canvas.setFont("Helvetica", 8)
            canvas.drawString(18 * mm, 10 * mm, f"{APP_NAME} v{VERSION}  |  {data.target}")
            canvas.drawRightString(w - 18 * mm, 10 * mm, f"Page {doc.page}")
            canvas.setStrokeColor(colors.HexColor("#0ea5e9"))
            canvas.setLineWidth(1.2)
            canvas.line(18 * mm, h - 14 * mm, w - 18 * mm, h - 14 * mm)
            canvas.restoreState()

        def badge(status: str) -> Any:
            return Paragraph(f'<font color="{STATUS_COLOR.get(status, "#6b7280")}"><b>{STATUS_LABEL.get(status, status)}</b></font>', body)

        story: List[Any] = []
        ov = "PASS" if data.overall_pass else "FAIL"
        vc = "#16a34a" if data.overall_pass else "#dc2626"
        story += [Spacer(1, 40 * mm), Paragraph(esc(data.title), ParagraphStyle("t", parent=ss["Title"], fontSize=28, alignment=0)),
                  Paragraph(esc(data.target), ParagraphStyle("t2", parent=body, fontSize=15, textColor=colors.HexColor("#0369a1"))),
                  Spacer(1, 10 * mm),
                  Paragraph(f'<font color="{vc}" size="34"><b>{ov}</b></font>', body), Spacer(1, 8 * mm)]
        if data.sample:
            story += [Paragraph('<font color="#92400e"><b>SAMPLE DATA</b> - synthetic numbers for documentation.</font>', body), Spacer(1, 4 * mm)]
        meta = [["Target", data.target], ["Date", data.started], ["Mode", data.mode or "-"], ["k6", data.k6_version or "-"],
                ["Tool", f"{APP_NAME} v{VERSION}"], ["Machine", data.machine], ["Author", data.author or "-"]]
        t = Table([[Paragraph(f"<b>{k}</b>", body), Paragraph(esc(str(v)), body)] for k, v in meta], colWidths=[28 * mm, 140 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [t, PageBreak()]

        story.append(Paragraph("Executive summary", h1))
        hdr = [Paragraph(f"<b>{x}</b>", body) for x in ("Test", "Verdict", "Requests", "Req/s", "Error", "p95 ms", "p99 ms")]
        rows = [hdr] + [[Paragraph(n.title(), body), badge(data.tests[n].status), fmt_num(data.tests[n].requests), fmt_num(data.tests[n].rps, 1),
                         f"{data.tests[n].error_rate * 100:.2f}%", fmt_num(data.tests[n].p95), fmt_num(data.tests[n].p99)] for n in names]
        tb = Table(rows, colWidths=[28 * mm, 24 * mm, 26 * mm, 24 * mm, 22 * mm, 22 * mm, 22 * mm], repeatRows=1)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")), ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        story += [tb, Paragraph("Findings and recommendations", h2)]
        sev = {"ok": "#16a34a", "info": "#0369a1", "warn": "#d97706", "fail": "#dc2626"}
        for f in data.findings:
            story.append(Paragraph(f'<font color="{sev[f.severity]}"><b>[{f.severity.upper()}]</b></font> <b>{esc(f.title)}</b><br/><font color="#64748b">{esc(f.detail)}</font>', body))
            story.append(Spacer(1, 2.5 * mm))

        story += [Paragraph("Results per test", h1)]
        mrows = [[Paragraph("<b>Metric</b>", body)] + [Paragraph(f"<b>{n.title()}</b>", body) for n in names]]
        for label, key, kind in self.METRIC_ROWS:
            mrows.append([Paragraph(label, body)] + [self._fmt(data.tests[n], key, kind) for n in names])
        cw = (174 * mm - 34 * mm) / max(len(names), 1)
        mt = Table(mrows, colWidths=[34 * mm] + [cw] * len(names), repeatRows=1)
        mt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")), ("FONTSIZE", (0, 0), (-1, -1), 8.5)]))
        story.append(mt)

        charts = self._mpl_charts(data)
        story.append(Paragraph("Charts", h1))
        if charts:
            for key in ("latency", "rps_err", "timeline"):
                if key in charts:
                    img = Image(io.BytesIO(charts[key]))
                    ratio = img.imageHeight / float(img.imageWidth)
                    img.drawWidth, img.drawHeight = 170 * mm, 170 * mm * ratio
                    story += [img, Spacer(1, 3 * mm)]
        else:
            story.append(Paragraph("Charts need matplotlib: pip install matplotlib", small))

        story.append(Paragraph("Endpoint breakdown", h1))
        any_ep = False
        for n in names:
            lst = sorted(data.tests[n].endpoints, key=lambda e: -e["p95"])[:8]
            if not lst:
                continue
            any_ep = True
            er = [[Paragraph(f"<b>{x}</b>", small) for x in ("Endpoint", "Requests", "Avg ms", "p95 ms", "Errors")]]
            er += [[Paragraph(esc(e["name"])[:60], small), fmt_num(e["count"]), fmt_num(e["avg"]), fmt_num(e["p95"]), f"{e['error_rate'] * 100:.1f}%"] for e in lst]
            et = Table(er, colWidths=[74 * mm, 24 * mm, 22 * mm, 22 * mm, 22 * mm], repeatRows=1)
            et.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")), ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")), ("FONTSIZE", (0, 0), (-1, -1), 8)]))
            story.append(KeepTogether([Paragraph(f"{n.title()}: slowest endpoints", h2), et]))
        if not any_ep:
            story.append(Paragraph("No per-endpoint data available.", small))

        story.append(Paragraph("Thresholds", h1))
        tr = [[Paragraph(f"<b>{x}</b>", small) for x in ("Test", "Threshold", "Result")]]
        for n, ts in data.tests.items():
            for expr, ok in ts.thresholds.items():
                tr.append([Paragraph(n.title(), small), Paragraph(esc(expr), small),
                           Paragraph(f'<font color="{"#16a34a" if ok else "#dc2626"}"><b>{"PASS" if ok else "FAIL"}</b></font>', small)])
        if len(tr) > 1:
            tt = Table(tr, colWidths=[28 * mm, 110 * mm, 30 * mm], repeatRows=1)
            tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")), ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1"))]))
            story.append(tt)
        story += [Paragraph("Generated files", h1)] + [Paragraph(esc(f), small) for f in data.files]
        doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm, bottomMargin=18 * mm,
                                title=data.title, author=data.author or APP_NAME)
        doc.build(story, onFirstPage=draw_page, onLaterPages=draw_page)
        return out

    # ------------------------------------------------------------------ demo data
    @staticmethod
    def build_demo_data() -> ReportData:
        """Synthetic, deterministic data for documentation screenshots (labelled SAMPLE DATA)."""
        rng = random.Random(42)
        eps_def = [("/", 0.8), ("/api/products", 1.3), ("/api/users", 1.0), ("/api/orders", 1.9), ("/search", 2.4), ("/login", 1.1)]
        specs = {  # peak = highest per-bucket p95 (ms); scale = share of peak that the whole-run p95 reaches
            "baseline": dict(vus=5, dur=130, base=215, peak=262, exp=1.0, rps=21, err=0.001, scale=0.95, status="pass"),
            "spike": dict(vus=200, dur=190, base=240, peak=2900, exp=2.2, rps=148, err=0.034, scale=0.80, status="threshold"),
            "soak": dict(vus=50, dur=1800, base=190, peak=520, exp=1.0, rps=118, err=0.004, scale=0.92, status="pass"),
            "stress": dict(vus=400, dur=480, base=250, peak=4000, exp=3.0, rps=203, err=0.092, scale=0.80, status="threshold"),
        }
        data = ReportData(title="Performance Test Report", target="example.com", mode="crawl", started="2026-12-13 10:42:07",
                          k6_version="1.4.0", machine="Linux 6.8 / Python 3.12 / 8 CPU", author="PremanTerminal", sample=True)
        limits = {"baseline": (800, 1500, .01), "spike": (2000, 4000, .05), "soak": (1000, 2000, .01), "stress": (1500, 3000, .05)}
        for name, s in specs.items():
            tl: List[Dict[str, float]] = []
            n = 60
            for i in range(n):
                f = i / (n - 1)
                if name == "baseline":
                    vus = 5.0
                elif name == "spike":
                    vus = 10 if f < .2 else (10 + 190 * (f - .2) / .1 if f < .3 else (200 if f < .6 else (200 - 190 * (f - .6) / .1 if f < .7 else 10)))
                elif name == "soak":
                    vus = 50 * min(1, f / .05)
                else:
                    vus = 400 * (int(f * 4 + .999) / 4) if f > 0.02 else 20
                share = (vus / s["vus"]) ** s["exp"]
                if name == "soak":
                    p95 = s["base"] + (s["peak"] - s["base"]) * f  # slow upward drift over time
                elif name == "baseline":
                    p95 = s["base"] + 30 * share
                else:
                    p95 = s["base"] + (s["peak"] - s["base"]) * share
                p95 += rng.uniform(-0.03, 0.03) * p95
                tl.append({"t": f * s["dur"], "vus": float(round(vus)), "p95": max(40.0, p95), "rps": s["rps"] * (0.3 + 0.7 * vus / s["vus"])})
            p95 = s["peak"] * s["scale"]
            reqs = s["rps"] * s["dur"]
            ts = TestStats(name=name, status=s["status"], requests=reqs, rps=s["rps"], error_rate=s["err"], avg=p95 * .42, min=round(s["base"] * .22, 1),
                           med=p95 * .33, max=p95 * 2.6, p90=p95 * .85, p95=p95, p99=p95 * 1.55, sent=reqs * 740, received=reqs * 9400,
                           vus_max=s["vus"], iterations=reqs, duration_s=s["dur"], timeline=tl)
            for fn, mult in eps_def:
                cnt = int(reqs / len(eps_def) * rng.uniform(.8, 1.2))
                ts.endpoints.append({"name": fn, "count": cnt, "avg": ts.avg * mult * .8, "p95": ts.p95 * mult * .85, "max": ts.max * mult,
                                     "errors": int(cnt * s["err"] * mult), "error_rate": s["err"] * mult})
            lim = limits[name]
            ts.thresholds = {f"http_req_duration: p(95)<{lim[0]}": ts.p95 < lim[0], f"http_req_duration: p(99)<{lim[1]}": ts.p99 < lim[1],
                             f"http_req_failed: rate<{lim[2]}": ts.error_rate < lim[2], "checks: rate>0.95": name != "stress"}
            data.tests[name] = ts
        data.files = [f"example.com_20261213-104207_{t}.{e}" for t in TEST_TYPES for e in ("js", "json", "log")] + [
            "example.com_20261213-104207_summary.html", "example.com_20261213-104207_summary.pdf", "discovered_urls.txt"]
        data.findings = analyse(data)
        return data


# =============================================================================
# 10. CLI
# =============================================================================
EPILOG = f"""\
examples:
  {CMD} --list
  {CMD} --mode crawl --target https://example.com --tests baseline,spike
  {CMD} --mode get  --target https://api.example.com --tests all --yes
  {CMD} --mode post --target https://api.example.com --records 500 --seed 42
  {CMD} --mode post --target https://api.example.com --dry-run

exit codes:
  0 OK | 1 thresholds failed | 2 usage/config error | 3 k6 missing | 130 interrupted

Only test systems you own or have written permission to test.
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=CMD, formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG,
        description=f"{APP_NAME} v{VERSION}: baseline, spike, soak and stress tests with k6, "
                    "plus an HTML + PDF report.")
    p.add_argument("--list", action="store_true", help="list modes, tests, config files, previous results and environment")
    p.add_argument("--mode", choices=MODES, help="crawl = discover links from a target; get/post = use your own endpoint lists")
    p.add_argument("--target", metavar="URL", help="base URL (required for crawl, base for relative endpoints)")
    p.add_argument("--tests", default="all", metavar="LIST",
                   help="comma list of baseline,spike,soak,stress or 'all' (default: all)")
    p.add_argument("--config", metavar="PATH", help="config directory or config.ini (default: ./config)")
    p.add_argument("--seed", type=int, metavar="N", help="seed for reproducible dummy data")
    p.add_argument("--records", type=int, metavar="N", help="dummy records per POST endpoint (default from config: 1000)")
    p.add_argument("--dry-run", action="store_true", help="generate data and k6 scripts, print k6 commands, do not run k6")
    p.add_argument("--yes", action="store_true", help="skip confirmations (authorisation, crawl review)")
    p.add_argument("--no-color", action="store_true", help="disable colours (also honours NO_COLOR)")
    p.add_argument("--verbose", action="store_true", help="show k6 output and debug details")
    p.add_argument("--quiet", action="store_true", help="only warnings, errors and the final verdict")
    p.add_argument("--no-pdf", action="store_true", help="do not build the PDF report")
    p.add_argument("--no-html", action="store_true", help="do not build the HTML report")
    p.add_argument("--version", action="version", version=f"{CMD} {VERSION}")
    p.add_argument("--ui-demo", action="store_true", help=argparse.SUPPRESS)
    return p


def _has(module: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def cmd_list(ui: TerminalUI, cfg: Config) -> int:
    ui.section("Modes")
    ui.table(["Mode", "Description"], [["crawl", "discover links/forms/APIs from --target, then test them"],
                                       ["get", "use GET endpoints from config/endpoints_get.txt"],
                                       ["post", "use POST endpoints + fields from config/endpoints_post.txt (seeded data)"]])
    ui.section("Tests")
    rows = []
    for t in TEST_TYPES:
        try:
            rows.append([t, K6ScriptGenerator.DESCRIPTIONS[t], fmt_dur(test_total_seconds(t, cfg))])
        except ConfigError as exc:
            rows.append([t, ui.paint(str(exc), C.RED), "-"])
    ui.table(["Test", "Description", "Duration"], rows)
    ui.section("Config files")
    rows = []
    for name in ("config.ini", "endpoints_get.txt", "endpoints_post.txt"):
        f = cfg.config_dir / name
        rows.append([ui.paint("found", C.GREEN) if f.is_file() else ui.paint("missing", C.YELLOW), str(f)])
    ui.table(["State", "Path"], rows)
    ui.section("Previous results")
    root = cfg.result_dir
    folders = sorted([d for d in root.iterdir() if d.is_dir()], reverse=True)[:15] if root.is_dir() else []
    if folders:
        ui.table(["Folder", "Files"], [[d.name, str(sum(1 for _ in d.iterdir()))] for d in folders])
    else:
        ui.raw(ui.paint(f"  none yet ({root})", C.GRAY))
    ui.section("Environment")
    k6v = K6Runner.check_k6()
    env_rows = [["Python", platform.python_version()], ["OS", f"{platform.system()} {platform.release()}"],
                ["k6", ui.paint(f"v{k6v}", C.GREEN) if k6v else ui.paint("not found (see --help / README)", C.RED)]]
    for label, mod in (("requests", "requests"), ("beautifulsoup4", "bs4"), ("faker", "faker"),
                       ("reportlab", "reportlab"), ("matplotlib", "matplotlib")):
        env_rows.append([label, ui.paint("installed", C.GREEN) if _has(mod) else ui.paint("optional, not installed", C.GRAY)])
    ui.table(["Component", "Status"], env_rows)
    return EXIT_OK


def _parse_tests(text: str) -> List[str]:
    items = [x.strip().lower() for x in text.split(",") if x.strip()]
    if not items or "all" in items:
        return list(TEST_TYPES)
    bad = [x for x in items if x not in TEST_TYPES]
    if bad:
        raise ConfigError(f"Unknown test(s): {', '.join(bad)}. Choose from {', '.join(TEST_TYPES)} or all")
    return [t for t in TEST_TYPES if t in items]


def _run(args: argparse.Namespace, ui: TerminalUI) -> int:
    cfg = load_config(args.config)
    if args.ui_demo:
        _ui_demo(ui)
        return EXIT_OK
    if args.list:
        ui.banner()
        return cmd_list(ui, cfg)
    ui.banner()
    ui.legend()

    # ---- authorisation
    ui.section("Authorization")
    ui.warn("Load testing can disrupt services. Only test systems you own or have WRITTEN permission to test.")
    if not ui.confirm("I confirm I am authorised to test this target"):
        ui.error("Authorisation not confirmed. Aborting.")
        return EXIT_USAGE
    tests = _parse_tests(args.tests)

    # ---- k6
    ui.section("Preparation")
    k6_version = K6Runner.check_k6()
    with ui.step("Checking k6") as s:
        if k6_version:
            s.ok(f"k6 v{k6_version}")
        elif args.dry_run:
            s.warn("k6 not installed (allowed with --dry-run)")
        else:
            s.fail("k6 not found")
            ui.raw(k6_install_help(), force=True)
            return EXIT_NO_K6
    with ui.step("Loading configuration") as s:
        s.ok(str(cfg.source) if cfg.source else "built-in defaults (no config.ini found)")

    # ---- mode + target
    mode = args.mode
    if not mode:
        if not (sys.stdin and sys.stdin.isatty()):
            raise ConfigError("--mode is required in non-interactive runs (crawl, get or post)")
        ui.raw("  1) crawl : discover links from a target URL\n  2) get   : my own GET endpoint list\n  3) post  : my own POST endpoint list + seeder")
        mode = {"1": "crawl", "2": "get", "3": "post"}.get(ui.ask("Choose mode [1-3]:"), "")
        if not mode:
            raise ConfigError("No mode selected")
    target = args.target or ""
    if not target and mode == "crawl":
        target = ui.ask("Target URL (e.g. https://example.com):")
        if not target:
            raise ConfigError("--target is required for crawl mode")
    if target and "://" not in target:
        target = "https://" + target

    seeder, gets, posts = Seeder(), [], []
    records = args.records or cfg.records
    gen = K6ScriptGenerator()
    runner = K6Runner(cfg)
    paths: Optional[ResultPaths] = None

    def make_paths(name: str) -> ResultPaths:
        rp = ResultPaths(cfg.result_dir, name)
        rp.ensure()
        return rp

    # ---- endpoints
    if mode == "crawl":
        paths = make_paths(target)
        opts = CrawlOptions.from_config(cfg)
        crawler = Crawler(opts)
        with ui.step(f"Crawling {target}") as s:
            def prog(visited: int, queued: int, found: int, errors: int, cur: str) -> None:
                s.update(min(99, visited / max(opts.max_pages, 1) * 100),
                         f"{visited} visited | {found} found | {errors} err | {cur[-40:]}")
            crawler.on_progress = prog
            result = crawler.crawl(target)
            st = result.stats
            s.ok(f"{len(result.urls)} URLs, {st['forms']} forms, {st['apis']} APIs, {st['assets']} assets in {st['seconds']}s")
        Crawler.save(result, paths)
        chosen = Crawler.review_and_confirm(result, ui)
        if chosen is None:
            ui.error("Aborted after crawl review.")
            return EXIT_USAGE
        gets, posts = crawl_to_endpoints(chosen, result.forms)
        posts = posts[:5]
    elif mode == "get":
        with ui.step("Reading GET endpoints") as s:
            gets = seeder.parse_get_file(cfg.config_dir / "endpoints_get.txt", target)
            s.ok(f"{len(gets)} endpoints") if gets else s.fail("no valid endpoints")
    else:
        with ui.step("Reading POST endpoints") as s:
            posts = seeder.parse_post_file(cfg.config_dir / "endpoints_post.txt", target)
            s.ok(f"{len(posts)} endpoints") if posts else s.fail("no valid endpoints")
    for err in seeder.errors:
        ui.warn(err)
    if not gets and not posts:
        raise ConfigError("No usable endpoints. Check your endpoint files (see README).")
    if paths is None:
        first = (gets or posts)[0].url
        paths = make_paths(target or first)

    # ---- seeding
    datasets: Dict[str, Path] = {}
    if posts:
        with ui.step("Seeding dummy POST data", total=len(posts)) as s:
            datasets = seeder.write_datasets(posts, records, args.seed, cfg.data_dir, lambda p, m: s.update(p, m))
            s.ok(f"{len(posts)} dataset(s) x {records} records ({'faker' if seeder.uses_faker else 'built-in generator'})")

    # ---- scripts
    scripts: Dict[str, Path] = {}
    with ui.step("Generating k6 scripts") as s:
        for t in tests:
            scripts[t] = gen.write(t, paths, gets, posts, cfg, datasets)
        s.ok(f"{len(scripts)} script(s) in {paths.folder}")
    if args.dry_run:
        ui.section("Planned k6 commands (dry run)")
        for t in tests:
            ui.raw("  " + " ".join(f'"{c}"' if " " in c else c for c in runner.build_command(scripts[t], paths, t)))
        ui.steps_summary()
        ui.info("Dry run finished: nothing was executed.")
        return EXIT_OK

    # ---- run
    ui.section("Running tests")
    runs: Dict[str, RunResult] = {}
    for i, t in enumerate(tests, 1):
        ui.overall(i, len(tests), t)
        with ui.step(f"k6 {t} test") as s:
            r = runner.run(scripts[t], paths, t, ui, s)
            runs[t] = r
            ts = parse_summary(t, r.summary_path, r.hs_path, r)
            info = f"p95 {ts.p95:,.0f}ms | err {ts.error_rate * 100:.2f}% | {ts.rps:,.0f} req/s" if ts.has_data else ""
            if r.interrupted:
                s.warn("interrupted, partial results kept")
            elif r.exit_code == 0:
                s.ok(info)
            elif r.exit_code == 99:
                s.fail(f"thresholds crossed | {info}")
            else:
                s.fail(f"k6 exit code {r.exit_code}, see {r.log_path.name}")
        if r.interrupted:
            break

    # ---- report
    ui.section("Report")
    builder = ReportBuilder()
    with ui.step("Collecting results") as s:
        data = builder.collect(paths, {"target": target or paths.target, "mode": mode, "k6_version": k6_version or ""}, runs, cfg)
        s.ok(f"{sum(1 for t in data.tests.values() if t.has_data)} test(s) parsed")
    if not args.no_html:
        with ui.step("Building HTML report") as s:
            s.ok(builder.build_html(data, paths.summary_file("html")).name)
    if not args.no_pdf:
        with ui.step("Building PDF report") as s:
            pdf = builder.build_pdf(data, paths.summary_file("pdf"))
            s.ok(pdf.name) if pdf else s.warn("reportlab missing: pip install reportlab (HTML report was still created)")

    # ---- final summary
    ui.steps_summary()
    ui.summary_box("Results", [("Folder", str(paths.folder)), ("HTML", paths.summary_file("html").name if not args.no_html else "-"),
                               ("PDF", paths.summary_file("pdf").name if not args.no_pdf else "-")])
    interrupted = any(r.interrupted for r in runs.values())
    failed = [t for t, r in runs.items() if not r.passed and not r.interrupted]
    ui.verdict_box(not failed and not interrupted,
                   "interrupted" if interrupted else (f"failed: {', '.join(failed)}" if failed else "all thresholds met"))
    return EXIT_INTERRUPTED if interrupted else (EXIT_THRESHOLD if failed else EXIT_OK)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(message)s")
    ui = TerminalUI(color=not args.no_color, quiet=args.quiet, verbose=args.verbose, assume_yes=args.yes)
    try:
        return _run(args, ui)
    except KeyboardInterrupt:
        ui.error("Interrupted by user")
        return EXIT_INTERRUPTED
    except ConfigError as exc:
        ui.error(str(exc))
        return EXIT_USAGE
    finally:
        ui.close()


if __name__ == "__main__":
    sys.exit(main())
