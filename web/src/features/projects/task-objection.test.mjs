import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// D821: the owner's direct change of a started task, the executor's objection and the owner's
// answer, rendered with real React. Neither a browser nor PostgreSQL evidence; HTTP is a substitute.
const directory = path.dirname(fileURLToPath(import.meta.url)), root = path.resolve(directory, "../../.."), dependency = createRequire(path.join(root, "package.json"));
const ts = dependency("typescript"), React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = name => name === "react" ? React : name === "@/components/ui/button" ? { Button: props => React.createElement("button", { type: props.type, disabled: props.disabled, onClick: props.onClick }, props.children) } : name.startsWith("@/") ? load(path.join(root, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name);
  const output = ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true }, fileName: filename }).outputText;
  loaded._compile(output, filename);
  return loaded.exports;
}
const { OwnerChangeNotice, StatusDelegatePicker, ownerChangeText } = load(path.join(directory, "task-objection.tsx"));
const { objectToChange, keepChange, setStatusDelegate } = load(path.join(root, "src/lib/project-work.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope = { categoryId: id(1), productId: id(2), projectId: id(3), principalId: id(4) };
const owner = id(9), executor = id(4);
const task = (objection = null) => ({ id: id(6), revision: 4, state: "in_progress", title: "泵测报告", assignee_id: executor, recipient_id: owner, owner_change: { revision: 4, action: "edit", at: "2030-10-17T12:00:00Z", objection } });
const objection = (kept = null) => ({ id: id(20), task_revision: 4, objector_id: executor, reason: "样件下周才到", at: "2030-10-17T13:00:00Z", kept });
const render = (row, principalId) => renderToStaticMarkup(React.createElement(OwnerChangeNotice, { task: row, principalId, projectOwner: owner, ownerName: "张负责", api: async () => ({}), scope, editable: true, onDone: () => {} }));

test("the executor reads the owner's direct change and may object once", () => {
  const html = render(task(), executor);
  assert.match(html, /张负责 直接调整了这项任务/);
  assert.match(html, /提出异议/);
  assert.doesNotMatch(render(task(objection()), executor), /提出异议/);
  assert.doesNotMatch(render(task(), id(8)), /提出异议/);
});

test("the owner sees the open objection and may keep the change; a kept change says why", () => {
  const html = render(task(objection()), owner);
  assert.match(html, /执行人提出了异议：样件下周才到/);
  assert.match(html, /维持原修改/);
  const kept = render(task(objection({ reason: "客户评审定了", at: "2030-10-17T14:00:00Z" })), owner);
  assert.match(kept, /维持了修改：客户评审定了/);
  assert.doesNotMatch(kept, /维持原修改</);
  assert.equal(ownerChangeText({ ...task(), owner_change: { ...task().owner_change, action: "cancel" } }, "张负责"), "张负责 直接取消了这项任务");
  assert.equal(render({ ...task(), owner_change: undefined }, owner), "");
});

test("the requests carry the exact task revision, reason and a fresh request key", async () => {
  const calls = [], api = async (route, body) => { calls.push({ route, body }); return { id: id(30), delegate_id: null, can_publish: true }; };
  await objectToChange(api, scope, task(), "  样件下周才到 ");
  await keepChange(api, scope, id(20), "客户评审定了");
  await setStatusDelegate(api, scope, id(7));
  await setStatusDelegate(api, scope, null);
  const base = `v1/categories/${scope.categoryId}/products/${scope.productId}/project-work/`;
  assert.equal(calls[0].route, `${base}objections?project_id=${scope.projectId}`);
  assert.deepEqual({ ...calls[0].body, request_key: "k" }, { task_id: id(6), task_revision: 4, reason: "样件下周才到", request_key: "k" });
  assert.equal(calls[1].route, `${base}objections/${id(20)}/keep?project_id=${scope.projectId}`);
  assert.equal(calls[2].route, `${base}status-delegate?project_id=${scope.projectId}`);
  assert.equal(calls[2].body.delegate_id, id(7));
  assert.equal(calls[3].body.delegate_id, null);
  assert.notEqual(calls[2].body.request_key, calls[3].body.request_key);
});

test("the delegate picker lists the team except the owner and starts from the current delegate", () => {
  const html = renderToStaticMarkup(React.createElement(StatusDelegatePicker, { members: [{ id: owner, name: "张负责" }, { id: id(7), name: "李工" }], ownerId: owner, delegateId: id(7), api: async () => ({}), scope, editable: true, onDone: () => {} }));
  assert.match(html, /只由我发布/);
  assert.match(html, /李工/);
  assert.doesNotMatch(html, /<option value="00000000-0000-4000-8000-000000000009"/);
});
