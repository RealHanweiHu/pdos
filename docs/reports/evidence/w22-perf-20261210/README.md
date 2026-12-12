# W22 · D932 看板并发与读取规模

**完成 D906 的两档计数和一处修复。** 40 个项目时，经理驾驶舱由 606 条 SQL 降至 298 条，完整列表由 426 条降至 272 条。两档各六种响应逐字节一致，144 项相关测试通过。**D902 保留现有两个整板线程，性能决策待静默复测。** 本次没有满足 W21 条件的延迟样本。

## 环境与取样

A 为 `a55e450c`，B 为 `2a490462`，共用带 P273 六个索引的 `s0_0990`。macOS 26.5.1 arm64，主机 10 核 / 32 GiB，Docker 虚拟机 5 核 / 7.67 GiB。PostgreSQL 16.14、Python 3.12.10、SQLAlchemy 2.1.2、psycopg 3.3.6。所有读写均在本工作树新建的 `pdos_test` 上进行。每个脚本都核验 Docker 容器 ID、标记和回环端口，显式设置 `TEST_DATABASE_URL`，下游服务按实际应用及认证角色访问。S 与 2S 复用同一租户、登录人及主品类。进程检查导入路径，旧版本从各自的 `git archive` 副本运行。[S 清点](fixture-S.json) · [2S 清点](fixture-2S.json)

| 租户内实际行数 | S | 2S |
|---|---:|---:|
| 项目 / 当前任务 | 20 / 200 | 40 / 400 |
| 跟踪风险 / 跟踪问题 | 40 / 20 | 80 / 40 |
| 采用标准阶段模板的项目 | 10 | 20 |
| 已发布规则 / 对应候选 | 100 / 100 | 200 / 200 |
| 具名项目状态更新 | 40 | 80 |
| 待输入小Pai运行 | 8 | 16 |

普通成员凭品类 Grant 访问，担任这些项目的负责人，另一人完成 G0 评审。每个 G0 项目衍生一个型号，正式采用十项计划。规则集中在一个型号及配置，经合成专业凭据与具名确认发布。待输入运行分布在个人和三个品类，用既有 kernel 测试帮助函数创建及写入提问事件，实现中未调用模型。2S 追加过程中，首次规则发布因 S 的合成签发方未配置而被业务校验拒绝。复测重新注册两阶段的同范围测试签发方，复用已建项目、待输入运行及候选，通过正常发布命令补齐规则。[可复用夹具](../../../../server/tests/perf_scale_fixture.py)

HTTP 使用实际 TestClient 路由及 Server-Timing 的 SQL 计数。治理摘要和各项目最新更新使用应用角色的只读请求快照；快照包含读取可见项目所需的语句。工具通过已获内部数据范围的合成运行进入 `workspace.inspect(kind=my_work)` 的真实绑定，记录请求上下文计数。原始 JSON 同时保留 SQL 形状、响应状态、字节数、哈希与集合长度。独立字节比对固定两版调用的观察时刻，包括项目排期引擎的当前时间及 PostgreSQL 的事务时钟；对完整 HTTP 响应体或工具完整 JSON 编码比较原始字节，保留字段及数组顺序。[读取脚本](scale-reads.py.txt) · [比对脚本](equivalence.py.txt)

## Part A · D902

**P273 是否达到或接近 W21 门槛仍待测。当前沿用代码中的 `BOARD_WORKERS=2`。** 五轮对照覆盖整板、侧栏提醒与待决运行在 1 / 4 / 8 并发下的读取，并扫过 B 版的 1、2、3、5 线程。共 135 个组合样本，轮首 1 分钟负载在 25.08 至 212.40 之间，全部超过协调者给出的上限 12。默认池与中间试验的所有样本也超过上限。有效的延迟、吞吐、连接峰值以及探针 p50/p95 样本数均为零。S 上 A/B 的成功请求 SQL 计数相同，整板 112、提醒 95、待决运行 85。线程数会影响并发执行的时机，SQL 条数本身不能判定 2 秒 / 300 毫秒门槛。[入场负载审计](high-load-invalid/admission-audit.json) · [每个请求、探针、时间与连接采样](high-load-invalid/board-rounds.jsonl)

