"""经验沉淀的系统自动化规则 (memory design §7.5, §14.6; P88 第 1 项; P160; P287).

* **规则** are preset per tenant and live in code (``RULES``). An administrator
  can stop or restart one (``memory_system_rule_settings``); nobody can rewrite
  what it does. No rule calls a model.
* **触发**: the business-event fan-out (``fanout.py``) asks ``dispatch`` once per
  event. 改版标待复核 runs in the fan-out's staleness handler; 品质问题关闭 (P160)
  runs here as a prefill, through the database system-rule function named by
  ``Rule.prefill``.
* **预填不是起草**: the item holds references, the candidate is computed when its
  assignee reads it (``lessons.py``) and enters the knowledge store only through
  that person's own ``knowledge.candidate.create``, after ``admit`` (T22, T25,
  T26). Golden cases are never written here.

P287 removed the model-drafting branch (the draft skill package
``experience_distillation``, the G0 and project-close drafting rules and their
dispatch port): it never drafted once. A later model-drafting rule needs its own
decision, a skill package with golden cases and qualification, and a real dispatch
port; its output would still pass ``admit``.
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import select, text

from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .m3_models import MemorySystemRuleSetting


@dataclass(frozen=True)
class Rule:
    key: str
    events: tuple[str, ...]
    confirmer: str
    label: str
    prefill: str | None = None  # a deterministic prefill run by the distillation handler


REVISION_EVENTS = ("proposal.item_patched", "proposal.g0_submitted", "proposal.g0_decided",
                   "change.effectivity_recorded")
RULES = {
    rule.key: rule for rule in (
        # P160: issues close through the effectiveness decision in production; issue.closed
        # is kept for the lineage path. No model and no skill gate (D692).
        Rule("distill_issue_closed", ("capa.effectiveness_decided", "issue.closed"),
             "issue_owner",
             "品质问题关闭且措施有效性已判定：不调用模型，按问题记录预填知识候选，"
             "问题负责人本人提交（knowledge.candidate.create）后才入库",
             prefill="issue_lesson"),
        Rule("stale_on_revision", REVISION_EVENTS, "note_reviewer",
             "变更生效、提案改版：不调用模型，把引用旧版本的条目标待复核并通知复核人"),
    )
}


def enabled(session, tenant_id, rule_key):
    return bool(session.scalar(text("SELECT public.memory_system_rule_enabled(:t, :r)"),
                               {"t": tenant_id, "r": rule_key}))


# Deterministic prefills: fixed system-rule functions, never a name taken from input.
PREFILLS = {"issue_lesson": text("SELECT public.memory_prefill_issue_lesson(:t, :e)")}


def dispatch(session, tenant_id, event):
    """The distillation handler of the fan-out: (outcome, detail). Never calls a model."""
    rules = [rule for rule in RULES.values()
             if rule.prefill and event["event_type"] in rule.events]
    if not rules:
        return "skipped", {"reason": "no_prefill_rule"}
    held, done = [], []
    for rule in rules:
        if not enabled(session, tenant_id, rule.key):
            held.append({"rule": rule.key, "reason": "rule_stopped"})
            continue
        # The function re-checks the event, the closure and the owner; 0 means nothing
        # qualified or this closure already has its item.
        added = session.scalar(PREFILLS[rule.prefill],
                               {"t": tenant_id, "e": UUID(str(event["event_id"]))})
        done.append({"rule": rule.key, "prefilled": added})
    if done:
        return "done", done[0] if len(done) == 1 and not held else {"rules": done, "held": held}
    return "held", {"rules": held}


# ---------------------------------------------------------------------------
# What may enter the knowledge store from a lesson: candidates only (T22, T25, T26).

GENERATED_SOURCES = frozenset({"xiaopai_answer", "scope_brief", "derived", "memory"})


class Evidence(StrictModel):
    root_source_id: UUID
    source_type: str = Field(min_length=1, max_length=40)
    has_result_receipt: bool = False


class Applicability(StrictModel):
    model: str = Field(min_length=1, max_length=80)
    build: str = Field(min_length=1, max_length=80)
    condition: str = Field(min_length=1, max_length=200)


class Drafted(StrictModel):
    kind: str = Field(pattern="^(scope_note|case_record|candidate_method)$")
    statement: str = Field(min_length=1, max_length=300)
    applicability: Applicability | None = None
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    counter_examples: list[str] = Field(default_factory=list, max_length=10)
    epistemic: str = "stated"


def admit(items):
    """Deterministic admission: (accepted, rejected). Nothing accepted is in effect."""
    accepted, rejected = [], []
    for raw in items:
        try:
            item = Drafted.model_validate(raw)
        except Exception:  # noqa: BLE001
            rejected.append({"item": raw, "reason": "shape"})
            continue
        roots = {value.root_source_id for value in item.evidence
                 if value.source_type not in GENERATED_SOURCES}
        if not roots:
            rejected.append({"item": raw, "reason": "no_root_source"})
            continue
        if item.epistemic == "verified":
            rejected.append({"item": raw, "reason": "cannot_verify"})
            continue
        if item.kind != "scope_note" and item.applicability is None:
            rejected.append({"item": raw, "reason": "applicability_required"})
            continue
        kind = item.kind
        receipted = {value.root_source_id for value in item.evidence
                     if value.source_type not in GENERATED_SOURCES and value.has_result_receipt}
        if kind == "candidate_method" and (len(receipted) < 2 or not item.counter_examples):
            kind = "case_record"  # 一次成功不推广 (§6.9)
        accepted.append({**item.model_dump(mode="json"), "kind": kind,
                         "evidence_count": len(roots), "status": "candidate",
                         "epistemic": item.epistemic})
    return accepted, rejected


# ---------------------------------------------------------------------------
# Administrator: stop or restart a preset rule. The rule text is not editable.


class RuleSetting(StrictModel):
    request_key: UUID
    enabled: bool


def rules_view(session, tenant_id):
    from .procedural import _admin  # noqa: F401  (callers check first)

    return {
        "version": "memory-system-rules/v2",
        "rules": [{"key": rule.key, "label": rule.label, "events": list(rule.events),
                   "prefills": rule.prefill is not None,
                   "confirmer": rule.confirmer, "enabled": enabled(session, tenant_id, rule.key)}
                  for rule in RULES.values()],
    }


def set_rule(session, ctx, rule_key, data):
    from .procedural import _admin

    _admin(session, ctx)
    if rule_key not in RULES:
        raise DomainError("NOT_FOUND", "没有这条系统规则。", 404,
                          detail={"reason_key": "rule_not_found"})
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                    {"k": f"memory-rule:{ctx.tenant_id}:{rule_key}"})
    fingerprint = digest({"rule": rule_key, "enabled": data.enabled})
    replay = session.scalar(select(MemorySystemRuleSetting).where(
        MemorySystemRuleSetting.set_by == ctx.actor_id,
        MemorySystemRuleSetting.request_key == data.request_key))
    if replay is not None:
        if replay.request_sha256 != fingerprint:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号对应不同的规则设置。",
                              detail={"reason_key": "rule_request_changed"})
        return rules_view(session, ctx.tenant_id)
    revision = (session.scalar(select(MemorySystemRuleSetting.revision).where(
        MemorySystemRuleSetting.rule_key == rule_key).order_by(
        MemorySystemRuleSetting.revision.desc()).limit(1)) or 0) + 1
    session.add(MemorySystemRuleSetting(
        id=uuid4(), tenant_id=ctx.tenant_id, rule_key=rule_key, revision=revision,
        enabled=data.enabled, set_by=ctx.actor_id, request_key=data.request_key,
        request_sha256=fingerprint))
    session.flush()
    return rules_view(session, ctx.tenant_id)
