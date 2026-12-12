# W22 D973 证据报告（2026-12-12）

- 执行人：`w22-d973`
- 目标：清除 P0 新增及改动页面正文中的内部记录版本号（`record-revision`）与原始记录 ID（`id-in-text`），改用用户可读的表述（标题、日期、人员/角色、已更新、最新版、运行序号等）；不提高扫描基线、不加豁免、不改请求载荷/React `key`/链接参数。
- 词表依据：`contracts/terms.json`、`web/src/lib/display-terms.ts`

## 逐处前后对照

### 1. `web/src/features/builds/build-change-disposition.tsx`
- **扫描命中**：`record-revision`（1 → 0，允许 0）
- **确认卡摘要（L136）**：
  - 改前：`{labels[operation]} · {String(change.request.title ?? "变更单")} · v{change.revision}`
  - 改后：`{labels[operation]} · {String(change.request.title ?? "变更单")}`
- **顺带清理（L41 计划项标签兜底）**：
  - 改前：`orderRecord(item.intent) ? String(item.intent.description) : item.id`
  - 改后：`orderRecord(item.intent) && typeof item.intent.description === "string" && item.intent.description.trim() ? item.intent.description : "计划项"`

### 2. `web/src/features/builds/build-change-orders.tsx`
- **扫描命中**：`id-in-text`（1 → 0，允许 0）
- **变更单概览卡片（L138）**：
  - 改前：标题下方直出 `变更请求编号 <code>{context.change.change_id}</code>`
  - 改后：移除正文中的 `变更请求编号 {change_id}` 段落，保留变更标题、状态与用途；请求载荷、下拉 `value` 与组件 `key` 中的 `change_id` 保持不变。

### 3. `web/src/features/builds/build-launch.tsx`
- **扫描命中**：`record-revision`（8 → 7，允许 7）、`id-in-text`（1 → 0，允许 0）
- **替代已作废的测试计划下拉选项（L159）**：
  - 改前：`{row.run_id} · v{row.revision}`
  - 改后：`{runIndex > 0 ? \`运行 ${runIndex}\` : "已作废测试计划"} · {time(row.execution_plan.window.start)}{typeof row.void_reason === "string" && row.void_reason.trim() ? \` · ${row.void_reason.trim().slice(0, 24)}\` : " · 已作废"}`（与相邻“运行”选择器的 `运行 N` 与 `formatMoment` 时间口径一致；`key` 和 `value` 仍用 `row.run_id`）

### 4. `web/src/features/builds/build-start.tsx`
- **扫描命中**：`id-in-text`（1 → 0，允许 0）
- **试制轮次完成/取消状态说明（L126）**：
  - 改前：`{build.end_decision.created_at} · 办理人 {build.end_decision.actor_id}{build.end_decision.receipt_id && \` · 回执 ${build.end_decision.receipt_id}\`}`
  - 改后：`{time(build.end_decision.created_at)} · {build.end_decision.actor_id === principalId ? "本人办理" : build.end_decision.actor_id === build.owner_id ? "负责人办理" : "已具名办理"}`（移除原始 ISO 时间、办理人 UUID 与回执 UUID，改用统一 `formatMoment` 时间与办理人角色说明）

### 5. `web/src/features/manufacturing/release-disposition.tsx`
- **扫描命中**：`id-in-text`（1 → 0，允许 0）、`record-revision`（1 → 0，允许 0）
- **处置记录说明 `DispositionNote`（L27）**：
  - 改前：`办理人 {record.actor_id} · <time ...>{formatMoment(record.recorded_at, { form: "long" })}</time>`
  - 改后：`{typeof record.actor_name === "string" && record.actor_name.trim() ? \`办理人 ${record.actor_name.trim()}\` : "已具名办理"} · <time ...>{formatMoment(record.recorded_at, { form: "long" })}</time>`
- **处置确认卡（L53）**：
  - 改前：`{label} v{revision} · {choice === "withdraw" ? "撤回" : "退役"} · {reason}`
  - 改后：`{choice === "withdraw" ? "撤回" : "退役"}{label} · {reason.trim()}`（提交命令仍保留 `id` 与 `revision`）

### 6. `web/src/features/manufacturing/release-packages.tsx`
- **扫描命中**：`record-revision`（1 → 0，允许 0）
- **跨配置沿用的测试 `ConfigurationVersions` / `CarryoverReceipts`（L62–78）**：
  - 改前：
    - 配置对比直出 `{label} v{String(pin.revision)}` 并带 `title={String(pin.id)}`
    - 标题直出 `测试 {String(item.id)} · 第 {String(item.revision)} 版`
    - 签名行直出 `具名人 {String(item.actor_id)} · 回执 {String(item.receipt_id)}`
  - 改后：
    - 标题显示测试标题或 `沿用测试 ${index + 1}`
    - 配置对比改为 `受测与放行配置对比：BOM…未变更/已更新、工程配置…、制造配置…`（按受测与放行目标的 `id` 与 `revision` 对比得出，无原始版本号与 UUID）
    - 理由行显示 `沿用理由：{String(item.reason)}`
    - 签名行显示 `具名确认人：{actor_name}` 或 `已由本人具名确认沿用`

### 7. `web/src/features/projects/project-certificates.tsx`
- **扫描命中**：`record-revision`（3 → 0，允许 0）、`id-in-text`（1 → 0，允许 0）
- **覆盖型号（L62）**：
  - 改前：`覆盖型号版本　v{c.model_revision}`
  - 改后：`覆盖型号　{c.model_revision === options.product.revision ? "最新版" : "早期版本（型号已更新）"}`
