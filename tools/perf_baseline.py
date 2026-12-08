"""Performance baseline and regression check for page reads and 小Pai runs (W19, P259).

Three commands; all read only:

- ``http``: time each request of a suite (``config/perf/read-suite.json``) against a
  running API, ``--repeat`` times after one warm-up. Records client wall time and the
  API's own ``Server-Timing`` (app time, SQL time, SQL statement count) per request.
- ``agent``: aggregate the run traces (``tools/xiaopai_trace.py``) of recent 小Pai runs:
  active time, first output, model calls, tokens, cache hit, per-tool time.
- ``compare``: compare two baseline files and exit 1 when a measure got slower than
  the tolerance allows. This is the regression check to run after an optimization.

    server/.venv/bin/python tools/perf_baseline.py http --api http://127.0.0.1:8911 \
        --account .local/personal-preview/account.json --out base.json
    server/.venv/bin/python tools/perf_baseline.py agent \
        --runtime .local/personal-preview/runtime.json --since 2026-11-28 --out agent.json
    server/.venv/bin/python tools/perf_baseline.py compare base.json after.json

The session token is read from the account file and never printed or written out.
"""

import argparse
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "config/perf/read-suite.json"
TIMING = re.compile(r'(app|db);dur=([0-9.]+)(?:;desc="([0-9]+) queries")?')


def _pct(values, q):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[index], 1)


def _stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    return {"n": len(values), "p50": round(statistics.median(values), 1),
            "p95": _pct(values, 0.95), "max": round(max(values), 1)}


def _get(api, path, token, timeout):
    request = urllib.request.Request(api.rstrip("/") + path, headers={
        "Authorization": f"Bearer {token}", "X-Request-ID": f"perf-{time.time_ns():x}"[:64],
    })
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            status, headers = response.status, response.headers
    except urllib.error.HTTPError as error:
        status, headers = error.code, error.headers
    except (urllib.error.URLError, TimeoutError):
        return {"status": "timeout", "wall_ms": (time.perf_counter() - started) * 1000}
    out = {"status": status, "wall_ms": (time.perf_counter() - started) * 1000}
    for name, dur, count in TIMING.findall(headers.get("Server-Timing", "")):
        out[f"{name}_ms"] = float(dur)
        if count:
            out["db_queries"] = int(count)
    return out


def _discover(api, token, timeout):
    """The first readable project, for the suite's path placeholders."""
    request = urllib.request.Request(api.rstrip("/") + "/v1/personal/projects?page_size=1",
                                     headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read())
    items = data.get("items") or data.get("projects") or []
    if not items:
        return {}
    first = items[0]
    ids = {key: (first.get(key) or {}).get("id") for key in ("category", "product", "project")}
    return {f"{key}_id": str(value) for key, value in ids.items() if value}


def run_http(args):
    token = json.loads(Path(args.account).read_text())["token"]
    suite = json.loads(Path(args.suite).read_text())
    values = _discover(args.api, token, args.timeout)
    results = {}
    for item in suite["requests"]:
        try:
            path = item["path"].format(**values)
        except KeyError:
            results[item["name"]] = {"skipped": "no readable project"}
            continue
        if "{}" in path or "//" in path.split("?")[0]:
            results[item["name"]] = {"skipped": "placeholder unresolved"}
            continue
        _get(args.api, path, token, args.timeout)  # warm-up, not counted
        samples = [_get(args.api, path, token, args.timeout) for _ in range(args.repeat)]
        statuses = sorted({str(s["status"]) for s in samples})
        results[item["name"]] = {
            "path": item["path"], "statuses": statuses,
            "wall_ms": _stats([s["wall_ms"] for s in samples]),
            "app_ms": _stats([s.get("app_ms") for s in samples]),
            "db_ms": _stats([s.get("db_ms") for s in samples]),
            "db_queries": _stats([s.get("db_queries") for s in samples]),
        }
        line = results[item["name"]]
        print(f"{item['name']:<20} {','.join(statuses):<8} wall p50 {line['wall_ms']['p50']:>8} "
              f"p95 {line['wall_ms']['p95']:>8} ms  db {line['db_ms']['p50']} ms "
              f"/ {line['db_queries']['p50']} queries", file=sys.stderr)
    return {"kind": "http", "version": 1, "captured_at": datetime.now(UTC).isoformat(),
            "api": args.api, "repeat": args.repeat, "suite": str(Path(args.suite)),
            "results": results}


