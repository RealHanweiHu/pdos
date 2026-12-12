"""Local PDOS verification gate. Run with the server virtualenv's Python."""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

TOOLS = Path(__file__).resolve().parent
MAC_LATENCY_CASE = (
    "tests/agent/enterprise_search/test_recovery_pg.py::"
    "test_registered_family_search_and_authority_batch_stay_constant_sql_and_under_one_second"
)


def snapshot(root, checkout):
    """Include the working tree's edits and additions, and omit ignored runtime state."""
    names = subprocess.check_output(
        [
            "git",
            "--no-optional-locks",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        cwd=root,
    )
    for name in os.fsdecode(names).split("\0"):
        source = root / name
        is_env = source.name == ".env" or source.name.startswith(".env.")
        if is_env and not source.name.endswith(".example"):
            continue
        if not name or not source.is_file():
            continue
        target = checkout / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def run_command(args, cwd, env, log):
    with log.open("a") as output:
        print("+", *args, file=output, flush=True)
        return subprocess.run(args, cwd=cwd, env=env, stdout=output, stderr=output).returncode


def result(passed=0, failures=(), **more):
    return {"passed": passed, "failed": len(failures), "failures": list(failures), **more}


def checks(commands, cwd, env, log):
    for index, args in enumerate(commands):
        if run_command(args, cwd, env, log):
            return result(index, [" ".join(map(str, args))])
    return result(len(commands))


def ruff_findings(tree, env, log):
    report = log.with_suffix(".json")
    status = run_command(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            "../ruff.toml",
            "--output-format",
            "json",
            "--output-file",
            report,
            ".",
            "../tools",
        ],
        tree / "server",
        env,
        log,
    )
    if status not in (0, 1) or not report.is_file():
        raise ValueError(f"Ruff could not check {tree.name} (exit {status})")
    sources, findings = {}, Counter()
    for row in json.loads(report.read_text()):
        path = Path(row["filename"])
        if path not in sources:
            sources[path] = path.read_bytes().splitlines()
        lines = sources[path][row["location"]["row"] - 1 : row["end_location"]["row"]]
        findings[(str(path.relative_to(tree)), row["code"], row["message"], tuple(lines))] += 1
    return findings


def lint(work, root, env, log, ledger):
    current = ruff_findings(work, env, log)
    baselines = [key for key in ledger if key.startswith("ruff@")]
    covered = Counter()
    if baselines and current:
        (key,) = baselines
        baseline = work.parent / "ruff-reference"
        baseline.mkdir()
        # D931 measured the same two directories. Recheck its immutable commit using
        # the gate's Ruff executable and the reference rules, from the same cwd.
        with tempfile.TemporaryFile() as archive:
            subprocess.run(
                ["git", "archive", key.split("@")[1], "server", "tools", "ruff.toml"],
                cwd=root,
                stdout=archive,
                check=True,
            )
            archive.seek(0)
            with tarfile.open(fileobj=archive) as files:
                files.extractall(baseline, filter="data")
        original = ruff_findings(baseline, env, log.with_stem("ruff-reference"))
        covered = current & original
    extra = current - covered
    with log.open("a") as out:
        for (path, code, message, _lines), count in extra.items():
            print(f"{path}: {code} {message} ({count})", file=out)
    return {
        "passed": int(not extra),
        "failed": extra.total(),
        "known_count": covered.total(),
        "diagnostics": current.total(),
        "ledger": ledger[baselines[0]] if covered else None,
    }


def contracts(root, env, log):
    before = root.parent / "expected-contracts"
    shutil.copytree(root / "contracts", before)
    return checks(
        [
            [sys.executable, "tools/validate_contracts.py"],
            [sys.executable, "tools/export_contracts.py"],
            ["diff", "-qr", before, root / "contracts"],
        ],
        root,
        env,
        log,
    )


def known_issue(ledger, node, detail):
    issue = ledger.get(node)
    if node == MAC_LATENCY_CASE and (
        sys.platform != "darwin" or "assert statistics.quantiles(durations" not in detail
    ):
        return None
    return issue


