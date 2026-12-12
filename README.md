<div align="center">

# PremanTerminal PerformanceTest

**Crawl or list your endpoints, seed dummy data, run baseline / spike / soak / stress tests with k6, and get one HTML + PDF report.**

[English](README.md) | [Bahasa Indonesia](README.id.md)

![Python](https://img.shields.io/badge/python-3.8%2B-blue) ![k6](https://img.shields.io/badge/engine-k6-7d64ff) ![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey) ![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)

<img src="assets/demo.svg" alt="Animated terminal simulation" width="100%">

</div>

> Illustrations and report screenshots in this README are generated from **sample data**, not from a real system.

## 1. Overview and features

`premanterminal-performancetest` is a single-file Python CLI (standard library only, optional extras) that drives [k6](https://k6.io).

- **Three input modes**: `crawl` (discover URLs, forms and JavaScript APIs from a target), `get` (your own GET list) and `post` (your own POST list with field definitions).
- **Advanced crawler**: robots.txt + Crawl-delay, sitemaps (index and gzip), forms, `srcset`, meta refresh, API discovery inside JS files, URL normalisation, trap protection (repeating paths, calendars, session IDs), retries with backoff, review step before testing.
- **Seeder**: realistic, unique dummy payloads that follow the fields you declare. Reproducible with `--seed`.
- **Four tests**: baseline, spike, soak, stress. All stages come from `config.ini` and are capped by `max_vus`.
- **RapidScan-style terminal**: spinner, progress bar, colours, timestamps, elapsed time, ETA, live VUs / req/s / p95 / error rate, final summary table and verdict.
- **Results folder** created only when missing: `result/<target>-<YYYY>-<MM>-<MonthName>/`.
- **One HTML report and one PDF report** with verdicts, charts, per-endpoint breakdown and automatic findings.
- Safe by default: authorisation prompt, `max_vus` cap, Ctrl+C keeps partial results.

## 2. Demo and screenshots

Terminal (`--ui-demo`):

![Terminal run](docs/screenshots/terminal-run.png)

HTML report (light and dark mode follow your system):

![HTML report summary](docs/screenshots/report-html-summary.png)

<details><summary>Full HTML report page</summary>

![HTML report full](docs/screenshots/report-html-full.png)

</details>

PDF report:

| Page 1 (cover) | Page 2 (summary, results) |
|---|---|
| ![PDF page 1](docs/screenshots/report-pdf-page-1.png) | ![PDF page 2](docs/screenshots/report-pdf-page-2.png) |

Architecture:

![Architecture](assets/architecture.svg)

## 3. Requirements and installation

You need **Python 3.8+** and **k6**. Everything else is optional.

### Windows

```powershell
winget install Python.Python.3.12
winget install k6 --source winget        # or: choco install k6
python --version ; k6 version
```

### macOS

```bash
brew install python k6
python3 --version && k6 version
```

### Linux (Debian/Ubuntu)

```bash
sudo apt update && sudo apt install -y python3 python3-pip python3-venv
# k6: follow https://grafana.com/docs/k6/latest/set-up/install-k6/  (adds the apt repo), or:
sudo snap install k6
```

Fedora/RHEL: `sudo dnf install python3 https://dl.k6.io/rpm/repo.rpm && sudo dnf install k6`.
Docker fallback for k6: `docker run --rm -i grafana/k6 run - < script.js`.

### Optional packages (virtual environment recommended)

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

| Package | Enables | Without it |
|---|---|---|
| `requests` | faster crawler HTTP client | built-in `urllib` is used |
| `beautifulsoup4` | tolerant HTML parsing | built-in `html.parser` |
| `faker` | richer dummy data | built-in generator |
| `reportlab` | **PDF** report | only HTML report (a hint is printed) |
| `matplotlib` | charts in the PDF | PDF without charts |

Verify: `python3 premanterminal-performancetest.py --list`.

## 4. Run it as a short command (no `python`, no `./`)

Goal: `premanterminal-performancetest --help` from any folder.

**Linux / macOS** (shebang + `chmod +x` + symlink):

```bash
chmod +x premanterminal-performancetest.py
mkdir -p ~/.local/bin
ln -sf "$PWD/premanterminal-performancetest.py" ~/.local/bin/premanterminal-performancetest
export PATH="$HOME/.local/bin:$PATH"      # add this line to ~/.bashrc or ~/.zshrc
premanterminal-performancetest --help
```

Or simply run `./install.sh`.

**Windows**: run `powershell -ExecutionPolicy Bypass -File .\install.ps1`. It creates `%USERPROFILE%\.ptperf\bin\premanterminal-performancetest.cmd` and adds that folder to your user PATH. Open a new terminal, then `premanterminal-performancetest --help`. Manual option: put the provided `premanterminal-performancetest.cmd` in a folder that is on your PATH.

**Any OS via pip / pipx** (creates a real console script from `pyproject.toml`):

```bash
pip install -e .            # or: pipx install --editable .
premanterminal-performancetest --help
```

The script name has hyphens, so it cannot be imported. The package `premanterminal_performancetest/` is a tiny wrapper that loads the root file by path; use an **editable** install so the root file is found.

Config, `data/` and `result/` are looked up in the current folder when it contains `config/`, otherwise next to the script.

## 5. Quick start

```bash
# 1) Crawl a site you own, run every test (long: soak defaults to 30 min)
premanterminal-performancetest --mode crawl --target https://example.com

# 2) Short smoke run
premanterminal-performancetest --mode crawl --target https://example.com --tests baseline

# 3) Your own GET endpoints (edit config/endpoints_get.txt)
premanterminal-performancetest --mode get --target https://api.example.com --tests baseline,spike

# 4) Your own POST endpoints with seeded data (edit config/endpoints_post.txt)
premanterminal-performancetest --mode post --target https://api.example.com --records 500 --seed 42

# 5) Preview only: seeds data, writes k6 scripts, prints the k6 commands
premanterminal-performancetest --mode post --target https://api.example.com --dry-run
```

Each test type:

```bash
premanterminal-performancetest --mode get --target https://api.example.com --tests baseline
premanterminal-performancetest --mode get --target https://api.example.com --tests spike
premanterminal-performancetest --mode get --target https://api.example.com --tests soak
premanterminal-performancetest --mode get --target https://api.example.com --tests stress
```

## 6. CLI reference

| Flag | Meaning |
|---|---|
| `--help` | usage and examples |
| `--list` | modes, tests, config files, previous results, k6/Python/OS, optional packages |
| `--version` | version |
| `--mode {crawl,get,post}` | input mode (interactive menu if omitted in a terminal) |
| `--target URL` | base URL (required for crawl; base for relative endpoints) |
| `--tests LIST` | `baseline,spike,soak,stress` or `all` (default) |
| `--config PATH` | config directory or `config.ini` (default `./config`) |
| `--seed N` | reproducible dummy data |
| `--records N` | records per POST endpoint (default from config: 1000) |
| `--dry-run` | generate scripts and data, print k6 commands, do not run k6 |
| `--yes` | skip confirmations (authorisation and crawl review), for CI |
| `--no-color` | plain output (also honours `NO_COLOR`) |
| `--verbose` / `--quiet` | show k6 output and debug / only warnings, errors and verdict |
| `--no-pdf` / `--no-html` | skip a report format |

Environment variables: `PTPERF_K6_BIN` (path to k6), `PTPERF_RESULT_DIR` (results folder), `PTPERF_FORCE_COLOR` / `FORCE_COLOR` (colours when piping).

Real `--help` output:

```text
usage: premanterminal-performancetest [-h] [--list] [--mode {crawl,get,post}]
                                      [--target URL] [--tests LIST]
                                      [--config PATH] [--seed N] [--records N]
                                      [--dry-run] [--yes] [--no-color]
                                      [--verbose] [--quiet] [--no-pdf]
                                      [--no-html] [--version]

PremanTerminal PerformanceTest v1.0.0: baseline, spike, soak and stress tests with k6, plus an HTML + PDF report.

options:
  -h, --help            show this help message and exit
  --list                list modes, tests, config files, previous results and
                        environment
  --mode {crawl,get,post}
                        crawl = discover links from a target; get/post = use
                        your own endpoint lists
  --target URL          base URL (required for crawl, base for relative
                        endpoints)
  --tests LIST          comma list of baseline,spike,soak,stress or 'all'
                        (default: all)
  --config PATH         config directory or config.ini (default: ./config)
  --seed N              seed for reproducible dummy data
  --records N           dummy records per POST endpoint (default from config:
                        1000)
  --dry-run             generate data and k6 scripts, print k6 commands, do
                        not run k6
  --yes                 skip confirmations (authorisation, crawl review)
  --no-color            disable colours (also honours NO_COLOR)
  --verbose             show k6 output and debug details
  --quiet               only warnings, errors and the final verdict
  --no-pdf              do not build the PDF report
  --no-html             do not build the HTML report
  --version             show program's version number and exit

examples:
  premanterminal-performancetest --list
  premanterminal-performancetest --mode crawl --target https://example.com --tests baseline,spike
  premanterminal-performancetest --mode get  --target https://api.example.com --tests all --yes
  premanterminal-performancetest --mode post --target https://api.example.com --records 500 --seed 42
  premanterminal-performancetest --mode post --target https://api.example.com --dry-run

exit codes:
  0 OK | 1 thresholds failed | 2 usage/config error | 3 k6 missing | 130 interrupted

Only test systems you own or have written permission to test.
```

Real `--list` output (shortened):

```text


=== MODES =======================================================
┌───────┬──────────────────────────────────────────────────────────────────────────┐
│ Mode  │ Description                                                              │
├───────┼──────────────────────────────────────────────────────────────────────────┤
│ crawl │ discover links/forms/APIs from --target, then test them                  │
│ get   │ use GET endpoints from config/endpoints_get.txt                          │
│ post  │ use POST endpoints + fields from config/endpoints_post.txt (seeded data) │
└───────┴──────────────────────────────────────────────────────────────────────────┘

=== TESTS =======================================================
┌──────────┬────────────────────────────────────────────────────────────────┬──────────┐
│ Test     │ Description                                                    │ Duration │
├──────────┼────────────────────────────────────────────────────────────────┼──────────┤
│ baseline │ Low constant load to measure normal performance.               │ 01:20    │
│ spike    │ Sudden traffic burst, then recovery.                           │ 02:50    │
│ soak     │ Moderate load for a long time to expose leaks and degradation. │ 34:00    │
│ stress   │ Ramp up in steps until the breaking point.                     │ 08:00    │
└──────────┴────────────────────────────────────────────────────────────────┴──────────┘

=== CONFIG FILES ================================================
┌───────┬─────────────────────────────────────────────┐
│ State │ Path                                        │
├───────┼─────────────────────────────────────────────┤
│ found │ ./config/config.ini         │
│ found │ ./config/endpoints_get.txt  │
│ found │ ./config/endpoints_post.txt │
└───────┴─────────────────────────────────────────────┘

=== PREVIOUS RESULTS ============================================
┌─────────────────────────────────┬───────┐
│ Folder                          │ Files │
├─────────────────────────────────┼───────┤
│ localhost_8765-2026-12-December │ 15    │
└─────────────────────────────────┴───────┘

=== ENVIRONMENT =================================================
┌────────────────┬─────────────────────────────────┐
│ Component      │ Status                          │
├────────────────┼─────────────────────────────────┤
│ Python         │ 3.12.3                          │
│ OS             │ Linux 6.18.44-fc-v1607          │
│ k6             │ not found (see --help / README) │
```

## 7. Configuration reference

### `config/config.ini`

Every key is optional. Main sections:

| Section | Keys |
|---|---|
| `[general]` | `max_vus` (hard cap, default 500), `records`, `body_format` (`json`/`form`), `user_agent`, `sleep_min`, `sleep_max`, `result_dir`, `data_dir` |
| `[headers]` | custom headers sent by the crawler and k6, for example `Authorization = Bearer TOKEN` |
| `[crawler]` | `max_depth`, `max_pages`, `concurrency`, `timeout`, `delay`, `retries`, `respect_robots`, `include_subdomains`, `use_sitemap`, `parse_js`, `cookies`, `include_regex`, `exclude_regex` |
| `[baseline]`, `[soak]` | `vus`, `duration`, `ramp`, `p95_ms`, `p99_ms`, `error_rate` |
| `[spike]`, `[stress]` | `stages` as `duration:vus,...`, `p95_ms`, `p99_ms`, `error_rate` |
| `[report]` | `title`, `author`, `logo_path` |

### `config/endpoints_get.txt`

```text
/
/api/products?limit=20
/api/users | header:X-Client=ptperf
/search | query:q=laptop; query:page=1
https://api.example.com/v1/health
```

One endpoint per line, `#` comments, blank lines ignored. Relative paths are joined with `--target`. Options after `|` are separated by `;`.

### `config/endpoints_post.txt`

```text
/api/users  | name:name, email:email, age:int(18-60), active:bool, role:enum(admin|user|guest)
/api/orders | user_id:int(1-1000), items:list, note:text, total:float(5-500), created:datetime
```

Field types: `string`, `text`, `int(min-max)`, `float(min-max)`, `bool`, `email`, `phone`, `uuid`, `date`, `datetime`, `url`, `name`, `address`, `password`, `enum(a|b|c)`, `list`.
Errors are reported with file name and line number, and one bad line never stops the run.

## 8. The seeder

For every POST endpoint the seeder writes `data/<endpoint>.json` (default 1000 unique records, e.g. unique emails). k6 loads it through `SharedArray`, so memory stays low even with many VUs. Use `--seed 42` for identical data on every run. In `crawl` mode, POST forms found on pages are converted to POST endpoints and field types are guessed from field names (`email`, `password`, `phone`, ...).

## 9. Terminal indicators

```text
[12:04:31] [RUN ] [ 2/4] ⠹ k6 spike test  ███████░░░░░░░░░ 58%  elapsed 00:12  ETA 00:09  VUs 120 | 85 req/s | err 0.4% | p95 312ms
```

| Colour | Meaning |
|---|---|
| cyan | info / in progress `[RUN ]` |
| green | OK / pass `[ OK ]` |
| yellow | warning / slow `[WARN]` |
| red | failure `[FAIL]` |
| magenta | section headers |
| blue | timestamps, elapsed time, ETA |
| gray | secondary details `[SKIP]` |

Live numbers come from k6's JSON stream. In CI (no TTY) the spinner is replaced by plain timestamped lines.

## 10. Results folder

```text
result/
└── example.com-2026-12-December/          created only if missing
    ├── example.com_20261213-104207_baseline.js        generated k6 script
    ├── example.com_20261213-104207_baseline.json      k6 --summary-export
    ├── example.com_20261213-104207_baseline_raw.json  k6 --out json (every data point)
    ├── example.com_20261213-104207_baseline_hs.json   handleSummary data
    ├── example.com_20261213-104207_baseline.log       k6 console output
    ├── ... same for spike, soak, stress
    ├── discovered_urls.txt, discovered_forms.json, discovered_assets.txt   (crawl mode)
    ├── example.com_20261213-104207_summary.html
    └── example.com_20261213-104207_summary.pdf
```

The target name is sanitised for the file system; month names are always English; timestamp format is `YYYYMMDD-HHMMSS`.

## 11. HTML and PDF reports

Both contain: cover (target, date, mode, k6/tool versions, machine), executive summary with PASS/FAIL per test, per-test table (requests, req/s, error rate, avg/min/med/max/p90/p95/p99, data sent/received, max VUs, iterations, duration), charts (latency, req/s, error rate, VUs-vs-latency timeline), slowest endpoints, thresholds, rule-based findings (for example "p95 exceeded 1 s at ~300 VUs"), and the list of generated files. The HTML is fully offline (inline CSS and SVG, light/dark, print friendly). Partial runs (Ctrl+C or only some tests) are handled.

## 12. How each test works (defaults)

| Test | Stages | Purpose |
|---|---|---|
| baseline | ramp 10s → 5 VUs, hold 1m, ramp down | normal performance reference |
| spike | 10s:10, 10s:10, 10s:200, 1m:200, 10s:10, 1m:10, 10s:0 | sudden burst and recovery |
| soak | ramp 2m → 50 VUs, hold 30m, ramp down | leaks and degradation over time |
| stress | 1m:50, 2m:100, 2m:200, 2m:400, 1m:0 | find the breaking point |

Every script has checks (status 2xx/3xx, duration), thresholds (`http_req_failed`, `http_req_duration` p95/p99), per-endpoint `name` tags, random think time and a `handleSummary`.

## 13. CI usage and exit codes

```bash
premanterminal-performancetest --mode get --target https://staging.example.com --tests baseline --yes --no-color --quiet
```

| Code | Meaning |
|---|---|
| 0 | all executed tests passed |
| 1 | thresholds failed (or k6 error) |
| 2 | usage or configuration error |
| 3 | k6 not installed |
| 130 | interrupted (Ctrl+C), partial report still written |

## 14. Troubleshooting and FAQ

**k6 not found.** Install it (section 3) or set `PTPERF_K6_BIN`. `--dry-run` works without k6.
**No colours / garbled bars.** Use `--no-color`, or a UTF-8 terminal (Windows Terminal recommended).
**No PDF.** `pip install reportlab matplotlib`; the HTML report is always created.
**Crawler finds few URLs.** JavaScript-only sites render links in the browser; add the routes to `endpoints_get.txt`. Check `respect_robots`, `max_depth`, `max_pages`, `exclude_regex`.
**Login required.** Put cookies or an `Authorization` header in `config.ini`.
**Is the soak test really 30 minutes?** Yes by default; shorten `[soak] duration` for a smoke test.
**My server returns 429.** You hit a rate limiter: lower `max_vus` or the stage targets.
**`ModuleNotFoundError` when importing the script.** The file name has hyphens; run it as a command or use the wrapper package.

## 15. Legal and ethical disclaimer

Load testing can degrade or take down services and may be illegal without permission. Only test systems you **own** or have **written authorisation** to test. The authors accept no liability for misuse. The tool asks for confirmation before running and caps virtual users by default.

## 16. Contributing and license

Issues and pull requests are welcome. Regenerate the visual assets with `python tools/make_demo_svg.py` and `python tools/make_screenshots.py`. `tools/fake_k6.py` is a k6 test double for development (`PTPERF_K6_BIN=tools/fake_k6.py`).

Licensed under the **GNU General Public License v3.0 or later (GPL-3.0-or-later)** (see `LICENSE`).