默认应用池第一次试验期间，本独立库有一个后端遭 SIGKILL，cgroup 记录了 OOM，3 个提醒请求返回 500。重启后已重新核对数据和迁移。后续单进程试验增加可用内存守卫，最终五轮共用应用池 2+8、认证池 2+4。原始结果全部保留在 `high-load-invalid/`，其中 `http-*.json` 也属于作废汇总。没有用这些读数判断 P273 或修改线程数。[事故记录](high-load-invalid/stock-incident.json) · [默认池原始记录](high-load-invalid/board-initial-dual-process.jsonl) · [最终统计及负载条件](boards-concurrency.py.txt)

收尾时最近三次独立采样为 29.96, 30.01, 30.54，未出现五分钟静默窗口。达到条件后可直接运行文末脚本。[Part B 期间的持续负载记录](part-b-load.jsonl)

## Part B · D906

S 为基线同一入口三次测量的中位数，补充的三个入口见独立文件。2S 使用未优化 B 版和一次请求计数。最后一列给出原始观察墙钟以便核对，两档均未通过静默入场，这些时间不能用于速度对比。项目索引取 navigation 视图，完整项目页每页最多 100 个。该表的 SQL 均来自成功响应。[S 样本](reads-S.json) · [S 补充样本](reads-S-extra.json) · [2S 样本](reads-2S.json)

| 读取 | S SQL | 2S SQL | 新增 SQL | S / 2S 墙钟 ms（作废） |
|---|---:|---:|---:|---:|
| 我的工作整板 | 112 | 166 | +54 | 1,981 / 2,437 |
| 侧栏提醒 | 95 | 149 | +54 | 1,114 / 2,001 |
| 待我决定的运行 | 85 | 139 | +54 | 930 / 1,797 |
| 单项目概览 | 93 | 93 | +0 | 1,121 / 1,816 |
| 经理驾驶舱 | 326 | 606 | +280 | 10,552 / 25,536 |
| 个人项目导航 | 12 | 12 | +0 | 158 / 192 |
| 个人项目全视图 | 226 | 426 | +200 | 6,114 / 13,151 |
| 型号内项目列表 | 22 | 22 | +0 | 415 / 644 |
| 单项目治理 | 27 | 27 | +0 | 412 / 586 |
| 可见项目治理摘要（原生） | 128 | 248 | +120 | 1,934 / 1,626 |
| 型号经验与知识规则 | 835 | 836 | +1 | 6,892 / 5,475 |
| 各项目最新状态更新（原生） | 4 | 4 | +0 | 172 / 98 |
| 经理周报页面 | 330 | 610 | +280 | 9,440 / 25,905 |
| 我的工作导出 | 104 | 158 | +54 | 2,429 / 2,778 |
| workspace.inspect 项目队列 | 240 | 440 | +200 | 6,157 / 13,389 |
| workspace.inspect 全看板含项目 | 375 | 629 | +254 | 8,479 / 15,648 |

### 访问频率与优先级

没有使用生产访问日志。以下权重代表一次可复现的业务浏览流程，即打开完整项目列表、驾驶舱、周报和知识页各一次，每次冷开都取一次侧栏提醒。估算的单位是在此流程中把 S 扩到 2S 后多执行的 SQL。前三项由实际 SQL 形状和同一归属路径计算，避免把一个页面的总增量与其中的子查询重复相加。[W21 冷开与侧栏访问记录](../../2026-12-08-phase2-performance-review.md)

1. **排期输入逐项目读取。** 对照修复前后的 S → 2S 增量，完整项目列表少增长 77 条，驾驶舱和周报各少增长 154 条。每新增项目，这三次读取分别少增长 3.85、7.70、7.70 条，合计可消除 385 条。驾驶舱除了计算项目完成时间，还在角色产能投影中再次读取输入。选中此项修复。
2. **有阶段记录的项目逐个计算治理摘要。** 原生摘要 128 → 248，新增的十个已采用阶段模板项目各加 12 条。完整列表、驾驶舱和周报都消费治理摘要，本流程约增加 360 条。相同单项目概览与治理详情保持 93 和 27 条；这些单项目结果不代表组合读取成本。
3. **待输入运行逐个读问题及来源。** 每新增八个待输入运行增加 54 条。提问事件、运行版本、会话品类、工具调用、待处理输入、人员名称各加 8 条，品类键另加 6 条。四次冷开共增加 216 条。每八次冷开就会超过上述四页面流程的 385 条排期增量。整板和导出均复用该路径。此夹具的运行均可在一页取得，导出的循环这次只读一页。
4. **知识列表在页内逐项验证。** S 和 2S 都返回 100 个候选和 100 条规则。2S 多 1 次原件版本读取。另在完全相同的 S 租户和型号上，持有生成到 62 条规则时的已提交事务快照，实际返回 62 对，查询 531 条。62 → 100 对增加 304 条，即每新增一对 8 条。分页上限遮住了增长，不能仅凭 835 → 836 判为常数成本。排序时按本流程中已经占满的页面计算，未满页且频繁打开知识页的租户可重新加权。[62 对快照](knowledge-window.json) · [对应请求与 SQL 形状](reads-K.json)