def pytest_stage(root, env, log, ledger, state, tests):
    xml = log.with_suffix(".xml")
    args = [
        "-q",
        "--disable-warnings",
        "--tb=short",
        "-o",
        "junit_family=legacy",
        "--junitxml",
        str(xml),
    ]
    if state:
        cmd = [sys.executable, TOOLS / "check_gate.py", "_pg", str(state), *args, *tests]
    else:
        workers = ["-n", "4"] if importlib.util.find_spec("xdist") else []
        cmd = [sys.executable, "-m", "pytest", "-p", "check_gate_pytest", *workers, *args, "tests"]
    status = run_command(cmd, root / "server", env, log)
    if status not in (0, 1) or not xml.exists():
        return result(failures=[f"pytest exited {status}"])
    passed = skipped = 0
    new, known = [], {}
    for case in ElementTree.parse(xml).iter("testcase"):
        module = case.get("file", "")
        classes = case.get("classname", "").removeprefix(module[:-3].replace("/", ".")).strip(".")
        node = "::".join(filter(None, [module, classes.replace(".", "::"), case.get("name")]))
        error, failure = case.find("error"), case.find("failure")
        if error is not None:
            new.append(node + " (error)")
        elif failure is not None:
            issue = known_issue(ledger, node, failure.text or "")
            if issue:
                known[node] = issue
            else:
                new.append(node)
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    if (not any((passed, known, skipped, new))) or (status and not (new or known)):
        new.append(f"pytest exited {status} without case outcomes")
    deselected = re.search(r"(\d+) deselected", log.read_text()[-8192:])
    return result(
        passed,
        new,
        known=known,
        skipped=skipped,
        deselected=int(deselected[1]) if deselected else 0,
    )


def pg_pytest(state, args):
    sys.path.insert(0, str(Path.cwd().parent / "tools"))
    import local_environment as local
    import pytest
    from sqlalchemy.engine import make_url

    local.STATE = Path(state)
    value = local.read_state()
    # Validate every role before allowing even the verification connection.
    for field in ("app_url", "admin_url", "auth_url", "dispatch_url"):
        url = make_url(value[field])
        if (
            url.host not in {"localhost", "127.0.0.1"}
            or url.port != value["port"]
            or url.database != "pdos_test"
            or url.query
        ):
            raise ValueError("Runtime contains a role outside its marked local database")
    path = os.environ["PYTHONPATH"]
    local.verified(value)
    os.environ["PYTHONPATH"] = path
    return pytest.main(args)


def node_result(log, status, file, ledger, web=None):
    output = log.read_text()
    counts = {
        key: int(n)
        for key, n in re.findall(r"^# (pass|fail|skipped|cancelled|todo) (\d+)\s*$", output, re.M)
    }
    failures = list(re.finditer(r"^[ \t]*not ok \d+ - (.+)$", output, re.M))
    new, known = [], {}
    for failure in failures:
        source = file
        if web:
            # The combined MJS run supplies its source path on the TAP diagnostic.
            location = re.match(
                r"\s+---\n(?:[^\n]*\n){0,5}?\s*location: ['\"](.+?):\d+:\d+['\"]",
                output[failure.end() :],
            )
            if location and Path(location[1]).is_relative_to(web):
                source = Path(location[1]).relative_to(web).as_posix()
        node = f"{source}::{failure[1]}"
        if node in ledger:
            known[node] = ledger[node]
        else:
            new.append(node)
    if (
        "pass" not in counts
        or counts.get("cancelled")
        or len(failures) != counts.get("fail")
        or status != int(bool(failures))
    ):
        new.append(f"{file}: incomplete Node test run (exit {status})")
    return result(
        counts.get("pass", 0),
        new,
        known=known,
        skipped=counts.get("skipped", 0) + counts.get("todo", 0),
    )


