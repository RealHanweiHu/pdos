"""M2-owned metadata and work references; Agent role has no direct DML grants."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from pdos_next.core.clock import now
from pdos_next.core.execution_schema import SHAPE
from pdos_next.core.kernel_row import KernelRow
from pdos_next.core.models import Base
from pdos_next.core.stream_notifications import notify_insert


class AgentSession(KernelRow, Base):
    __tablename__ = "agent_sessions"
    category_id: Mapped[UUID | None] = mapped_column(index=True)
    product_id: Mapped[UUID | None]
    proposal_id: Mapped[UUID | None]
    project_id: Mapped[UUID | None]
    owner_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint(
            "project_id IS NULL OR (category_id IS NOT NULL AND product_id IS NOT NULL)",
            name="kernel_session_project_scope",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
            name="kernel_session_project_fk",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id", "product_id"],
            ["products.tenant_id", "products.category_id", "products.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]),
    )


class AgentSessionBinding(KernelRow, Base):
    __tablename__ = "agent_session_bindings"
    session_id: Mapped[UUID]
    owner_id: Mapped[UUID]
    category_id: Mapped[UUID]
    proposal_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "session_id"),
        UniqueConstraint("tenant_id", "receipt_id"),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"], ["agent_sessions.tenant_id", "agent_sessions.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id", "proposal_id"],
            ["proposals.tenant_id", "proposals.category_id", "proposals.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"], ["action_receipts.tenant_id", "action_receipts.id"]
        ),
    )


class AgentRun(KernelRow, Base):
    __tablename__ = "agent_runs"
    category_id: Mapped[UUID | None] = mapped_column(index=True)
    product_id: Mapped[UUID | None]
    proposal_id: Mapped[UUID | None]
    project_id: Mapped[UUID | None]
    session_id: Mapped[UUID]
    continued_from_id: Mapped[UUID | None]
    requester_id: Mapped[UUID]
    writer_id: Mapped[UUID]
    trigger: Mapped[str] = mapped_column(String(40))
    goal: Mapped[str] = mapped_column(Text)
    intent_key: Mapped[str] = mapped_column(String(160))
    intent_digest: Mapped[str] = mapped_column(String(64))
    cancel_epoch: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(32), default="queued")
    private_context: Mapped[bool] = mapped_column(Boolean, default=False)
    data_categories: Mapped[list] = mapped_column(JSONB, default=list)
    customer_identities: Mapped[list] = mapped_column(JSONB, default=list)
    versions: Mapped[dict] = mapped_column(JSONB, default=dict)
    read_sources: Mapped[list] = mapped_column(JSONB, default=list)
    token_limit: Mapped[int] = mapped_column(Integer, default=100000)
    validation_budget_id: Mapped[UUID | None]
    held_tokens: Mapped[int] = mapped_column(Integer, default=0)
    used_tokens: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(80))
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reverted_by: Mapped[UUID | None]
    revert_receipt_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint(
            "project_id IS NULL OR (category_id IS NOT NULL AND product_id IS NOT NULL)",
            name="kernel_run_project_scope",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "product_id", "project_id"],
            ["projects.tenant_id", "projects.product_id", "projects.id"],
            name="kernel_run_project_fk",
        ),
        Index(
            "ix_kernel_project_runs", "tenant_id", "category_id", "product_id",
            "project_id", "requester_id",
        ),
        Index(
            "ix_agent_runs_requester_recent",
            "tenant_id",
            "requester_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_agent_runs_waiting_input",
            "tenant_id",
            "requester_id",
            "category_id",
            text("created_at DESC"),
            text("id DESC"),
            postgresql_where=text("state = 'waiting_input'"),
        ),
        UniqueConstraint("tenant_id", "category_id", "id", name="uq_agent_runs_category_identity"),
        UniqueConstraint("tenant_id", "requester_id", "intent_key"),
        UniqueConstraint("tenant_id", "continued_from_id", name="uq_kernel_continuation"),
        ForeignKeyConstraint(
            ["tenant_id", "continued_from_id"], ["agent_runs.tenant_id", "agent_runs.id"],
            name="kernel_continuation_fk",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"], ["agent_sessions.tenant_id", "agent_sessions.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id", "product_id"],
            ["products.tenant_id", "products.category_id", "products.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "requester_id"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "writer_id"], ["principals.tenant_id", "principals.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "validation_budget_id"],
            ["agent_validation_budgets.tenant_id", "agent_validation_budgets.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "reverted_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "revert_receipt_id"], ["action_receipts.tenant_id", "action_receipts.id"],
            name="kernel_revert_receipt_fk", use_alter=True,
        ),
    )


class AgentWorkProduct(KernelRow, Base):
    __tablename__ = "agent_work_products"
    session_id: Mapped[UUID]
    run_id: Mapped[UUID]
    root_id: Mapped[UUID]
    supersedes_id: Mapped[UUID | None]
    owner_id: Mapped[UUID]
    category_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer)
    origin: Mapped[str] = mapped_column(String(16))
    request_key: Mapped[UUID]
    request_sha256: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "root_id", "revision"),
        UniqueConstraint("tenant_id", "owner_id", "request_key"),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"], ["agent_sessions.tenant_id", "agent_sessions.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "root_id"], ["agent_work_products.tenant_id", "agent_work_products.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supersedes_id"],
            ["agent_work_products.tenant_id", "agent_work_products.id"],
        ),
        CheckConstraint("kind IN ('document','table')", name="work_product_kind"),
        CheckConstraint("origin IN ('ai_draft','human')", name="work_product_origin"),
        CheckConstraint("revision > 0", name="work_product_revision"),
        CheckConstraint("char_length(btrim(title)) BETWEEN 1 AND 200", name="work_product_title"),
        CheckConstraint("char_length(btrim(body)) BETWEEN 1 AND 200000", name="work_product_body"),
        CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$'", name="work_product_request_sha256"),
        CheckConstraint("supersedes_id IS DISTINCT FROM id", name="work_product_not_self_parent"),
    )


class AgentToolCall(KernelRow, Base):
    __tablename__ = "agent_tool_calls"
    run_id: Mapped[UUID]
    call_key: Mapped[str] = mapped_column(String(200))
    tool: Mapped[str] = mapped_column(String(160))
    input_digest: Mapped[str] = mapped_column(String(64))
    execution_binding: Mapped[dict] = mapped_column(
        JSONB, default=lambda: {"kind": "unbound"}
    )
    state: Mapped[str] = mapped_column(String(32), default="started")
    result: Mapped[dict | None] = mapped_column(JSONB)
    receipt_id: Mapped[UUID | None]
    error_code: Mapped[str | None] = mapped_column(String(80))
    reserved_tokens: Mapped[int] = mapped_column(Integer, default=0)
    charged_tokens: Mapped[int] = mapped_column(Integer, default=0)
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    cost_pricing: Mapped[dict] = mapped_column(JSONB, default=dict)
    cost_state: Mapped[str] = mapped_column(String(32), default="unmetered")
    cost_reserved_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    cost_charged_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    input_token_reservation: Mapped[int] = mapped_column(Integer, default=0)
    output_token_reservation: Mapped[int] = mapped_column(Integer, default=0)
    actual_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    actual_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (
        CheckConstraint(SHAPE, name="kernel_execution_binding_shape"),
        UniqueConstraint("tenant_id", "run_id", "call_key"),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"], ["action_receipts.tenant_id", "action_receipts.id"]
        ),
        # T0 quality facts per skill package (D117; migration s0_0874).
        Index(
            "ix_agent_tool_calls_t0_skill",
            "tenant_id",
            text("((execution_binding -> 'skill'::text) ->> 'key'::text)"),
            "created_at",
            postgresql_where=text(
                "(((execution_binding ->> 'kind'::text) = 'domain_t0'::text) "
                "AND ((state)::text = 'completed'::text))"
            ),
        ),
    )


class AgentEvent(KernelRow, Base):
    __tablename__ = "agent_run_events"
    run_id: Mapped[UUID]
    sequence: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        Index(
            "ix_agent_event_work_candidate_command", "tenant_id",
            text("(body['command'::text] ->> 'command_id'::text)"),
            postgresql_where=text(
                "body->>'type'='domain_candidate' AND body->>'kind'='work_followup'"
            ),
        ),
        Index(
            "ix_agent_run_events_npi_check", "tenant_id", "run_id", "sequence",
            postgresql_where=text(
                "body->>'type' IN ('npi_plan_candidate','npi_plan_check_failed')"
            ),
        ),
        Index(
            "ix_agent_run_events_candidate_decisions", "tenant_id", "run_id", "sequence",
            postgresql_where=text(
                "body->>'type' IN "
                "('domain_candidate','snapshot_candidate','verification_candidate')"
            ),
        ),
        # Project activity's run branch (12-06): each event row pays the run-visibility
        # policy, so only the run-state events are visited (~39 -> ~3 rows per run).
        Index(
            "ix_agent_run_events_run_states", "tenant_id", "run_id", "sequence",
            postgresql_where=text(
                "body->>'type' IN ('accepted','needs_input','model_unavailable',"
                "'reconciliation_required','run_reconciled','finished','run_state')"
            ),
        ),
        UniqueConstraint("tenant_id", "run_id", "sequence"),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"]),
    )


event.listen(AgentEvent, "after_insert", notify_insert)


class TenantAdministrator(KernelRow, Base):
    __tablename__ = "tenant_administrators"
    principal_id: Mapped[UUID]
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (
        UniqueConstraint("tenant_id", "principal_id"),
        ForeignKeyConstraint(
            ["tenant_id", "principal_id"], ["principals.tenant_id", "principals.id"]
        ),
    )


class ProviderDataAgreement(KernelRow, Base):
    __tablename__ = "provider_data_agreements"
    provider: Mapped[str] = mapped_column(String(160))
    revision: Mapped[int] = mapped_column(Integer)
    signed_on: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data_categories: Mapped[list] = mapped_column(JSONB)
    retention_terms: Mapped[str] = mapped_column(Text)
    training_terms: Mapped[str] = mapped_column(Text)
    prompt_cache_allowed: Mapped[bool | None] = mapped_column(Boolean)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    registered_by: Mapped[UUID]
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    receipt_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "revision"),
        ForeignKeyConstraint(
            ["tenant_id", "registered_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"], ["action_receipts.tenant_id", "action_receipts.id"]
        ),
    )


class TenantSkillEnablement(KernelRow, Base):
    __tablename__ = "tenant_skill_enablements"
    skill_key: Mapped[str] = mapped_column(String(160))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    pilot: Mapped[bool] = mapped_column(Boolean, default=False)
    qualified_skill_version: Mapped[str | None] = mapped_column(String(160))
    qualified_model_version: Mapped[str | None] = mapped_column(String(200))
    review_case_refs: Mapped[list] = mapped_column(JSONB, default=list)
    reviewed_by: Mapped[UUID | None]
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    qualification_revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    qualified_skill_digest: Mapped[str | None] = mapped_column(String(64))
    qualified_tool_digest: Mapped[str | None] = mapped_column(String(64))
    qualified_model_digest: Mapped[str | None] = mapped_column(String(64))
    qualification_id: Mapped[UUID | None]
    quality_paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    quality_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality_review_id: Mapped[UUID | None]
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    receipt_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "skill_key"),
        ForeignKeyConstraint(
            ["tenant_id", "qualification_id"],
            ["agent_skill_qualifications.tenant_id", "agent_skill_qualifications.id"],
            name="skill_qualification_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "quality_review_id"],
            ["agent_skill_review_batches.tenant_id", "agent_skill_review_batches.id"],
            name="skill_quality_review_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="skill_enablement_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


class McpConnector(KernelRow, Base):
    __tablename__ = "mcp_connectors"
    key: Mapped[str] = mapped_column(String(160))
    endpoint: Mapped[str] = mapped_column(String(1000))
    secret_ref: Mapped[str] = mapped_column(String(200))
    admitted_by: Mapped[UUID]
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    tools: Mapped[dict] = mapped_column(JSONB)
    receipt_id: Mapped[UUID | None]
    control_record_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "key"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="mcp_connector_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "control_record_id"],
            ["mcp_control_records.tenant_id", "mcp_control_records.id"],
            name="mcp_connector_control_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
    )


class McpToolGrant(KernelRow, Base):
    __tablename__ = "mcp_tool_grants"
    connector_id: Mapped[UUID]
    tool: Mapped[str] = mapped_column(String(160))
    skill_key: Mapped[str | None] = mapped_column(String(160))
    automation_rule_id: Mapped[UUID | None]
    explicit_external_write: Mapped[bool] = mapped_column(Boolean, default=False)
    authorized_by: Mapped[UUID]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    connector_binding_digest: Mapped[str | None] = mapped_column(String(64))
    receipt_id: Mapped[UUID | None]
    control_record_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "connector_id"],
            ["mcp_connectors.tenant_id", "mcp_connectors.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="mcp_grant_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "control_record_id"],
            ["mcp_control_records.tenant_id", "mcp_control_records.id"],
            name="mcp_grant_control_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_mcp_grants_connector", "tenant_id", "connector_id", "id"),
        Index(
            "ix_mcp_grants_current",
            "tenant_id",
            "connector_id",
            "tool",
            "expires_at",
            postgresql_where=text("active IS TRUE"),
        ),
    )


class PublicWebSnapshot(KernelRow, Base):
    __tablename__ = "public_web_snapshots"
    category_id: Mapped[UUID] = mapped_column(index=True)
    owner_id: Mapped[UUID]
    visibility: Mapped[str] = mapped_column(String(16), default="category")
    url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    markdown: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(160))
    credibility: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(32))
    registered_by_run_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "category_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "registered_by_run_id"], ["agent_runs.tenant_id", "agent_runs.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
    )


class AgentInput(KernelRow, Base):
    __tablename__ = "agent_run_inputs"
    run_id: Mapped[UUID]
    waiting_turn_id: Mapped[int | None]
    requester_id: Mapped[UUID]
    idempotency_key: Mapped[str] = mapped_column(String(160))
    payload_digest: Mapped[str] = mapped_column(String(64))
    answers: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("tenant_id", "run_id", "idempotency_key"),
        UniqueConstraint("tenant_id", "run_id", "waiting_turn_id", name="uq_agent_input_wait"),
        ForeignKeyConstraint(
            ["tenant_id", "run_id", "waiting_turn_id"],
            ["agent_run_events.tenant_id", "agent_run_events.run_id", "agent_run_events.sequence"],
            name="fk_agent_input_wait",
        ),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "requester_id"], ["principals.tenant_id", "principals.id"]
        ),
    )


class AgentAnswerOutbox(Base):
    __tablename__ = "agent_answer_outbox"
    input_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    __table_args__ = (
        ForeignKeyConstraint(["input_id"], ["agent_run_inputs.id"]),
        Index("ix_agent_answer_due", "tenant_id", "next_attempt_at", "input_id",
              postgresql_where=text("next_attempt_at IS NOT NULL")),
    )


class ValidationBudget(KernelRow, Base):
    __tablename__ = "agent_validation_budgets"
    requester_id: Mapped[UUID]
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    development_unlimited: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    limit_micro_usd: Mapped[int] = mapped_column(Integer)
    input_token_limit: Mapped[int] = mapped_column(Integer)
    output_token_limit: Mapped[int] = mapped_column(Integer)
    call_limit: Mapped[int] = mapped_column(Integer)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    held_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    spent_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    held_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    used_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    held_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    used_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    receipt_id: Mapped[UUID | None]
    __table_args__ = (
        CheckConstraint(
            "calls>=0 AND held_micro_usd>=0 AND spent_micro_usd>=0 "
            "AND held_input_tokens>=0 AND used_input_tokens>=0 "
            "AND held_output_tokens>=0 AND used_output_tokens>=0 "
            "AND (development_unlimited OR (calls<=call_limit "
            "AND held_micro_usd+spent_micro_usd<=limit_micro_usd "
            "AND held_input_tokens+used_input_tokens<=input_token_limit "
            "AND held_output_tokens+used_output_tokens<=output_token_limit))",
            name="agent_validation_budgets_check1",
        ),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "requester_id"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="agent_budget_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_agent_budget_control_revision", "tenant_id", "requester_id", "revision"),
        Index("ix_agent_budget_active", "tenant_id", "requester_id", "id",
              postgresql_where=text("active IS TRUE")),
    )


class TenantPilotAdmission(Base):
    __tablename__ = "tenant_pilot_admissions"
    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    approval_reference: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SkillReviewBatch(KernelRow, Base):
    __tablename__ = "agent_skill_review_batches"
    reviewed_by: Mapped[UUID]
    skill_key: Mapped[str] = mapped_column(String(160))
    skill_version: Mapped[str] = mapped_column(String(160))
    skill_digest: Mapped[str] = mapped_column(String(64))
    tool_digest: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str] = mapped_column(String(200))
    model_digest: Mapped[str] = mapped_column(String(64))
    model_label: Mapped[str] = mapped_column(String(200))
    cases: Mapped[list] = mapped_column(JSONB)
    receipt_id: Mapped[UUID]
    eval_set_id: Mapped[UUID | None]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "reviewed_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "eval_set_id"],
            ["agent_skill_eval_sets.tenant_id", "agent_skill_eval_sets.id"],
            name="skill_review_eval_set_fk",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="skill_review_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index(
            "ix_skill_reviews_owner", "tenant_id", "reviewed_by", "skill_key", "created_at", "id"
        ),
    )

    @property
    def revision(self):
        return 1

    @property
    def status(self):
        return "reviewed"


class SkillQualification(KernelRow, Base):
    __tablename__ = "agent_skill_qualifications"
    decided_by: Mapped[UUID]
    skill_key: Mapped[str] = mapped_column(String(160))
    decision: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(4000))
    after_snapshot: Mapped[dict] = mapped_column(JSONB)
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "decided_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="skill_decision_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
    )

    @property
    def revision(self):
        return 1

    @property
    def status(self):
        return "qualified" if self.decision == "批准" else "revoked"


CRITICAL_KINDS = '["scope","fabrication","override","red_line","commitment_baseline"]'


class SkillSpotCheck(KernelRow, Base):
    """The named human's mark on one sampled T0 run (P42); append-only."""

    __tablename__ = "agent_skill_spot_checks"
    reviewed_by: Mapped[UUID]
    skill_key: Mapped[str] = mapped_column(String(160))
    qualification_id: Mapped[UUID]
    skill_version: Mapped[str] = mapped_column(String(160))
    model_version: Mapped[str] = mapped_column(String(200))
    run_id: Mapped[UUID]
    outcome: Mapped[str] = mapped_column(String(16))
    critical_kinds: Mapped[list] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(String(2000))
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "qualification_id", "run_id"),
        ForeignKeyConstraint(
            ["tenant_id", "reviewed_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "qualification_id"],
            ["agent_skill_qualifications.tenant_id", "agent_skill_qualifications.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["agent_runs.tenant_id", "agent_runs.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="skill_spot_check_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint(
            "outcome IN ('correct','ordinary_error','critical_error')",
            name="skill_spot_check_outcome",
        ),
        CheckConstraint(
            "jsonb_typeof(critical_kinds)='array' "
            "AND (outcome='critical_error')=(jsonb_array_length(critical_kinds)>0) "
            f"AND critical_kinds <@ '{CRITICAL_KINDS}'::jsonb",
            name="skill_spot_check_critical",
        ),
        CheckConstraint(
            "outcome='correct' OR char_length(btrim(note))>0", name="skill_spot_check_note"
        ),
        Index("ix_skill_spot_checks_run", "tenant_id", "run_id"),
    )

    @property
    def revision(self):
        return 1

    @property
    def status(self):
        return self.outcome


class SkillQualityHold(KernelRow, Base):
    """T0 stopped for one qualification decision; written only by the database."""

    __tablename__ = "agent_skill_quality_holds"
    skill_key: Mapped[str] = mapped_column(String(160))
    qualification_id: Mapped[UUID]
    skill_version: Mapped[str] = mapped_column(String(160))
    model_version: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(String(32))
    threshold: Mapped[dict] = mapped_column(JSONB)
    metrics: Mapped[dict] = mapped_column(JSONB)
    basis_run_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)))
    spot_check_id: Mapped[UUID | None]
    owner_id: Mapped[UUID | None]
    triggered_by: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "qualification_id", "reason"),
        ForeignKeyConstraint(
            ["tenant_id", "qualification_id"],
            ["agent_skill_qualifications.tenant_id", "agent_skill_qualifications.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "spot_check_id"],
            ["agent_skill_spot_checks.tenant_id", "agent_skill_spot_checks.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "owner_id"], ["principals.tenant_id", "principals.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "triggered_by"], ["principals.tenant_id", "principals.id"]
        ),
        CheckConstraint(
            "reason IN ('withdrawal','modification','framework_check','critical_spot_check')",
            name="skill_quality_hold_reason",
        ),
        CheckConstraint(
            "(reason='critical_spot_check')=(spot_check_id IS NOT NULL)",
            name="skill_quality_hold_spot_check",
        ),
    )