`workspace.inspect` 两条入口复用项目或整板读取。各项目最新状态的批量读取恒为 4 条；这项计数无法测出扫描历史记录和排序的单条查询成本。型号项目列表在同一型号内始终只含一个 G0 项目。测试未覆盖多项目共用一个型号、大量历史周报、NPI 试模轮次或待确认候选包。

### D873 后续

先为当前事件投影建立对照样本，加入真正待确认的候选包、过期 / 撤回 / 已决定候选、已答问题和跨品类权限撤销。按租户、请求人、品类和运行保存候选事件序号、取消轮次、冻结幂等键及最新待答问题序号，随提交、回答、撤回和幂等凭据消费更新，在同一事务内或由有可重放位点的投影维护。请求按可见范围批量读候选行，再用当前授权、受众、来源、候选版本和既有领域状态复核。三个品类快照各自取全部本人 request keys；先用执行计划确认按候选键集合读取的效果。对新旧投影逐字段比对可见性、计数、分页及折叠状态，再用上述 S/2S SQL 和静默主机的整板 / 会话门槛复核。

## 已实施的修复与验证

对已经过访问控制、需要排期的项目按每批 32 个加载当前任务版本及其计划输入。当前指针和任务版本继续经过原有 RLS 条件；旧任务仍能解析其此前计划的事项。单项目入口、排期计算及 NPI 工作日历沿用原逻辑。项目完成日期和经理驾驶舱的角色产能共用这一批量路径。S 的 20 个项目需一批，2S 的 40 个需两批。[项目读取](../../../../server/pdos_next/domain/my_work/views.py) · [当前任务查询](../../../../server/pdos_next/domain/projects/work/owner.py) · [排期输入批量读取](../../../../server/pdos_next/domain/projects/work/forecast.py) · [角色产能](../../../../server/pdos_next/domain/projects/team/capacity.py)

| 读取 | S 修前 → 修后 SQL | 2S 修前 → 修后 SQL |
|---|---:|---:|
| 个人项目全视图 | 226 → 149 | 426 → 272 |
| 经理驾驶舱 | 326 → 172 | 606 → 298 |
| 经理周报页面 | 330 → 176 | 610 → 302 |
| workspace.inspect 项目队列 | 240 → 163 | 440 → 286 |
| workspace.inspect 全看板含项目 | 375 → 298 | 629 → 475 |
| 单项目概览 | 93 → 93 | 93 → 93 |

两档对六种响应共完成十二个逐字节比较。单项目概览用作对照。对仓库 `tools/perf_baseline.py compare` 只提供语句数据，墙钟分位留空。看板并发负对照与修前修后墙钟仍需静默窗口。[S 响应哈希](equivalence-S.json) · [2S 响应哈希](equivalence-2S.json) · [S 比较输出](compare-statements-S.txt) · [2S 比较输出](compare-statements-2S.txt)

回归测试 `test_portfolio_and_cockpit_batch_current_forecast_inputs` 经领域命令建立两个可见的带计划项目，统计当前任务版本查询。原版完整列表执行两次并令断言失败，候选完整列表一次、驾驶舱两次，后者另需计算角色产能。144 项验证覆盖个人跨品类与权限撤销、驾驶舱、周报、排期、NPI 角色产能、运行上下文及基于排期日期的自动化。均在本任务标记库单进程运行。[回归测试](../../../../server/tests/my_work/test_forecast_reads.py) · [先红后绿及受影响测试记录](test-results.txt)

## 空闲主机上复现 Part A

