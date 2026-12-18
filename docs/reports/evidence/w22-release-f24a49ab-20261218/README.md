# 12-18 生产发布：P286 与切换到 Qwen3.8

目标是北京 ECS `i-2zegs03qgfe8rtbcw642` 上的 Compose 项目 `pdos-live`。发布的是 `w22/p1-figures` 分支的提交 `f24a49ab44f3eaa2fc7a97f0eb5f4247469f4c6a`，已推送到 GitHub。原线上版本是 `9c3d71de9176`，清单里记的 `a6b9e617` 已过时。

| 项目 | 结果 |
|---|---|
| 发布目录 | `/opt/pdos/releases/f24a49ab44f3`，镜像 `pdos-server`/`pdos-web:f24a49ab44f3`，修订号标签已核对 |
| 迁移 | 业务库 `pdos_next`：`s0_0967` → `s0_1030` |
| 切换前备份 | `20261217T180722Z-pdos-live`，校验通过（`BACKUP_VERIFIED`） |
| 回放检查 | 3 条线上工作流（`TenantMaintenance`、`XiaopaiGraphWork`），失败 0 |
| 冒烟 | 8 个服务全部运行，api healthy；公网 `/login` 200，未登录 `/api/v1/session` 401；Worker 两条队列都有轮询、积压 0；无 Nondeterminism |
| 模型 | 平台配置（P286）：默认 `qwen3.8-flash`（`reasoning_effort=low`），困难任务路由到 `qwen3.8-max`；MiniMax 已移除 |

## 过程中发现并处理的问题

1. **第一次迁移在 `s0_0984` 失败，已整体回滚。** 该迁移按 `pg_get_constraintdef` 原文比对一条检查约束。生产库的约束建于早期迁移历史，写法是逐元素转型 `ARRAY[('scheduled'::character varying)::text, …]`，含义相同。本地演练用的是新建空库，所以没暴露。失败后数据库仍在 `s0_0967`，立即恢复了旧 Worker，服务恢复到原版本。修复见提交 `f24a49ab`：两种写法都接受，其他或多出的约束照旧报错，并加了单元测试。随后在 ECS 上用生产备份恢复出隔离临时库，完整迁移到 `s0_1030` 后才正式切换。临时库已删除。**以后发版前的迁移演练应在生产备份副本上做。**
2. **构建上下文。** 旧做法把 `docs` 整个排除在构建上下文之外，现在的服务端镜像需要 `docs/design/category-seeds`。`.dockerignore` 改为排除 `docs`、保留该目录。
3. **PostgreSQL 调优参数没有生效。** 新版 compose 改了 `shared_buffers`、`max_connections` 100→150 等。这次用 `--no-deps` 只换 api/worker/web/probe，数据库和 Temporal 没有重建，所以调优参数要等以后单独安排一次数据库重启才会生效。
4. **记忆索引报错（不是本次代码缺陷）。** 新版分词词典版本变了，22 条情景记忆需要重建索引。11 条成功；另外 11 条属于 2 个已停用账号，停用账号按权限读不到自己的记录，任务以 `FORBIDDEN_SCOPE` 失败。在用账号没有受影响。后台调度会反复尝试这些记录，待办：跳过停用账号。
5. **切换到 Qwen 时，生产的宿主白名单里只有 MiniMax。** Qwen 只作为 11-30 登记的应用内连接存在。切换脚本把这两个连接的型号、限额和价卡（有效期到 12-30）提升为白名单行，并把租户 `openai-compatible` 凭据槽改为引用 Qwen Flash 连接已有的 host-vault 凭据，没有写入新密钥。写入的是符号链接背后的真文件，并持有应用自己的 `connections.lock`。原文件备份为 `tenant-runtime.before-qwen38-switch.39281b18afc2.json`。API 和 Worker 读到的新配置 SHA-256 都是 `315ddc4e…`，DashScope `/models` 返回 200，并列出两个模型。

## 回滚

- 应用：`/etc/pdos/pdos-live/compose.before-f24a49ab44f3`、`backup.before-f24a49ab44f3` 指回 `9c3d71de9176`。本次迁移只新增，旧代码兼容。
- 模型：把上面的备份文件还原为 `model-config/tenant-runtime.json`。

## 未完成

- 通过小Pai 正式入口发起一次真实调用（例如 7+5），确认运行记录里的模型是 `qwen3.8-flash`。需要登录用户在页面上操作。
- 生产现在跑的是 `w22/p1-figures` 上的提交，主线 `pdos-next/design-v1.1` 还没有合入。
