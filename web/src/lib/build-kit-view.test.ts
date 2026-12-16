import test from "node:test";
import assert from "node:assert/strict";
import { parseShortages } from "./build-kit-view";

test("P279：每行一项缺料，可带数量和单位，空行忽略", () => {
  assert.deepEqual(parseShortages("外壳 ABS 20 pcs\n\n电机 3\n密封圈（待补样）"), [
    { material: "外壳 ABS", quantity: "20", unit: "pcs" },
    { material: "电机", quantity: "3" },
    { material: "密封圈（待补样）" },
  ]);
  assert.deepEqual(parseShortages("   \n"), []);
  assert.equal(parseShortages(Array.from({ length: 250 }, (_, i) => `料${i}`).join("\n")).length, 200);
});
