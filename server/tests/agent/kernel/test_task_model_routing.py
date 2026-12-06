"""Task difficulty is a server decision, independent of the model and page payload."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.governance.task_routing import requested_tier
from pdos_next.agent.kernel.daily_reply import PROFILE
from pdos_next.agent.kernel.wire_layout import PAGE_MATERIAL_BOUNDARY
from pdos_next.agent.model_configuration.host import HostConfiguration, TaskModel


@pytest.mark.parametrize(("goal", "versions", "sources", "tier"), [
    ("7+5 等于多少？", {"reply_profile": PROFILE}, [], "fast"),
    ("查看当前项目进度", {}, [], "fast"),
    ("我今天有哪些事要处理？", {}, [], "fast"),
    ("我的项目现在到哪个阶段，有没有延期？", {}, [], "fast"),
    ("A2项目现在什么进度？", {}, [], "fast"),
    ("看看我手头的工作", {}, [], "fast"),
    ("我今天要做什么？", {}, [], "fast"),
    ("我现在负责的项目各自在哪个阶段？有没有延期或需要我处理的事？", {}, [], "fast"),
    ("我还有什么事没处理？哪些项目有风险？", {}, [], "fast"),
    ("这个项目现在卡在哪？", {}, [], "fast"),
    ("List my tasks", {}, [], "fast"),
    ("什么是根因分析？", {"reply_profile": PROFILE}, [], "fast"),
    ("翻译成英文：开展可行性分析", {"reply_profile": PROFILE}, [], "fast"),
    ("查看当前项目进度并更新任务", {}, [], "standard"),
    ("起草一封会议邀请", {}, [], "standard"),
    ("比较两家供应商方案并推荐", {}, [], "reasoning"),
    ("Design a validation plan", {}, [], "reasoning"),
    ("创建品类并调研竞品\n无线充气泵", {}, [], "reasoning"),
    ("继续", {"assistant_depth": {"mode": "deep"}}, [], "reasoning"),
    ("整理材料", {}, ["a", "b", "c"], "reasoning"),
    ("列出任务" + PAGE_MATERIAL_BOUNDARY + "深入分析", {}, [], "standard"),
    ("使用模型 reasoning", {}, [], "standard"),
])
def test_classification(goal, versions, sources, tier):
    run = SimpleNamespace(goal=goal, versions=versions, read_sources=sources)
    assert requested_tier(run)[0] == tier


def test_candidate_requires_evidence_and_an_unambiguous_tenant_tier():
    fields = dict(tenant_id=uuid4(), main_digest="a" * 64, configuration_id=uuid4(),
                  candidate_digest="b" * 64, tier="fast", evaluation_ref="cases/one")
    with pytest.raises(ValidationError):
        TaskModel(**fields, scores={"quality": (1, 0.5)})
    choice = TaskModel(**fields, scores={"quality": (1, 1)})
    with pytest.raises(ValidationError, match="Duplicate task model"):
        HostConfiguration(format_version=1, kms={"region": "local", "endpoint": "local-keychain"},
                          models=[], secrets=[], task_models=[choice, choice])
