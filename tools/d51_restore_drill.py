"""D51/D211 command-level AT-47 drill on this worktree's marked environment, timed.

Runs the public ``tools/backup_restore.py`` commands one after another as separate
processes (exactly what an operator types), then checks the restored PostgreSQL-backed
Temporal with ``tools/workflow_replay_check.py``-equivalent replay, and destroys the
restore. Writes a JSON report with each command, its exit code and wall time; prints no
credential. The source environment is never written.

  server/.venv/bin/python tools/d51_restore_drill.py --out <absolute report.json>
"""

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
TOOL = "tools/backup_restore.py"


def step(report, name, argv):
    started = time.monotonic()
    result = subprocess.run([PYTHON, *argv], cwd=ROOT, capture_output=True, text=True)
    seconds = round(time.monotonic() - started, 2)
    report["steps"].append({
        "step": name,
        "command": "server/.venv/bin/python " + " ".join(argv),
        "exit_code": result.returncode,
        "seconds": seconds,
        "stdout_tail": result.stdout.strip().splitlines()[-12:],
        "stderr_tail": result.stderr.strip().splitlines()[-6:] if result.returncode else [],
    })
    if result.returncode:
        raise RuntimeError(f"{name} failed")
    return result.stdout


async def restored_temporal(address):
    sys.path.insert(0, str(ROOT / "tools"))
    sys.path.insert(0, str(ROOT / "server"))
    import workflow_replay_check
    from temporalio.client import Client

    client = await Client.connect(address, namespace="pdos-next")
    counts = {}
    async for row in client.list_workflows(limit=5000):
        key = f"{row.workflow_type}|{row.status.name}"
        counts[key] = counts.get(key, 0) + 1
    with tempfile.TemporaryDirectory(prefix="pdos-d51-replay-") as scratch:
        directory = Path(scratch) / "running"
        await workflow_replay_check.export(
            client, directory, workflow_replay_check.DEFAULT_QUERY, 1000
        )
        running = await workflow_replay_check.replay(directory)
        directory = Path(scratch) / "recorded"
        # Every recorded history of a production workflow type (tests also leave
        # histories of their own test-only workflow classes in this namespace).
        names = sorted(
            cls.__temporal_workflow_definition.name for cls in workflow_replay_check.workflows()
        )
        query = " OR ".join(f'WorkflowType = "{name}"' for name in names)
        await workflow_replay_check.export(client, directory, query, 1000)
        recorded = await workflow_replay_check.replay(directory)
    return counts, running, recorded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = {"version": "pdos-d51-at47-cli/v1", "steps": []}
    started = time.monotonic()
    restore_dir = None
    backup_dir = None
    try:
        output = step(report, "backup", [TOOL, "backup"])
        backup_dir = ROOT / output.split("Backup written: ", 1)[1].splitlines()[0].strip()
        manifest = json.loads((backup_dir / "manifest.json").read_text())
        report["backup"] = {
            "databases": {
                name: {
                    "tables": len(db["tables"]),
                    "rows": sum(t["rows"] for t in db["tables"].values()),
                    "alembic_version": db.get("alembic_version"),
                    "temporal_persistence": db.get("temporal_persistence"),
                }
                for name, db in manifest["databases"].items()
            },
            "files": len(manifest["files"]),
            "bytes": sum(p.stat().st_size for p in backup_dir.iterdir()),
            "objects": len((manifest.get("objects") or {}).get("files", {})),
            "temporal_sqlite": manifest.get("temporal_sqlite"),
            "kms": manifest["kms"],
        }
        output = step(report, "restore", [TOOL, "restore", str(backup_dir.relative_to(ROOT))])
        restore_dir = ROOT / output.split("new marked environment: ", 1)[1].splitlines()[0].strip()
        rel_backup = str(backup_dir.relative_to(ROOT))
        rel_restore = str(restore_dir.relative_to(ROOT))
        verified = step(report, "verify", [TOOL, "verify", rel_backup, rel_restore])
        report["verify"] = json.loads(verified.strip().splitlines()[-1])
        audit = json.loads(step(report, "audit-outbound", [TOOL, "audit-outbound", rel_restore]))
        report["audit_outbound"] = {
            table: {k: v for k, v in row.items() if k != "ids"} for table, row in audit.items()
        }
        step(report, "serve-temporal", [TOOL, "serve-temporal", rel_restore])
        state = json.loads((restore_dir / "restore.json").read_text())
        address = f"127.0.0.1:{state['temporal_port']}"
        t0 = time.monotonic()
        for _ in range(120):
            try:
                counts, running, recorded = asyncio.run(restored_temporal(address))
                break
            except Exception:  # server still starting
                time.sleep(1)
        else:
            raise RuntimeError("restored Temporal unavailable")
        report["restored_temporal"] = {
            "persistence": state.get("temporal_persistence"),
            "seconds_until_ready_and_replayed": round(time.monotonic() - t0, 2),
            "workflows_by_type_status": counts,
            "replay_running": running,
            "replay_recorded_all": {k: v for k, v in recorded.items() if k != "workflow_types"}
            | {"workflow_types": recorded["workflow_types"]},
        }
        # Gate: every in-flight history (what a new Worker would resume) replays. The
        # recorded set also holds completed histories that tests produced with patched
        # graph constants; their failures are listed in the report, not hidden.
        if not running["passed"]:
            raise RuntimeError("restored in-flight history replay failed")
        report["result"] = "passed"
    except Exception as error:
        report["result"] = f"failed: {error}"
    finally:
        if restore_dir is not None and restore_dir.exists():
            step(report, "destroy", [TOOL, "destroy", str(restore_dir.relative_to(ROOT))])
        if backup_dir is not None and backup_dir.exists():
            import shutil

            shutil.rmtree(backup_dir)
            report["backup_removed"] = True
        report["total_seconds"] = round(time.monotonic() - started, 2)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"result": report["result"], "total_seconds": report["total_seconds"]}))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