def run_agent(args):
    sys.path[:0] = [str(ROOT / "tools")]
    import xiaopai_trace as tracing

    engine = tracing.connect(args)
    found = tracing.traces(engine, tracing.recent(engine, args.since, args.scan, args.tenant))
    finished = [t for t in found if t["run"]["status"] in {"completed", "partial"}]
    calls = [c for t in finished for c in t["model_calls"] if c["state"] == "completed"]
    tools = {}
    for t in finished:
        for tool in t["tools"]:
            tools.setdefault(tool["tool"], []).append(tool["duration_ms"])
    findings = {}
    for t in finished:
        for f in t["findings"]:
            findings[f["code"]] = findings.get(f["code"], 0) + 1
    results = {
        "active_ms": _stats([t["time"]["active_ms"] for t in finished]),
        "first_output_ms": _stats([t["time"]["first_output_ms"] for t in finished]),
        "model_calls_per_run": _stats([t["summary"]["model_calls"] for t in finished]),
        "model_ms_per_run": _stats([t["time"]["model_ms"] for t in finished]),
        "unattributed_ms": _stats([t["time"]["unattributed_ms"] for t in finished]),
        "call_first_output_ms": _stats([c["first_output_ms"] for c in calls]),
        "call_total_ms": _stats([c["total_ms"] for c in calls]),
        "call_input_tokens": _stats([c["input_tokens"] for c in calls]),
        "call_cache_hit_ratio": _stats([
            c["cache_hit_ratio"] * 100 for c in calls if c["cache_hit_ratio"] is not None]),
        **{f"tool:{name}_ms": _stats(values) for name, values in sorted(tools.items())
           if len([v for v in values if v is not None]) >= 3},
    }
    return {"kind": "agent", "version": 1, "captured_at": datetime.now(UTC).isoformat(),
            "since": args.since, "runs": len(found), "finished_runs": len(finished),
            "statuses": {s: sum(t["run"]["status"] == s for t in found)
                         for s in sorted({t["run"]["status"] for t in found})},
            "finding_counts": dict(sorted(findings.items(), key=lambda kv: -kv[1])),
            "results": results}


def _measures(baseline):
    """name -> (p50, p95) for every timing measure in a baseline."""
    out = {}
    for name, value in baseline["results"].items():
        if baseline["kind"] == "http":
            if isinstance(value, dict) and "wall_ms" in value:
                out[f"{name}.wall_ms"] = value["wall_ms"]
                out[f"{name}.db_queries"] = value["db_queries"]
        elif name.endswith("_ms") or name in {"model_calls_per_run", "call_input_tokens"}:
            out[name] = value
    return out


def run_compare(args):
    base = json.loads(Path(args.base).read_text())
    new = json.loads(Path(args.new).read_text())
    if base["kind"] != new["kind"]:
        raise SystemExit("Compare two baselines of the same kind.")
    old, now_ = _measures(base), _measures(new)
    worse = []
    print(f"{'measure':<40} {'base p50':>10} {'new p50':>10} {'change':>8}")
    for name in sorted(old.keys() & now_.keys()):
        a, b = old[name].get("p50"), now_[name].get("p50")
        if a is None or b is None:
            continue
        change = (b - a) / a if a else 0.0
        mark = ""
        floor = args.floor_queries if name.endswith("db_queries") else args.floor_ms
        if change > args.tolerance and b - a > floor:
            mark = "  slower"
            worse.append(name)
        elif change < -args.tolerance and a - b > floor:
            mark = "  faster"
        print(f"{name:<40} {a:>10} {b:>10} {change:>+8.0%}{mark}")
    if worse:
        print(f"\n{len(worse)} measure(s) slower than {args.tolerance:.0%}: {', '.join(worse)}")
        sys.exit(1)
    print("\nNo measure slower than the tolerance.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    http = sub.add_parser("http")
    http.add_argument("--api", required=True)
    http.add_argument("--account", required=True, help="JSON file with the session token")
    http.add_argument("--suite", default=str(SUITE))
    http.add_argument("--repeat", type=int, default=5)
    http.add_argument("--timeout", type=float, default=60)
    http.add_argument("--out")
    agent = sub.add_parser("agent")
    where = agent.add_mutually_exclusive_group(required=True)
    where.add_argument("--runtime")
    where.add_argument("--database-url")
    agent.add_argument("--since", required=True)
    agent.add_argument("--scan", type=int, default=300)
    agent.add_argument("--tenant")
    agent.add_argument("--out")
    compare = sub.add_parser("compare")
    compare.add_argument("base")
    compare.add_argument("new")
    compare.add_argument("--tolerance", type=float, default=0.25)
    compare.add_argument("--floor-ms", type=float, default=50)
    compare.add_argument("--floor-queries", type=float, default=2)
    args = parser.parse_args(argv)
    if args.command == "compare":
        run_compare(args)
        return
    result = run_http(args) if args.command == "http" else run_agent(args)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