- **覆盖配置（L63）**：
  - 改前：`覆盖配置　{c.configurations.map(r => configName(r) + " v" + r.revision).join("、")}`
  - 改后：按当前配置版本比对，显示配置名称；如已更新则标注 `（已更新）`，缺失则显示 `历史配置`
- **检测报告（L64）**：
  - 改前：`检测报告　{c.reports.map(r => (options.sources.find(s => s.id === r.id)?.title ?? "已归档原件") + " v" + r.revision).join("、") || "待补"}`
  - 改后：显示资料标题；如资料已更新则按 `contracts/terms.json` 标注 `（资料已更新）`，缺失则显示 `已归档原件`
- **登记记录行（L65）**：
  - 改前：`v{c.revision} · {timeText(c.recorded_at)} · 回执 {c.receipt_id}`
  - 改后：`{c.revision > 1 ? "已更新 · " : ""}登记于 {timeText(c.recorded_at)}`
- **更新按钮（L66）**：
  - 改前：`更新 v{c.revision}`
  - 改后：`更新证书`
- **覆盖工程配置勾选列表（L123）**：
  - 改前：`{c.name} · v{c.revision}`
  - 改后：`{c.name}{c.created_at ? \` · ${timeText(c.created_at)}\` : ""}`（`checked` 与提交载荷中的 `id`/`revision` 保持不变）

### 8. `web/src/features/projects/project-close-review.tsx`
- **扫描命中**：`id-in-text`（2 → 0，允许 0）
- **未结束试制/测试阻塞列表（L86）**：
  - 改前：`{!isBuild && <> · {row.id}</>}`（测试运行行直出 UUID）
  - 改后：移除 `row.id`，同请求下有多次运行时以 `（运行 ${runOrdinal}）` 区分，链接参数仍保留 `build`/`request`/`run`
- **项目关闭记录（L92–95）**：
  - 改前：显示 `<p>回执 {review.closure.receipt_id}</p>`，且处置列表兜底为 `d.id` 和 `d.follow_up_owner_id`
  - 改后：移除回执编号段落，处置列表兜底分别改为 `已处置工作项` 与 `指定成员`
- **办理成功提示（L126、L134）**：
  - 改前：`已办理，回执 ${receipt.id}` / `已保存知识候选，回执 ${receipt.id}`
  - 改后：`已办理。` / `已保存知识候选。`

### 9. `web/src/features/projects/project-governance.tsx`
- **扫描命中**：`record-revision`（7 → 6，允许 6）、`id-in-text`（2 → 0，允许 0）
- **成果候选依据（L53、L179）**：
  - 改前：正文 `候选依据 · {candidate.name ?? candidate.id} · v{candidate.revision}`；自动写入理由含 `${candidate.id} v${candidate.revision}`
  - 改后：正文 `候选依据 · {candidate.name?.trim() || "最新版记录"}`；自动写入理由改为 `确认「${c.label}」依据：${candidate.name.trim()}`（或 `确认「${c.label}」依据`），绑定载荷 `{ id, revision }` 保持不变
- **阶段历史与预览中的风险接受与会签（L28、L212）**：
  - 改前：
    - 预览 `conditionLine`：`会签：${risk.cosignature.actor_id}（${risk.cosignature.reason}）`
    - 历史 `h.conditions`：`风险接受人 {item.risk_acceptance.actor_id} · {item.risk_acceptance.reason} · 回执 {item.risk_acceptance.receipt_id} · 会签人 ${item.risk_acceptance.cosignature.actor_id} · ${item.risk_acceptance.cosignature.reason}`
    - 历史 `<small>`：`h.actor_id===principalId?"本人办理":\`办理人 ${h.actor_id}\``
  - 改后：
    - 预览 `conditionLine`：`${actorText(risk.cosignature.actor_id, "项目成员")}已会签：${risk.cosignature.reason}`
    - 历史 `h.conditions`：`{actorText(item.risk_acceptance.actor_id, "负责人")}已接受风险：{item.risk_acceptance.reason}` 与 `{actorText(item.risk_acceptance.cosignature.actor_id, "项目成员")}已会签：{item.risk_acceptance.cosignature.reason}`（移除原始 `actor_id` 与 `receipt_id`）
    - 历史 `<small>`：`h.actor_id===principalId?"本人办理":peopleNames.has(h.actor_id)?\`办理人 ${peopleNames.get(h.actor_id)}\`:"项目成员办理"`

## 验证证据

| 检查项 | 命令 | 结果 |
| --- | --- | --- |
| 展示卫生扫描（基线未改动） | `node tools/web_ts_test.mjs "/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/w22-d973/web" src/lib/display-hygiene.test.ts` | 4/4 通过，`display-hygiene-baseline.json` 无改动 |
| TypeScript 类型检查 | `cd web && ./node_modules/.bin/tsc --noEmit` | 通过（exit 0） |
| ESLint（全部 9 个改动文件） | `cd web && ./node_modules/.bin/eslint <9 files>` | 通过（exit 0，0 error / 0 warning） |
| 受影响页面测试（`.test.mjs`） | `node --test web/src/features/builds/build-change-orders.test.mjs web/src/features/manufacturing/release-packages.test.mjs web/src/features/projects/project-governance.test.mjs web/src/features/projects/project-views.test.mjs web/src/features/projects/project-professional-records.test.mjs web/src/features/projects/project-release-packages.test.mjs` | 74/74 通过 |
| 受影响视图合同测试（`.test.ts`） | `web_ts_test.mjs` 运行 `build-change-orders-view.test.ts`、`build-launch-view.test.ts`、`build-start-view.test.ts` | 65/65 通过（24 + 25 + 16） |
| 关联制造与团队测试 | `manufacturing-publication.test.mjs`（26/26）、`manufacturing-preparation.test.ts`（50/50）、`project-team.test.mjs`（4/4） | 80/80 通过 |
