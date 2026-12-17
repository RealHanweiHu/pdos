"""The named category receipt selects the current, immutable policy original."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import select, text

from pdos_next.core.models import Artifact, Audit, Category, Outbox, Principal, Receipt
from pdos_next.core.service import digest, source_for
from pdos_next.domain.categories.policy_schemas import Edit as Edit
from pdos_next.domain.categories.policy_schemas import Settings
from pdos_next.errors import DomainError
from pdos_next.schemas.verification.contracts import SourceRef

OPERATION = "category.policy_defaults.update"


def preset(category, selected=None):
    from pdos_next.domain.projects.npi.recommend import recommend

    key = selected or recommend(category.name, category.purpose)["key"]
    regulated = key == "regulated_safety"
    return key, Settings(
        risk="high" if regulated else "medium",
        independent_verification=regulated,
        change_quality_signature=regulated,
        release_publication_required=key != "structural_accessory",
        capa_minimum_records=3 if regulated else 1,
    )


def register(s, ctx, category, template, settings, revision):
    """Retain a real category-wide artifact readable from each product's existing source checks."""
    doc = {"template": template, "settings": settings.model_dump(), "revision": revision}
    content = json.dumps(doc, ensure_ascii=False, sort_keys=True)
    artifact = Artifact(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=category.id,
        product_id=None,
        owner_id=ctx.actor_id,
        visibility="category",
        title=f"品类默认政策 · 第 {revision} 版",
        source_label="品类默认政策",
        content=content,
        content_hash=digest(content),
        revision=1,
        status="active",
    )
    s.add(artifact)
    s.flush([artifact])
    from pdos_next.core.service import EVENTS

    operation = "evidence.artifact.register"
    semantic = digest([category.id, artifact.id, artifact.content_hash])
    receipt = Receipt(
        id=uuid4(),
        command_id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=category.id,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        operation=operation,
        subject_type="artifact",
        subject_id=artifact.id,
        subject_revision=artifact.revision,
        visibility="category",
        request_digest=semantic,
        intent_digest=digest([operation, artifact.id, artifact.revision, semantic]),
        result={"id": str(artifact.id), "revision": artifact.revision, "status": artifact.status},
    )
    s.add(receipt)
    s.flush([receipt])
    scope = dict(
        tenant_id=ctx.tenant_id,
        category_id=category.id,
        actor_id=ctx.actor_id,
        receipt_id=receipt.id,
    )
    s.add_all(
        [
            Audit(**scope, operation=operation),
            Outbox(
                **scope,
                type=EVENTS[operation],
                subject_id=artifact.id,
                subject_revision=artifact.revision,
                correlation_id=receipt.command_id,
            ),
        ]
    )
    return {**doc, "artifact_id": str(artifact.id)}


@dataclass(frozen=True)
class Default:
    receipt: Receipt
    source: SourceRef
    settings: Settings
    template: str
    revision: int

    @property
    def reads(self):
        return [{"artifact_id": str(self.source.id), "expected_revision": self.source.revision}]

    @property
    def watermark(self):
        return {
            "receipt_id": str(self.receipt.id),
            "revision": self.revision,
            "source": self.source.model_dump(mode="json"),
        }


def current(s, ctx, product_id=None):
    """Only named category creation/edit receipts can identify the default original."""
    if not s.info.get("read_snapshot"):
        s.execute(
            select(Category.id)
            .where(Category.id == ctx.category_id, Category.tenant_id == ctx.tenant_id)
            .with_for_update(read=True)
        )
    record = s.scalar(
        select(Receipt)
        .where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.category_id == ctx.category_id,
            Receipt.product_id.is_(None),
            Receipt.subject_id == ctx.category_id,
            Receipt.operation.in_(("category.create", OPERATION)),
            Receipt.result.has_key("policy_defaults"),  # noqa: W601
        )
        .order_by(Receipt.subject_revision.desc(), Receipt.id.desc())
        .limit(1)
    )
    if record is None:
        return None
    doc = dict(record.result["policy_defaults"])
    artifact = source_for(s, ctx, product_id, UUID(doc.pop("artifact_id")), 1)
    if (
        artifact.product_id is not None
        or artifact.owner_id != record.actor_id
        or artifact.visibility != "category"
        or digest(artifact.content) != artifact.content_hash
        or json.loads(artifact.content) != doc
    ):
        raise DomainError("INTEGRITY_MISMATCH", "品类政策与具名回执的来源不一致。")
    return Default(
        record,
        SourceRef(
            id=artifact.id,
            revision=1,
            kind="artifact",
            position=f"line:1;quote_sha256:{sha256(artifact.content.encode()).hexdigest()}",
        ),
        Settings.model_validate(doc["settings"]),
        doc["template"],
        doc["revision"],
    )


def for_project(s, ctx, pid, project, purpose, family):
    default = current(s, ctx, pid)
    if default is None:
        return None
    allowed = s.scalar(
        text("SELECT public.category_policy_fallback_allowed(:t,:c,:p,:j,:family,:purpose)"),
        dict(t=ctx.tenant_id, c=ctx.category_id, p=pid, j=project, family=family, purpose=purpose),
    )
    return default if allowed else None