在本工作树根目录执行下列 POSIX sh 命令，选用新的私有目录及独立数据库，保留本次 2S 环境。共用环境只需链接 `server/.venv`。建库及制备 S 完成后，脚本每 10 秒采样负载，累计连续 300 秒低于 12 才进入各轮 / 各档；跨休眠采样缺口清空窗口。入场样本、每轮 `uptime` 及请求期间负载峰值都会落盘。执行中越界的样本保留并标记无效，再等待下一段连续静默。认证材料保存在该私有目录，链接凭据有效期按既有四小时测试方案处理。

```sh
set -eu
ev=docs/reports/evidence/w22-perf-20261210
py="$PWD/server/.venv/bin/python"
export W22_SCRATCH="$PWD/.local/w22-quiet-$(date +%Y%m%d-%H%M%S)"
export TMPDIR="$W22_SCRATCH/tmp" PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD/server:$PWD/packages/pdos-agent-runtime/src"
mkdir -p "$TMPDIR" "$W22_SCRATCH/reference"
git archive a55e450c server packages contracts config assets | tar -x -C "$W22_SCRATCH"
git archive 2a490462 server packages contracts config assets | tar -x -C "$W22_SCRATCH/reference"
"$py" "$ev/fixture-run.py.txt" create
"$py" "$ev/fixture-run.py.txt" S
"$py" "$ev/boards-concurrency.py.txt" --rounds 5 --waves 1
"$py" "$ev/summarize.py.txt"
for other in A5,B2 B2,B1 B2,B3 B2,B5; do
    a=${other%,*}
    b=${other#*,}
    "$py" tools/perf_baseline.py compare "$ev/http-$a.json" "$ev/http-$b.json" > "$ev/compare-quiet-$a-$b.txt" || test "$?" -eq 1
done
```

每轮轮换 A5、B2 的先后及 B1、B3、B5 的顺序。每档在单个回环服务进程上清理连接池、预热、发出 1 / 4 / 8 个业务请求。前后版本使用发布时默认连接池，内存守卫会在虚拟机可用内存低于 768 MiB 时停止默认池试验。原始输出 `board-quiet-rounds.jsonl` 独占创建，防止覆盖样本。统计脚本跳过负载无效样本；p50/p95 为成功请求分位数，同时输出失败数、总尝试分布、成功吞吐、SQL 数、探针延迟及数据库非空闲 / 总连接的 50 ms 采样峰值。8 并发档先放行八个业务请求，探针在首个名额释放后启动。探针同时记录 HTTP 往返与包含排队的用户侧时间，全程最多八个在途请求。基线版本及 B2 测三个路由，其余线程档只影响整板，独立读取和侧栏提醒不受这个常量控制。

要复现 Part B，可在上述 S 租户上按以下命令执行。输出会写入脚本所在证据目录，复现实验应使用该目录的副本。

```sh
for size in S 2S; do
    if test "$size" = 2S; then "$py" "$ev/fixture-run.py.txt" 2S; fi
    "$py" "$ev/fixture-inventory.py.txt"
    W22_BENCH_CODE="$W22_SCRATCH/reference" "$py" "$ev/scale-reads.py.txt" --label "$size" --no-warmup --repeat 1
    "$py" "$ev/equivalence.py.txt" "$size" project_full cockpit weekly_brief workspace_inspect workspace_all overview
    "$py" "$ev/count-compare.py.txt" "$size"
done
"$py" "$ev/fixture-run.py.txt" pytest -q tests/my_work/test_forecast_reads.py
```

在同一静默窗口内，另可分别于 S 和 2S 执行 `paired-reads.py.txt S project_full cockpit` 和对应的 `2S` 命令，取得五轮交替的读取墙钟；在 2S 执行 `boards-concurrency.py.txt --fix` 可取得排期修复前后整板的负对照。只有符合静默条件的样本才能用于比较延迟。

## D940 · 批量读取可见项目的治理摘要

**采用阶段模板的项目从 10 个增至 20 个时，原生治理摘要均执行 18 条 SQL。** 修前从 128 条增至 248 条。五种读取在 S、2S 共十个完整响应逐字节一致。本轮只比较语句数。参考版与候选版均已包含 D932 的排期优化。[S 响应校验](equivalence-d940-S.json) · [2S 响应校验](equivalence-d940-2S.json)

