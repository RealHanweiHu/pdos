# Local check gate

Run from a checkout with the server virtualenv and installed `web/node_modules`. Use the virtualenv Python to check another Git worktree that shares those dependencies.

```sh
server/.venv/bin/python tools/check_gate.py
server/.venv/bin/python tools/check_gate.py --keep-going --root /path/to/worktree
server/.venv/bin/python tools/check_gate.py --pg /absolute/path/to/runtime.json \
  tests/projects/work_pg/test_revision.py
```

The gate runs Ruff from `server/`, validates and re-exports contracts, executes the offline server suite, then runs Next type generation, TypeScript, ESLint, and the Node MJS and jiti TS suites. An optional final PG stage accepts explicit test files or pytest node IDs. Its runtime file must pass the repository’s container, loopback port, database name and database marker checks.

Each run copies the checkout’s tracked and non-ignored files, including current edits, to a temporary directory under `.local/check-gate/`. Contracts, generated web types and test caches are written there. The stage table, logs and `summary.json` identify new failures, registered failures, skips and durations. The process exits 1 on a new failure and normally stops at that stage. Use `--keep-going` for the full table.

**Offline selection.** D50 used fixture-based routing and prohibited live Postgres connections in its pure-logic shard. The gate follows pytest’s transitive fixtures, including literal `request.getfixturevalue()` references, to deselect database cases. It also deselects service guard marks and the unmarked local Temporal upgrade test. Pure tests in mixed PG files still run. The gate clears inherited database and provider settings and uses four workers when pytest-xdist is installed, otherwise one. Generated UUID and ZIP parameter labels are stable across worker collections.

**Known failures.** The ledger uses full node IDs and ledger issue numbers. No TypeScript case is listed: the four D895-era `project-work.test.ts` cases were repaired by D931, so any failure there is new. The D931 PG timing exception applies on macOS only at its latency assertion. Ruff also checks D931’s immutable reference (its Git object must be available locally) with its original rules, recording only matching file, rule, message, source span and occurrence count as existing lint debt. New diagnostics still fail the stage. Detailed counts and exact test IDs are in the JSON summary.
