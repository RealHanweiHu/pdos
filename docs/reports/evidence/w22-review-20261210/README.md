# W22 集成审阅 D947

审阅的是 `dorado` 中截至 D949 的 W22 固定快照，基准为 `2a4904620a7b918cb351b6f4329a95ea61bb2e3d`，数据库版本为 `s0_1001`。发现 **4 个未修 Major 和 1 个未修 Minor**。两处页面仍会显示已失效的记录，两处外部等待撤回不能维持依赖或完整运行的一致性。建议先修复这四项，再作为发布候选。没有发现封闭清单的三个明确指令操作以外的小Pai T1 直接写通路。

完整门禁八个阶段通过，13 项本人保存的直接与显式预览两臂通过，25 对重新生成的规模响应逐字节一致。2,378 个扩展用例的最终结果为 2,356 个通过，19 个故障在干净基准复现，2 个真实模型入口跳过，1 个用例有一臂按 15 分钟静默规则记录为环境挂起。八个容量恢复后的数据库用例均已按指定流程运行。

| 级别 | 位置 | 影响及独立证据 | 建议修复 | 干净基准 |
| --- | --- | --- | --- | --- |
| Major | `web/src/features/knowledge/knowledge-index.tsx:152`、`:155`、`:156` | 重读失败时，已发布的旧快照仍会出现在最终的知识列表。类别读取失败只设置 `scopeFailed`，问答失败只追加提示，两个分支均未移除已经填好的旧行。最终的 `publish()` 仍汇总它们。用同一合成 React 用例给旧问答一次缓存命中，再令重读返回 503，候选在结算后仍显示旧问答且同时提示问答不可读。403 问答进入相同分支，类别 403 同样不能清除已加载的类别行。 | 把等待重读的临时行与已核对的数据分开。问答拒绝时清除问答行，类别拒绝时清除对应品类的各类行，同时清除由这些行打开的详情。以缓存命中后重读失败为前置覆盖最终渲染。 | 同一用例候选 0/1、干净提交 1/1。 |
| Major | `server/migrations/versions/s0_1001_external_wait_run_undo.py:120`、`:229`；`server/pdos_next/domain/my_work/inbox/service.py:327`、`:369` | 对等待的提醒状态依赖只在准备撤回时查询。收件箱命令读提醒后，取的是按个人及种类划分的收件箱锁。等待撤回锁的是当前指针，两者没有共同的互斥锁。已安装的延迟触发器检查同事务的撤回回执和等待版本，未复核提醒依赖；数据库核对显示 `inbox_states.target_id` 的外键数为 0。两次正常操作重叠时，可产生已标记阅读、当前指针却已删除的等待。现有引用先提交的串行用例通过。 | 让写入等待引用和撤回取得同一等待身份锁，在锁内重核目标存在性和消费关系；用两个连接覆盖正常阅读提醒与撤回的两种提交顺序。 | 这是 D935 新增的物理删除路径。旧版本未授予该删除权限。此项按已安装的 SQL、索引约束及两条业务命令审阅，未进行越权测试。 |
| Major | `server/migrations/versions/s0_1001_external_wait_run_undo.py:191`；现有延迟触发函数 `m3_evidence_run_revert_atom()` | 一次真实合成运行同时登记一个外部等待和一个独立推断型证据声明。两次业务写入均成功，撤回预览返回 200，使用该预览执行却返回 422 `CONSTRAINT_VALIDATION_FAILED`，整个命令回滚。已安装的证据守卫在提交时再次调用消费判断，此时等待指针已由命令删除；其逐项校验也缺少等待分支。八个专门等待用例没有覆盖这种混合运行。 | 分开撤回前消费判断与提交时校验。提交守卫按原始版本和本次撤回的完整清单验证每个等待，并覆盖等待+证据、一个等待多版本的组合。 | 相同合成用例在干净 Python 上于预览返回 409，在候选上预览 200、保存 422。混合撤回是未完成的新承诺，新增的错误预览可独立区分。对照共用已验证的 s0_1001 测试库。 |
| Major | `web/src/features/projects/project-list.tsx:49`、`web/src/lib/portfolio-reads.ts:79`、`web/src/features/projects/project-cockpit.tsx:48` | 即使服务端新返回的完整目录已经为空，旧项目仍会作为详情初始数据再次显示。目录逐行写缓存，对本次响应中消失的项目没有失效操作；详情缓存也没有时限。合成项目先出现在目录，下一次成功重读确认为空，然后用原地址打开详情，新页面再次获得旧项目行。该行包含范围、负责人、定义、工作包和计划摘要。 | 成功取得完整目录后按 api 和本人替换完整快照或逐项驱逐；单项目读取拒绝或返回空时也清除对应条目。若仅需点击过渡，可把它限制在一次导航并设置有效期。 | 同一组件操作候选 0/1，干净提交 1/1。 |
| Major（已修） | 原 `server/pdos_next/domain/change/publication_finalization.py:302` | 正式变更在覆盖材料完整时，通过合格本人、选型和准备，再在最终写入时从原命令重建载荷，丢掉 P241 在执行载荷中签出的令牌。三条独立实际链的一步 `change.order.prepare` 均返回 503 `FACT_PUBLIC_PROOF_TOKEN_REQUIRED`。覆盖未知、跳过正式发布守卫的订单准备返回 200。修订后，零预览本人保存及独立夹具的显式预览保存均贯通选型、准备、实施、生效、独立验证及关闭。两个完整用例的数据库原子组和重放断言通过。 | 将已验证的执行载荷绑定到本事务的最终发布状态并在最终共同证明校验中使用。原始命令仍作为请求身份。在具有完整覆盖材料的链中同时验证直接保存和明确预览。 | 作为 D948 扩面未完成项。干净基准已有完整载荷必须等于原命令的更早限制；未将此项归因为新引入的回归。 |
| Minor | `web/src/features/my-work/lib/personal-boards.ts:130` | 同一人的看板在两个不同刷新键下读取，较新的请求先返回计数 2，旧请求后返回计数 1。旧响应覆盖 `lastResolved`，随后挂载的页面先显示 1；该值可持续至下一次重读或缓存过期。 | 向 `lastResolved` 发布时同时核对请求所在的条目、看板 epoch 和身份。 | 相同异步顺序候选 0/1，干净提交 1/1。 |
| Minor（已修） | 原 `server/pdos_next/domain/my_work/views.py:517` 中 `current_wait_answered` 的导入 | D941 使 domain 对 agent 的反向导入从 86 增至 87，超过库中主动维护的 86 上限。`test_reverse_imports_of_the_agent_layer_do_not_grow[domain]` 失败。逐文件 AST 对照把增量定位到这一条。 | 将共同的待答 SQL 谓词放在持有运行记录的 core，或复用此处已有的所有者入口。保留既有上限。 | 干净 pytest 对照通过。修订后两项定义均归 core；独立 AST 为 domain 84、core 41，两项新的上限断言通过，两个旧入口均重导出同一函数。 |
| Minor（已修） | `tools/check_gate_known_failures.json:2`、`tools/check_gate.py:257` | 项目用例已修订为 27/27，早期门禁仍按四个标题豁免任意失败。对每个标题提供无关的合成 TAP 断言失败，实际门禁均判断为 0 个新增。 | 移除已修四项。现行台账只保留 macOS 指定延迟断言和 Ruff 基准。 | 基准尚无 D937 门禁；修订后同样四次输入均判为 1 个新增、0 个已知。 |