| 读取 | S 修前 → 修后 SQL | 2S 修前 → 修后 SQL | 修后 S → 2S 增量 |
|---|---:|---:|---:|
| 个人项目全视图 | 149 → 39 | 272 → 42 | +3 |
| 经理驾驶舱 | 172 → 62 | 298 → 68 | +6 |
| 经理周报 | 176 → 66 | 302 → 72 | +6 |
| workspace.inspect 项目队列 | 163 → 53 | 286 → 56 | +3 |
| 可见项目原生治理摘要 | 128 → 18 | 248 → 18 | +0 |

继续使用 D932 的标记数据库，在其中新建合成租户，由同一普通成员先读取 20 个项目的 S 夹具，再将其扩为 40 个项目的 2S。每档均有一半项目采用标准阶段模板，五个入口各读取一次。S 参考版的阶段事件、撤回记录和逾期任务等查询各执行 10 次，2S 各执行 20 次；两档候选版各执行一次。计数包含请求身份和事务设置。修后完整列表仍增加 3 条 SQL、驾驶舱增加 6 条，反映 D932 排期批次从一批增为两批。[夹具 S](fixture-d940-S.json) · [夹具 2S](fixture-d940-2S.json) · [S 原始语句形状](reads-bytes-d940-S-candidate.json) · [2S 原始语句形状](reads-bytes-d940-2S-candidate.json) · [S 比较输出](compare-statements-d940-S.txt) · [2S 比较输出](compare-statements-d940-2S.txt)

按品类进入只读快照，再以最多 32 个有治理事件的项目为一批，重读当前 RLS 范围中的项目与型号关联、固定定义的来源与当前规格、计划、治理事件、撤回记录和逾期任务。每个项目仍执行固定定义与版本核对、来源检查、门禁、健康度及时间线计算。缺失或多重项目关联沿用原读取规则。单项目及非快照路径保留单项目读取。带发布包、NPI 指标、后续条件或绑定里程碑的项目仍会按其业务事实读取附加证据；本表覆盖标准阶段模板场景。[批量投影](../../../../server/pdos_next/domain/projects/governance/projection.py) · [治理计算](../../../../server/pdos_next/domain/projects/governance/service.py) · [定义读取](../../../../server/pdos_next/domain/categories/products/definitions.py) · [固定项目定义](../../../../server/pdos_next/domain/projects/service.py) · [阶段撤回映射](../../../../server/pdos_next/domain/projects/npi/withdrawal.py)

回归测试 `test_directory_batches_adopted_project_governance` 为两个可见项目分别采用阶段模板，将目录中的阶段 ID 与各项目详情逐项核对，并计数阶段事件查询。D932 参考版查询两次触发断言，D940 查询一次通过。共 360 项相关测试通过，覆盖定义与来源、品类授权、阶段评审与撤回、项目列表、驾驶舱、周报及工具读取。[回归测试](../../../../server/tests/projects/test_governance_batch.py) · [测试路径、结果及基线指纹](d940-test-results.txt)

复现时在本工作树为 D940 选用新的私有目录，令其中 `runtime.json` 指向 D932 已核验的本地状态文件。`reference` 使用 `2a490462` 的 `server packages contracts config assets` 快照，并复制上述指纹文件列出的四个 D932 源文件到快照的对应位置。以下 POSIX sh 命令在仓库根目录执行，新目录不能含已有夹具账号。

```sh
set -eu
ev=docs/reports/evidence/w22-perf-20261210
py="$PWD/server/.venv/bin/python"
export W22_SCRATCH="$PWD/.local/w22-d940-$(date +%Y%m%d-%H%M%S)"
export PYTHONPATH="$PWD/server:$PWD/packages/pdos-agent-runtime/src" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$W22_SCRATCH/reference" "$W22_SCRATCH/tmp"
export TMPDIR="$W22_SCRATCH/tmp"
ln -s "$PWD/.local/w22-perf/runtime.json" "$W22_SCRATCH/runtime.json"
git archive 2a490462 server packages contracts config assets | tar -x -C "$W22_SCRATCH/reference"
for f in my_work/views.py projects/work/forecast.py projects/work/owner.py projects/team/capacity.py; do
    cp "server/pdos_next/domain/$f" "$W22_SCRATCH/reference/server/pdos_next/domain/$f"
done
for size in S 2S; do
    "$py" "$ev/fixture-run.py.txt" "$size"
    "$py" "$ev/fixture-inventory.py.txt" --series d940
    "$py" "$ev/equivalence.py.txt" --series d940 "$size" project_full cockpit weekly_brief workspace_inspect governance_summary
    "$py" "$ev/count-compare.py.txt" "d940-$size"
done
```

