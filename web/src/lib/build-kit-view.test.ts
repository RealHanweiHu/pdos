import test from "node:test";
import assert from "node:assert/strict";
import { citableCommitments, commitmentRefs, parseShortages, shortageText } from "./build-kit-view";
import type { CommitmentView } from "./supply-commitments";

test("P279：每行一项缺料，可带数量和单位，空行忽略", () => {
  assert.deepEqual(parseShortages("外壳 ABS 20 pcs\n\n电机 3\n密封圈（待补样）"), [
    { material: "外壳 ABS", quantity: "20", unit: "pcs" },
    { material: "电机", quantity: "3" },
    { material: "密封圈（待补样）" },
  ]);
  assert.deepEqual(parseShortages("   \n"), []);
  assert.equal(parseShortages(Array.from({ length: 250 }, (_, i) => `料${i}`).join("\n")).length, 200);
});

const item = (commitment_id: string, revision: number, state: "open" | "closed", build_id = "b1") =>
  ({ commitment_id, revision, state, build_id } as unknown as CommitmentView);

test("D974：只列本轮未关闭的承诺，勾选钉住当前版本，不在列表里的不猜", () => {
  const rows = [item("c1", 2, "open"), item("c2", 1, "closed"), item("c3", 4, "open", "b2"), item("c4", 1, "open")];
  const citable = citableCommitments(rows, "b1");
  assert.deepEqual(citable.map(row => row.commitment_id), ["c1", "c4"]);
  assert.deepEqual(commitmentRefs(new Set(["c1", "gone"]), citable), [{ commitment_id: "c1", revision: 2 }]);
  assert.deepEqual(commitmentRefs(new Set(), citable), []);
});

test("D974 实测：重新确认从当前缺料开始，回填文字能原样解析回同样的行", () => {
  const rows = [{ material: "密封圈", quantity: "10", unit: "pcs" }, { material: "外壳 ABS", quantity: "3" }, { material: "说明书（待补）" }];
  assert.equal(shortageText(rows), "密封圈 10 pcs\n外壳 ABS 3\n说明书（待补）");
  assert.deepEqual(parseShortages(shortageText(rows)), rows);
  assert.equal(shortageText([]), "");
});
