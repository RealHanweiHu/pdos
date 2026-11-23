"""Prepare an independently confirmable revision from the owner's actual draft."""

import json
from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.schema_base import StrictModel
from pdos_next.domain.categories.preproject.category_creation import CategoryCreate, InitialGroups
from pdos_next.domain.categories.preproject.category_draft_edits import (
    CategoryHumanEdits,
    revised_groups,
)
from pdos_next.errors import DomainError

from .category_candidate import validate


class CategoryRevision(StrictModel):
    run_id: UUID
    candidate_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    human_edits: CategoryHumanEdits | None = None


def prepare_revision(session, ctx, data, *, parent=None):
    revision = data.category_revision
    if (
        ctx.category_id
        or data.restart_from_run_id
        or data.sources
        or data.product_id
        or data.project_id
        or data.proposal_id
        or data.work_followup_action
        or data.verification_action
    ):
        raise DomainError("VALIDATION_FAILED", "请从个人草案开始修订。", 422)
    session_id = parent.session_id if parent is not None else data.session_id
    return revision_context(
        session, ctx, revision, session_id=session_id, start_discussion=data.session_id is not None
    )


def revision_context(session, ctx, revision, *, session_id=None, start_discussion=False):
    run, event = editable_candidate(
        session, ctx, revision.run_id, revision.candidate_digest, lock=start_discussion
    )
    if session_id is not None and run.session_id != session_id:
        raise DomainError("FORBIDDEN_SCOPE", "请在这份草案所属的会话中讨论。", 403)
    if start_discussion:
        from pdos_next.agent.session.conversation import next_turn
        from pdos_next.agent.session.run_store import current_wait_event

        wait = current_wait_event(session, run)
        if wait is None or wait.id != event.id or session.scalar(next_turn(run)):
            raise DomainError("VERSION_CONFLICT", "草案等待状态已变化，请打开最新消息。")
    original = CategoryCreate(
        **event.body["input"],
        deidentified_confirmed=False,
        prepared_by_run_id=revision.run_id,
        candidate_digest=revision.candidate_digest,
        idempotency_key=f"revise:{event.id}",
    )
    # An ended run remains readable as the owner's working material, never as
    # authority to adopt its cancelled candidate or reuse a previous run's citations.
    urls = []
    if run.state not in {"failed", "cancelled"}:
        proof = validate(session, ctx, original, _read_only=True)
        urls = [s.snapshot.final_url for s in proof.snapshots]
    groups = revised_groups(original.groups, revision.human_edits)
    edits = revision.human_edits
    # URLs and text describe the baseline. A new run must establish its own citation proofs.
    material = {
        "品类名称": edits.name if edits else original.name,
        "主要场景": edits.purpose if edits else original.purpose,
        "品类键": original.key,
        "知识": [k.model_dump(mode="json", exclude_none=True) for k in groups.knowledge],
        "规格": [p.model_dump(mode="json", exclude_none=True) for p in groups.parameters],
        "公开页面": urls,
    }
    return (
        "\n\n当前草案底稿\n本人提问时直接回答。只有明确要求修改时才起草新版，保留未要求改动的内容。"
        "修订时用 category.create 提交完整新版供确认；"
        "引用公开页面时在本次运行重新读取核对。\n"
        + json.dumps(material, ensure_ascii=False, separators=(",", ":"))
    )


class SaveDraft(StrictModel):
    candidate_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_revision: int = Field(ge=0, strict=True)
    human_edits: CategoryHumanEdits


def editable_candidate(session, ctx, run_id, candidate_key, *, lock=False):
    from pdos_next.agent.enterprise_search.assistant_answer import checked_sources
    from pdos_next.agent.governance.run_reconciliation import owner

    from .category_candidate import candidate_digest

    query = select(AgentRun).where(AgentRun.id == run_id)
    run = session.scalar(query.with_for_update() if lock else query)
    owner(session, ctx, run)
    if (
        run.category_id
        or run.project_id
        or run.proposal_id
        or run.product_id
        or run.reverted_at
        or run.private_context
        or run.customer_identities
        or run.read_sources
    ):
        raise DomainError("FORBIDDEN_SCOPE", "这份草案已不可修订。", 403)
    checked_sources(session, run)
    event = session.scalar(
        select(AgentEvent).where(
            AgentEvent.tenant_id == ctx.tenant_id,
            AgentEvent.run_id == run.id,
            AgentEvent.body["type"].astext == "category_candidate",
            AgentEvent.body["candidate_digest"].astext == candidate_key,
        )
    )
    if event is None or candidate_digest(run, event.body) != candidate_key:
        raise DomainError("SOURCE_UNAVAILABLE", "这份草案已不可用，请重新打开。", 409)
    return run, event


def working_copies(session, run_id, digests):
    key = AgentEvent.body["candidate_digest"].astext
    events = session.scalars(
        select(AgentEvent)
        .where(
            AgentEvent.run_id == run_id,
            AgentEvent.body["type"].astext == "category_draft_edited",
            key.in_(digests),
        )
        .distinct(key)
        .order_by(key, AgentEvent.sequence.desc())
    )
    return {
        e.body["candidate_digest"]: {"revision": e.sequence, "edits": e.body["human_edits"]}
        for e in events
    }


def save_edits(session, ctx, run_id, data):
    from sqlalchemy import func

    run, event = editable_candidate(session, ctx, run_id, data.candidate_digest, lock=True)
    groups = InitialGroups.model_validate(event.body["input"]["groups"])
    revised_groups(groups, data.human_edits)
    latest = working_copies(session, run.id, [data.candidate_digest]).get(data.candidate_digest)
    edits = data.human_edits.model_dump(mode="json")
    if latest and latest["edits"] == edits:
        return latest
    if data.expected_revision != (latest["revision"] if latest else 0):
        raise DomainError("VERSION_CONFLICT", "这份草案已有更新，请重新打开后核对修改。", 409)
    sequence = (
        session.scalar(select(func.max(AgentEvent.sequence)).where(AgentEvent.run_id == run.id))
        or 0
    )
    session.add(
        AgentEvent(
            tenant_id=run.tenant_id,
            run_id=run.id,
            sequence=sequence + 1,
            body={
                "type": "category_draft_edited",
                "candidate_digest": data.candidate_digest,
                "edited_by": str(ctx.actor_id),
                "human_edits": edits,
            },
        )
    )
    session.flush()
    return {"revision": sequence + 1, "edits": edits}