## D941 · 在各自快照中批量读取小Pai待答运行

**同一成员有 8 个或 16 个待答运行时，完整看板都执行 78 条 SQL，侧栏都执行 61 条，待决定列表都执行 51 条。** 两档均分布在个人范围和三个品类，每个范围由 2 个待答运行扩为 4 个。两个版本均包含 D932 和 D940，使用同一标记数据库、同一合成租户和普通成员。以下为每次读取的语句数。[S 夹具](fixture-d941-S.json) · [2S 夹具](fixture-d941-2S.json)

| 读取 | S 修前 → 修后 | 2S 修前 → 修后 | 修后从 S 到 2S 增量 |
|---|---:|---:|---:|
| 个人完整看板 | 112 → 78 | 166 → 78 | +0 |
| 侧栏提醒 | 95 → 61 | 149 → 61 | +0 |
| 小Pai 待决定列表 | 85 → 51 | 139 → 51 | +0 |
| 个人工作 XLSX 导出 | 104 → 70 | 158 → 70 | +0 |
| workspace.inspect 完整看板 | 188 → 154 | 245 → 157 | +3 |

完整工具看板在 2S 多出 3 条 SQL，分别属于项目排期的计划版本、任务和任务当前版本批次。2S 的五个入口各节省 88 条 SQL。[S 语句形状](reads-bytes-d941-S-candidate.json) · [2S 语句形状](reads-bytes-d941-2S-candidate.json)

原生待决定列表每个范围最多取 30 个运行。在该范围现有的只读、可重复读快照内，一次载入待答运行的来源证明版本，交由原有的批量权限与来源核对逻辑，随后按当前等待轮次合并读取问题事件与已提交答复。运行列表、候选投影及归档保留原有作用域。若批量来源核对抛出领域异常，该页逐运行复核，单个异常不会遮掉其他可见项。2S 下，问题轮次、版本、工具调用和会话各读取 4 批。数据库仍按运行计算有效等待轮次，各品类各自读取该用户的请求幂等键。[待决定投影](../../../../server/pdos_next/domain/my_work/run_decisions.py) · [等待轮次读取](../../../../server/pdos_next/agent/session/run_store.py) · [S 比较](compare-statements-d941-S.txt) · [2S 比较](compare-statements-d941-2S.txt)

修复时还复现了一个状态窗口。答复已提交、工作流尚未恢复时，旧列表会把运行显示为“需核对”，看板的“等我回复”列表也会补回该运行。现在等待列表依照数据库判定的**当前轮次**检查已提交的答复，并在分页前排除已答、已取消及已整次撤回的等待项。若同一运行还有其他待确认候选，卡片仍保留该候选。后续新问题照常出现。[等待列表](../../../../server/pdos_next/domain/my_work/views.py) · [状态与可见性测试](../../../../server/tests/my_work/test_pending_run_reads.py)

S 和 2S 各比较五种完整响应，十对均逐字节一致。HTTP 直接比较响应体，工具比较完整序列化结果。为使两次 XLSX 生成接收相同输入，比较脚本固定了导出编号、观察时间、工作簿修改时间和 ZIP 成员的时间戳。审计记录在真实 RLS 会话中写入、刷新，再回滚比较专用的外层事务，以便另一版使用同一导出编号。另行从两个版本的真实 HTTP 路由各下载 S、2S 工作簿，每次正常提交审计，用完整下载文件的 SHA-256、大小及导出人核对审计记录。这四次的 SQL 数与上表一致。[S 完整响应指纹](equivalence-d941-S.json) · [2S 完整响应指纹](equivalence-d941-2S.json) · [已提交导出的核对](d941-export-audits.json)

语句数回归测试 `test_run_decisions_statement_count_is_flat_with_more_waits_in_the_same_scopes` 从 2 个待答运行扩到 6 个，参考版由 29 条升至 55 条，触发断言。修后两次均为 26 条。其他回归验证本人范围和品类分别使用只读可重复读事务、失去品类授权及他人私有会话的可见性、取消与整次撤回、已答轮次与新问题及独立候选。相关测试共 97 项通过，1 项需真实付费模型的显式启用，依任务约束跳过。[四项新回归](../../../../server/tests/my_work/test_pending_run_reads.py) · [测试范围及结果](d941-test-results.txt)