## 评审候选边界

D947 的候选是 D949 与审阅中确认的 D948、D941、D937 补正已合入、数据库唯一 head 为 `s0_1001` 的 W22。00:06 与 00:29 保存的两份候选在 4,069 个服务端、Web、工具路径上逐文件相同。最终再查 `git ls-files -co --exclude-standard`，排除依赖符号链接后两树的 4,068 个路径及文件内容全部一致。12-11 01:44 起维护者继续在原树集成独立 P0 工作；06:45 时与 W22 快照差异已为 29 个代码、测试与迁移文件。P0 的 `s0_1002` 和 `s0_1004` 未应用到 D947 库。

两组扩展测试先保留 01:43:03 已记录的 541 和 18 项。其后在仍变化的原树上得到的 522 和 588 项结果仅存档，不作 W22 归因。两组余下 642 加 1,163 项从固定候选重跑，另有 14 项独占库计时/恢复组。固定检出使用原样复制的 `.local/w22-claude/pytest.sh` 和同一标记库状态文件。门禁、后续重试和基准对照均使用固定源码。13 项本人保存的两臂、实际零预览制造对照、首轮完整门禁、迁移往返、129 项重点回归和 35 对响应字节对照都在后续 P0 改动之前完成。

## 授权、数据与基准核对

- 在签名、范围与授权链核对中，D930 的普通对话与规则采用相同的三个操作：`scope_note.save`、`work.task.accept`、`work.task.start`。读取当时的注册表核对了档位、反向命令及工具，旧的 `CONVERSATION_EXCLUDED_OPERATIONS` 没有运行时引用。D934 将 `UNIVERSAL_REVERT_OPERATIONS` 固定为空。六个仍有执行口、尚缺整次撤回所有者的既有缺口为 `field.feedback.create`、`knowledge.candidate.create`、`proposal.item.patch`、`release.package.assemble`、`research.snapshot.register`、`supply.commitment.record`。已有历史回执与墓碑的读取仍有用途。
- 核对移出 RULES 的七项：`product.definition.draft`、`quality.capa.draft`、`quality.issue.create`、`work.plan.propose`、`change.request.create`、`verification.request.create`、`verification.schedule.propose`。它们仍通过相同的 T0 技能披露；generic、intake、preproject 内容三个持久化候选集合都不包含它们。无资格时图中仍调用 `ports.prepare`，资格判断和候选制备是不同的路径。通用草稿拒绝逻辑只针对 `evidence.link.create`。没有发现被移除的已登记持久候选。
- D935 在已安装 PG 上检查授权、RLS、依赖和延迟触发器。仅应用角色获得等待当前表的删除权限，受控 AI 角色没有该权限；正常命令验证同一事务中已经消费的确认、本人授权、撤回回执、归属运行及完整版本链。上述并发依赖问题涉及有权的正常用户操作。
- D940/D941/D945 阅读范围核对覆盖项目与品类、私有运行、来源可读性、被撤销授权、项目产品关联及知识规则。单个或批量投影使用 `require_access`/项目权限、类别快照和当前来源检查。批量仅一条产品关联采用快路径，缺失或多条关联回退原投影。D941 有意从待决定视图移除已回答待恢复的运行，保留仍待评审的卡片。独立读取性能工作树保存的两臂完整响应（S、2S、知识 K62），逐字节比较，再按清单重算长度和 SHA-256。9 个清单共 35 对全部相等。另在 D947 标记库从头用业务命令创建规模夹具，对固定 W22 与干净基准在同一合成租户、同一观察时点实际执行两臂。62 对知识的 1 项、S 和 2S 各 12 项共 25 对新响应全量字节及 SHA-256 相同，共 1,414,003 字节/臂。项目目录 SQL 在 S 从 226 降到 39、2S 从 426 降到 42；本人看板两档分别从 112、166 降到 78；知识三档从 531、835、835 降到 40。这些是查询数与字节对照。`figures.agree` 的断言另计入重点组。
- D948 扩面时独立从注册表和命令路径确认 12 项有效 T1。两个试产操作改前普通保存均为 422，显式预览均为 200；其余八个受查 owner 文件此前与基准一致。修订后的第一次 owner 复核另检出三个 CAPA 动作仍被上游重复校验拒绝，候选准备和写入中还有两处同样判断。三个合法输入模型的一步调用均返回 503、显式 token 调用均成功，干净树同样如此。协调器修订后，三个 CAPA 的两个 owner 输入均通过。完整 HTTP 臂使用不同的合成夹具，逐项登记。

制造域 `baseline/service.py:382` 仍在本地复制 `core/service.py:73` 的六字段 `command_digest` 算法。六个实际调用操作在两个入口用的是同一注册模型。当前结果一致；后续清理可让制造域直接调用 `command_digest(command)`，避免再次出现这次 D948 已修的指纹分歧。基准已存在该重复，此项不计入新增故障。

