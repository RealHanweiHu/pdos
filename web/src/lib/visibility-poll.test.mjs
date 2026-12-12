import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(dir, "../..");
const dep = createRequire(path.join(web, "package.json"));
const ts = dep("typescript");

function load(filename) {
  const loaded = new Module(filename);
  loaded.require = name => dep(name);
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const { startVisibilityPoll } = load(path.join(dir, "visibility-poll.ts"));

test("visibility poll pauses while hidden, refreshes once on becoming visible, and cleans up", t => {
  const originalSetInterval = globalThis.setInterval;
  const originalClearInterval = globalThis.clearInterval;
  const timers = new Map();
  let nextId = 0;
  globalThis.setInterval = (fn, ms) => {
    const id = ++nextId;
    timers.set(id, { fn, ms });
    return id;
  };
  globalThis.clearInterval = id => { timers.delete(id); };
  t.after(() => {
    globalThis.setInterval = originalSetInterval;
    globalThis.clearInterval = originalClearInterval;
  });

  const listeners = new Set();
  const doc = {
    visibilityState: "visible",
    addEventListener(type, fn) { if (type === "visibilitychange") listeners.add(fn); },
    removeEventListener(type, fn) { if (type === "visibilitychange") listeners.delete(fn); },
  };
  const fireVisibility = state => {
    doc.visibilityState = state;
    for (const fn of listeners) fn();
  };
  const tickInterval = () => {
    for (const { fn } of timers.values()) fn();
  };

  let polls = 0;
  const stop = startVisibilityPoll(() => { polls += 1; }, 2500, { doc });
  assert.equal(timers.size, 1);
  assert.equal([...timers.values()][0].ms, 2500);
  assert.equal(listeners.size, 1);

  // Visible interval ticks poll normally.
  tickInterval();
  assert.equal(polls, 1);

  // Spurious visibilitychange while already visible does not double-poll.
  fireVisibility("visible");
  assert.equal(polls, 1);

  // Hidden tab pauses all interval polls.
  fireVisibility("hidden");
  tickInterval();
  tickInterval();
  tickInterval();
  assert.equal(polls, 1);

  // Returning to visible triggers exactly one immediate refresh.
  fireVisibility("visible");
  assert.equal(polls, 2);

  // Subsequent visible ticks resume normal cadence.
  tickInterval();
  assert.equal(polls, 3);

  // Starting while already hidden still refreshes once when becoming visible.
  stop();
  assert.equal(timers.size, 0);
  assert.equal(listeners.size, 0);

  doc.visibilityState = "hidden";
  let hiddenStartPolls = 0;
  const stop2 = startVisibilityPoll(() => { hiddenStartPolls += 1; }, 2500, { doc });
  tickInterval();
  assert.equal(hiddenStartPolls, 0);
  fireVisibility("visible");
  assert.equal(hiddenStartPolls, 1);
  stop2();
});
