import assert from "node:assert/strict";
import test from "node:test";
import { refusedOutright } from "./named-command";

test("an outright refusal clears the stored submission; unknown outcomes keep it (walkthrough N3)", () => {
  for (const status of [400, 404, 409, 410, 422]) assert.equal(refusedOutright(status), true, String(status));
  // Scope loss is handled by each page; network loss and server faults may have written.
  for (const status of [401, 403, 500, 502, 503, 504, undefined, null, "409x"]) assert.equal(refusedOutright(status), false, String(status));
});