## D948 本人保存的十三项操作

每臂使用独立合成租户和相同的业务材料。计数包含实际保存与原请求重放。试产结果的每臂各有一次刻意注入的最终写入故障，两次均返回预期的 500，并通过完整回滚断言。

| 操作 | 直接保存 HTTP 200 | 显式预览后保存 HTTP 200 | 预期回滚 HTTP 500（两臂合计） |
| --- | ---: | ---: | ---: |
| `change.close` | 3 | 3 | 0 |
| `change.effectivity.record` | 6 | 6 | 0 |
| `change.implementation.record` | 8 | 8 | 0 |
| `change.order.prepare` | 4 | 4 | 0 |
| `change.selection.decide` | 8 | 8 | 0 |
| `change.verification.record` | 3 | 3 | 0 |
| `npi.pilot.create` | 3 | 3 | 0 |
| `npi.pilot.result.record` | 5 | 5 | 2 |
| `quality.capa.observation.record` | 3 | 3 | 0 |
| `quality.capa.verification.candidate.record` | 2 | 2 | 0 |
| `quality.capa.verification.review` | 1 | 1 | 0 |
| `quality.issue.root_cause.decide` | 2 | 2 | 0 |
| `release.exception.withdraw` | 2 | 2 | 0 |

生产命令路径提交给服务器的直接保存请求均不带令牌。十项操作使用不经过预览的 fixture。既有试产和放行例外 fixture 专门校验预览的证明，三项在该组先校验预览再去掉令牌提交；三个操作另在全新夹具中自始至终零预览，试产新建、试产结果和例外撤回全部取得 200，实际回执、审计、outbox、请求键、已消费证明和重放均通过。

## 验证结果

- 对已标记的 `pdos-next-test-20261002-1ea69a0c/pdos_test` 从 `s0_1001` 逐步降至 `s0_0990` 后逐步升回；唯一 head 为 `s0_1001`。22 个重点测试文件 129 项通过，覆盖 ORM、存储函数漂移、八项等待撤回、权限与业务数字。
- 原生 JavaScript 用例 2,164 项通过，Web 类型生成和 TypeScript 检查通过。ESLint 0 错误、1 条旧警告。在 D931 的测试修订合入前，65 个 TypeScript 文件中 918 项通过、4 项失败，四项均在干净基准上复现。
- Ruff 在 `server/` 下报告 4,580 条。与独立基准逐个比较文件、规则、消息和重复次数，差异为 0。合同校验通过，覆盖 87 项操作、105 项事件、70 个验收编号。
- D931 清单有 2,281 个非付费节点。按节点标识核对，47 个与重点组完全一致，2,232 个进入扩展组。两个旧通用撤回测试已随 D934 替换，现行重点组另有两项撤回拒绝断言。两个原测试也各自进入干净树及固定 W22 的历史合同对照。59 个付费节点排除。2,378 个扩展节点全部取得初次记录。两组 20 项故障对照与 36 项先决条件重跑完成。容量恢复后对最后八项逐项串行执行，结果见下表。

## 容量恢复后 8 个 PostgreSQL 用例的结果

共享 Docker 虚拟机曾仅余 244 KiB，P13 及其后的候选 6 项、基准 8 项受到 `DiskFull` 影响。协调器于 12 月 11 日恢复容量后，实测可用 22 GiB，并重新核对容器、端口、库名与迁移版本。随后逐项、串行执行，任何时点只运行一个 pytest 进程。每次使用 `-o faulthandler_timeout=600`，连续 15 分钟无测试进度则终止该进程并记环境挂起。此前的磁盘错误单独保留在执行历史里。

| 完整测试节点（相对于 `server/`） | 新观测 |
| --- | --- |
| `tests/projects/test_project_first_plan.py::test_independent_project_creation_is_closed_without_writes[private]` | 全库计数核对在独占条件下两臂都通过。候选通过，13.8 秒；基准通过，13.6 秒。 |
| `tests/projects/test_project_first_plan.py::test_independent_project_creation_is_closed_without_writes[category]` | 全库计数核对在独占条件下两臂都通过。候选通过，13.5 秒；基准通过，12.9 秒。 |
| `tests/projects/test_project_first_plan.py::test_direct_project_read_does_not_fall_back_or_write_after_scope_change` | 全库计数核对在独占条件下两臂都通过。候选通过，13.6 秒；基准通过，12.9 秒。 |
| `tests/verification/test_verification_execution.py::test_t1_records_unknowns_and_real_reference_samples_without_quality_authority` | 两臂均在第 214 行对直接保存的响应取 `code` 时得到 `KeyError`。这是已在干净基准复现的测试契约差异。 |
| `tests/agent/enterprise_search/test_similar_history_pg.py::test_actual_page_warm_latency_and_sql_count` | 两臂通过。页面 p95 为候选 0.572 秒、基准 0.715 秒，两臂 12 次观测均为 31 条 SQL。 |
| `tests/agent/enterprise_search/test_similar_history_completion_pg.py::test_native_change_and_title_page_inclusive_p95_and_constant_sql[setup0]` | 两臂通过。变更详情、问题起草、变更起草的 p95 在候选为 0.807、0.702、0.565 秒，在基准为 0.737、0.619、0.760 秒；阈值均为 1.000 秒。 |
| `tests/ops/test_p13_read_performance_pg.py::test_p13_heavy_change_paths_including_coverage_publication` | 固定 W22 用时 564.4 秒通过。6 条路径各完成 30 个合成样本，共 180 个；全部业务校验通过。影响计算 p95 为 4.074 秒、215 条 SQL，覆盖发布为 3.702 秒、234 条 SQL。 |
| `tests/agent/enterprise_search/test_recovery_pg.py::test_registered_family_search_and_authority_batch_stay_constant_sql_and_under_one_second` | 固定 W22 的独占库热样本 p95 为 9.884 秒，阈值 0.300 秒。干净基准从 19:02:07 到 19:23:41（PST）没有用例输出，核对已静默 1,294.5 秒后按协调器上限终止。期间主机墙钟和进程单调时钟出现间隔，进程只累计 217.8 秒，配置的 600 秒诊断尚未触发。D931 已登记同一 macOS 断言，本次未取得独立的基准 p95。 |

