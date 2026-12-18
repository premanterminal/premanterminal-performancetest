#!/usr/bin/env python3
"""Server lokal untuk dashboard premanterminal-performancetest (hanya standard library).

Jalankan:  python ui/server.py [--port 8765] [--cli PATH] [--allow-host HOST]
Server hanya mendengarkan 127.0.0.1 dan memanggil CLI lewat subprocess.
"""
import argparse, configparser, importlib.util, json, os, platform, random, re, shutil
import signal, subprocess, sys, threading, time, webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

HERE = Path(__file__).resolve().parent
T = r'(?:baseline|spike|soak|stress)'
FILE_RE = re.compile(r'^(?P<tgt>.+)_(?P<ts>\d{8}-\d{6})_(?P<test>%s)(?P<kind>_raw|_hs)?\.(?P<ext>json|log|js)$' % T)
TAG_RE = re.compile(r'^\[\d{2}:\d{2}:\d{2}\]\s*\[(.{4})\]\s?')
LEVEL = {'RUN ': 'i', ' OK ': 'o', 'WARN': 'w', 'FAIL': 'f', 'SKIP': 't'}
FLAGS = {'--dry-run', '--yes', '--no-color', '--verbose', '--quiet', '--no-pdf', '--no-html'}
OPTS = {'--mode': r'(crawl|get|post)', '--target': r'https?://\S+', '--seed': r'\d{1,9}',
        '--records': r'\d{1,6}', '--tests': r'(all|%s(,%s)*)' % (T, T)}
MIME = {'.html': 'text/html; charset=utf-8', '.pdf': 'application/pdf', '.json': 'application/json',
        '.log': 'text/plain; charset=utf-8', '.txt': 'text/plain; charset=utf-8'}
