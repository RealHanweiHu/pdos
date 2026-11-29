"""D793 (P219): Independent Critic read-only subtask profile (G0 pilot).

Runs strictly AFTER deterministic gate precheck (D682) in a clean context with
zero write permissions on the ``reasoning`` capability tier. Produces cited,
advisory findings attached to the G0 review package without blocking human
sign-off. Any finding lacking valid citations into the frozen G0 packet is
dropped by host verification.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Literal

from pydantic import Field, model_validator

from pdos_next.agent.subtasks.profile_registry import default_profile_registry
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

CriticCategory = Literal[
    "evidence_contradiction",
    "cross_doc_inconsistency",
    "omitted_condition",
]
CriticSeverity = Literal["high", "medium", "low"]

CRITIC_SYSTEM_PROMPT = (
    "你是独立的 G0 评审包只读复核专家（Independent Critic）。"
    "确定性门禁预检已完成完整性校验，你只审查预检覆盖不到的三类【实质性硬缺陷】："
    "1) evidence_contradiction：证据/测试/报价/RFQ 与提案结论之间存在明确直接的数值或事实冲突"
    "（若数据一致或已留合理缓冲，如排期大于交期、目标成本高于报价，绝不报错）；"
    "2) cross_doc_inconsistency：不同章节之间存在明确直接的口径冲突（如出海市场与认证清单矛盾、"
    "防护等级宣称与结构开孔冲突）；"
    "3) omitted_condition：核心量化指标（声压级/续航/跌落/防护/高风险合规如锂电运输）"
    "完全缺失基本测试或合规条件"
    "（若正文已写出基本测试条件如温度/距离/标准号/负载，严禁吹毛求疵追问次要细节或假设性风险）。\n"
    "高精度硬约束：\n"
    "- 只报告真正影响 G0 立项决策的硬缺陷（high/medium）；严禁输出 low 级泛泛建议、延伸追问、"
    "次要文档缺失或主观担忧。\n"
    "- 同一根因缺陷只输出 1 条合并后的 finding，禁止拆分凑数；单个评审包最多 3 条。\n"
    "- 每条意见必须引用封存评审包内实际存在的 ref_id，不得捏造引用，不得重复预检已报缺项。\n"
    "- 空列表是完全正常的合格结论：如果评审包数据自洽、口径一致且核心指标已附基本条件，"
    "必须直接返回 {\"findings\": []}。意见仅供具名评审人参考，不阻断签核。"
)

# Fields that must NEVER leak into the critic's clean context (drafting persuasion / chat logs).
FORBIDDEN_CONTEXT_KEYS = frozenset(
    {
        "drafting_chat",
        "author_messages",
        "conversation_history",
        "persuasion_notes",
        "previous_assistant_turns",
    }
)


class G0PrecheckResult(StrictModel):
    """Deterministic zero-LLM structural precheck output that MUST precede the critic."""

    executed: Literal[True] = True
    passed: bool
    missing_fields: list[str] = Field(default_factory=list)
    covered_keys: list[str] = Field(default_factory=list)

    @property
    def precheck_digest(self) -> str:
        return digest(self.model_dump(mode="json"))


class G0PacketItem(StrictModel):
    """One sealed item (proposal section, claim, RFQ requirement, quote, or test fact)."""

    ref_id: str = Field(min_length=1, max_length=120)
    kind: Literal[
        "proposal_section",
        "evidence_claim",
        "rfq_requirement",
        "supplier_quote",
        "compliance_note",
        "cost_line",
        "schedule_milestone",
    ]
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=4000)
    numeric_facts: dict[str, Any] = Field(default_factory=dict)


class G0ReviewPacket(StrictModel):
    """Frozen, clean-context G0 review package handed to the Independent Critic."""

    proposal_id: str = Field(min_length=1, max_length=120)
    proposal_title: str = Field(min_length=1, max_length=240)
    category_name: str = Field(min_length=1, max_length=160)
    precheck: G0PrecheckResult
    items: list[G0PacketItem] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_ref_ids(self):
        ids = [item.ref_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("G0ReviewPacket item ref_ids must be unique")
        return self

    @property
    def valid_ref_ids(self) -> frozenset[str]:
        return frozenset(item.ref_id for item in self.items)

    @property
    def packet_digest(self) -> str:
        return digest(self.model_dump(mode="json"))


class CriticCitation(StrictModel):
    ref_id: str = Field(min_length=1, max_length=120)
    excerpt: str = Field(min_length=1, max_length=400)


class CriticFinding(StrictModel):
    finding_id: str = Field(min_length=1, max_length=80)
    category: CriticCategory
    severity: CriticSeverity
    summary: str = Field(min_length=1, max_length=1000)
    citations: list[CriticCitation] = Field(min_length=1, max_length=10)
    suggested_question: str = Field(min_length=1, max_length=500)
    precheck_key: str | None = Field(default=None, max_length=120)


class CriticRawOutput(StrictModel):
    findings: list[CriticFinding] = Field(default_factory=list, max_length=20)


class CriticReport(StrictModel):
    """Host-verified, citation-grounded, non-blocking critic report attached to a G0 package."""

    gate: Literal["G0"] = "G0"
    proposal_id: str
    packet_digest: str
    precheck_digest: str
    profile_name: Literal["critic"] = "critic"
    tier: Literal["reasoning"] = "reasoning"
    advisory_only: Literal[True] = True
    blocks_human_signoff: Literal[False] = False
    clean_context_verified: Literal[True] = True
    findings: list[CriticFinding] = Field(default_factory=list)
    dropped_uncited_count: int = 0
    deduplicated_precheck_count: int = 0


def run_deterministic_g0_precheck(raw_proposal: dict[str, Any]) -> G0PrecheckResult:
    """Zero-LLM structural completeness check preceding the Independent Critic (D682 style)."""
    required_sections = ("commercial_summary", "technical_summary", "cost_and_schedule")
    present_kinds = {
        str(item.get("ref_id", ""))
        for item in raw_proposal.get("items", [])
        if isinstance(item, dict)
    }
    missing = [sec for sec in required_sections if not any(sec in ref for ref in present_kinds)]
    return G0PrecheckResult(
        executed=True,
        passed=not missing,
        missing_fields=missing,
        covered_keys=[f"missing:{field}" for field in missing],
    )


def build_clean_critic_messages(
    packet: G0ReviewPacket, *, extra_context: dict | None = None
) -> list[dict]:
    """Assemble clean-context messages for the critic, refusing any drafting chat leakage."""
    if extra_context:
        leaked = FORBIDDEN_CONTEXT_KEYS & set(extra_context)
        if leaked:
            raise DomainError(
                "FORBIDDEN_SCOPE",
                f"Independent Critic 上下文禁止携带起草对话历史: {sorted(leaked)}",
                403,
            )
    payload = {
        "gate": "G0",
        "proposal_id": packet.proposal_id,
        "proposal_title": packet.proposal_title,
        "category_name": packet.category_name,
        "precheck_covered_keys": packet.precheck.covered_keys,
        "items": [item.model_dump(mode="json") for item in packet.items],
    }
    return [
        {"role": "system", "content": CRITIC_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, sort_keys=True),
        },
    ]


def verify_critic_findings(
    packet: G0ReviewPacket,
    raw_findings: list[dict[str, Any]] | list[CriticFinding],
) -> CriticReport:
    """Host-verify critic findings: enforce citation grounding, dedup precheck, never block."""
    valid_refs = packet.valid_ref_ids
    covered = set(packet.precheck.covered_keys) | set(packet.precheck.missing_fields)
    accepted: list[CriticFinding] = []
    dropped_uncited = 0
    deduped_precheck = 0

    for entry in raw_findings:
        try:
            finding = (
                entry
                if isinstance(entry, CriticFinding)
                else CriticFinding.model_validate(entry)
            )
        except Exception:
            dropped_uncited += 1
            continue
        if finding.precheck_key and finding.precheck_key in covered:
            deduped_precheck += 1
            continue
        valid_cites = [c for c in finding.citations if c.ref_id in valid_refs]
        if not valid_cites or len(valid_cites) != len(finding.citations):
            dropped_uncited += 1
            continue
        accepted.append(finding)

    return CriticReport(
        proposal_id=packet.proposal_id,
        packet_digest=packet.packet_digest,
        precheck_digest=packet.precheck.precheck_digest,
        findings=accepted,
        dropped_uncited_count=dropped_uncited,
        deduplicated_precheck_count=deduped_precheck,
    )


class G0IndependentCritic:
    """Orchestrates clean-context G0 review via the registered ``critic`` read-only profile."""

    def __init__(self, runner: Callable[[list[dict], dict[str, Any]], dict[str, Any]]):
        spec = default_profile_registry().get("critic")
        if spec.write_tools_allowed or spec.default_tier != "reasoning":
            raise ValueError("Invalid critic subtask profile configuration")
        self.profile = spec
        self.runner = runner

    def review(
        self,
        packet: G0ReviewPacket,
        *,
        extra_context: dict[str, Any] | None = None,
    ) -> CriticReport:
        if not packet.precheck.executed:
            raise DomainError("VALIDATION_FAILED", "Independent Critic 必须在门禁预检之后运行。")
        messages = build_clean_critic_messages(packet, extra_context=extra_context)
        runtime_meta = {
            "profile": self.profile.name,
            "tier": self.profile.default_tier,
            "write_tools_allowed": False,
            "tool_calls_budget": self.profile.default_budget.tool_calls,
            "packet_digest": packet.packet_digest,
        }
        raw = self.runner(messages, runtime_meta)
        raw_findings = raw.get("findings", []) if isinstance(raw, dict) else []
        return verify_critic_findings(packet, raw_findings)


def attach_critic_advisory(
    submission_package: dict[str, Any], report: CriticReport
) -> dict[str, Any]:
    """Attach a non-blocking CriticReport to a G0 submission package without altering sign-off."""
    return {
        **submission_package,
        "critic_advisory": report.model_dump(mode="json"),
        "critic_blocks_signoff": False,
    }


def deterministic_offline_critic_runner(
    messages: list[dict], _meta: dict[str, Any]
) -> dict[str, Any]:
    """Zero-LLM structured sanity critic used for offline harness smoke & contract tests.

    Inspects structured ``numeric_facts`` contradictions, cross-doc mismatches, and
    explicit missing-condition flags in synthetic G0 packets without calling any LLM.
    """
    payload = json.loads(messages[-1]["content"])
    items = payload.get("items", [])
    by_ref = {item["ref_id"]: item for item in items}
    findings: list[dict[str, Any]] = []
    idx = 1

    # 1. Numeric contradiction checks across pairs sharing a metric_key
    by_metric: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        nf = item.get("numeric_facts") or {}
        metric = nf.get("metric")
        if metric:
            by_metric.setdefault(str(metric), []).append(item)

    for metric, group in sorted(by_metric.items()):
        if len(group) < 2:
            continue
        ev_kinds = {"evidence_claim", "rfq_requirement", "supplier_quote", "cost_line"}
        ev_items = [it for it in group if it["kind"] in ev_kinds]
        prop_items = [it for it in group if it["kind"] == "proposal_section"]
        for ev in ev_items:
            for prop in prop_items:
                ev_val = ev["numeric_facts"].get("value")
                prop_val = prop["numeric_facts"].get("value")
                direction = ev["numeric_facts"].get("conflict_rule", "ne")
                contradicted = False
                if isinstance(ev_val, (int, float)) and isinstance(prop_val, (int, float)):
                    if direction == "prop_gt_ev" and prop_val > ev_val:
                        contradicted = True
                    elif direction == "prop_lt_ev" and prop_val < ev_val:
                        contradicted = True
                    elif direction == "ne" and ev_val != prop_val:
                        contradicted = True
                elif ev_val is not None and prop_val is not None and ev_val != prop_val:
                    contradicted = True
                if contradicted:
                    findings.append(
                        {
                            "finding_id": f"F-{idx:02d}",
                            "category": "evidence_contradiction",
                            "severity": "high",
                            "summary": (
                                f"指标 {metric} 存在证据与提案结论矛盾："
                                f"{ev['ref_id']} 为 {ev_val}，而 {prop['ref_id']} 宣称 {prop_val}。"
                            ),
                            "citations": [
                                {"ref_id": ev["ref_id"], "excerpt": ev["content"][:160]},
                                {"ref_id": prop["ref_id"], "excerpt": prop["content"][:160]},
                            ],
                            "suggested_question": f"请核实 {metric} 以哪份依据为准并修正 G0 结论。",
                        }
                    )
                    idx += 1

    # 2. Cross-document inconsistency checks (items declaring conflicting_with / mismatch_key)
    by_cross: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        nf = item.get("numeric_facts") or {}
        key = nf.get("cross_doc_key")
        if key:
            by_cross.setdefault(str(key), []).append(item)

    for key, group in sorted(by_cross.items()):
        values = {
            str(it["numeric_facts"].get("cross_doc_value"))
            for it in group
            if it["numeric_facts"].get("cross_doc_value") is not None
        }
        if len(values) > 1:
            first, second = group[0], group[1]
            findings.append(
                {
                    "finding_id": f"F-{idx:02d}",
                    "category": "cross_doc_inconsistency",
                    "severity": "high",
                    "summary": (
                        f"跨文档项 {key} 不一致：{first['ref_id']} 与 {second['ref_id']} 声明冲突。"
                    ),
                    "citations": [
                        {"ref_id": first["ref_id"], "excerpt": first["content"][:160]},
                        {"ref_id": second["ref_id"], "excerpt": second["content"][:160]},
                    ],
                    "suggested_question": (
                        f"请对齐 {first['ref_id']} 与 {second['ref_id']} 关于 {key} 的口径。"
                    ),
                }
            )
            idx += 1

    # 3. Omitted operating condition checks
    cond_re = re.compile(
        r"(条件未知|未说明测试|缺少.*条件|未注明.*温度|未说明.*距离|未明确.*工况|未列出.*认证)"
    )
    for item in items:
        nf = item.get("numeric_facts") or {}
        if nf.get("requires_condition") and not nf.get("condition_specified"):
            findings.append(
                {
                    "finding_id": f"F-{idx:02d}",
                    "category": "omitted_condition",
                    "severity": "medium",
                    "summary": (
                        f"{item['ref_id']} 给出量化承诺但缺少必要工况/测试条件"
                        f"（{nf.get('requires_condition')}）。"
                    ),
                    "citations": [
                        {"ref_id": item["ref_id"], "excerpt": item["content"][:160]},
                    ],
                    "suggested_question": (
                        f"请补充 {item['ref_id']} 的 {nf.get('requires_condition')} 测试条件。"
                    ),
                }
            )
            idx += 1
        elif cond_re.search(item["content"]) and not nf.get("condition_specified", True):
            if item["ref_id"] in by_ref:
                findings.append(
                    {
                        "finding_id": f"F-{idx:02d}",
                        "category": "omitted_condition",
                        "severity": "medium",
                        "summary": f"{item['ref_id']} 提及缺省条件但未锁定边界。",
                        "citations": [
                            {"ref_id": item["ref_id"], "excerpt": item["content"][:160]},
                        ],
                        "suggested_question": f"请补齐 {item['ref_id']} 的边界条件。",
                    }
                )
                idx += 1

    return {"findings": findings}