上述 8 个节点实际执行 14 臂，11 臂通过、2 臂断言失败、1 臂达到静默上限。恢复延迟用例的候选臂已在此前独占库跑完。首次扩展分组的原始结果为 2,312 通过、28 失败、38 跳过；36 个条件性跳过在补齐本地服务后通过。另有 129 项重点验证及历史合同对照，单独计数。

## 命令与计数

下表从 `dorado/` 运行。`PY` 为借用的 `server/.venv/bin/python` 解释器，`PG` 为 `.local/w22-claude/pytest.sh`，`ALEMBIC` 为同目录的 `alembic.sh`。PG 入口强制验证容器标记、库名和端口 61904。`CLEAN` 为 `git worktree add --detach /tmp/d947.buLgPS/clean 2a490462` 建立的基准树，`TMP` 为 `/tmp/d947.buLgPS`，`FROZEN` 为其 `frozen` 链接指向的固定检出，`DORADO` 为协调器工作树。两个 Python 源码臂均指明各自的 `server` 和 `packages/pdos-agent-runtime/src`。未启动付费模型。

| 命令 | 已取得的结果 |
| --- | --- |
| `git rev-parse HEAD`、`git status --short --untracked-files=all`、`git diff --name-status 2a490462`、`git diff --check` | 核对集成基准、已跟踪与新文件。检查时 patch 空白错误 0。 |
| `(cd server && ruff check --no-cache . --output-format concise)`，在 CLEAN 重复，逐文件、规则和消息按重数比较 | 第一版双方各 4,580；D948/D949 更新后候选 4,579，基准 4,580，新增 0、消除 1。 |
| `PY tools/validate_contracts.py`；在临时副本执行 `PY tools/export_contracts.py` 和 `diff -qr` | 合同 87 项操作、105 项事件、70 个验收编号。147 个 payload 和 OpenAPI 重新导出后目录差异 0。 |
| `ALEMBIC heads`、`ALEMBIC current`、`ALEMBIC downgrade s0_1000`、`ALEMBIC downgrade s0_0990`、`ALEMBIC upgrade s0_1000`、`ALEMBIC upgrade s0_1001`、`ALEMBIC current` | 4 个单步迁移全部通过，前后唯一 head 为 `s0_1001`。`scope-constraint-catalog.sh` 在只读事务逐列核对两条已安装的 `run_reverted_records` 外键，分别指向 `categories(tenant_id,id)` 和 `products(tenant_id,category_id,id)`，2/2。 |
| `PG -v --tb=short -o faulthandler_timeout=600 @focus.files`（文件名见下方） | 22 文件、129 通过，294.02 秒。 |
| `PY -m pytest -p no:cacheprovider -p d947_selection -q --tb=short tests`，清除 DB URL，两轮使用 `D947_GROUP=unit`、`unit2` | 首批停跑前 2,968 通过、1 失败。该失败在干净树单跑复现。第二批重新收集并排除已经通过的节点，8,426 通过、1 跳过、2 失败、4 个通过运行时 fixture 才发现需要库；这四项已转入 PG。两轮不是可直接相加的同一树全量验收。 |
| `(cd CLEAN/server && PY -m pytest -p no:cacheprovider -q --tb=short tests/agent/kernel/test_generic_candidates.py::test_d712_candidate_delivery_ratchet_only_decreases)` | 基准 1 失败；候选合入 D931 的修订后该项通过。 |
| `rsync -a --exclude '.next*' --exclude '*.tsbuildinfo' web/ TMP/type-web/`，在副本运行 `node_modules/.bin/next typegen && node_modules/.bin/tsc --noEmit`；在 web 执行 `eslint src` | 类型生成与编译均通过；lint 0 错误、1 既有警告。 |
| 在 web 执行 `node --test` 加全部 `*.test.mjs`；逐个执行 `node <指定的 jiti-test.mjs> "$PWD" <*.test.ts>` | MJS 200 文件、2,164 通过。TS 首轮 65 文件、918 通过、4 个 `project-work.test.ts` 失败。在 CLEAN 同文件复现这 4 个；D931 修订后于候选单跑该文件 27/27。 |
| 三个 `*.test.tsx` 以 jiti 试跑，再以已安装的 `tsx` Node loader 运行 | jiti 遇到 JSX 解析错误；tsx 3 文件、115 通过。 |
| `PG -v --tb=short tests/agent/enterprise_search/test_verification_guidance_tools.py tests/agent/enterprise_search/test_verification_action_temporal_pg.py tests/manufacturing/preparation_transactions/test_transactions.py ../tools/tests` | 159 通过（含工具 157、制造准备 1、指引 1），235.08 秒。未传私有 Temporal 地址时 6 项跳过，已使用专有回环 Temporal 重跑。 |
| `PG -p tests.conftest -o pythonpath=... -q --tb=short TMP/test_mixed_wait_inferred.py`；同一脚本使用 CLEAN Python 重跑 | 候选 1 失败于保存 422，37.19 秒；干净 1 失败于预览 409，12.71 秒。更早的 extracted 试样未提供摘录证明，未计入比较。 |
| 对候选及干净臂分别执行 `REVIEW_WEB=<tree>/web node --test TMP/{knowledge-case,boards-case,portfolio-delist}.mjs` | 三个互相独立的合成 UI 行为：候选各 0/1、基准各 1/1。 |
| 仅对标记库读 `pg_trigger`、`pg_proc`、`pg_constraint`、表角色权限及 `pg_get_triggerdef`；解析当前 checkout 和 CLEAN 的 Python AST | 核对实际安装的撤回、inbox 触发器和依赖条件。inbox 目标外键 0。domain → agent 导入分别 87 和 86，core 均为 41。 |
| 注册表程序读取 `tier_of`、`effective_tier_of`、`_needs_confirmation`、`handler`、`LIVE_CONSUMPTION_OPERATIONS`；并执行双方 `default_registry`、generic/intake/content 候选集合对照 | 受查的 17 个原 owner 操作中 12 个有效 T1、4 个核心 T2、1 个无需确认的 T0；另核对制造基线四项和新增的质量根因动作。移除的七项前后工具档位、披露和候选集合均一致，豁免从真改为假。 |
| 自合成样本直接调用 CAPA 生产 owner 的解析和绑定，分别送原命令和服务器补 token 的执行模型；在 CLEAN 重复 | 早期候选及基准均为一步 0/3、显式 3/3。四处 CAPA 宿主修订后候选两种形式各 3/3。 |
| 对 `equivalence-{S,2S,d940-*,d941-*,d945-*}.json` 对应原始 `.bin` 的两个臂执行二进制全量比较，独立重算长度和 `sha256` | 两档初版 12 对、D940 10 对、D941 10 对、D945 三档 3 对，共 35/35。 |
| `rg` 检索变更函数名、表名、操作键和错误码；与 D931 `uncovered-nodes.tsv.gz` 对齐后在标记库执行 `PG -p d947_selection -v --tb=short` | 185 个关键词文件。扩展选择共 2,378 项，其中 2,232 项来自 D931 余项，另 47 项精确匹配重点组，2 个已替换的原始测试另作历史合同对照。D931 59 个付费门控节点排除。此前与另一进程共库时的 5 项未计；已在单独的 13 项搜索分片内重跑通过。 |
| 私有临时 Temporal：`temporal server start-dev --headless --ip 127.0.0.1 --port <private-port> --namespace pdos-next-m3-worker-d947-1ea69a0c`；`PG -v --tb=short tests/core/test_payload_matches_command.py tests/agent/enterprise_search/test_verification_action_temporal_pg.py <4个运行时依赖库的项目/收件箱用例>` | 13/13 通过，926.35 秒。包含 6/6 个 D949 Temporal/PG 变体，使用合成 provider。另在基准运行两个分层/计划来源测试为 2/2。计划来源检查在未加载旧文件行号的新进程中两臂均通过。 |
| `git worktree add --detach TMP/gate-root 2a490462`，使用 gate 快照复制集成文件并核对 tracked code diff 完全一致。`PY TMP/gate-root/tools/check_gate.py --keep-going --root TMP/gate-root --pg <dorado>/.local/w22-claude/runtime.json tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard tests/core/test_storage_schema_drift_pg.py tests/my_work/test_pending_run_reads.py` | 门禁生成物位于审阅的临时目录。最终快照与集成代码的二进制 tracked diff 一致，含两项最新台账及最新 CAPA、正式变更修订。Ruff 为 0 新增、4,619 条既有，合同三步通过；Web 类型 2/2、ESLint 1/1、原生 JS 2,164/2,164、TS 922/922、指定 PG 6/6。无库阶段受下行所述临时目录命名影响，首轮工具退出 1。 |
| `/bin/zsh TMP/freeze-consistency.sh`、`frozen-wide1.sh`、`frozen-wide2.sh` | 核对仍为指定容器、61904、`s0_1001`。保留有时间边界的前 559 项，换用两份内容逐文件相同的固定源码之一重跑 1,805 项；后来变动工作树上的 1,110 项不作计数。 |
| `/bin/zsh TMP/gate-path-control.sh` | 门禁的首个完整代码快照在 macOS 的 `/private/tmp` 下，无库结果 11,941 通过、1 失败。该用例要求整个报告字符串不含 `private`，而调试报告记录了测试源码的绝对路径。实际调用同一测试函数：集成源码常规路径通过，临时目录中的集成及干净两臂均失败。正常路径的固定源码整门禁复跑已通过，见下行。 |
| `PY "$FROZEN/tools/check_gate.py" --keep-going --root "$FROZEN" --pg "$DORADO/.local/w22-claude/runtime.json" tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard tests/core/test_storage_schema_drift_pg.py tests/my_work/test_pending_run_reads.py` | 正常路径上的完整固定候选门禁退出 0，八个阶段通过。Ruff 0 新增、4,619 条既有；合同 3/3；无库 11,942 通过、2,812 未选择、另 7 项子测试通过；Web 类型 2/2、ESLint 1/1、MJS 2,164/2,164、TS 922/922；指定 PG 6/6。 |
| `PG -p d947_compare @early-worker.files`；在 CLEAN 使用同一 17 个节点和独立合成 Temporal namespace | 两臂各 15 失败、2 通过，每项结果和失败行一一相同。八项 Worker 的运行结果、检查点或接续断言，一项内存向量读取，五项构建确认契约，一项质量随访过期错误码均在基准复现。两个身份图变体在提供本地 Temporal 二进制后两臂均通过。 |
| 执行 CLEAN 的 `tests/agent/kernel/test_universal_run_revert_pg.py`，并将同一未改历史文件作为外部用例交给固定 W22 的 `PG -p tests.conftest` | D931 标识中已随 D934 替换的两个用例在基准 2/2。W22 对后继人工回执仍按约拒绝（通过）；只有孤立回执、无真实等待版本的旧测试期望墓碑成功，W22 返回设计要求的 409 `UNDO_BLOCKED_BY_DEPENDENCY`（旧断言失败）。当前八项真实等待和两项缺少反向命令的用例均通过。这是已批准的合同变化。 |
| `/bin/zsh "$TMP/integrated-scale.sh"`，以固定候选 `PG` 执行 `perf_scale_fixture.py::test_seed_s`（K62）及 `::test_extend_to_2s`（complete-S、2S）；以证据脚本 `equivalence.py.txt` 在 CLEAN 和固定 W22 分别实际请求 | 三次真实制备通过。每档同一普通成员的响应复核为 K62 1/1、S 12/12、2S 12/12，分别 185,996、522,232、705,775 字节。实际入口包括完整项目、驾驶舱、周报、两个小Pai读取、概览、治理汇总、本人看板、提醒、待决、XLSX 导出及知识列表。同一固定时钟下重新读取所有原始字节和 SHA-256，25 对全部相等。 |
| `/bin/zsh "$TMP/late-paired.sh"`，3 个后续失败各在固定 W22 和 CLEAN 使用专有合成 Temporal namespace 重跑 | 钉钉正式线缆的交付条数、成本命令确认、工装验收参数化拒绝三项在两臂各 0/3，均停在同一断言、同一行。 |
| `/bin/zsh "$TMP/wide2-remainder.sh"`；在主要分组继续运行时，把余下验证与工作流的 62 项交给第二个固定源码进程 | 补充分组 61 通过、1 失败。主要分组最后 62 项与补充分组的实际结果交集为 0；按节点并集合并得到 1,181 个完整结果。主进程在已得到全部非重叠结果后停止，未把终止当作测试结论。两大扩展组首次合计 2,364 项，2,300 通过、26 失败、38 跳过。 |
| `PG -p d947_compare @conditional-first.files` 和 `@conditional-remainder.files`，两次均验证本地 Temporal CLI 与预装沙箱镜像 | 36 个基于本地二进制或容器的合成用例在先后两批 35/35、1/1 通过。其余两个由关键词命中的真实模型入口保持跳过，均在 D931 非付费清单之外。 |
| `PG -p d947_selection @solo.files`，13 个搜索恢复/计时用例及 1 个 P13 真实业务计时 | 搜索组 12 通过；macOS 的 40 次热样本 p95 为 9.884 秒，阈值 0.300 秒，断言行 756。与字节和 SQL 的结论分开计。原先与协调器其他测试重叠的前 5 项在独占分组中全部通过。P13 运行中 Docker VM 的卷文件系统耗尽，未取得 30 组有效观测。预设的下一轮两臂分别有 6、8 个用例受同一 `DiskFull` 影响，不能用于判断产品回归。 |
| `source "$TMP/temporal-env.sh" && python3 "$TMP/resumed/serial.py"`，执行上表逐项列出的八个节点。每次用 `PG -o faulthandler_timeout=600 --disable-warnings --tb=short -v -s <node>`，干净臂使用同一标记环境并从 CLEAN/server 加载代码。 | 共 14 个独立 pytest 进程，串行运行：11 通过、2 断言失败、1 环境挂起。具体断言、样本和基准结果列在容量恢复表。 |
| `PG -q tests/change/publication_finalization/` | 当前正式变更修订的 74 项通过，3.21 秒。 |
| `D948_RESULTS=TMP/current-capa.jsonl PG -p d947_pair_final -o 'pythonpath=TMP .' -v --tb=short tests/quality/followup_transactions/test_capa_fact_flow.py::test_actual_candidate_rule_and_observation_keep_complete_sources_current_and_receipt` | 两个全新的合成夹具分别运行零预览本人直接保存、手动预览后保存。两臂均通过，240.92 秒。两臂的根因、CAPA 候选与观察记录均为 200；两次观察记录的保存与重放都得到同一业务结果。 |
| `D948_RESULTS=TMP/current-order.jsonl PG -p d947_pair_final -o 'pythonpath=TMP .' -v --tb=short tests/change/execution/test_order_preparation_chain.py` | 覆盖未知的订单准备与两项授权选型在两个全新租户中通过直接保存、显式预览和重放。每臂两次选型、两次订单保存/重放均为 200；2 项通过，457.65 秒。覆盖完整的正式路径另列。 |
| `D948_RESULTS=TMP/current-completion.jsonl PG -p d947_pair_final -o 'pythonpath=TMP .' -v --tb=short tests/change/execution/test_native_field_completion_chain.py` | 两个合成租户的正式全覆盖链全部通过，2/2，1,335.02 秒。两臂均核对正式事实、回执、审计、outbox、请求键和已消费的证明以及重放。两臂各有 19 次目标 HTTP 保存及重放，全部返回 200。 |
| `PG -p d947_pair_final -o 'pythonpath=TMP .' -v --tb=short tests/change/execution/test_partial_observation_review_chain.py` | CAPA 观察与独立具名复核在零预览直接保存和显式预览两臂均为 200。两份完整测试均核对了实际观察人、独立复核人、固定观察引用、证明及 `unknown` 结论。第一臂已输出 PASSED 后，CPython 的故障输出线程卡在 `dump_traceback`，主线程等待取消；两次 `sample` 证实。只终止该测试进程，保留其结果，余下五个独立样本关闭故障输出定时器继续。 |
| `PDOS_RELEASE_EXCEPTION_LINK=1 PG -p d947_no_preview -o 'pythonpath=TMP .' -o faulthandler_timeout=0 -v --tb=short tests/manufacturing/native_pilot_transactions/test_transactions.py tests/manufacturing/release_policy_transactions/test_decisions.py` | 将试产的现有输入端点输出和例外撤回输入直接送保存端点，全程未调用三项操作的预览。实际数据库原子组、状态变化及重放均通过，2/2，184.95 秒。 |
| `/bin/zsh TMP/category-worker-thread.sh` | 从两个 checkout 分别加载实际 `category_create` 函数体，替换数据库会话和信号端口。无接续、已结束、接续发送成功、接续发送失败四种情况均检查事务先退出、信号在事件循环上执行，且返回状态正确。集成版四次均在线程中执行同步事务，旧版四次均在事件循环上。 |
| `/bin/zsh TMP/legacy-project-roots.sh` | 两树实际项目 owner 各运行 3 种合成查询结果。需要解析治理根且完全无可见关联时，两树都在取 `link.definition_id` 时抛 `AttributeError`；有两条关联时，两树都采用原查询返回的第一行，没有业务层排序。D940 对 0 或多条均回退同一 owner，未引入差异。 |
| 对 `_group_summaries`、`current_forecasts`、`preload_page_artifacts` 注入打乱顺序的合成只读查询结果，运行 `/bin/zsh TMP/boundaries-verified.sh` | 项目数 0、1、31、32、33、64、65，以及来源数 0、1、99、100、101、200、201 全部通过。每组核对项目顺序、无计划/无任务、0/1/2 关联选择与来源缺行；这些分页边界属于组件级测试，权限由单独的 PG 用例覆盖。 |
| `/bin/zsh TMP/parsed-usage.sh`、`/bin/zsh TMP/digest-registry.sh` | 遍历剩余解析命令载荷的 owner，两处正式制造发布、一处正式放行、一处外部交接均保留核心 T2。六个使用制造指纹的操作，其模型与核心命令注册表一一相同。 |