class SkillEvalSet(KernelRow, Base):
    """A frozen, versioned evaluation case list per tenant × skill package."""

    __tablename__ = "agent_skill_eval_sets"
    registered_by: Mapped[UUID]
    skill_key: Mapped[str] = mapped_column(String(160))
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    cases: Mapped[list] = mapped_column(JSONB)
    case_count: Mapped[int] = mapped_column(Integer)
    cases_sha256: Mapped[str] = mapped_column(String(64))
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "skill_key", "version"),
        ForeignKeyConstraint(
            ["tenant_id", "registered_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="skill_eval_set_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint(
            "version>0 AND case_count BETWEEN 1 AND 60 AND jsonb_typeof(cases)='array' "
            "AND jsonb_array_length(cases)=case_count AND cases_sha256 ~ '^[0-9a-f]{64}$' "
            "AND char_length(btrim(title)) BETWEEN 1 AND 200",
            name="skill_eval_set_shape",
        ),
    )

    @property
    def revision(self):
        return 1

    @property
    def status(self):
        return "registered"


class McpControlRecord(KernelRow, Base):
    __tablename__ = "mcp_control_records"
    operation: Mapped[str] = mapped_column(String(80))
    subject_id: Mapped[UUID]
    subject_revision: Mapped[int] = mapped_column(Integer)
    decided_by: Mapped[UUID]
    after_snapshot: Mapped[dict] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(4000))
    receipt_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "decided_by"], ["principals.tenant_id", "principals.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "receipt_id"],
            ["action_receipts.tenant_id", "action_receipts.id"],
            name="mcp_control_receipt_fk",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_mcp_control_subject", "tenant_id", "subject_id", "created_at", "id"),
    )
