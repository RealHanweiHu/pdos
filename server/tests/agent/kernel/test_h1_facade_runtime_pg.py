"""Isolated PG16 end-to-end runtime proof for D792 facade primitives (2.1.0-h1-draft)."""

import json
from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.session.conversation_acl import manifests as collect_manifest
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.providers.types import ProviderUsage
from tests.agent.enterprise_search.test_assistant_pg import execute, fixture
from tests.agent.enterprise_search.test_retrieval_pg import index, register


class FacadeEnterpriseClient:
    """Drives workspace.search(kind='enterprise') -> assistant.extract -> native text reply."""

    def __init__(self):
        self.disclosed = []

    def close(self):
        pass

    def turn(self, _route, **kwargs):
        messages = kwargs["messages"]
        names = {row["name"] for row in kwargs["tools"]}
        values = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        if names == {"assistant.passage.read", "result.read"}:
            context = json.loads(messages[0]["content"])["context"]
            cid = context["citation_id"]
            if not values or values[-1].get("next_cursor") is not None:
                cursor = values[-1]["next_cursor"] if values else 0
                return ModelTurn(
                    calls=(
                        ToolCall(
                            id="facade-child-read",
                            name="assistant.passage.read",
                            arguments={"citation_id": cid, "cursor": cursor, "page_chars": 2000},
                        ),
                    ),
                    usage=ProviderUsage(10, 2),
                )
            return ModelTurn(
                structured={
                    "rows": [
                        {
                            "citation_id": cid,
                            "statement": "测试压力为 150 PSI，保压 30 秒。",
                            "quote": "150 PSI，保压 30 秒",
                        }
                    ]
                },
                usage=ProviderUsage(10, 2),
            )
        self.disclosed.append(deepcopy(names))
        assert "workspace.search" in names and "workspace.inspect" in names
        assert "assistant.search" not in names and "memory.search" not in names
        assert len(names) <= 10
        if not values:
            return ModelTurn(
                calls=(
                    ToolCall(
                        id="facade-search",
                        name="workspace.search",
                        arguments={"kind": "enterprise", "query": "气密性测试"},
                    ),
                ),
                usage=ProviderUsage(10, 2),
            )
        if "items" in values[-1]:
            cid = values[-1]["items"][0]["citation_id"]
            return ModelTurn(
                calls=(
                    ToolCall(
                        id="facade-extract",
                        name="assistant.extract",
                        arguments={"citation_ids": [cid]},
                    ),
                ),
                usage=ProviderUsage(10, 2),
            )
        return ModelTurn(
            text="根据充气泵出厂气密性测试规范，测试压力为 150 PSI，保压 30 秒。",
            usage=ProviderUsage(10, 2),
        )


class FacadeInspectClient:
    """Drives workspace.inspect(kind='conversation_history') + workspace.search(kind='memory')."""

    def close(self):
        pass

    def turn(self, _route, **kwargs):
        messages = kwargs["messages"]
        names = {row["name"] for row in kwargs["tools"]}
        values = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        assert "workspace.inspect" in names and "workspace.search" in names
        assert "conversation.history" not in names and "memory.search" not in names
        if not values:
            return ModelTurn(
                calls=(
                    ToolCall(
                        id="facade-hist",
                        name="workspace.inspect",
                        arguments={"kind": "conversation_history", "params": {"page_size": 10}},
                    ),
                    ToolCall(
                        id="facade-mem",
                        name="workspace.search",
                        arguments={"kind": "memory", "query": "气密性"},
                    ),
                ),
                usage=ProviderUsage(10, 2),
            )
        return ModelTurn(text="之前问过充气泵气密性测试标准。", usage=ProviderUsage(10, 2))


def test_d792_facade_search_extract_inspect_and_acl_end_to_end_pg(setup, tmp_path, monkeypatch):
    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path / "objects"))
    monkeypatch.setattr(
        PromptCatalog,
        "active",
        property(lambda self: self.version("2.1.0-h1-draft")),
    )
    artifact_id = register(
        setup,
        "充气泵出厂气密性测试规范 QS-AT-2026-014",
        "测试压力为 150 PSI，保压 30 秒，压降不得超过 3 PSI。",
    )
    assert index(setup, artifact_id)["status"] == "ready"

    client = FacadeEnterpriseClient()
    owner, scope1, host1, _ = fixture(setup, client)
    out1 = execute(owner, scope1, host1)
    assert out1["status"] == "completed", out1
    sources = out1["result"]["assistant"]["sources"]
    assert any(item["title"] == "充气泵出厂气密性测试规范 QS-AT-2026-014" for item in sources), out1

    with Session(setup.admin) as session:
        tools1 = set(
            session.scalars(
                select(AgentToolCall.tool).where(
                    AgentToolCall.run_id == scope1.run_id,
                    AgentToolCall.state == "completed",
                )
            ).all()
        )
        assert {"model", "workspace.search", "assistant.extract"} <= tools1
        assert "assistant.search" not in tools1
        run_row = session.get(AgentRun, scope1.run_id)
        session_id = run_row.session_id
        manifests = collect_manifest(session, [run_row])
        assert manifests[str(scope1.run_id)]["unverified"] == []

    # Turn 2: workspace.inspect(conversation_history) + workspace.search(memory)
    client2 = FacadeInspectClient()
    owner2, scope2, host2, _ = fixture(
        setup, client2, session_id=session_id, continued_from_id=scope1.run_id,
    )
    out2 = execute(owner2, scope2, host2)
    assert out2["status"] == "completed", out2

    with Session(setup.admin) as session:
        tools2 = set(
            session.scalars(
                select(AgentToolCall.tool).where(
                    AgentToolCall.run_id == scope2.run_id,
                    AgentToolCall.state == "completed",
                )
            ).all()
        )
        assert {"model", "workspace.inspect", "workspace.search"} <= tools2
        run_row2 = session.get(AgentRun, scope2.run_id)
        manifests2 = collect_manifest(session, [run_row2])
        assert manifests2[str(scope2.run_id)]["unverified"] == []