本轮没有进行并发或延迟测量。D873 可先给待决定列表增加候选较多、历史幂等键较多的夹具，区分按运行数、候选数和已消费幂等键数增长的成本，再决定读模型需要保存哪些事实。跨品类可见性、等待轮次与候选仍可用本轮的旧新投影对照复核。

以下命令在仓库根目录执行。参考版以 2a490462 为起点，叠加九个已验收的 D932/D940 源文件。补丁只在私有参考目录内重建 D932 版的个人视图。[基线指纹](d941-reference.sha256) · [基线个人视图补丁](d941-reference-views.patch)

```sh
set -eu
ev="$PWD/docs/reports/evidence/w22-perf-20261210"
py="$PWD/server/.venv/bin/python"
export W22_SCRATCH="$PWD/.local/w22-d941-$(date +%Y%m%d-%H%M%S)"
export PYTHONPATH="$PWD/server:$PWD/packages/pdos-agent-runtime/src" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$W22_SCRATCH/reference" "$W22_SCRATCH/tmp"
export TMPDIR="$W22_SCRATCH/tmp"
ln -s "$PWD/.local/w22-perf/runtime.json" "$W22_SCRATCH/runtime.json"
git archive 2a490462 server packages contracts config assets | tar -x -C "$W22_SCRATCH/reference"
while read -r digest f; do
    if [ "$f" != server/pdos_next/domain/my_work/views.py ]; then
        cp "$f" "$W22_SCRATCH/reference/$f"
    fi
done < "$ev/d941-reference.sha256"
patch -s -d "$W22_SCRATCH/reference" -p1 < "$ev/d941-reference-views.patch"
(cd "$W22_SCRATCH/reference" && shasum -a 256 -c "$ev/d941-reference.sha256")
for size in S 2S; do
    "$py" "$ev/fixture-run.py.txt" "$size"
    "$py" "$ev/fixture-inventory.py.txt" --series d941
    "$py" "$ev/equivalence.py.txt" --series d941 "$size" boards reminder decisions export workspace_all
    "$py" "$ev/count-compare.py.txt" "d941-$size"
    for arm in reference candidate; do
        code="$PWD"
        if [ "$arm" = reference ]; then code="$W22_SCRATCH/reference"; fi
        W22_BENCH_CODE="$code" "$py" "$ev/scale-reads.py.txt" --only export --no-warmup --repeat 1 \
            --label "d941-live-export-$size-$arm"
    done
done
"$py" "$ev/d941-export-audits.py.txt"
"$py" "$ev/fixture-run.py.txt" pytest -q tests/my_work/test_pending_run_reads.py
```

## D945 · 批量核对型号经验与知识规则

**型号知识列表在三档夹具上均执行 40 条 SQL。** 满页的 100 对候选和规则原需 835 条，减少 795 条。三个完整 HTTP 响应均与包含 D941 评审修订的参考版逐字节相同。共用带标记的独立数据库、同一租户和普通成员登录，按顺序从 62 对扩至 100 对，再扩至 200 对。候选和规则分别取最近 100 条。[62 对原始比对](equivalence-d945-K62.json) · [S 原始比对](equivalence-d945-S.json) · [2S 原始比对](equivalence-d945-2S.json)

| 夹具 | 库中候选 / 规则对数 | 返回对数 | 修前 SQL | 修后 SQL | 减少 SQL | 完整响应字节 |
|---|---:|---:|---:|---:|---:|---:|
| 62 对检查点 | 62 | 62 | 531 | 40 | 491 | 185,996 |
| S | 100 | 100 | 835 | 40 | 795 | 299,654 |
| 2S | 200 | 100 | 835 | 40 | 795 | 299,874 |

62 对增到 100 对时，旧版增加了 304 条语句。每对多读两次回执、两次品类、两次原件版本头、一次项目和一次项目与固定定义的关联。S 修前这五类查询分别执行 201、200、200、102、100 次。修后分别为 3、1、1、2、1 次。规模夹具共享一个发布项目、一个目标配置和两份不同的来源，版本头与已上传原件的可见性合在同一条查询中。计数包含请求认证和事务设置。D932 的 2S 基线为 836 条，与本轮参考值的差异可定位到多一次原件版本行读取。[62 对比较](compare-statements-d945-K62.txt) · [S 比较](compare-statements-d945-S.txt) · [2S 比较](compare-statements-d945-2S.txt) · [修前语句形状](reads-bytes-d945-S-reference.json) · [修后语句形状](reads-bytes-d945-S-candidate.json)

