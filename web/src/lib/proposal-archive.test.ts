import test from "node:test";
import assert from "node:assert/strict";
import { ARCHIVE_LIMIT, nextArchived, saveArchived } from "./proposal-archive";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

test("归档只加入新的、恢复只去掉所选，不重复，超过上限时丢掉最早归档的", () => {
  assert.deepEqual(nextArchived([id(1)], [id(1), id(2)], true), [id(1), id(2)]);
  assert.deepEqual(nextArchived([id(1), id(2), id(3)], [id(2)], false), [id(1), id(3)]);
  const many = Array.from({ length: ARCHIVE_LIMIT }, (_, n) => id(n + 10));
  const next = nextArchived(many, [id(1)], true);
  assert.equal(next.length, ARCHIVE_LIMIT);
  assert.equal(next.at(-1), id(1));
  assert.ok(!next.includes(id(10)));
});

test("保存时带上其余偏好；别人先保存了偏好时重读一次再存", async () => {
  const bodies: unknown[] = [];
  let reads = 0;
  const api = async <T,>(path: string, body?: unknown): Promise<T> => {
    if (body === undefined) { reads++; return { revision: reads, preferences: { default_home: "inbox", archived_proposal_ids: reads === 1 ? [] : [id(9)] } } as T; }
    bodies.push(body);
    if (bodies.length === 1) throw Object.assign(new Error("个人偏好已更新"), { status: 409 });
    return { preferences: (body as { preferences: unknown }).preferences } as T;
  };
  const saved = await saveArchived(api, [id(2)], true);
  assert.deepEqual(saved, [id(9), id(2)]);
  const last = bodies.at(-1) as { expected_revision: number; preferences: Record<string, unknown> };
  assert.equal(last.expected_revision, 2);
  assert.equal(last.preferences.default_home, "inbox");
  assert.equal(Object.keys(last.preferences).length, 10);
});
