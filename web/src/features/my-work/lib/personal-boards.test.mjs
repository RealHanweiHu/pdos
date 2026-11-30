import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url)), dep = createRequire(path.resolve(dir, "../../../../package.json")), ts = dep("typescript");
const mod = new Module(path.join(dir, "personal-boards.ts"));
mod.require = name => dep(name);
mod._compile(ts.transpileModule(readFileSync(mod.id, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, mod.id);
const { boardPlacement, boardsMaxAgeMs, boardsReadKey, parsePersonalBoards, readPersonalBoards } = mod.exports;
const me = "11111111-1111-4111-8111-111111111111";
const page = (decide = 1) => ({ version: "personal-boards/v1", principal_id: me, as_of: "2026-11-29T00:00:00Z", counts: { decide, do: 0, wait: 0, reminder: decide, late: 0 },
  kinds: { decide: 0, receive: 0, pai: decide, task: 0, verify: 0, risk: 0, commitment: 0, test: 0, external: 0, received: 0 }, truncated: [], unavailable_runs: 0, run_decisions: { runs: [] } });

test("the first page load shares the shell's read; a refresh is one new read shared by its callers", async () => {
  let calls = 0;
  const api = async () => page(++calls);
  assert.equal(boardsReadKey(0), undefined);
  assert.equal(boardsReadKey(2), "2:0");
  assert.equal(boardsReadKey(2, 1), "2:1");
  // Shell badge, page headline and the run list on first load: one request.
  const first = await Promise.all([readPersonalBoards(api, me), readPersonalBoards(api, me, { key: boardsReadKey(0) }), readPersonalBoards(api, me)]);
  assert.deepEqual([calls, ...first.map(item => item.counts.decide)], [1, 1, 1, 1]);
  // The person presses refresh: headline and run list ask together and get the same new read.
  const refreshed = await Promise.all([readPersonalBoards(api, me, { key: boardsReadKey(1) }), readPersonalBoards(api, me, { key: boardsReadKey(1, 0) })]);
  assert.deepEqual([calls, ...refreshed.map(item => item.counts.decide)], [2, 2, 2]);
  // A later unkeyed caller (the shell after a page change) reuses the refreshed value, never the older one.
  assert.equal((await readPersonalBoards(api, me)).counts.decide, 2);
  // Retrying only the run list is its own read.
  assert.equal((await readPersonalBoards(api, me, { key: boardsReadKey(1, 1) })).counts.decide, 3);
  // After the recent value ages out the server is asked again.
  assert.equal((await readPersonalBoards(api, me, { now: Date.now() + boardsMaxAgeMs + 1 })).counts.decide, 4);
});

test("a partial or foreign read is refused rather than shown as numbers", () => {
  assert.equal(parsePersonalBoards(page(3), me).counts.decide, 3);
  for (const broken of [null, { ...page(), principal_id: "22222222-2222-4222-8222-222222222222" }, { ...page(), counts: { decide: 1 } }, { ...page(), kinds: {} }, { ...page(), version: "other" }])
    assert.throws(() => parsePersonalBoards(broken, me));
});

test("P236: the page places its rows by the server's list; a cut-short queue keeps the page's own placement for its kinds only", () => {
  const boards = { decide: [{ key: "attention:a", kind: "decide", due: null, late: null, state: null }], do: [{ key: "task:t1", kind: "task", due: "2026-12-03T09:00:00+00:00", late: true, state: "in_progress" }], wait: [{ key: "task:t2", kind: "submitted", due: null, late: false, state: "submitted" }] };
  const { placed, unsure } = boardPlacement({ boards, truncated: [] });
  assert.deepEqual([...placed.keys()], ["attention:a", "task:t1", "task:t2"]);
  assert.deepEqual(placed.get("task:t1"), { board: "do", due: "2026-12-03T09:00:00+00:00", late: true });
  // Work handed in sits with what I wait on, though the page still knows it as a task row.
  assert.equal(placed.get("task:t2").board, "wait");
  assert.equal(unsure.size, 0);
  // 30 小Pai packages cut short: only 小Pai rows may be missing from the list, promises are still exact.
  assert.deepEqual([...boardPlacement({ boards, truncated: ["pai"] }).unsure], ["pai"]);
  assert.deepEqual([...boardPlacement({ boards, truncated: ["tasks"] }).unsure].sort(), ["commitment", "task"]);
  assert.ok(boardPlacement({ boards, truncated: ["something-new"] }).unsure.has("received"));
  // An older server or a malformed row: the page keeps its own placement.
  assert.equal(boardPlacement({ truncated: [] }), null);
  assert.equal(boardPlacement({ boards: { ...boards, do: [{ kind: "task" }] }, truncated: [] }), null);
  assert.equal(boardPlacement({ boards: { decide: [], do: [] }, truncated: [] }), null);
  assert.equal(boardPlacement(null), null);
});
