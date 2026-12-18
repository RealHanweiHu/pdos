# 监控告警与值班

适用欠债总表 D213，以及 v1.1 §10“技术界面显示延迟、错误、费用、重试、队列积压”。

探针、指标端点和告警格式已实现，并在本地隔离环境跑通（[证据](../reports/evidence/w11-ops-20261108/README.md)）。2026-11-26 已按 [P210](../design/2026-10-08-pdos-next-design-confirmation.md#p210) 在 `infra/compose.pilot.yaml` 内置 `probe` 服务（`--profile monitoring` 启用）并在 API/Worker 接入 D64 钉钉 `OfficialAdapter` 宿主配置（`HostConfiguration.dingtalk`）；钉钉告警群机器人凭据与真实地址随目标环境启用前由你填入 `/etc/pdos/pilot.env`。阈值是建议起步值，值班人和响应时限由你定，都标“〔你〕”。

## 1. 监控项

| 信号 | 指标来源 | 告警条件（建议起步值〔你〕） | 级别 |
|---|---|---|---|
| 探活 | 探针请求 API `GET /health`、Web 登录页和 Worker 的指标端点（第 2.1 节） | 连续 3 次失败（每分钟一次，约 3 分钟） | 严重 |
| 错误率 | API 进程的 `GET /ops/metrics`：按状态类别累计的响应数；探针取两次之差 | 两次之间至少 20 个请求，且 5xx 占比 ≥ 5% | 严重 |
| Activity 失败率 | Worker 进程的 `/ops/metrics`：按结果累计的 Activity 次数；探针取两次之差 | 两次之间至少 5 次结束，且失败 ≥ 20%（停机取消不算失败） | 警告 |
| 队列积压：事件外发 | 数据库函数 `ops_health_counters`（迁移 `s0_0867`）：每个租户未投递事件数、最早一条的等待秒数 | 最早一条等待 ≥ 300 秒，或未投递 ≥ 200 条 | 警告 |
| 队列积压：Temporal | 主队列的工作流和三条队列各自的 Activity 轮询、积压、最早任务等待时间及 Activity 启动前排队时间（第 6.1 节） | 没有 Worker 在取任务（严重）；积压 ≥ 100 个，最早任务等待 ≥ 300 秒，或本轮启动的 Activity 平均排队 ≥ 5 秒（警告） | 严重 / 警告 |
| 模型失败率 | 同一函数：最近 15 分钟小Pai模型调用中失败和结果未知的比例；超过 10 分钟仍未结束的调用数 | 至少 5 次调用且失败或未知 ≥ 20%；或有 1 个调用超过 10 分钟未结束 | 警告 |
| 探针自身 | 取数失败（指标端点、数据库、Temporal 连不上） | 出现即报 | 警告 |

说明：
- 模型失败率按租户算，只数小Pai的模型调用（`agent_tool_calls` 里绑定类型为 `model` 的记录），“结果未知”算失败。模型服务商整体不可用时，探活和错误率可能都正常，这一项是唯一信号。
- `ops_health_counters` 只返回数字，不返回任何 ID 或内容；只对会话设定的租户有效；只有技术调度角色 `pdos_next_dispatch` 能执行，应用、认证、AI 角色都不能。
- 主机、磁盘、RDS 连接数与慢查询用阿里云云监控，随 D210 一起配（D350）。

## 2. 指标端点

`GET /ops/metrics`，Prometheus 文本格式，内容：`pdos_up`、`pdos_database_up`（应用角色能否执行 `SELECT 1`）、`pdos_http_responses_total{class=...}`、请求耗时直方图。只按状态类别计数，不带路径、用户、租户。

- 默认关闭。设置环境变量 `PDOS_METRICS_TOKEN`（至少 32 个字符）后开启，请求要带 `Authorization: Bearer <令牌>`，错误令牌返回 401。
- 不在 OpenAPI 文档里，Web 的 BFF 不转发它；只在内网给探针读（见发布手册第 6 节）。
- 实现在 `server/pdos_next/ops/metrics.py`，只加了计数中间件，不改任何业务逻辑。

### 2.1 Worker 指标端点（D349）

Worker 进程自己开一个只答 `GET /ops/metrics` 的监听，口径与上面相同：Prometheus 文本格式、同一个 `PDOS_METRICS_TOKEN` 作 Bearer 令牌、不带 Activity 名、工作流、用户、租户标签。

- 没有令牌（或不足 32 个字符）时**不开监听**，端口不存在；有令牌时监听 `PDOS_WORKER_METRICS_ADDRESS`（默认 `127.0.0.1:9464`）。部署在容器里时改成内网地址，不对公网开放。
- 错误令牌返回 401，其他路径和方法返回 404。
- 内容：`pdos_up`、`pdos_process_start_time_seconds`、`pdos_database_up`（应用角色 `SELECT 1`）、`pdos_worker_stopping`（停机中为 1，见[发布手册](release-and-rollback.md)第 4 节第 2 步）、`pdos_worker_activity_slots`（并发上限）、`pdos_worker_activities_running`、`pdos_worker_activities_total{outcome="completed|failed|cancelled"}`、Activity 耗时直方图、`pdos_worker_discovery_errors_total`（投递循环里各发现步骤失败的轮数）。
- 计数由 Temporal 拦截器完成，不改任何 Activity。“失败”按每次尝试计；Temporal 重试后成功的，前一次仍记一次失败。
- 探针配置里填 `targets.worker_metrics_url` 后才读；Worker 没有别的端点，取不到就记一次 Worker 探活失败。
- 实现在 `server/pdos_next/ops/worker_metrics.py`。

## 3. 探针

`python -m pdos_next.ops.probe --config <配置> [--state <状态文件>] [--once]`，在 `server/` 下用 `server/.venv/bin/python` 执行。不带 `--once` 时按配置里的间隔（默认 60 秒）一直跑，部署成常驻进程或定时任务随 D210。

配置示例：本机直连见 `config/ops/monitoring.example.json`，轻云单机 Compose（`--profile monitoring` 容器内网）见 `config/ops/monitoring.pilot.example.json`（指向 `http://api:8898`、`http://web:3000`、`http://worker:9464`），内容是地址、阈值、告警通道和值班的配置位。探针用到的环境变量：

| 变量 | 用途 |
|---|---|
| `PDOS_METRICS_TOKEN` | 读 API 指标端点 |
| `DISPATCH_DATABASE_URL` | 技术调度角色连接，执行 `ops_health_counters` |
| `PDOS_WORKFLOW_TENANTS` | 要统计的租户，逗号分隔，与 Worker 相同 |
| `PDOS_TEMPORAL_ADDRESS`、`PDOS_TEMPORAL_NAMESPACE` | Temporal 地址 |
| `PDOS_ALERT_DINGTALK_WEBHOOK`、`PDOS_ALERT_DINGTALK_SECRET` | 钉钉群机器人地址和加签密钥（等 D64） |
| `PDOS_ALERT_DINGTALK_MOBILES` | 告警时 @ 的手机号，逗号分隔（〔你〕） |

去重：同一告警持续存在时，每 30 分钟〔你〕重发一次；消失后发一条“已恢复”。状态文件只有本人可读，保存连续失败次数、上次计数和当前告警。

## 4. 告警通道：钉钉群

- 用钉钉群的自定义机器人，安全设置选“加签”。地址必须是 `https://oapi.dingtalk.com/...`，其他地址拒绝。
- 消息是 markdown：环境名、每条告警的级别、摘要和告警键、已恢复的告警，末尾指向这页。不带任何业务内容、客户名或原件名。
- 机器人回复错误码时，探针在自己的日志里报错，下一轮继续。
- 没有配置机器人时，告警以 JSON 行写到探针的标准输出，什么也不往外发。
- **待 D64**：建群、加机器人、拿到地址和密钥，放进凭据管家，再配到探针的环境变量里。与产品内钉钉应用（D64 的企业内部应用）是两套凭据。

## 5. 值班（〔你〕待定）

| 项 | 内容 |
|---|---|
| 主值班 | 〔你〕 |
| 备值班 | 〔你〕 |
| 值班时段 | 〔你〕（例如工作日 9–18 点；时段外只处理严重告警） |
| 严重告警响应时限 | 〔你〕（建议 15 分钟内确认、1 小时内给出处理方向） |
| 警告响应时限 | 〔你〕（建议当个工作日内） |
| 升级 | 〔你〕：超过时限无人确认时找谁 |

确认告警：在钉钉群里回复“已接 + 告警键”。处理完写一句原因和处理方式。

## 6. 收到告警先做什么

| 告警键 | 先查 | 常见原因 |
|---|---|---|
| `liveness:api` / `liveness:web` | 进程是否在、最近一次发布、主机资源 | 进程退出、发布中、端口或证书问题 |
| `error_rate:api` | API 日志里 5xx 的接口和报错 | 数据库不可用（同时看 `pdos_database_up`）、新版本缺陷（按发布手册判断是否回滚） |
| `liveness:worker` | Worker 进程是否在；`pdos_worker_stopping` 是否为 1 | Worker 退出或正在停机；令牌或监听地址改了 |
| `activity_failure:worker` | Worker 日志里失败的 Activity 和报错 | Activity 依赖不可用（数据库、扫描器、模型服务商）；新版本缺陷 |
| `backlog:pollers:*` | Worker 进程是否在、能否连上 Temporal | Worker 退出或卡住；发布后没启动 Worker |
| `backlog:temporal_*` | Worker 日志里的 Activity 报错和耗时 | 查对应队列的依赖、槽位和积压（第 6.1 节） |
| `backlog:outbox_*` | Worker 投递循环的日志 | Worker 停了、调度角色连不上数据库、某个事件反复失败 |
| `model_failure:*` / `model_open:*` | 模型配置页、服务商状态、运行核对页 | 服务商故障或限流、凭据失效、费用上限；小Pai会显示不可用原因，人员可继续用业务入口（AT-45） |
| `probe:*` | 探针自身的连接配置 | 令牌、口令或地址改了 |

处理时不手工改业务表；运行卡住走[中断运行结果核对](pdos-next-run-reconciliation.md)，外发结果不明走[备份手册](backup-and-restore.md)第 5 节第 4 步的核对办法。

### 6.1 Worker 三队列（P288 S5、D908）

同一进程中的三个 Worker 共用一个指标端点。探针的 `targets.temporal_task_queue` 按下表顺序列三条队列。原配置若只填主队列名，新探针会自动推导另外两条。切换探针和配置时要配套，旧探针只识别字符串。

| 队列 | 工作与默认槽数 | 排队增长时先查 |
|---|---|---|
| `pdos-next-domain-v1` | 全部工作流和短 Activity，`PDOS_WORKER_ACTIVITY_THREADS=4`（1–64） | Workflow 和 Activity 的 poller 分开看。查业务池等待、PostgreSQL CPU、提交延迟、租约争用和升级前留在主队列的长任务 |
| `pdos-next-model-v1` | 小Pai 主图和子任务的模型 Activity，`PDOS_WORKER_MODEL_SLOTS=8`（1–32） | 查服务商延迟、限流、失败与重试退避。每个活动模型节点还需一条独立租约连接 |
| `pdos-next-background-v1` | 解析扫描、检索与嵌入、记忆维护、自动化与通道投递，`PDOS_WORKER_BACKGROUND_SLOTS=2`（1–16） | 查扫描器、对象存储、嵌入批次、索引重建、投递依赖和数据库负载 |

- 告警键后缀标识队列名与任务类型。`backlog:pollers:*` 表示最近没有轮询，要结合槽位是否用满、最近一次轮询时间和 Worker 日志判断。两条副队列只应有 Activity poller。
- `pdos_worker_queue_{slots,running,pollers,backlog_count,backlog_age_seconds}` 分别给出各队列 Activity 槽数、运行数、轮询者数、近似积压数和最老任务等待秒数，标签为 `queue`。`backlog:temporal_count:*` 和 `backlog:temporal_age:*` 分别按 100 个、300 秒告警。`NaN` 或 `probe:temporal:*` 表示取数不全，先核对命名空间、权限和 DescribeTaskQueue 统计支持，不能据此判定排空。
- `pdos_worker_queue_wait_seconds` 直方图按本次尝试从调度到启动的时间计，不含运行时间。探针对相邻采样的 `_sum` 与 `_count` 取增量，某队列有启动样本且平均等待达到 `temporal_queue_wait_seconds`（建议 5 秒）时发 `backlog:temporal_wait:*`。完全停取时看积压和 poller 告警。
- 增槽前先核对[连接预算](../reports/evidence/w23-s5-capacity-20261217/README.md#落地)、API 进程数、数据库保留连接和同实例 Temporal 用量。试点模板按一个 Worker 进程、两个 API 进程配置。RDS 需按实例规格核对。出现 `DATABASE_BUSY` 时同时检查业务池和独立组合锁会话上限，不要直接扩大并发。

### 6.2 停止分流和退回旧镜像

1. 正常为 `PDOS_WORKER_SPLIT_QUEUES=1`，总槽数 14。紧急回退时先保留含 S5 的镜像，在 `pilot.env` 设为 `0`，按发布流程重建 Worker 容器使环境生效，确认所有派发端已停止分流。新任务全部回主队列，模型、后台各保留 1 槽持续排空，默认总槽数 6。直接重启原容器不会更新环境。
2. **换回不含 S5 的旧镜像前，必须通过 DescribeTaskQueue 或 Temporal CLI 确认两条副队列的 Activity 积压均为 0。** 这些任务没有排队超时，过早停掉最后的轮询者会使任务一直等待。在目标环境指定实际地址和命名空间后，可执行以下只读检查。

   ```sh
   for queue in pdos-next-model-v1 pdos-next-background-v1; do
     temporal task-queue describe --address "${PDOS_TEMPORAL_ADDRESS:?}" \
       --namespace "${PDOS_TEMPORAL_NAMESPACE:?}" \
       --task-queue "$queue" --task-queue-type activity
   done
   ```

3. 两条队列的 `ApproximateBacklogCount` 都要稳定为 0。统计有延迟，还要核对各队列 `pdos_worker_queue_running=0`，检查在途工作流是否有指向旧队列的待重试 Activity（退避中的任务可能尚未入队）。有遗留或统计不明时继续运行排空 Worker，等待完成或按运行核对手册处理。误切旧镜像后有任务卡住，先恢复含 S5 的镜像并保持开关为 0。
4. 确认排空后才按[发布与回滚手册](release-and-rollback.md)切换旧镜像，配套恢复旧探针和单队列配置。重新启用分流时恢复开关为 1、重建 Worker，并确认三个 Activity 队列和主队列工作流均有轮询，槽数与预期一致。

## 7. 已知缺口

- D350：主机、磁盘、RDS 指标和云监控告警随 D210。
- 阈值是起步建议，试点两周后按实际数据调整〔你〕。