def _category(s, ctx, *, write):
    from pdos_next.core.accounts.management import is_administrator, require_administrator
    from pdos_next.core.category_scope import category_scope
    from pdos_next.domain.categories.preproject.access import human

    category_scope(s, ctx, lock=write)
    if write:
        human(s, ctx)
    if write and ctx.agent_call_id:
        raise DomainError("NAMED_DECISION_REQUIRED", "品类政策须由本人确认。", 403)
    query = select(Category).where(
        Category.tenant_id == ctx.tenant_id, Category.id == ctx.category_id
    )
    category = s.scalar(
        query.with_for_update().execution_options(populate_existing=True) if write else query
    )
    if not category:
        raise DomainError("FORBIDDEN_SCOPE", "当前身份无权读取该品类。", 403)
    actor = s.get(Principal, ctx.actor_id)
    named = (
        actor.kind == "human"
        and ctx.actor_id == ctx.requester_id
        and not (ctx.run_id or ctx.agent_run_id or ctx.agent_call_id)
    )
    allowed = (
        named
        and category.status == "active"
        and (category.owner_id == ctx.actor_id or is_administrator(s))
    )
    if write and allowed and category.owner_id != ctx.actor_id:
        require_administrator(s, ctx, lock=True)
    if write and not allowed:
        raise DomainError(
            "FORBIDDEN_SCOPE", "只有品类负责人或租户管理员可修改有效品类的政策。", 403
        )
    return category, allowed


def read(s, ctx):
    category, allowed = _category(s, ctx, write=False)
    default = current(s, ctx)
    template, settings = (default.template, default.settings) if default else preset(category)
    from pdos_next.domain.projects.npi.starter import PRESET_CATALOG

    names = {item["key"]: item["name"] for item in PRESET_CATALOG}
    return {
        "revision": default.revision if default else 0,
        "template": template,
        # D984: the settings page names the template; revision 0 means not yet registered.
        "template_name": names.get(template, template),
        "settings": settings.model_dump(),
        "can_edit": allowed,
        "category_revision": category.revision,
    }


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def requires_category_write(command):
    return False  # The owner/administrator decision is checked under the category lock.


def validate(s, ctx, command, scope, payload):
    category, _ = _category(s, ctx, write=True)
    if scope.id is not None:
        raise DomainError("FORBIDDEN_SCOPE", "默认政策仅属于品类。", 403)
    old = current(s, ctx)
    if command.expected_revision != scope.revision or payload.expected_revision != (
        old.revision if old else 0
    ):
        raise DomainError("VERSION_CONFLICT", "品类或默认政策已更新，请重新核对。")
    return category, old


def preview_view(s, ctx, command, scope, payload):
    category, previous = validate(s, ctx, command, scope, payload)
    return {
        "category": category.name,
        "operation": OPERATION,
        "revision": payload.expected_revision + 1,
        "template": previous.template if previous else preset(category)[0],
        "previous": previous.settings.model_dump() if previous else None,
        "proposed": payload.settings.model_dump(),
        "reason": payload.reason,
    }


def apply_validated(s, ctx, command, scope, payload, validated):
    category, previous = validated
    revision = payload.expected_revision + 1
    template = previous.template if previous else preset(category)[0]
    # The new original is writable by a read-only manager only after the
    # shared command bus has consumed this exact category confirmation.
    s.flush()
    doc = register(s, ctx, category, template, payload.settings, revision)
    return (
        SimpleNamespace(
            id=category.id,
            revision=revision,
            status="active",
            action_result={
                "tier": "T1",
                "reason": payload.reason,
                "policy_defaults": doc,
                "previous": previous.watermark if previous else None,
            },
        ),
        "category_policy_defaults",
        "category",
    )


def update(s, ctx, data):
    """The settings form submits the same T1 command as the generic human API."""
    from pdos_next.core.contracts import Command
    from pdos_next.core.service import execute

    category, _ = _category(s, ctx, write=True)
    command = Command(
        command_id=uuid4(),
        operation=OPERATION,
        category_id=category.id,
        product_id=None,
        expected_revision=category.revision,
        idempotency_key=data.idempotency_key,
        payload=data.model_dump(mode="json", exclude={"idempotency_key"}, exclude_none=True),
    )
    return execute(s, ctx, command)


def quality(s, ctx, pid, project_id, purpose):
    from pdos_next.domain.builds.professional_authority.service import _project

    value = for_project(s, ctx, pid, project_id, purpose, "quality")
    if value is None:
        raise DomainError("INTEGRATION_REQUIRED", "请先保存品类默认政策或发布项目政策。", 503)
    product, _ = _project(s, ctx, pid, project_id)
    if product.category_id != ctx.category_id:
        raise DomainError("FORBIDDEN_SCOPE", "质量政策不在项目所属品类。", 403)
    mark = {
        **value.watermark,
        "id": str(value.source.id),
        "state": "active",
        "valid_from": value.receipt.created_at.isoformat(),
        "valid_until": datetime.max.replace(tzinfo=UTC).isoformat(),
    }
    return {
        "id": str(value.source.id),
        "revision": value.revision,
        "risk": value.settings.risk,
        "independent_verification": value.settings.independent_verification,
        "capa_minimum_records": value.settings.capa_minimum_records,
        "nature": "real",
        "valid_until": None,
        "facts_revision": digest([project_id, purpose, mark]),
        "sources": [value.source.model_dump(mode="json")],
        "required_source_read_set": value.reads,
        "source_basis": [mark],
        "private": False,
    }
