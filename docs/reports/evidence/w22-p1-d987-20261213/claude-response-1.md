# D987 / P280 对 agy 第一轮复核的处理（Claude）

agy 结论：block。逐条核实，全部成立，处理如下（仍未提交）。

1. **[blocker] 判断函数缺调用者范围核对**：照建议改为失闭：当前会话租户不符、或对该型号无品类授权或受众权限时返回 true（需要变更控制），不泄漏也不放宽；REVOKE 补上 `pdos_agent, pdos_next_auth, pdos_next_dispatch`。新用例 `test_change_control_check_fails_closed_outside_the_caller_scope`（外租户、无关型号都返回 true，本型号无配置返回 false）。
2. **[should-fix] 起草触发器并发窗口**：成立。在判断前锁型号行，但用 `FOR UPDATE` 而不是建议的 `FOR SHARE`：两个并发草稿都先拿共享锁、再在 `lifecycle_reference` 升级为排他锁会互相死锁；直接取与后面同一把排他锁则只是排队。
3. **[should-fix] 残留边界**：写进 P280“残留边界”一项（已建配置未开工的窗口、私有配置的不可见影响、失闭对小Pai 的影响），错误提示补“含尚未共享的私有配置”。
4. **[should-fix] 测试缺口**：补了 4.1 起草后才出现配置（冻结被拒、草稿保持未冻结、再续版须挂变更请求，`test_configuration_after_drafting_still_requires_change`）、4.5 再次冻结后项目关联前移到新版、以及 blocker 的失闭用例。未补：4.2 无配置时主动挂了变更请求的草稿仍须变更单（条件 `d.change_request_id IS NOT NULL OR …` 直接覆盖，且你已核对无绕过）、4.3 变体隔离、4.4 他人私有配置（判断函数以属主身份计数，失闭用例覆盖了权限一侧）。
5. **[nit] 文案**：草稿态空选项改为“沿用草稿关联的变更请求（草稿没挂时就不挂）”；`definition_update.py` 提示改为“请先续版出新草稿再修改；已有工程配置用过时，续版须挂变更请求”。

验证：D957/P280 相关 6 项实库用例通过；隔离库重装 `s0_1023` 并升→降→升通过；规格续版、冻结与变更相关 46 个文件回归与完整检查门见清单 D987。
