# W10 · D43 全站亮暗主题 × 多尺寸只读浏览器走查证据（2026-11-26）

- **被测环境**：本机个人预览 `http://127.0.0.1:3038`（后端 `s0_0952`，基于提交 `ded9c8ef` 构建的发布版 Web `BUILD_ID=Dn1HJjfrLP7nu-AatSzlP`，Worker 绑定 P1-4 分析沙箱镜像 `sha256:c1fb2645…`）
- **走查性质**：只读 UI / 导航 / 主题 / 响应式验收，**零真实模型调用、零破坏性写入**

## 一、亮暗主题 × 多尺寸走查矩阵

在 **Light / Dark** 双主题 × **Desktop (`1440×900`) / Mobile (`375×812`) / Narrow Mobile (`320×568`)** 全部 6 组组合下检验以下页面（统一核验 `document.documentElement.scrollWidth <= window.innerWidth`、零控制台错误、零 `>=400` HTTP 错误）：

| 页面 / 路由 | Desktop `1440×900` (亮/暗) | Mobile `375×812` (亮/暗) | Narrow `320×568` (亮/暗) | 重点功能与样式核验 |
|---|---|---|---|---|
| **我的工作** (`?area=work`) | PASS / PASS | PASS / PASS | PASS / PASS | Wave 1 三栏总览（要我拍板 / 要我干活 / 等别人）+ 折叠区“更多”正常渲染，零横向溢出（微项：长提案催办标题在卡片内缘右截断未带 `...`，不溢页） |
| **收件箱** (`?area=inbox`) | PASS / PASS | PASS / PASS | PASS / PASS | 通知分组、筛选菜单与右侧详情面板正常，零错误 |
| **项目** (`?area=projects`) | PASS / PASS | PASS / PASS | PASS / PASS | 列表 / 看板 / 时间轴 / 驾驶舱切换正常，零溢出 |
| **管理者驾驶舱** (`?area=projects` → 驾驶舱) | PASS / PASS | PASS / PASS | PASS / PASS | Wave 2 **`小Pai 例外 0`** 实时计数与筛选已接入（已消除“未接入”占位） |
| **项目集** (`?area=programs`) | PASS / PASS | PASS / PASS | PASS / PASS | 正常渲染，零溢出 |
| **知识** (`?area=knowledge`) | PASS / PASS | PASS / PASS | PASS / PASS | 正常渲染，零溢出（仍需用户目测确认视觉口径） |
| **产品** (`?area=category`) | PASS / PASS | PASS / PASS | PASS / PASS | 正常渲染，零溢出 |
| **小Pai** (`?area=pai`) | PASS / PASS | PASS / PASS | PASS / PASS | 会话列表与工作栏正常，零溢出 |
| **设置 → 技能与资格 / 偏好 / 模型 / 治理** (`?area=settings`) | PASS / PASS | PASS / PASS | PASS / PASS | Prompt 视图显示当前生效 **`2.0.1-p0-draft.md`**、19 个技能包、案例审阅与 **D725② 私有草稿免资格直写（提案条目修订）** 状态面板与价值指标表（320px 内部局部横滑、整页零溢出） |
| **项目概览（A2、A3）** (`?area=cockpit`) | **修后 PASS** | — | — | 见第二节实时抓出的 `overview.py` HTTP 500 修复与复验 |

## 二、走查发现并当场修复的真实线上缺陷

1. **项目概览 HTTP 500（`server/pdos_next/domain/projects/cockpit/overview.py:509`）**：
   - **现象**：打开存在首版自动计划失败历史的真实项目 **桌面空气净化器 A3（合成演练）** 概览页时，`GET .../projects/{id}/overview` 返回 **HTTP 500**（`TypeError: sequence item 0: expected str instance, dict found`）。
   - **根因**：`npi/continuation.py:96` 将 `value["error"]["detail"]`（字典对象）存入 `planning["failures"]`，而 `overview.py:509` 直接执行 `"；".join(planning.get("failures", ()))`。
   - **修复**：新增 `_failure_summary()` 安全提取结构化失败字典中的人类可读 `message`/`summary`/`detail`（过滤纯内部错误码并平滑回退默认提示），新增回归单测 `server/tests/projects/test_overview_failure_summary.py`（Ruff + pytest 通过）。
   - **实时复验**：热重载 `8901` 预览 API（`pid=70415`）后在浏览器重开 A3 概览页，`GET .../overview` 恢复 **HTTP 200**，正常展示 **`首版项目计划待办理`** 与侧栏实时 **`小Pai 例外: 没有按规则触发的例外`**，零控制台错误与零横向溢出。

## 三、D43 余项边界（诚实标注）
- 本轮为只读全站亮暗 × 三尺寸（1440 / 375 / 320px）走查；交互写入类走查（新上传文件进 Run、品类候选保存、会话改名/置顶/归档、手机确认、新保存提案续接及 D394 串内确认卡真实模型端到端）与知识页用户目测确认待单独安排。
