"""Calling notes are a registered, required part of a command; no DB, model or network."""

import pytest

from pdos_next.agent.domain_bindings.command_usage import PENDING_LIMIT, pending, registry, require
from pdos_next.agent.domain_bindings.tools import COMPUTE, M3_TIERS, READS, default_registry
from pdos_next.core.contracts import PAYLOADS
from pdos_next.errors import DomainError


def test_every_registered_tool_has_a_calling_note():
    known = set(registry())
    for item in default_registry().definitions("main"):
        assert item["name"] in known, f"{item['name']} reaches 小Pai with no registered note"


def test_a_new_domain_command_cannot_reach_the_model_unregistered():
    with pytest.raises(DomainError) as error:
        require([*PAYLOADS, "change.invented.command"])
    assert error.value.code == "SOURCE_UNAVAILABLE"
    assert "change.invented.command" in error.value.detail["operations"]


def test_unwritten_notes_may_only_decrease():
    assert len(pending()) <= PENDING_LIMIT, (
        f"{len(pending())} commands lack 何时调用, above the {PENDING_LIMIT} ratchet; "
        "write the note instead of raising the cap"
    )


def test_every_skill_disclosed_write_tool_has_calling_note():
    from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog

    catalog, known = SkillCatalog(), registry()
    missing = []
    for entry in catalog.index:
        skill = catalog.configuration(entry["key"])
        if not skill:
            continue
        for op in sorted(skill.operations):
            if op in known and known[op].tier != "READ" and not known[op].written:
                missing.append((entry["key"], op))
    assert missing == [], f"Skill-disclosed write tools lack 何时调用: {missing}"


def test_no_description_is_generated_from_the_name_alone():
    generated = set(PAYLOADS) | READS | COMPUTE | set(M3_TIERS) | {"skill.load"}
    for item in default_registry().definitions("main"):
        description = item["description"]
        # Either a written note, or an explicit statement that it is unwritten.
        assert description.rstrip("。") != item["name"]
        assert len(description) > len(item["name"]) + 4
        # MCP and research have explicit calling notes in their own ToolSpecs.
        if item["name"] in generated and not registry()[item["name"]].written:
            assert "何时调用尚未登记" in description


def test_written_notes_never_claim_an_unregistered_effect():
    import re

    known_sources = {
        "v1.1 附录 A",
        "v1.1 §03.2、§05.12 与附录 A",
        "v1.1 §05.12 四时间",
        "DC-11 档位政策",
        "工具规格原有描述",
        "企业 RAG 设计 v0.4 §8.1",
        "企业 RAG 设计 v0.4 §10.1",
        "企业 RAG 设计 v0.4 §7.9、§11.10",
        "企业 RAG 设计 v0.4 §7.9、§8.3",
        "企业 RAG 设计 v0.4 §7.9",
        "企业 RAG 设计 v0.4 §7.5–7.8 / P30",
    }
    for _name, usage in registry().items():
        if usage.produces is not None:
            assert usage.produces and "." in usage.produces
        assert usage.source in known_sources or re.fullmatch(
            r"确认稿 P\d+(?:、P\d+)*", usage.source
        ), usage.source
        assert usage.tier in {"T0", "T1", "T2", "T2-prepare-only", "READ"}


def test_prepare_only_reads_as_preparation_not_execution():
    registered = default_registry()
    for item in registered.definitions("main"):
        spec = registered.get(item["name"])
        if spec.tier == "T2-prepare-only":
            assert not item["description"].startswith("办理")
        if spec.kind == "read" and spec.tier == "READ":
            assert not item["description"].startswith("办理")
