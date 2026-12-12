#!/usr/bin/env python3
"""Test double for k6 (development only). Set PTPERF_K6_BIN to this file to exercise
premanterminal-performancetest without k6 installed. It reads the generated script,
simulates a compressed test run and writes k6-compatible output files."""
import json as _json, os, random, re, sys, time, datetime as dt

class json:  # compact separators like real k6 output
    dumps = staticmethod(lambda o: _json.dumps(o, separators=(',', ':')))
    dump = staticmethod(lambda o, f: _json.dump(o, f))
    loads = staticmethod(_json.loads)

def main():
    a = sys.argv[1:]
    if a and a[0] == "version":
        print("k6 v1.4.0 (fake test double)"); return 0
    summary = raw = hs = script = None
    i = 1
    while i < len(a):
        if a[i] == "--summary-export": summary = a[i + 1]; i += 2
        elif a[i] == "--out": raw = a[i + 1].split("=", 1)[1]; i += 2
        elif a[i] == "-e": hs = a[i + 1].split("=", 1)[1]; i += 2
        else: script = a[i]; i += 1
    src = open(script, encoding="utf-8").read()
    test = re.search(r"- (\w+) test", src).group(1).lower()
    stages = json.loads(re.search(r"stages: (\[.*?\]),\n", src).group(1))
    names = re.findall(r'"name": "([^"]+)"', src) or ["/"]
    p95lim = float(re.search(r"p\(95\)<(\d+)", src).group(1))
    peak = max(s["target"] for s in stages)
    rng = random.Random(7)
    sim_s = 6.0
    steps = 60
    t0 = dt.datetime.now()
    reqs = fails = 0
    durs = []
    base = {"baseline": 140, "spike": 260, "soak": 190, "stress": 300}[test]
    errp = {"baseline": 0.001, "spike": 0.03, "soak": 0.004, "stress": 0.09}[test]
    with open(raw, "w") as fh:
        for s in range(steps):
            f = s / (steps - 1)
            vus = max(1, int(peak * (0.2 + 0.8 * min(1, f * 2) if test != "spike" else (1 if 0.3 < f < 0.6 else 0.15))))
            ts = (t0 + dt.timedelta(seconds=f * 600)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "+00:00"
            fh.write(json.dumps({"type": "Point", "metric": "vus", "data": {"time": ts, "value": vus, "tags": {}}}) + "\n")
            for _ in range(40):
                nm = rng.choice(names)
                d = base + vus * (0.9 if test == "stress" else 0.35) + rng.expovariate(1 / 40)
                failed = 1 if rng.random() < errp * (1 + vus / peak) else 0
                tags = {"name": nm}
                fh.write(json.dumps({"type": "Point", "metric": "http_req_duration", "data": {"time": ts, "value": d, "tags": tags}}) + "\n")
                fh.write(json.dumps({"type": "Point", "metric": "http_req_failed", "data": {"time": ts, "value": failed, "tags": tags}}) + "\n")
                fh.write(json.dumps({"type": "Point", "metric": "iterations", "data": {"time": ts, "value": 1, "tags": {}}}) + "\n")
                reqs += 1; fails += failed; durs.append(d)
            fh.flush()
            print(f"running ({int(f*600)//60}m{int(f*600)%60:02d}.0s), {vus:02d}/{peak} VUs, {reqs} complete and 0 interrupted iterations", flush=True)
            time.sleep(sim_s / steps)
    durs.sort()
    q = lambda p: durs[int(len(durs) * p) - 1]
    dur = {"avg": sum(durs) / len(durs), "min": durs[0], "med": q(.5), "max": durs[-1], "p(90)": q(.9), "p(95)": q(.95), "p(99)": q(.99)}
    rate = fails / reqs
    errlim = float(re.search(r"http_req_failed: \['rate<([\d.]+)'", src).group(1))
    ok95, ok_err = dur["p(95)"] < p95lim, rate < errlim
    thr = {"p(95)<%g" % p95lim: not ok95}
    summ = {"metrics": {
        "http_reqs": {"count": reqs, "rate": reqs / 600},
        "http_req_failed": {"value": rate, "passes": fails, "fails": reqs - fails, "thresholds": {"rate<%g" % errlim: not ok_err}},
        "http_req_duration": dict(dur, thresholds=thr),
        "data_sent": {"count": reqs * 700, "rate": 1}, "data_received": {"count": reqs * 9000, "rate": 1},
        "vus_max": {"value": peak, "min": 0, "max": peak}, "iterations": {"count": reqs, "rate": reqs / 600}}}
    json.dump(summ, open(summary, "w"))
    if hs:
        hsd = {"metrics": {k: {"values": v, "thresholds": {kk: {"ok": not vv} for kk, vv in v.get("thresholds", {}).items()}} for k, v in summ["metrics"].items()},
               "state": {"testRunDurationMs": 600000}}
        json.dump(hsd, open(hs, "w"))
    print(f"  ptperf {test}: {reqs} requests, p95 {dur['p(95)']:.0f}ms")
    return 0 if (ok95 and ok_err) else 99

if __name__ == "__main__":
    sys.exit(main())
