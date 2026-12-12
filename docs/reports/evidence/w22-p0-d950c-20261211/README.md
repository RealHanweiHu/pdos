# W22 P0 D950c（UI）：设置页“专业职责与资格”交付证据

- **任务**：D950c（P0, agy, UI）— 对应决策 [P277 第 1 项](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277)
- **工作树**：`/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/w22-p0-grants-ui`（基于 `2a490462` 应用 W22 集成基线 `w22-base2`，未修改任何后端 `server/` 文件，未提交）
- **日期**：2026-12-11

## 交付范围与文件清单

| 文件 | 变更 | 说明 |
|---|---|---|
| `web/src/features/settings/lib/professional-grants.ts` | 新增 | 纯视图逻辑与契约层：角色/类型/状态词表（经 `labelOf` 兜底，不泄露英文码）、全部 58 项专业操作的 7 阶段生命周期中文分组、用途词表、权限门控（租户管理员 / 品类负责人 / 服务端 `can_manage` 权威值）、30 天内到期与已到期高亮判定、列表筛选与计数、表单校验、`professional.grant.record` / `professional.grant.revoke` T2 命令构建与提交 |
| `web/src/features/settings/professional-grants.tsx` | 新增 | 设置页按品类展示“专业职责与资格”列表、角色/状态/需关注筛选、过期与 30 天内到期警示横幅与卡片高亮、空状态说明（无授权时无法批准试制开工、复核测试结果或审批工程变更）、授予抽屉表单（成员、专业、类型、按研发阶段分组勾选操作、适用用途、有效期快捷预设与 `DateTimeField`、理由、可选证据原件）、撤销抽屉，以及复用 `NamedCommandReview` + `DecisionSummary` 的两步具名 T2 签批流程 |
| `web/src/features/settings/lib/professional-grants.test.ts` | 新增 | 视图逻辑单元测试（6 组测试）：权限门控、到期与 30 天内到期边界高亮、58 项操作按 7 阶段分组与角色过滤及零禁用词/零原始 key 泄露、筛选计数、响应归一化容错、表单校验与两步 T2 预览/签批提交 |
| `web/src/features/settings/lib/settings-sections.ts` | 修改 | 在设置侧栏“工作区”组新增 `professional-grants`（“专业职责与资格”） |
| `web/src/features/settings/platform-settings.tsx` | 修改 | 将 `professional-grants` 纳入品类范围页签并按需动态挂载 `ProfessionalGrantsSettings` |
| `web/src/lib/named-command.ts` & `web/src/lib/named-command.test.mjs` | 修改 | 向后兼容扩展 `NamedCommand.product_id: string \| null` 与 `makeCategoryCommand`，使品类级 T2 命令可直接复用 `previewCommand` 和 `NamedCommandReview` |
| `web/src/app/api/[...path]/route.ts` | 修改 | Next.js BFF 放行 `GET /v1/categories/{category_id}/professional-grants`（仅 GET，允许可选 `role`/`state` 查询）与 `GET /v1/categories/{category_id}/originals`（供可选证据原件下拉使用）；`v1/commands` 与 `v1/commands/preview` 复用已有通道 |

## 面向 D950a 后端合入的契约对齐与接线说明

UI 已按任务契约完全隔离在独立模块中，D950a 合入后可直接接线；以下细节点供联调核对：

1. **读取响应 `GET /v1/categories/{category_id}/professional-grants`**：
   - 前端 `normalizeGrantsReading` 同时兼容 `{ items: [...] }`、`{ grants: [...] }` 与裸数组，并支持常见字段别名（`person_name` / `principal_name` / `grantee_name`、`granted_by_name` / `granted_by.name` / `granted_by`、`evidence_original` 对象或 `evidence_original_id` + `evidence_original_title`、`revoked_reason` / `revoke_reason`）。
   - **建议 D950a 返回顶层字段 `can_manage: boolean` 与 `category_revision: number`**（与 `npi-frameworks/settings` 和 `members` 保持一致）：若暂未返回，前端会自动从 `GET /v1/categories/{category_id}/members` 补读 `category_revision` 与品类负责人身份，结合 `session.administrator` 做权限门控；服务端返回 `can_manage` 时以服务端为权威值。