在现有只读、可重复读事务内，按候选页和规则页预取原始回执和品类，再按规则页读取项目及其固定定义关联。每批至多 100 个来源 ID，按实际来源型号调用原有的来源读取与登记核对。每条版本仍独立核对回执绑定、正文摘要、原件版本和可见性、目标配置、专业职责与有效期。一个来源失效时，其他规则仍分别核对。候选撤回标记仍按原来的租户、操作和原回执 ID 过滤。带原生业务结果回执的规则仍按其具体结果复核。以上数字覆盖本夹具上的读取，未测并发延迟。[知识列表](../../../../server/pdos_next/domain/knowledge/views.py) · [来源核对](../../../../server/pdos_next/domain/knowledge/provenance.py) · [配置关联](../../../../server/pdos_next/domain/knowledge/owner.py) · [项目读取](../../../../server/pdos_next/domain/projects/work/owner.py)

测试 `test_model_knowledge_checks_distinct_receipts_and_sources_in_one_page_batch` 先读 1 对，再读 3 对，每对使用不同原件。参考版从 42 条增至 62 条，触发断言。相同用例修后为 39 和 39 条。该测试启用合成签发方，验证可用规则，再撤回其中一份测试来源，只有对应规则需要复核。三档规模比较沿用 D932 的独立读取进程，合成签发方没有在该进程启用，两版都返回需要复核的历史资格。测试 `test_knowledge_workspace_hides_only_the_receipt_with_a_retained_p271_tombstone` 在隔离库中植入一条历史撤回登记，核对被标记候选隐藏、另一候选保留。独立的公共命令测试覆盖实际生成撤回登记。238 项相关测试通过，亦验证了 D941 评审修订中需要复核的运行不会显示问题。[回归测试](../../../../server/tests/knowledge/pg/test_workspace_batch.py) · [测试范围与结果](d945-test-results.txt)

以下命令在本工作树根目录执行。参考版为 2a490462 叠加已验收的 D932、D940、D941 和 D941 的评审修订。项目读取文件同时涉及多个任务，用基线补丁在私有目录还原。每一步先核对隔离库标记。[基线源文件指纹](d945-reference.sha256) · [基线项目读取补丁](d945-reference-project-owner.patch)

```sh
set -eu
ev="$PWD/docs/reports/evidence/w22-perf-20261210"
py="$PWD/server/.venv/bin/python"
export W22_SCRATCH="$PWD/.local/w22-d945-$(date +%Y%m%d-%H%M%S)"
export PYTHONPATH="$PWD/server:$PWD/packages/pdos-agent-runtime/src" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$W22_SCRATCH/reference" "$W22_SCRATCH/tmp"
export TMPDIR="$W22_SCRATCH/tmp"
ln -s "$PWD/.local/w22-perf/runtime.json" "$W22_SCRATCH/runtime.json"
git archive 2a490462 server packages contracts config assets | tar -x -C "$W22_SCRATCH/reference"
while read -r digest f; do
    if [ "$f" != server/pdos_next/domain/projects/work/owner.py ]; then
        cp "$f" "$W22_SCRATCH/reference/$f"
    fi
done < "$ev/d945-reference.sha256"
patch -s -d "$W22_SCRATCH/reference" -p1 < "$ev/d945-reference-project-owner.patch"
(cd "$W22_SCRATCH/reference" && shasum -a 256 -c "$ev/d945-reference.sha256")
for stage in K62 complete-S 2S; do
    "$py" "$ev/fixture-run.py.txt" "$stage"
    size=$stage
    if [ "$stage" = complete-S ]; then size=S; fi
    "$py" "$ev/fixture-inventory.py.txt" --series d945
    "$py" "$ev/equivalence.py.txt" --series d945 "$size" knowledge
    "$py" "$ev/count-compare.py.txt" "d945-$size"
done
"$py" "$ev/fixture-run.py.txt" pytest -q tests/knowledge/pg/test_workspace_batch.py
```