重点组文件（相对于 `server/`）

```text
tests/agent/kernel/test_external_wait_run_revert_pg.py
tests/agent/kernel/test_universal_run_revert_pg.py
tests/agent/kernel/test_instructed_direct_pg.py
tests/automations/pg/test_rule_writes_pg.py
tests/agent/kernel/test_private_drafts_quality_pg.py
tests/core/test_storage_schema_drift_pg.py
tests/core/test_trusted_source_work.py
tests/projects/work_pg/test_figure_scenes_pg.py
tests/projects/cockpit_pg/test_project_status_pg.py
tests/projects/work_pg/test_task_progress_pg.py
tests/agent/kernel/test_personal_work_reads_pg.py
tests/knowledge/pg/test_workspace_batch.py
tests/my_work/test_forecast_reads.py
tests/my_work/test_pending_run_reads.py
tests/my_work/test_question_page_review.py
tests/projects/test_governance_batch.py
tests/agent/kernel/test_instructed_direct_p271.py
tests/agent/kernel/test_private_drafts.py
tests/agent/kernel/test_run_revert_coverage.py
tests/core/test_event_loop_offload.py
tests/core/test_p241_reduced_approvals.py
tests/projects/external_wait/test_storage.py
```

## 临时命令索引

上表给出可在仓库中重跑的主要命令与数量。下表保存此次审阅临时目录内每个入口的调用名和退出状态；分段任务、基准对照和被后续版本取代的试跑分别保留。终止的试跑不会加进最终通过数。脚本内的生产代码查找使用 `rg`，版本对照使用 `git diff` / `git show`，运行状态使用 `ps`、`wc`、`tail` 及 JSONL 逐节点去重。