2. **命令写入 `professional.grant.record` 与 `professional.grant.revoke`**：
   - 走标准品类级命令总线：`POST /v1/categories/{category_id}/commands/preview` → 校验 `write_tier === "T2"`、`named_decision === true` 及服务端签发的 `approval_token` → 原样提交 `POST /v1/categories/{category_id}/commands`。
   - `professional.grant.record` payload 字段：`principal_id`、`role`（`engineering` \| `quality` \| `manufacturing` \| `knowledge`）、`kind`（`duty` \| `qualification`）、`operations`（`string[]`）、`purposes`（`string[]`）、`valid_from`（ISO 或 `null`）、`valid_until`（ISO 或 `null`）、`reason`（`string`）、可选 `evidence_original_id`（选中原件有 `artifact_id` 时同步写入 `source_read_set`）。若 D950a 最终字段名采用 `evidence_artifact_id` 或 `evidence_source`，联调时仅需调整 `buildGrantRecordCommand` 一处。
   - `professional.grant.revoke` payload 字段：`grant_id`、可选 `expected_grant_revision`（当读取项包含 `revision` 时自动携带）、`reason`。
   - **关于 `purposes` 通配符 `"*"`**：表单默认提供“全部适用用途（`"*"`）”以及常用研发用途和自定义输入；若 D950a 对通配用途采用特定字面量（如 `"all"` 或留空列表），只需调整 `PRESET_PURPOSES` 与 `buildGrantRecordCommand` 即可。
3. **可选后续 SSOT 收口**：
   - 本任务按约束未改动跨端 `contracts/terms.json`；待 D950a 合入后，可将 `PROFESSIONAL_ROLE_LABELS` / `PROFESSIONAL_KIND_LABELS` / `PROFESSIONAL_STATE_LABELS` 按 P274 方式同步提升至 `contracts/terms.json`。

## 验证证据

| 检查项 | 命令（均在 `web/` 下执行，借用只读符号链接 `node_modules`） | 结果 |
|---|---|---|
| TypeScript 类型检查 | `./node_modules/.bin/tsc --noEmit` | **通过**（0 错误） |
| ESLint 全量检查 | `./node_modules/.bin/eslint src` | **通过**（exit 0，0 错误；1 条历史 warning 位于无关文件 `src/lib/personal-preferences.test.mjs:108`） |
| ESLint 改动文件定向检查 | `./node_modules/.bin/eslint` 全部 7 个新增/改动文件 | **通过**（0 错误 0 警告） |
| 视图逻辑单元测试 | `node ../tools/web_ts_test.mjs "$PWD" src/features/settings/lib/professional-grants.test.ts` | **6 / 6 通过**（权限门控、到期与 30 天内到期高亮、58 项操作生命周期分组与禁用词校验、筛选计数、响应归一化、T2 预览与签批提交） |
| 展示卫生检查 | `node ../tools/web_ts_test.mjs "$PWD" src/lib/display-hygiene.test.ts` | **4 / 4 通过**（新增 `.tsx` 零原始 JSON / 零码值直出 / 零版本号 / 零 ID 直出，与 `contracts/terms.json` 保持 1:1 一致） |
| 通用具名命令单测 | `node --test src/lib/named-command.test.mjs` | **5 / 5 通过**（含新增品类级命令测试） |
| BFF 代理路由回归 | `node ../tools/web_ts_test.mjs "$PWD" 'src/app/api/[...path]/route.test.ts'` | **96 / 96 通过** |
| 设置页与外壳既有回归 | `node --test src/features/settings/*.test.mjs src/features/settings/lib/*.test.mjs src/features/shell/app-shell-knowledge.test.mjs` | **74 / 74 通过** |