def web_tests(web, env, log, ledger, suffix):
    files = sorted(p.relative_to(web).as_posix() for p in web.rglob(f"*.test.{suffix}"))
    if not files:
        return result(failures=[f"No .test.{suffix} files collected"])
    if suffix == "mjs":
        status = run_command(
            ["node", "--test", "--test-reporter=tap", "--test-concurrency=4", *files], web, env, log
        )
        return node_result(log, status, "node --test", ledger, web)
    folder = log.with_suffix("")
    folder.mkdir()

    def one(file):
        output = folder / f"{files.index(file):03}.log"
        status = run_command(
            ["node", "--test-reporter=tap", TOOLS / "web_ts_test.mjs", web, file],
            web,
            env,
            output,
        )
        return node_result(output, status, file, ledger)

    with ThreadPoolExecutor(max_workers=4) as executor:
        rows = list(executor.map(one, files))
    log.write_text("\n".join(f"{i:03}.log {f}" for i, f in enumerate(files)) + "\n")
    return result(
        sum(r["passed"] for r in rows),
        [n for r in rows for n in r["failures"]],
        known={k: v for r in rows for k, v in r["known"].items()},
        skipped=sum(r["skipped"] for r in rows),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=TOOLS.parent)
    parser.add_argument("--keep-going", action="store_true")
    parser.add_argument("--pg", type=Path, metavar="RUNTIME_JSON")
    parser.add_argument("tests", nargs="*", help="explicit PG tests/... files or node IDs")
    args = parser.parse_args()
    root = args.root.resolve()
    if not (root / "server/pyproject.toml").is_file() or not (root / "web/package.json").is_file():
        parser.error("--root must name a PDOS checkout")
    if args.pg and not args.pg.is_file():
        parser.error("--pg must name an existing runtime state file")
    if bool(args.pg) != bool(args.tests):
        parser.error("--pg requires both a runtime.json and at least one PG test file")
    tests = []
    for spec in args.tests:
        path, separator, case = spec.removeprefix("server/").partition("::")
        file = (root / "server" / path).resolve()
        if (
            not file.is_relative_to(root / "server/tests")
            or not file.is_file()
            or file.suffix != ".py"
        ):
            parser.error(f"Expected a file in server/tests: {spec}")
        tests.append(str(file.relative_to(root / "server")) + separator + case)
    state = args.pg.resolve(strict=True) if args.pg else None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    output = root / ".local/check-gate" / stamp
    output.mkdir(parents=True)
    ledger = json.loads((TOOLS / "check_gate_known_failures.json").read_text())
    summary = {"root": str(root), "stages": [], "output": str(output)}
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT")
        if k in os.environ
    }
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp) / "checkout"
        snapshot(root, work)
        shutil.copy2(TOOLS / "check_gate_pytest.py", Path(tmp) / "check_gate_pytest.py")
        web = work / "web"
        (web / "node_modules").symlink_to((root / "web/node_modules").resolve())
        env.update(
            PYTHONPATH=os.pathsep.join(
                map(
                    str,
                    [
                        work / "server",
                        work / "packages" / "pdos-agent-runtime/src",
                        Path(tmp),  # Use this gate's selector for every target checkout.
                        work / "tools",
                    ],
                )
            ),
            PYTHONDONTWRITEBYTECODE="1",
            NEXT_TELEMETRY_DISABLED="1",
            JITI_FS_CACHE="false",
            TMPDIR=tmp,
        )
        bins = web / "node_modules/.bin"
        stages = [
            ("ruff", lambda log: lint(work, root, env, log, ledger)),
            ("contracts", lambda log: contracts(work, env, log)),
            ("no-db", lambda log: pytest_stage(work, env, log, ledger, None, [])),
            (
                "web-types",
                lambda log: checks(
                    [[bins / "next", "typegen"], [bins / "tsc", "--noEmit"]], web, env, log
                ),
            ),
            ("web-eslint", lambda log: checks([[bins / "eslint", "src"]], web, env, log)),
            ("web-mjs", lambda log: web_tests(web, env, log, ledger, "mjs")),
            ("web-ts", lambda log: web_tests(web, env, log, ledger, "ts")),
        ]
        if state:
            stages.append(("pg", lambda log: pytest_stage(work, env, log, ledger, state, tests)))
        print(f"Stage            Pass   New Known   Skip   Seconds    {output}", flush=True)
        for name, stage in stages:
            start = time.monotonic()
            log = output / f"{name}.log"
            try:
                row = stage(log)
            except (
                OSError,
                ValueError,
                ElementTree.ParseError,
                subprocess.CalledProcessError,
            ) as exc:
                row = result(failures=[str(exc)])
            row.update(stage=name, seconds=round(time.monotonic() - start, 2), log=log.name)
            summary["stages"].append(row)
            known = row.get("known_count", len(row.get("known", {})))
            print(
                f"{name:13} {row['passed']:7} {row['failed']:5} {known:5} "
                f"{row.get('skipped', 0):6} {row['seconds']:9.2f}",
                flush=True,
            )
            if row["failed"] and not args.keep_going:
                break
    summary["unrun"] = [name for name, _ in stages[len(summary["stages"]) :]]
    summary["ok"] = not any(r["failed"] for r in summary["stages"])
    destination = output / "summary.json"
    destination.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print("PASS" if summary["ok"] else "FAIL", destination)
    return int(not summary["ok"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["_pg"]:
        sys.exit(pg_pytest(sys.argv[2], sys.argv[3:]))
    sys.exit(main())