CSP_UI = ("default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
          "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
CSP_FILE = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
CFG = {}
STATE = {'run': None, 'last': None}
LOCK = threading.Lock()


# ---------- lokasi, config, threshold ----------
def base_dir():
    cwd = Path.cwd()
    return cwd if (cwd / 'config').is_dir() else CFG['cli'].parent

def read_cfg():
    cp = configparser.ConfigParser(inline_comment_prefixes=('#', ';'))
    try:
        cp.read(base_dir() / 'config' / 'config.ini', encoding='utf-8')
    except (OSError, configparser.Error):
        pass
    return cp

def result_root():
    d = os.environ.get('PTPERF_RESULT_DIR') or read_cfg().get('general', 'result_dir', fallback='result')
    p = Path(d)
    return (p if p.is_absolute() else base_dir() / p).resolve()

def thr(test):
    """Threshold dari config.ini. Default 1000 ms dan 1% bila tidak ada (asumsi, cek config Anda)."""
    cp = read_cfg()
    def g(k, d):
        try:
            return float(cp.get(test, k))
        except (configparser.Error, ValueError):
            return d
    e = g('error_rate', 1.0)
    return {'p95': g('p95_ms', 1000.0), 'err': e * 100 if e < 1 else e}  # <1 dianggap pecahan


# ---------- parsing hasil k6 ----------
WANT = ('"http_req_duration"', '"http_req_failed"', '"vus"')

def pct(a, p):
    if not a:
        return 0.0
    a = sorted(a)
    return a[min(len(a) - 1, int(len(a) * p / 100))]

class Bucketer:
    """Mengubah baris NDJSON k6 (--out json) menjadi titik time series per `size` detik."""
    def __init__(self, test, size=5):
        self.test, self.size, self.cur, self.v = test, size, None, 0
        self._clr()
    def _clr(self):
        self.d, self.f = [], []
    def point(self):
        if not self.d and not self.v:
            return None
        return {'test': self.test, 'vus': int(self.v), 'rps': len(self.d) / self.size, 'p95': pct(self.d, 95),
                'err': 100 * sum(self.f) / len(self.f) if self.f else 0.0}
    def feed(self, line):
        if not any(w in line for w in WANT):
            return None
        try:
            r = json.loads(line)
            dt = r['data']
            t = datetime.fromisoformat(dt['time'][:19]).timestamp()
        except (ValueError, KeyError, TypeError):
            return None
        if r.get('type') != 'Point':
            return None
        k, out = int(t // self.size), None
        if self.cur is None:
            self.cur = k
        elif k > self.cur:
            out = self.point()
            self._clr()
            self.cur = k
        m, v = r.get('metric'), dt.get('value', 0)
        if m == 'http_req_duration':
            self.d.append(v)
        elif m == 'http_req_failed':
            self.f.append(v)
        elif m == 'vus':
            self.v = v
        return out
    def flush(self):
        p = self.point()
        self._clr()
        return p

def series(path, test):
    b, pts = Bucketer(test), []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            p = b.feed(line)
            if p:
                pts.append(p)
    p = b.flush()
    if p:
        pts.append(p)
    return pts

def endpoints(paths):
    acc = {}
    for path in paths:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"http_req_duration"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    tg, v = r['data'].get('tags') or {}, r['data']['value']
                except (ValueError, KeyError, TypeError):
                    continue
                e = acc.setdefault(tg.get('name') or tg.get('url') or '?', [0, []])
                e[0] += 1
                if len(e[1]) < 4000:
                    e[1].append(v)
                else:
                    j = random.randrange(e[0])
                    if j < 4000:
                        e[1][j] = v
    out = [{'name': n, 'reqs': c, 'p95': pct(s, 95)} for n, (c, s) in acc.items()]
    return sorted(out, key=lambda x: -x['p95'])[:15]

def mv(m):
    return m.get('values', m) if isinstance(m, dict) else {}

def num(d, *ks):
    for k in ks:
        if isinstance(d.get(k), (int, float)):
            return float(d[k])
    return None

def summarize(test, path):
    """Baca file --summary-export. Mendukung bentuk lama (datar) dan baru ('values')."""
    try:
        M = json.loads(Path(path).read_text('utf-8')).get('metrics', {})
    except (OSError, ValueError, AttributeError):
        return None
    d, q, f, vm = (mv(M.get(k, {})) for k in ('http_req_duration', 'http_reqs', 'http_req_failed', 'vus_max'))
    t, p95 = thr(test), num(d, 'p(95)') or 0.0
    rate = num(f, 'rate', 'value')
    if rate is None:
        ps, fl = f.get('passes', 0), f.get('fails', 0)
        rate = ps / (ps + fl) if ps + fl else 0.0
    err = rate * 100
    return {'test': test, 'pass': p95 <= t['p95'] and err <= t['err'], 'reqs': int(num(q, 'count') or 0),
            'rps': num(q, 'rate') or 0.0, 'err': err, 'avg': num(d, 'avg') or 0.0, 'p95': p95,
            'p99': num(d, 'p(99)'), 'vus': int(num(vm, 'max', 'value') or 0)}

def findings(res, pts):
    out = []
    for r in res:
        if r['pass']:
            continue
        t, a = thr(r['test']), [p for p in pts if p['test'] == r['test']]
        x = next((p for p in a if p['p95'] > t['p95']), None)
        y = next((p for p in a if p['err'] > t['err']), None)
        if x:
            out.append(f"{r['test']}: p95 melewati {t['p95']:.0f} ms pada sekitar {x['vus']} VUs.")
        if y:
            out.append(f"{r['test']}: error rate melewati {t['err']:g}% pada sekitar {y['vus']} VUs.")
        if not (x or y):
            out.append(f"{r['test']}: threshold gagal (p95 {r['p95']:.0f} ms, error {r['err']:.2f}%).")
    return out or (['Semua tes yang dijalankan lulus threshold.'] if res else [])


# ---------- pemindaian folder result/ ----------
def scan(root, since=0):
    """-> {'folder|target_timestamp': {'files': {test: {'sum'|'raw'|'hs': Path}}, 'mt': float}}"""
    runs = {}
    if not root.is_dir():
        return runs
    for d in (x for x in root.iterdir() if x.is_dir()):
        for f in d.iterdir():
            m = FILE_RE.match(f.name)
            if not m or m['ext'] != 'json':
                continue
            try:
                mt = f.stat().st_mtime
            except OSError:
                continue
            if mt < since:
                continue
            r = runs.setdefault(f'{d.name}|{m["tgt"]}_{m["ts"]}', {'files': {}, 'mt': 0})
            r['files'].setdefault(m['test'], {})[(m['kind'] or '_sum').lstrip('_')] = f
            r['mt'] = max(r['mt'], mt)
    return runs

def load_run(key):
    r = scan(result_root()).get(key)
    if not r:
        return None
    order = sorted(r['files'].items(), key=lambda kv: max(p.stat().st_mtime for p in kv[1].values()))
    pts, res = [], []
    for t, fs in order:
        if 'raw' in fs:
            pts += series(fs['raw'], t)
        if 'sum' in fs:
            s = summarize(t, fs['sum'])
            if s:
                res.append(s)
    ep = endpoints([fs['raw'] for _, fs in order if 'raw' in fs])
    return {'points': pts, 'results': res, 'endpoints': ep, 'findings': findings(res, pts)}

def runs_list():
    items = sorted(scan(result_root()).items(), key=lambda kv: -kv[1]['mt'])[:50]
    out = []
    for k, v in items:
        tgt, ts = k.split('|', 1)[1].rsplit('_', 1)
        when = datetime.strptime(ts, '%Y%m%d-%H%M%S')
        out.append({'id': k, 'label': f"{tgt}  {when:%Y-%m-%d %H:%M}  ({', '.join(sorted(v['files']))})"})
    return out

def k6_version():
    b = os.environ.get('PTPERF_K6_BIN') or shutil.which('k6')
    if not b:
        return None
    try:
        o = subprocess.run([b, 'version'], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'v?(\d+\.\d+\.\d+)', o)
    return m.group(1) if m else (o.strip()[:40] or None)

def env():
    pk = {'requests': 'requests', 'beautifulsoup4': 'bs4', 'faker': 'faker', 'reportlab': 'reportlab', 'matplotlib': 'matplotlib'}
    return {'k6': k6_version(), 'python': platform.python_version(), 'os': f'{platform.system()} {platform.release()}',
            'packages': {k: importlib.util.find_spec(v) is not None for k, v in pk.items()}, 'thresholds': thr('baseline')}


# ---------- menjalankan CLI ----------
def validate(args):
    if not isinstance(args, list):
        raise ValueError('args harus berupa list.')
    out, seen, i = [], {}, 0
    while i < len(args):
        a = str(args[i])
        if a in FLAGS:
            out.append(a)
            i += 1
        elif a in OPTS:
            v = str(args[i + 1]) if i + 1 < len(args) else ''
            if not re.fullmatch(OPTS[a], v):
                raise ValueError(f'Nilai tidak valid untuk {a}.')
            out += [a, v]
            seen[a] = v
            i += 2
        else:
            raise ValueError(f'Argumen tidak diizinkan: {a}')
    if '--yes' not in out:
        raise ValueError('Centang pernyataan izin pengujian (--yes) dulu.')
    if '--mode' not in seen or '--target' not in seen:
        raise ValueError('--mode dan --target wajib diisi.')
    host = urlparse(seen['--target']).hostname or ''
    if CFG['allow'] and host not in CFG['allow']:
        raise ValueError(f'Host {host} tidak ada di daftar --allow-host server.')
    if '--no-color' not in out:
        out.append('--no-color')
    return out

class Run:
    def __init__(self):
        self.events, self.cond, self.closed, self.proc, self.start = [], threading.Condition(), False, None, time.time()
    def emit(self, **ev):
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()
    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()

def start_run(args):
    with LOCK:
        r = STATE['run']
        if r and not r.closed:
            raise RuntimeError('Masih ada run yang berjalan.')
        run = STATE['run'] = Run()
    kw = {'start_new_session': True} if os.name != 'nt' else {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    e = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8', NO_COLOR='1')
    try:
        run.proc = subprocess.Popen([sys.executable, str(CFG['cli']), *args], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                                    bufsize=1, env=e, **kw)
    except OSError as ex:
        run.close()
        raise RuntimeError(f'Gagal menjalankan CLI: {ex}')
    threading.Thread(target=work, args=(run,), daemon=True).start()

def tail(run, tails, test, path):
    if path not in tails:  # tes baru dimulai: tutup bucket terakhir tes sebelumnya
        for s in tails.values():
            p = s['b'].flush()
            if p:
                run.emit(type='metric', **p)
        tails[path] = {'b': Bucketer(test), 'pos': 0, 'buf': b''}
    st = tails[path]
    try:
        with open(path, 'rb') as f:
            f.seek(st['pos'])
            chunk = f.read(8 << 20)
    except OSError:
        return
    st['pos'] += len(chunk)
    *lines, st['buf'] = (st['buf'] + chunk).split(b'\n')
    for ln in lines:
        p = st['b'].feed(ln.decode('utf-8', 'replace'))
        if p:
            run.emit(type='metric', **p)

def watch(run, tails, known):
    runs = scan(result_root(), run.start - 1)
    for _, r in sorted(runs.items(), key=lambda kv: kv[1]['mt']):
        for t, fs in r['files'].items():
            if 'raw' in fs:
                tail(run, tails, t, fs['raw'])
            if 'sum' in fs and fs['sum'] not in known:
                s = summarize(t, fs['sum'])
                if s:
                    known.add(fs['sum'])
                    run.emit(type='test', result=s)

def work(run):
    tails, known, stop_mon, last_prog = {}, set(), threading.Event(), 0.0
    def monitor():
        while True:
            fin = stop_mon.is_set()
            try:
                watch(run, tails, known)
            except Exception as ex:  # pemantau tidak boleh mematikan run
                run.emit(type='log', line=f'Pemantau hasil error: {ex}', level='w')
            if fin:
                return
            time.sleep(1)
    th = threading.Thread(target=monitor, daemon=True)
    th.start()
    for raw in run.proc.stdout:
        line = raw.strip()
        if not line:
            continue
        if 'ETA' in line:  # baris progres: batasi 1 per 5 detik
            if time.time() - last_prog < 5:
                continue
            last_prog = time.time()
        m = TAG_RE.match(line)
        run.emit(type='log', line=line[m.end():] if m else line, level=LEVEL.get(m.group(1), 'i') if m else 'i')
    code = run.proc.wait()
    stop_mon.set()
    th.join()
    for s in tails.values():
        p = s['b'].flush()
        if p:
            run.emit(type='metric', **p)
    runs = scan(result_root(), run.start - 1)
    key = max(runs, key=lambda k: runs[k]['mt']) if runs else None
    STATE['last'] = key
    d = load_run(key) if key else None
    msg = {0: ('Selesai.', 'o'), 1: ('Selesai, threshold gagal.', 'f'), 2: ('Argumen atau konfigurasi tidak valid.', 'f'),
           3: ('k6 tidak terpasang.', 'f'), 130: ('Dihentikan, hasil parsial disimpan.', 'w')}.get(code, (f'Proses berakhir, kode {code}.', 'f'))
    run.emit(type='log', line=msg[0], level=msg[1])
    run.emit(type='done', run=key, code=code, endpoints=d['endpoints'] if d else [], findings=d['findings'] if d else [])
    run.close()

def stop_run():
    r = STATE['run']
    if not r or r.closed or not r.proc or r.proc.poll() is not None:
        return False
    try:
        if os.name == 'nt':
            r.proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(r.proc.pid, signal.SIGINT)  # CLI + k6 satu grup, CLI menulis hasil parsial
    except OSError:
        pass
    def escalate():
        time.sleep(20)
        if r.proc.poll() is None:
            r.proc.terminate()
            time.sleep(5)
        if r.proc.poll() is None:
            r.proc.kill()
    threading.Thread(target=escalate, daemon=True).start()
    return True

def make_report(body):
    key = body.get('run')
    key = STATE['last'] if key in (None, '', 'current', 'live') else key
    if not isinstance(key, str) or '|' not in key:
        raise ValueError('Belum ada run yang bisa dibuat laporannya.')
    folder, stem = key.split('|', 1)
    if not re.fullmatch(r'[\w.\-]+', folder) or not re.fullmatch(r'[\w.\-]+_\d{8}-\d{6}', stem):
        raise ValueError('ID run tidak valid.')
    urls = {}
    for fmt in body.get('formats') or ['html']:
        if fmt not in ('html', 'pdf'):
            raise ValueError('Format tidak dikenal.')
        p = result_root() / folder / f'{stem}_summary.{fmt}'
        if not p.is_file():
            raise LookupError(f'{p.name} belum ada. CLI membuat laporan di akhir run (cek opsi --no-{fmt}'
                              + (' dan paket reportlab/matplotlib' if fmt == 'pdf' else '') + ').')
        urls[fmt] = '/files/' + quote(f'{folder}/{p.name}')
    return {'url': next(iter(urls.values())), 'urls': urls}


# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    server_version = 'ptperf-ui'
    def log_message(self, *a):
        pass
    def _host_ok(self):
        return (self.headers.get('Host') or '').lower() in {f'127.0.0.1:{CFG["port"]}', f'localhost:{CFG["port"]}'}
    def _origin_ok(self):
        o = self.headers.get('Origin')
        return o is None or o in {f'http://127.0.0.1:{CFG["port"]}', f'http://localhost:{CFG["port"]}'}
    def _send(self, code, body=b'', ctype='application/json; charset=utf-8', extra=()):
        self.send_response(code)
        for k, v in (('Content-Type', ctype), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                     ('X-Content-Type-Options', 'nosniff'), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {'error': 'Host tidak diizinkan'})
        p = urlparse(self.path).path
        try:
            if p in ('/', '/index.html'):
                return self._send(200, (HERE / 'dashboard.html').read_bytes(), 'text/html; charset=utf-8',
                                  [('Content-Security-Policy', CSP_UI), ('X-Frame-Options', 'DENY')])
            if p == '/api/env':
                return self._json(200, env())
            if p == '/api/runs':
                return self._json(200, runs_list())
            if p.startswith('/api/runs/'):
                d = load_run(unquote(p[len('/api/runs/'):]))
                return self._json(200, d) if d else self._json(404, {'error': 'Run tidak ditemukan'})
            if p == '/api/stream':
                return self._stream()
            if p.startswith('/files/'):
                return self._file(unquote(p[len('/files/'):]))
            self._json(404, {'error': 'Tidak ada'})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._json(500, {'error': str(e)})

    def do_POST(self):
        if not self._host_ok() or not self._origin_ok():
            return self._json(403, {'error': 'Asal permintaan ditolak'})
        p = urlparse(self.path).path
        try:
            if p == '/api/stop':
                return self._json(200, {'stopped': stop_run()})
            if 'application/json' not in (self.headers.get('Content-Type') or ''):
                return self._json(415, {'error': 'Gunakan application/json'})
            n = int(self.headers.get('Content-Length') or 0)
            if n > 65536:
                return self._json(413, {'error': 'Permintaan terlalu besar'})
            body = json.loads(self.rfile.read(n) or b'{}')
            if not isinstance(body, dict):
                raise ValueError('Body harus berupa objek JSON.')
            if p == '/api/run':
                start_run(validate(body.get('args') or []))
                return self._json(202, {'id': 'live'})
            if p == '/api/report':
                return self._json(200, make_report(body))
            self._json(404, {'error': 'Tidak ada'})
        except ValueError as e:
            self._json(400, {'error': str(e)})
        except LookupError as e:
            self._json(404, {'error': str(e)})
        except RuntimeError as e:
            self._json(409, {'error': str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._json(500, {'error': str(e)})

    def _stream(self):
        run = STATE['run']
        if not run:
            return self._send(204)
        try:
            i = int(self.headers.get('Last-Event-ID') or -1) + 1
        except ValueError:
            i = 0
        self.send_response(200)
        for k, v in (('Content-Type', 'text/event-stream'), ('Cache-Control', 'no-store')):
            self.send_header(k, v)
        self.end_headers()
        try:
            while True:
                with run.cond:
                    if i >= len(run.events) and not run.closed:
                        run.cond.wait(15)
                    batch, closed = run.events[i:], run.closed
                if not batch:
                    if closed:
                        break
                    self.wfile.write(b': ping\n\n')
                    self.wfile.flush()
                    continue
                for ev in batch:
                    self.wfile.write(f'id: {i}\ndata: {json.dumps(ev)}\n\n'.encode())
                    i += 1
                self.wfile.flush()
        except OSError:
            pass

    def _file(self, rel):
        root = result_root()
        f = (root / rel).resolve()
        if root not in f.parents or f.suffix not in MIME or not f.is_file():
            return self._json(404, {'error': 'Berkas tidak ada'})
        extra = [('Content-Security-Policy', CSP_FILE)] if f.suffix == '.html' else []
        self._send(200, f.read_bytes(), MIME[f.suffix], extra)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Dashboard web lokal untuk premanterminal-performancetest')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--cli', help='path premanterminal-performancetest.py (default: satu level di atas ui/)')
    ap.add_argument('--allow-host', action='append', default=[], help='batasi target uji ke host ini (boleh berulang)')
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args(argv)
    cli = Path(a.cli) if a.cli else HERE.parent / 'premanterminal-performancetest.py'
    if not cli.is_file():
        sys.exit(f'CLI tidak ditemukan: {cli}. Gunakan --cli PATH.')
    CFG.update(cli=cli.resolve(), allow=set(a.allow_host), port=a.port)
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), H)
    srv.daemon_threads = True
    url = f'http://127.0.0.1:{a.port}/'
    print(f'Dashboard: {url}  (Ctrl+C untuk berhenti)')
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop_run()
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
