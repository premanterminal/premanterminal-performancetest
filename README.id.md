<div align="center">

# PremanTerminal PerformanceTest

**Crawl atau tulis daftar endpoint, buat data dummy, jalankan tes baseline / spike / soak / stress dengan k6, lalu dapatkan satu laporan HTML + PDF.**

[English](README.md) | [Bahasa Indonesia](README.id.md)

![Python](https://img.shields.io/badge/python-3.8%2B-blue) ![k6](https://img.shields.io/badge/engine-k6-7d64ff) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey) ![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)

<img src="assets/demo.svg" alt="Simulasi terminal beranimasi" width="100%">

</div>

> Ilustrasi dan screenshot laporan di README ini dibuat dari **data contoh**, bukan dari sistem sungguhan.

## 1. Ringkasan dan fitur

`premanterminal-performancetest` adalah CLI Python satu file (hanya pustaka standar, paket tambahan opsional) yang menjalankan [k6](https://k6.io).

- **Tiga mode input**: `crawl` (temukan URL, form, dan API JavaScript dari target), `get` (daftar GET milikmu), dan `post` (daftar POST beserta definisi field).
- **Crawler canggih**: robots.txt + Crawl-delay, sitemap (index dan gzip), form, `srcset`, meta refresh, penemuan API di dalam file JS, normalisasi URL, proteksi crawler trap (path berulang, kalender, session ID), retry dengan backoff, dan tahap review sebelum tes.
- **Seeder**: data dummy realistis dan unik sesuai field yang kamu tulis. Bisa diulang persis dengan `--seed`.
- **Empat tes**: baseline, spike, soak, stress. Semua tahap berasal dari `config.ini` dan dibatasi `max_vus`.
- **Terminal ala RapidScan**: spinner, progress bar, warna, timestamp, waktu berjalan, ETA, VUs / req/s / p95 / error rate langsung, tabel ringkasan akhir, dan verdict.
- **Folder hasil** dibuat hanya jika belum ada: `result/<target>-<TAHUN>-<BULAN>-<NamaBulan>/`.
- **Satu laporan HTML dan satu PDF** berisi verdict, grafik, rincian per endpoint, dan temuan otomatis.
- Aman secara bawaan: konfirmasi izin, batas `max_vus`, Ctrl+C tetap menyimpan hasil parsial.

## 2. Demo dan screenshot

Terminal (`--ui-demo`):

![Terminal berjalan](docs/screenshots/terminal-run.png)

Laporan HTML (mode terang dan gelap mengikuti sistem):

![Ringkasan laporan HTML](docs/screenshots/report-html-summary.png)

<details><summary>Halaman penuh laporan HTML</summary>

![Laporan HTML penuh](docs/screenshots/report-html-full.png)

</details>

Laporan PDF:

| Halaman 1 (sampul) | Halaman 2 (ringkasan, hasil) |
|---|---|
| ![PDF halaman 1](docs/screenshots/report-pdf-page-1.png) | ![PDF halaman 2](docs/screenshots/report-pdf-page-2.png) |

Arsitektur:

![Arsitektur](assets/architecture.svg)

## 3. Kebutuhan dan instalasi

Kamu butuh **Python 3.8+** dan **k6**. Yang lain opsional.

### Windows

```powershell
winget install Python.Python.3.12
winget install k6 --source winget        # atau: choco install k6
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
# k6: ikuti https://grafana.com/docs/k6/latest/set-up/install-k6/  (menambah repo apt), atau:
sudo snap install k6
```

Fedora/RHEL: `sudo dnf install python3 https://dl.k6.io/rpm/repo.rpm && sudo dnf install k6`.
Alternatif Docker untuk k6: `docker run --rm -i grafana/k6 run - < script.js`.

### Paket opsional (disarankan memakai virtual environment)

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

| Paket | Fungsi | Tanpa paket ini |
|---|---|---|
| `requests` | HTTP client crawler lebih cepat | memakai `urllib` bawaan |
| `beautifulsoup4` | parsing HTML lebih toleran | memakai `html.parser` bawaan |
| `faker` | data dummy lebih kaya | generator bawaan |
| `reportlab` | laporan **PDF** | hanya HTML (ada petunjuk di layar) |
| `matplotlib` | grafik di PDF | PDF tanpa grafik |

Verifikasi: `python3 premanterminal-performancetest.py --list`.

## 4. Menjalankan dengan perintah singkat (tanpa `python`, tanpa `./`)

Tujuan: `premanterminal-performancetest --help` dari folder mana pun.

**Linux / macOS** (shebang + `chmod +x` + symlink):

```bash
chmod +x premanterminal-performancetest.py
mkdir -p ~/.local/bin
ln -sf "$PWD/premanterminal-performancetest.py" ~/.local/bin/premanterminal-performancetest
export PATH="$HOME/.local/bin:$PATH"      # tambahkan baris ini ke ~/.bashrc atau ~/.zshrc
premanterminal-performancetest --help
```

Atau cukup jalankan `./install.sh`.

**Windows**: jalankan `powershell -ExecutionPolicy Bypass -File .\install.ps1`. Skrip ini membuat `%USERPROFILE%\.ptperf\bin\premanterminal-performancetest.cmd` dan menambahkan folder itu ke PATH user. Buka terminal baru, lalu `premanterminal-performancetest --help`. Cara manual: letakkan file `premanterminal-performancetest.cmd` di folder yang sudah ada di PATH.

**Semua OS lewat pip / pipx** (membuat console script sungguhan dari `pyproject.toml`):

```bash
pip install -e .            # atau: pipx install --editable .
premanterminal-performancetest --help
```

Nama file memakai tanda minus sehingga tidak bisa di-import. Paket `premanterminal_performancetest/` hanyalah pembungkus kecil yang memuat file root lewat path; pakai instalasi **editable** supaya file root ditemukan.

Config, `data/`, dan `result/` dicari di folder saat ini jika ada `config/`, kalau tidak di samping skrip.

## 5. Mulai cepat

```bash
# 1) Crawl situs milikmu, jalankan semua tes (lama: soak bawaan 30 menit)
premanterminal-performancetest --mode crawl --target https://example.com

# 2) Uji asap singkat
premanterminal-performancetest --mode crawl --target https://example.com --tests baseline

# 3) Endpoint GET milikmu (edit config/endpoints_get.txt)
premanterminal-performancetest --mode get --target https://api.example.com --tests baseline,spike

# 4) Endpoint POST milikmu dengan data seeder (edit config/endpoints_post.txt)
premanterminal-performancetest --mode post --target https://api.example.com --records 500 --seed 42

# 5) Pratinjau saja: buat data, tulis skrip k6, tampilkan perintah k6
premanterminal-performancetest --mode post --target https://api.example.com --dry-run
```

Tiap jenis tes:

```bash
premanterminal-performancetest --mode get --target https://api.example.com --tests baseline
premanterminal-performancetest --mode get --target https://api.example.com --tests spike
premanterminal-performancetest --mode get --target https://api.example.com --tests soak
premanterminal-performancetest --mode get --target https://api.example.com --tests stress
```

## 6. Referensi CLI

| Flag | Arti |
|---|---|
| `--help` | petunjuk dan contoh |
| `--list` | mode, tes, file config, hasil sebelumnya, k6/Python/OS, paket opsional |
| `--version` | versi |
| `--mode {crawl,get,post}` | mode input (menu interaktif jika dikosongkan di terminal) |
| `--target URL` | URL dasar (wajib untuk crawl; basis untuk endpoint relatif) |
| `--tests LIST` | `baseline,spike,soak,stress` atau `all` (bawaan) |
| `--config PATH` | folder config atau `config.ini` (bawaan `./config`) |
| `--seed N` | data dummy bisa diulang persis |
| `--records N` | jumlah record per endpoint POST (bawaan dari config: 1000) |
| `--dry-run` | buat skrip dan data, tampilkan perintah k6, k6 tidak dijalankan |
| `--yes` | lewati konfirmasi (izin dan review crawl), untuk CI |
| `--no-color` | output polos (juga mengikuti `NO_COLOR`) |
| `--verbose` / `--quiet` | tampilkan output k6 dan debug / hanya peringatan, error, dan verdict |
| `--no-pdf` / `--no-html` | lewati salah satu format laporan |

Variabel lingkungan: `PTPERF_K6_BIN` (path k6), `PTPERF_RESULT_DIR` (folder hasil), `PTPERF_FORCE_COLOR` / `FORCE_COLOR` (warna saat output di-pipe).

Output `--help` asli:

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

Output `--list` asli (dipersingkat):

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

## 7. Referensi konfigurasi

### `config/config.ini`

Semua key opsional. Bagian utama:

| Bagian | Key |
|---|---|
| `[general]` | `max_vus` (batas keras, bawaan 500), `records`, `body_format` (`json`/`form`), `user_agent`, `sleep_min`, `sleep_max`, `result_dir`, `data_dir` |
| `[headers]` | header kustom untuk crawler dan k6, misalnya `Authorization = Bearer TOKEN` |
| `[crawler]` | `max_depth`, `max_pages`, `concurrency`, `timeout`, `delay`, `retries`, `respect_robots`, `include_subdomains`, `use_sitemap`, `parse_js`, `cookies`, `include_regex`, `exclude_regex` |
| `[baseline]`, `[soak]` | `vus`, `duration`, `ramp`, `p95_ms`, `p99_ms`, `error_rate` |
| `[spike]`, `[stress]` | `stages` berformat `durasi:vus,...`, `p95_ms`, `p99_ms`, `error_rate` |
| `[report]` | `title`, `author`, `logo_path` |

### `config/endpoints_get.txt`

```text
/
/api/products?limit=20
/api/users | header:X-Client=ptperf
/search | query:q=laptop; query:page=1
https://api.example.com/v1/health
```

Satu endpoint per baris, komentar dengan `#`, baris kosong diabaikan. Path relatif digabung dengan `--target`. Opsi setelah `|` dipisah dengan `;`.

### `config/endpoints_post.txt`

```text
/api/users  | name:name, email:email, age:int(18-60), active:bool, role:enum(admin|user|guest)
/api/orders | user_id:int(1-1000), items:list, note:text, total:float(5-500), created:datetime
```

Tipe field: `string`, `text`, `int(min-max)`, `float(min-max)`, `bool`, `email`, `phone`, `uuid`, `date`, `datetime`, `url`, `name`, `address`, `password`, `enum(a|b|c)`, `list`.
Kesalahan dilaporkan dengan nama file dan nomor baris, dan satu baris yang salah tidak menghentikan proses.

## 8. Seeder

Untuk setiap endpoint POST, seeder menulis `data/<endpoint>.json` (bawaan 1000 record unik, misalnya email unik). k6 memuatnya lewat `SharedArray` sehingga memori tetap hemat walau VU banyak. Pakai `--seed 42` agar datanya sama di tiap run. Pada mode `crawl`, form POST yang ditemukan diubah menjadi endpoint POST dan tipe field ditebak dari namanya (`email`, `password`, `phone`, ...).

## 9. Indikator terminal

```text
[12:04:31] [RUN ] [ 2/4] ⠹ k6 spike test  ███████░░░░░░░░░ 58%  elapsed 00:12  ETA 00:09  VUs 120 | 85 req/s | err 0.4% | p95 312ms
```

| Warna | Arti |
|---|---|
| cyan | info / sedang berjalan `[RUN ]` |
| hijau | OK / lulus `[ OK ]` |
| kuning | peringatan / lambat `[WARN]` |
| merah | gagal `[FAIL]` |
| magenta | judul bagian |
| biru | timestamp, waktu berjalan, ETA |
| abu-abu | detail tambahan `[SKIP]` |

Angka live berasal dari aliran JSON k6. Di CI (tanpa TTY) spinner diganti baris polos bertimestamp.

## 10. Folder hasil

```text
result/
└── example.com-2026-12-December/          dibuat hanya jika belum ada
    ├── example.com_20261213-104207_baseline.js        skrip k6 hasil generate
    ├── example.com_20261213-104207_baseline.json      k6 --summary-export
    ├── example.com_20261213-104207_baseline_raw.json  k6 --out json (semua titik data)
    ├── example.com_20261213-104207_baseline_hs.json   data handleSummary
    ├── example.com_20261213-104207_baseline.log       output konsol k6
    ├── ... sama untuk spike, soak, stress
    ├── discovered_urls.txt, discovered_forms.json, discovered_assets.txt   (mode crawl)
    ├── example.com_20261213-104207_summary.html
    └── example.com_20261213-104207_summary.pdf
```

Nama target dibersihkan agar aman untuk sistem file; nama bulan selalu bahasa Inggris; format timestamp `YYYYMMDD-HHMMSS`.

## 11. Laporan HTML dan PDF

Keduanya berisi: sampul (target, tanggal, mode, versi k6/tool, mesin), ringkasan eksekutif dengan PASS/FAIL per tes, tabel per tes (request, req/s, error rate, avg/min/med/max/p90/p95/p99, data terkirim/diterima, VU maksimum, iterasi, durasi), grafik (latensi, req/s, error rate, timeline VU terhadap latensi), endpoint paling lambat, threshold, temuan berbasis aturan (misalnya "p95 melewati 1 detik di ~300 VU"), dan daftar file hasil. HTML sepenuhnya offline (CSS dan SVG inline, terang/gelap, ramah cetak). Run parsial (Ctrl+C atau hanya sebagian tes) ditangani.

## 12. Cara kerja tiap tes (bawaan)

| Tes | Tahap | Tujuan |
|---|---|---|
| baseline | naik 10s → 5 VU, tahan 1m, turun | acuan performa normal |
| spike | 10s:10, 10s:10, 10s:200, 1m:200, 10s:10, 1m:10, 10s:0 | lonjakan mendadak dan pemulihan |
| soak | naik 2m → 50 VU, tahan 30m, turun | kebocoran dan penurunan performa seiring waktu |
| stress | 1m:50, 2m:100, 2m:200, 2m:400, 1m:0 | mencari titik jenuh |

Setiap skrip punya checks (status 2xx/3xx, durasi), threshold (`http_req_failed`, `http_req_duration` p95/p99), tag `name` per endpoint, jeda acak, dan `handleSummary`.

## 13. Pemakaian di CI dan kode keluar

```bash
premanterminal-performancetest --mode get --target https://staging.example.com --tests baseline --yes --no-color --quiet
```

| Kode | Arti |
|---|---|
| 0 | semua tes yang dijalankan lulus |
| 1 | threshold gagal (atau error k6) |
| 2 | kesalahan penggunaan atau konfigurasi |
| 3 | k6 belum terpasang |
| 130 | dihentikan (Ctrl+C), laporan parsial tetap dibuat |

## 14. Pemecahan masalah dan FAQ

**k6 tidak ditemukan.** Pasang (bagian 3) atau set `PTPERF_K6_BIN`. `--dry-run` tetap jalan tanpa k6.
**Tidak ada warna / bar berantakan.** Pakai `--no-color`, atau terminal UTF-8 (Windows Terminal disarankan).
**PDF tidak dibuat.** `pip install reportlab matplotlib`; laporan HTML selalu dibuat.
**Crawler menemukan sedikit URL.** Situs yang linknya dirender JavaScript di browser perlu rutenya ditambahkan ke `endpoints_get.txt`. Periksa `respect_robots`, `max_depth`, `max_pages`, `exclude_regex`.
**Perlu login.** Isi cookie atau header `Authorization` di `config.ini`.
**Apakah soak benar-benar 30 menit?** Ya secara bawaan; perpendek `[soak] duration` untuk uji asap.
**Server mengembalikan 429.** Kamu terkena rate limiter: turunkan `max_vus` atau target tahap.
**`ModuleNotFoundError` saat meng-import skrip.** Nama file memakai tanda minus; jalankan sebagai perintah atau pakai paket pembungkus.

## 15. Disclaimer hukum dan etika

Load test dapat menurunkan kinerja atau menjatuhkan layanan dan bisa melanggar hukum bila tanpa izin. Hanya uji sistem yang **kamu miliki** atau yang kamu punya **izin tertulis** untuk diuji. Penulis tidak bertanggung jawab atas penyalahgunaan. Tool ini meminta konfirmasi sebelum berjalan dan membatasi virtual user secara bawaan.

## 16. Kontribusi dan lisensi

Issue dan pull request dipersilakan. Buat ulang aset visual dengan `python tools/make_demo_svg.py` dan `python tools/make_screenshots.py`. `tools/fake_k6.py` adalah k6 tiruan untuk pengembangan (`PTPERF_K6_BIN=tools/fake_k6.py`).

Berlisensi **GNU General Public License v3.0 atau yang lebih baru (GPL-3.0-or-later)** (lihat `LICENSE`).
