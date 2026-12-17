# 交接问题复现记录

仅用于 `5549070b` 的隔离合成检查。下面的三个临时测试文件在候选副本中运行，不改变应用代码。测试观察已接收样件、已完成整改和已结项的三种状态。断言记录当前行为，后续修复应把成功接续写入正式验收用例。

在隔离副本按下列路径放置文件。使用仓内工具核对专用 `pdos_test` 的容器标识、端口、数据库标记和迁移版本，显式提供应用、认证、派发和测试库连接。在 `server/` 运行指定文件，开启 `PDOS_TEST_LLM_TRIPWIRE=1`。不要使用业务环境或真实资料。

| 检查 | 观察结果 |
|---|---|
| 确认排测资源 | 同一请求接收范围保持 1 组，确认前后可选资源从 0 变为 1，开测后为 running |
| 确认整改规则 | 两项措施完成、根因已签，规则 0，观察与复核均有授权且不可办理 |
| 转持续工程、具名跟进 | 两种方式均进入售后清单，原提出人预览撤回从 200 变为 409，办理上下文只读 |

运行输出见 [checks.txt](checks.txt)。页面入口核对按 `web/src` 业务调用点和 `app/api` 的代理注册分开查找。两版代码的业务页面均没有调用 `verification-launch/confirm-resources` 和 `capa-facts/confirm-rule`，也没有发送对应的 `test.resources.confirm` 和 `quality.capa.rule.confirm` 命令。排测表单只列出可选资源，整改事实表单只列出现有规则。这里没有执行浏览器点击。

## server/tests/projects/test_flow_review_probe.py

```python
"""Read and preview the same ECN before and after an ordinary named project closure."""
import pytest
from projects import test_sustaining_quality_d962_pg as flow
from projects.test_sustaining_quality_d962_pg import knowledge_work, configuration
from projects.test_lifecycle_d962_pg import path

@pytest.mark.parametrize("handoff", ["sustaining", "follow_up"])
def test_close_and_continue_ecn(knowledge_work, monkeypatch, handoff):
    work = knowledge_work
    actor = work.setup
    original = flow.accepted
    facts = {}
    def read(endpoint, change_id):
        response = actor.client.get(path(actor) + "/change-execution/" + endpoint,
                                    headers=actor.headers, params={"change_id": change_id})
        assert response.status_code == 200, (endpoint, response.status_code)
        return response.json()

    def observe(setup, command, *a, **kw):
        if command["operation"] != "project.close":
            return original(setup, command, *a, **kw)
        ecn = next(i for i in command["payload"]["dispositions"] if i["kind"] == "ecn")
        if handoff == "follow_up":
            ecn.update(action=handoff, follow_up_owner_id=str(actor.human))
        before = read("order-context", ecn["id"])
        assert before.get("read_only") is None
        def preview():
            return flow.send(work, flow.command(work, "change.request.withdraw", {
                "change_id": ecn["id"], "visibility": before["change"]["visibility"],
                "expected_change_revision": ecn["revision"], "reason": "核对同一变更的处置入口",
            }), preview=True)
        first = preview()
        result = original(setup, command, *a, **kw)
        second = preview()
        after = read("order-context", ecn["id"])
        capabilities = read("completion-context", ecn["id"])["capabilities"]
        assert after["change"] == before["change"]
        facts.update(before_preview=first.status_code, after_preview=second.status_code,
                     read_only=after.get("read_only"), change_id=ecn["id"],
                     available=[k for k,v in capabilities.items() if v["allowed"]])
        return result
    monkeypatch.setattr(flow, "accepted", observe)
    flow.test_located_complaint_in_sustaining_without_test_run(work, False)
    home = actor.client.get(path(actor) + "/sustaining", headers=actor.headers).json()
    cid = facts.pop("change_id")
    item = next(i for i in home["items"] if i["kind"] == "ecn" and i["id"] == cid)
    assert item["action"] == handoff
    print("OBSERVATION", handoff, facts)
    assert facts["before_preview"] == 200
    assert facts["after_preview"] == 409
    assert facts["read_only"]["reason"] == "project_closed"
    assert facts["available"] == []
```

## server/tests/quality/followup_transactions/test_flow_review_rule.py

```python
"""Inspect the real CAPA facts API after actions and the root-cause decision."""
from quality.followup_transactions import test_capa_fact_flow as flow
from quality.followup_transactions.fixtures import (
    accepted_work, followup_integration_contract, followup_work, known_configuration,
    launch_work, operational_work, quality_work, ready_work, results_work,
)

def test_first_capa_rule(followup_work):
    work = followup_work
    flow.accepted(work.quality, flow.complete_command(work,(0,1)))
    flow.accepted(work.quality, flow.root_command(work))
    row = flow.fixed_issue(work)
    assert row.status == "awaiting_verification"
    ops = [flow.fact_commands.RULE_OPERATION, flow.fact_commands.OBSERVATION_OPERATION,
           flow.fact_commands.REVIEW_OPERATION]
    for kind in ("duty","qualification"):
        flow.import_authority(work, "quality", kind, subject_id=str(work.quality.human),
                              operations=ops, external_id=f"rule-check-{kind}-{work.issue_id}")
    base = f"/v1/categories/{work.setup.category}/products/{work.setup.product}"
    response = work.quality.client.get(base+"/capa-facts", headers=work.quality.headers,
                                       params={"issue_id": str(work.issue_id)})
    assert response.status_code == 200, response.status_code
    data = response.json()
    states = {k:(v["authority"]["authorized"],v["allowed"]) for k,v in data["operations"].items()}
    print("CAPA", row.status, "rules", len(data["rules"]), "authorized/allowed", states, flush=True)
    assert data["rules"] == [] and "RULE_PUBLICATION_REQUIRED" in response.text
    assert all(not v["allowed"] for v in data["operations"].values())
```

## server/tests/verification/launch/test_flow_review_lab.py

```python
"""Observe unmodified command/HTTP paths before and after the lab resource confirmation."""
from verification.launch import test_named_resources_pg as lab

def test_lab_inputs(setup,monkeypatch):
    original = lab.runs.accepted_work.__wrapped__
    start = lab.runs.started
    observations = []
    def observe(work):
        view = lab.runs.listing(work)
        facts = view["resource_facts"]
        current = lab.runs.current(work,view)
        assert current["is_current"] and current["accepted_coverage"]
        observations.append(len(facts))
        print("LAB", "accepted pairs",len(current["accepted_coverage"]),
              "resource facts",len(facts),"runs",len(view["runs"]),flush=True)
    def on_accept(work,*a,**kw):
        flow=original(work,*a,**kw)
        try:
            yield_value=next(flow)
            observe(work)
            yield yield_value
        finally:
            flow.close()
    def on_start(work,*a,**kw):
        observe(work)
        value=start(work,*a,**kw)
        print("LAB start",lab.runs.fixed_run(work)["status"],flush=True)
        return value
    monkeypatch.setattr(lab.runs.accepted_work,"__wrapped__",on_accept)
    monkeypatch.setattr(lab.runs,"started",on_start)
    lab.test_named_build_and_lab_without_external_issuers(setup,monkeypatch)
    assert observations == [0,1]
```
