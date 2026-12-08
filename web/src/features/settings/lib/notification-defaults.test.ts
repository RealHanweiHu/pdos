import assert from "node:assert/strict";
import test from "node:test";
import { defaultsBody, defaultsDraft, defaultsProblems, type NotificationDefaults } from "./notification-defaults";

const current: NotificationDefaults = { merge_window_minutes: 10, mention_cooldown_days: 1, revision: 0, is_default: true, reason: null, updated_at: null, updated_by: null, can_manage: true, cooldown_basis: "按租户工厂日历的工作日计算" };

test("a draft starts from the current values and needs a reason and a change", () => {
  const draft = defaultsDraft(current);
  assert.deepEqual(draft, { window: "10", days: "1", reason: "" });
  assert.deepEqual(defaultsProblems(draft, current), ["请写明修改原因。"]);
  assert.deepEqual(defaultsProblems({ ...draft, reason: "试点" }, current), ["数值与当前相同，无需保存。"]);
  assert.deepEqual(defaultsProblems({ window: "30", days: "2", reason: " 试点 " }, current), []);
});

test("values outside the database's ranges are caught before saving", () => {
  assert.equal(defaultsProblems({ window: "0", days: "6", reason: "x" }, current).length, 2);
  assert.equal(defaultsProblems({ window: "1.5", days: "1", reason: "x" }, current).length, 1);
  assert.equal(defaultsProblems({ window: "1441", days: "1", reason: "x" }, current).length, 1);
});

test("the body carries the revision it was based on and the retry key", () => {
  assert.deepEqual(defaultsBody({ window: "30", days: "2", reason: " 试点 " }, 3, "key"), { merge_window_minutes: 30, mention_cooldown_days: 2, reason: "试点", expected_revision: 3, request_key: "key" });
});
