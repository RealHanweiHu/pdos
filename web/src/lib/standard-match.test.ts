import test from "node:test";
import assert from "node:assert/strict";
import { matchConclusion, type MatchProduct } from "./standard-match";

const product = (name: string, status: MatchProduct["status"], differs: number, unknown: number, revision: number | null = 3): MatchProduct =>
  ({ name, definition_revision: revision, status, counts: { meets: 5 - differs - unknown, differs, unknown } });

test("有型号全部满足时写出几款满足，并提示去 CRM 报价", () => {
  const result = matchConclusion([product("A1", "selected_specs_meet", 0, 0), product("A2", "has_differences", 1, 0)]);
  assert.equal(result.conclusion, "2 款中 1 款所选规格全部满足：A1");
  assert.match(result.next, /CRM 报价/);
  assert.equal(result.tone, "ok");
});

test("都不满足时写出最接近的一款，并说明没有已发布定义的型号", () => {
  const result = matchConclusion([product("B1", "has_differences", 2, 0), product("B2", "needs_review", 0, 1), product("B3", "needs_review", 0, 2, null)]);
  assert.equal(result.conclusion, "3 款都不能直接满足，最接近的是 B2（差异 0 项，待核对 1 项）");
  assert.match(result.next, /立项书/);
  assert.equal(result.basis, "2 款按已发布定义核对，1 款还没有已发布定义，无法判断");
});
