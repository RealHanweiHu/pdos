"""D740 ④: a mid-run message is its own type only for prompt versions that know it."""

import json

from pdos_next.agent.kernel.pipeline import BeforeModelContext, build_default_pipeline
from pdos_next.agent.kernel.wire_layout import typed


class Registry:
    skill_hooks = {}


def messages(version):
    pipeline = build_default_pipeline(Registry(), [], steered_notice="按补充调整")
    ctx = BeforeModelContext(
        phase="turn", scope=None, goal="查 D16 的价格", state={}, loaded={}, messages=[],
        server_message=lambda kind, source, body, *, legacy: typed(
            version, "main", kind, source, body, legacy=legacy),
        steered_messages=[{"id": "s1", "text": "改成查 D18"}], prompt_version=version,
    )
    return [json.loads(item["content"]) for item in pipeline.run_before_model(ctx).messages]


def test_candidate_version_sends_during_run_message():
    first, notice = messages("2.1.2-steer-draft")
    assert first == {"type": "during_run_message", "source": "requester", "message": "改成查 D18"}
    assert notice["type"] == "server_instruction"


def test_active_version_keeps_the_flagged_human_answer():
    first, _ = messages("2.1.1-h2-draft")
    assert first == {"type": "human_answers", "source": "requester", "during_run": True,
                     "answers": {"message": "改成查 D18"}}