<details><summary>临时脚本调用</summary>

```text
/bin/zsh "$TMP/all-controls.sh"  [exit 0]
/bin/zsh "$TMP/api-pair-setup.sh"  [exit 0]
/bin/zsh "$TMP/audit-refresh.sh"  [exit 0]
/bin/zsh "$TMP/batch-boundaries.sh"  [exit 1]
/bin/zsh "$TMP/boards-order.sh"  [exit 0]
/bin/zsh "$TMP/boundaries-verified.sh"  [exit 0]
/bin/zsh "$TMP/capa-owner-comparison.sh"  [exit 0]
/bin/zsh "$TMP/category-worker-thread.sh"  [exit 0]
/bin/zsh "$TMP/clean-ruff-compare.sh"  [exit 0]
/bin/zsh "$TMP/clean-source.sh"  [exit 1]
/bin/zsh "$TMP/conditional-overlap.sh"  [exit 0]
/bin/zsh "$TMP/conditional-reruns.sh"  [exit 0]
/bin/zsh "$TMP/contract-drift.sh"  [exit 0]
/bin/zsh "$TMP/contracts.sh"  [exit 0]
/bin/zsh "$TMP/controls-at-gate-completion.sh"  [exit 0]
/bin/zsh "$TMP/coverage-audit.sh"  [exit 0]
/bin/zsh "$TMP/current-pairs-v2.sh"  [exit 143]
/bin/zsh "$TMP/d931-web.sh"  [exit 1]
/bin/zsh "$TMP/d948-paired.sh"  [exit 1]
/bin/zsh "$TMP/db-guards.sh"  [exit 0]
/bin/zsh "$TMP/db-targets.sh"  [exit 0]
/bin/zsh "$TMP/digest-registry.sh"  [exit 0]
/bin/zsh "$TMP/dingtalk-offline-control.sh"  [exit 0]
/bin/zsh "$TMP/direct-human-fixture.sh"  [exit 0]
/bin/zsh "$TMP/direct-manufacturing-controls.sh"  [exit 0]
/bin/zsh "$TMP/early-direct-manufacturing.sh"  [exit 0]
/bin/zsh "$TMP/early-worker-controls.sh"  [exit 0]
/bin/zsh "$TMP/env-finalize.sh"  [exit 0]
/bin/zsh "$TMP/exclusive-latency.sh"  [exit 143]
/bin/zsh "$TMP/expand-early-controls.sh"  [exit 0]
/bin/zsh "$TMP/extra-equalities.sh"  [exit 0]
/bin/zsh "$TMP/finalize-storage-report.sh"  [exit 0]
/bin/zsh "$TMP/focus.sh"  [exit 0] | 129 passed, 348 warnings in 294.02s (0:04:54)
/bin/zsh "$TMP/freeze-consistency.sh"  [exit 0]
/bin/zsh "$TMP/fresh-pair.sh"  [exit 0]
/bin/zsh "$TMP/fresh-seam.sh"  [exit 1]
/bin/zsh "$TMP/frozen-local-temporal.sh"  [exit 0]
/bin/zsh "$TMP/frozen-offline-rechecks.sh"  [exit 0]
/bin/zsh "$TMP/frozen-wide1.sh"  [exit 1]
/bin/zsh "$TMP/frozen-wide2.sh"  [exit 143]
/bin/zsh "$TMP/gate-and-wide.sh"  [exit 143]
/bin/zsh "$TMP/gate-audit.sh"  [exit 0]
/bin/zsh "$TMP/gate-ledger-fix.sh"  [exit 0]
/bin/zsh "$TMP/gate-normal-path.sh"  [exit 143]
/bin/zsh "$TMP/gate-path-control.sh"  [exit 0]
/bin/zsh "$TMP/gate-stale-ledger.sh"  [exit 0]
/bin/zsh "$TMP/gate-worktree.sh"  [exit 0]
/bin/zsh "$TMP/guards-source.sh"  [exit 0]
/bin/zsh "$TMP/imports-and-candidates.sh"  [exit 1]
/bin/zsh "$TMP/integrated-scale.sh"  [exit 0]
/bin/zsh "$TMP/inventory.sh"  [exit 0]
/bin/zsh "$TMP/knowledge-recheck.sh"  [exit 0]
/bin/zsh "$TMP/late-paired.sh"  [exit 0]
/bin/zsh "$TMP/layer-fix.sh"  [exit 0]
/bin/zsh "$TMP/ledger.sh"  [exit 0]
/bin/zsh "$TMP/legacy-project-roots.sh"  [exit 0]
/bin/zsh "$TMP/migrations.sh"  [exit 0]
/bin/zsh "$TMP/mixed-inferred.sh"  [exit 1] | 1 failed, 10 warnings in 37.19s
/bin/zsh "$TMP/mixed-wait.sh"  [exit 1] | 1 failed, 10 warnings in 57.63s
/bin/zsh "$TMP/pair-final-schedule.sh"  [exit 143]
/bin/zsh "$TMP/pair-transport-refresh.sh"  [exit 0]
/bin/zsh "$TMP/paired-current.sh"  [exit 143]
/bin/zsh "$TMP/paired-final-setup.sh"  [exit 0]
/bin/zsh "$TMP/paired-manufacturing-scope.sh"  [exit 0]
/bin/zsh "$TMP/paired-process-sample.sh"  [exit 0]
/bin/zsh "$TMP/parsed-usage.sh"  [exit 0]
/bin/zsh "$TMP/perf-bytes.sh"  [exit 0]
/bin/zsh "$TMP/pin-controls.sh"  [exit 143]
/bin/zsh "$TMP/portfolio-delist.sh"  [exit 0]
/bin/zsh "$TMP/prepare-regression-controls.sh"  [exit 0]
/bin/zsh "$TMP/priority-live.sh"  [exit 0]
/bin/zsh "$TMP/project-report.sh"  [exit 0]
/bin/zsh "$TMP/queue-priority.sh"  [exit 0] | 1 failed, 10 warnings in 12.71s
/bin/zsh "$TMP/queue-wide1.sh"  [exit 143]
/bin/zsh "$TMP/queue-wide2.sh"  [exit 143]
/bin/zsh "$TMP/registry-compat.sh"  [在 audit-refresh.sh 中调用，见该入口结果]
/bin/zsh "$TMP/regression-controls.sh"  [exit 143]
/bin/zsh "$TMP/regression-messages.sh"  [exit 0]
/bin/zsh "$TMP/regression.sh"  [exit 1]
/bin/zsh "$TMP/report-capa-review.sh"  [exit 0]
/bin/zsh "$TMP/report-command-index.sh"  [exit 0]
/bin/zsh "$TMP/report-coverage.sh"  [exit 0]
/bin/zsh "$TMP/report-digest-maintenance.sh"  [exit 0]
/bin/zsh "$TMP/report-findings.sh"  [exit 0]
/bin/zsh "$TMP/report-formal-close.sh"  [exit 0]
/bin/zsh "$TMP/report-freeze-counts.sh"  [exit 0]
/bin/zsh "$TMP/report-frozen-scope.sh"  [exit 0]
/bin/zsh "$TMP/report-gate-path.sh"  [exit 0]
/bin/zsh "$TMP/report-no-preview.sh"  [exit 0]
/bin/zsh "$TMP/report-offload.sh"  [exit 0]
/bin/zsh "$TMP/report-pair-matrix.sh"  [exit 0]
/bin/zsh "$TMP/report-paired-order.sh"  [exit 0]
/bin/zsh "$TMP/report-project-roots.sh"  [exit 0]
/bin/zsh "$TMP/report-refresh.sh"  [exit 0]
/bin/zsh "$TMP/report-regression-progress.sh"  [exit 0]
/bin/zsh "$TMP/report-stage-capa.sh"  [exit 0]
/bin/zsh "$TMP/report-stage-gate.sh"  [exit 0]
/bin/zsh "$TMP/restart-final-gate.sh"  [exit 143]
/bin/zsh "$TMP/resume-after-watchdog.sh"  [exit 143]
/bin/zsh "$TMP/resume-storage.sh"  [旧恢复入口，依新要求改用 resumed/serial.py]
/bin/zsh "$TMP/ruff-updated.sh"  [exit 0]
/bin/zsh "$TMP/ruff.sh"  [exit 1]
/bin/zsh "$TMP/sandbox-fixture.sh"  [exit 0]
/bin/zsh "$TMP/scope-constraint-catalog.sh"  [exit 0]
/bin/zsh "$TMP/seam-rerun.sh"  [exit 0]
/bin/zsh "$TMP/seam-with-helpers.sh"  [在 seam-rerun.sh 中调用，见该入口结果]
/bin/zsh "$TMP/shard-manifest.sh"  [exit 0]
/bin/zsh "$TMP/suite-environment.sh"  [exit 0]
source "$TMP/temporal-env.sh"  [给合成运行提供私有本机 Temporal 地址与 namespace]
/bin/zsh "$TMP/temporal.sh"  [本次审阅的合成 Temporal 服务，未计入测试]
/bin/zsh "$TMP/tier-audit.sh"  [exit 0]
/bin/zsh "$TMP/tsx.sh"  [exit 0]
/bin/zsh "$TMP/unit-clean.sh"  [exit 1] | 1 failed in 0.50s
/bin/zsh "$TMP/unit.sh"  [exit 2]
/bin/zsh "$TMP/unit2.sh"  [exit 1] | 2 failed, 8426 passed, 1 skipped, 6317 deselected, 24 warnings, 4 errors in 488.62s (0:08:08)
/bin/zsh "$TMP/watchdog-latency.sh"  [exit 0]
/bin/zsh "$TMP/watchdog-sample.sh"  [exit 0]
/bin/zsh "$TMP/web-clean.sh"  [exit 1]
/bin/zsh "$TMP/web-lint.sh"  [exit 0]
/bin/zsh "$TMP/web-mjs.sh"  [exit 0]
/bin/zsh "$TMP/web-ts.sh"  [exit 1]
/bin/zsh "$TMP/web-type.sh"  [exit 0]
/bin/zsh "$TMP/wide-pg-1.sh"  [exit 0]
/bin/zsh "$TMP/wide-pg-2.sh"  [exit 143]
/bin/zsh "$TMP/wide2-remainder.sh"  [exit 0]
/bin/zsh "$TMP/worker-fixture-events.sh"  [exit 0]
/bin/zsh "$TMP/worker-fixture-state.sh"  [exit 0]
```

</details>
