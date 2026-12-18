"""Explicit project activity subjects and minimal display projections.

This is a read catalogue, not an ACL or a writer. The query owner must retain
ordinary subject RLS and verify the actual Receipt/Outbox group. Each command's
primary receipt subject appears once; Current, capture and child rows do not.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from sqlalchemy import SQLColumnExpression, and_, case, exists, func, literal, or_, select

from pdos_next.core import models as registered_models  # noqa: F401
from pdos_next.domain.builds.configurations.models import (
    BomRevision,
    EngineeringConfiguration,
    ProcessRevision,
)
from pdos_next.domain.builds.execution.models import ActualConfiguration, BuildLot, SampleAllocation
from pdos_next.domain.builds.models import (
    Build,
    BuildKitConfirmation,
    BuildLifecycleDecision,
    BuildReadiness,
)
from pdos_next.domain.builds.operational_facts.models import BuildOperationalFact
from pdos_next.domain.builds.professional_authority.models import ProfessionalFact
from pdos_next.domain.builds.sample_handoff.models import SampleReadinessFact
from pdos_next.domain.builds.start.models import BuildAuthorizationDecision, BuildStart
from pdos_next.domain.builds.test_resources.models import TestResourceFact
from pdos_next.domain.categories.preproject.models import ProposalDecision
from pdos_next.domain.categories.products.freeze_models import DefinitionSignoff
from pdos_next.domain.change.controlled_store import ChangePolicyFact, ChangeSelectionFact
from pdos_next.domain.change.coverage.models import ChangeCoverageFact
from pdos_next.domain.change.execution.models import ChangeRequestVersion
from pdos_next.domain.delivery.certificates.models import CertificateVersion
from pdos_next.domain.manufacturing.baseline.models import PreparationVersion
from pdos_next.domain.manufacturing.baseline.publication_models import (
    ManufacturingBaselinePublication,
)
from pdos_next.domain.manufacturing.cost_execution.models import CostEstimate, CostInputSnapshot
from pdos_next.domain.manufacturing.external_handoff.models import (
    ExternalHandoffAuthorization,
    ExternalReceipt,
)
from pdos_next.domain.manufacturing.release.exceptions.models import ReleaseExceptionDecision
from pdos_next.domain.manufacturing.release.models import (
    ReleaseDecision,
    ReleaseDisposition,
    ReleasePackage,
)
from pdos_next.domain.manufacturing.release.policy_models import ReleasePolicyFact
from pdos_next.domain.manufacturing.supply_commitments.models import SupplyCommitmentVersion
from pdos_next.domain.manufacturing.supply_execution.models import KitProjection, SupplySnapshot
from pdos_next.domain.manufacturing.trials.native_models import (
    NativePilotObservation,
    NativePilotRun,
)
from pdos_next.domain.projects.external_wait.models import ExternalWaitVersion
from pdos_next.domain.projects.governance.models import GovernanceEvent
from pdos_next.domain.projects.models import PlanProposal, PlanRevision, Project
from pdos_next.domain.projects.work.change_models import WorkChange
from pdos_next.domain.projects.work.models import (
    ProjectStatusUpdate,
    ProjectStatusWithdrawal,
    WorkTaskVersion,
)
from pdos_next.domain.quality.capa.fact_storage_models import (
    NamedReviewRecord,
    ObservationFact,
    RuleFact,
)
from pdos_next.domain.quality.capa.verification.models import (
    CapaVerificationEvidence,
    RemediationLinkRecord,
)
from pdos_next.domain.quality.execution.models import QualityIssueVersion, QualityPolicyFact
from pdos_next.domain.verification.execution.models import VerificationPreparation
from pdos_next.domain.verification.handoff.models import ActualMethodBatch
from pdos_next.domain.verification.launch.models import VerificationRunVersion
from pdos_next.domain.verification.preparation.models import FormalVerificationRequest
from pdos_next.domain.verification.results.models import TestResultProjection

SQLExpr = SQLColumnExpression[Any]


@dataclass(frozen=True)
class ActivitySource:
    model: type
    subject_kind: str
    operations: tuple[str, ...]
    view: str
    label: str
    # Called as predicate(source, tenant_id, product_id, project_id), using the
    # same unaliased model as columns/subject_id. None means model.project_id.
    project_predicate: Callable | None = None
    product_column: SQLExpr | None = None
    subject_id: SQLExpr | None = None
    subject_revision: SQLExpr | None = None
    columns: dict[str, SQLExpr] = field(default_factory=dict)
    on_behalf_of: SQLExpr | None = None

    def __post_init__(self):
        object.__setattr__(self, "columns", MappingProxyType(dict(self.columns)))


def _build_readiness_project(source, tenant_id, product_id, project_id):
    return exists(
        select(literal(1))
        .select_from(Build)
        .where(
            Build.tenant_id == tenant_id,
            Build.product_id == product_id,
            Build.project_id == project_id,
            Build.id == source.model.build_id,
            Build.revision == source.model.build_revision,
        )
        .correlate(source.model, registered_models.Project)
    )


def _configuration_project(source, tenant_id, product_id, project_id):
    model = source.model
    planned_id, actual_id, actual_revision = (
        (
            Build.engineering_configuration_id,
            ActualConfiguration.actual_engineering_configuration_id,
            ActualConfiguration.actual_engineering_revision,
        )
        if model is EngineeringConfiguration
        else (
            Build.manufacturing_configuration_id,
            ActualConfiguration.actual_manufacturing_configuration_id,
            ActualConfiguration.actual_manufacturing_revision,
        )
    )
    planned = exists(
        select(literal(1))
        .select_from(Build)
        .where(
            Build.tenant_id == tenant_id,
            Build.product_id == product_id,
            Build.project_id == project_id,
            planned_id == model.id,
        )
        .correlate(model, registered_models.Project)
    )
    actual = exists(
        select(literal(1))
        .select_from(ActualConfiguration)
        .where(
            ActualConfiguration.tenant_id == tenant_id,
            ActualConfiguration.product_id == product_id,
            ActualConfiguration.project_id == project_id,
            actual_id == model.id,
            actual_revision == model.revision,
        )
        .correlate(model, registered_models.Project)
    )
    return or_(planned, actual)


def _bom_project(source, tenant_id, product_id, project_id):
    model = source.model
    configuration = and_(
        EngineeringConfiguration.tenant_id == tenant_id,
        EngineeringConfiguration.product_id == product_id,
        EngineeringConfiguration.bom_id == model.id,
        EngineeringConfiguration.bom_revision == model.revision,
    )
    planned = exists(
        select(literal(1))
        .select_from(Build)
        .join(
            EngineeringConfiguration,
            EngineeringConfiguration.id == Build.engineering_configuration_id,
        )
        .where(
            Build.tenant_id == tenant_id,
            Build.product_id == product_id,
            Build.project_id == project_id,
            configuration,
        )
        .correlate(model, registered_models.Project)
    )
    actual = exists(
        select(literal(1))
        .select_from(ActualConfiguration)
        .join(
            EngineeringConfiguration,
            and_(
                EngineeringConfiguration.id
                == ActualConfiguration.actual_engineering_configuration_id,
                EngineeringConfiguration.revision
                == ActualConfiguration.actual_engineering_revision,
            ),
        )
        .where(
            ActualConfiguration.tenant_id == tenant_id,
            ActualConfiguration.product_id == product_id,
            ActualConfiguration.project_id == project_id,
            configuration,
        )
        .correlate(model, registered_models.Project)
    )
    return or_(planned, actual)


def _g0_project(source, tenant_id, product_id, project_id):
    model = source.model
    return and_(
        model.tenant_id == tenant_id,
        model.created_product_id == product_id,
        model.created_project_id == project_id,
        model.outcome == "approved",
        model.receipt_id.is_not(None),
    )


SOURCES = (
    ActivitySource(
        WorkChange, "work_task_change",
        ("work.task.change.propose", "work.task.change.decide"),
        "plan", "具名任务变更",
        columns={"title": WorkChange.body["declaration"]["reason"].astext,
                 "sources": WorkChange.command["payload"]["sources"]},
    ),
    ActivitySource(
        DefinitionSignoff,
        "definition_review",
        ("product.definition.review",),
        "plan",
        "规格专业核对",
        columns={"title": DefinitionSignoff.body["definition"]["title"].astext},
    ),
    ActivitySource(
        DefinitionSignoff,
        "definition_revision",
        ("product.definition.publish",),
        "plan",
        "规格冻结",
        columns={"title": DefinitionSignoff.body["definition"]["title"].astext},
    ),
    # G0's receipt belongs to the Proposal, not the Decision. The Decision has
    # no revision: literal(None) instructs the owner to use the actual receipt's
    # subject_revision, pinned by Decision.receipt_id, never a fabricated 1.
    ActivitySource(
        ProposalDecision,
        "proposal",
        ("proposal.g0.decide",),
        "plan",
        "项目建立依据",
        project_predicate=_g0_project,
        product_column=ProposalDecision.created_product_id,
        subject_id=ProposalDecision.proposal_id,
        subject_revision=literal(None),
        columns={"title": ProposalDecision.creation["project_name"].astext},
        on_behalf_of=ProposalDecision.signer_grant_snapshot["on_behalf_of"].astext,
    ),
    ActivitySource(
        Project,
        "project",
        ("project.close", "project.owner.transfer", "project.sustaining.open"),
        "plan",
        "项目记录",
        project_predicate=lambda source, tenant, product, project: source.model.id == project,
        columns={"title": Project.name},
    ),
    ActivitySource(
        GovernanceEvent,
        "project_governance",
        (
            "work.outcome.bind", "work.stage.condition.resolve", "work.stage.risk.cosign",
            "work.baseline.approve", "work.stage.decide",
        ),
        "plan",
        "阶段与计划决定",
        columns={
            "summary": case(
                (GovernanceEvent.review["condition_resolution"]["action"].astext == "close",
                 "关闭了阶段遗留条件"),
                (GovernanceEvent.review["condition_resolution"]["action"].astext == "waive",
                 "豁免了阶段遗留条件"),
            ),
            "title": func.coalesce(
                GovernanceEvent.review["condition_resolution"]["label"].astext,
                GovernanceEvent.review["stage_name"].astext,
                GovernanceEvent.review["name"].astext,
            ),
        },
        on_behalf_of=GovernanceEvent.review["on_behalf_of"].astext,
    ),
    ActivitySource(PlanProposal, "plan_proposal", ("work.plan.propose",), "plan", "计划候选"),
    ActivitySource(PlanRevision, "plan_revision", ("work.plan.apply",), "plan", "应用的计划"),
    ActivitySource(
        BomRevision,
        "bom_revision",
        ("engineering.bom.revise",),
        "build",
        "关联BOM记录",
        project_predicate=_bom_project,
        columns={"title": BomRevision.name, "sources": BomRevision.sources},
    ),
    ActivitySource(
        EngineeringConfiguration,
        "engineering_configuration",
        ("engineering.configuration.create",),
        "build",
        "关联工程配置记录",
        project_predicate=_configuration_project,
        columns={
            "title": EngineeringConfiguration.name,
            "sources": EngineeringConfiguration.sources,
        },
    ),
    ActivitySource(
        ProcessRevision,
        "process_revision",
        ("npi.process.revise",),
        "build",
        "关联制造配置记录",
        project_predicate=_configuration_project,
        columns={"title": ProcessRevision.name, "sources": ProcessRevision.sources},
    ),
    ActivitySource(
        Build, "build", ("build.create",), "build", "试制计划", columns={"title": Build.name}
    ),
    ActivitySource(
        BuildReadiness,
        "build_readiness",
        ("build.readiness.compute",),
        "build",
        "准备条件计算",
        project_predicate=_build_readiness_project,
    ),
    ActivitySource(
        BuildAuthorizationDecision,
        "build_authorization",
        ("build.engineering.authorize", "build.manufacturing.authorize"),
        "start",
        "专业开工决定",
        columns={"sources": BuildAuthorizationDecision.sources},
    ),
    ActivitySource(
        BuildKitConfirmation,
        "build_kit_confirmation",
        ("build.kit.confirm",),
        "execution",
        "齐套确认",
        columns={
            "title": select(Build.name).where(
                Build.tenant_id == BuildKitConfirmation.tenant_id,
                Build.product_id == BuildKitConfirmation.product_id,
                Build.project_id == BuildKitConfirmation.project_id,
                Build.id == BuildKitConfirmation.build_id,
            ).scalar_subquery(),
        },
    ),
    ActivitySource(
        BuildLifecycleDecision,
        "build_lifecycle_decision",
        ("build.end", "build.deviation.accept"),
        "execution",
        "试制执行决定",
        columns={
            "title": select(Build.name).where(
                Build.tenant_id == BuildLifecycleDecision.tenant_id,
                Build.product_id == BuildLifecycleDecision.product_id,
                Build.project_id == BuildLifecycleDecision.project_id,
                Build.id == BuildLifecycleDecision.build_id,
            ).scalar_subquery(),
            "summary": case(
                (BuildLifecycleDecision.status == "completed", "完成了本轮试制"),
                (BuildLifecycleDecision.status == "cancelled", "取消了本轮试制"),
            ),
        },
    ),
    ActivitySource(
        BuildStart,
        "build_start",
        ("build.start",),
        "start",
        "实际开工记录",
        columns={
            "sources": BuildStart.sources,
            "occurred_at": BuildStart.occurred_at,
            "original_timezone": BuildStart.occurred_timezone,
        },
    ),
    ActivitySource(
        BuildOperationalFact,
        "build_operational_fact",
        ("build.operational_facts.import",),
        "start",
        "受控执行事实",
        columns={"sources": BuildOperationalFact.sources},
    ),
    ActivitySource(
        ActualConfiguration,
        "actual_configuration",
        ("build.configuration.actual.record",),
        "execution",
        "实际配置记录",
        columns={
            "sources": ActualConfiguration.sources,
            "occurred_at": ActualConfiguration.observed_at,
        },
    ),
    ActivitySource(
        BuildLot,
        "build_lot",
        ("build.output.record",),
        "execution",
        "实际产出批次",
        columns={
            "title": BuildLot.lot_label,
            "sources": BuildLot.sources,
            "occurred_at": BuildLot.occurred_at,
        },
    ),
    ActivitySource(
        SampleAllocation,
        "sample_allocation",
        ("build.sample.allocate",),
        "execution",
        "样件分配记录",
        columns={"sources": SampleAllocation.sources},
    ),
    ActivitySource(
        SampleReadinessFact,
        "sample_readiness_fact",
        ("build.sample.readiness.record",),
        "handoff",
        "样件就绪记录",
        columns={
            "sources": SampleReadinessFact.sources,
            "occurred_at": SampleReadinessFact.occurred_at,
            "original_timezone": SampleReadinessFact.occurred_timezone,
        },
    ),
    ActivitySource(
        SupplySnapshot,
        "supply_snapshot",
        ("supply.snapshot.record",),
        "supply",
        "供给快照",
        columns={"sources": SupplySnapshot.sources},
    ),
    ActivitySource(
        KitProjection, "supply_coverage", ("supply.kit.compute",), "supply", "齐套计算记录"
    ),
    ActivitySource(
        SupplyCommitmentVersion,
        "supply_commitment",
        ("supply.commitment.record",),
        "supply",
        "供方承诺登记",
        columns={
            "title": SupplyCommitmentVersion.body["supplier_ref"].astext,
            "sources": SupplyCommitmentVersion.sources,
        },
    ),
    ActivitySource(
        CostInputSnapshot,
        "cost_inputs",
        ("cost.inputs.record",),
        "cost",
        "成本输入快照",
        columns={"sources": CostInputSnapshot.sources},
    ),
    ActivitySource(
        CostEstimate, "cost_estimate", ("cost.estimate.compute",), "cost", "成本计算记录"
    ),
    ActivitySource(
        VerificationPreparation,
        "verification_preparation",
        ("verification.preparation.record",),
        "verification",
        "验证准备记录",
        columns={"sources": VerificationPreparation.sources},
    ),
    ActivitySource(
        FormalVerificationRequest,
        "verification_request",
        (
            "verification.request.create",
            "verification.method.prepare",
            "verification.schedule.propose",
        ),
        "professional",
        "验证请求及方法记录",
        columns={
            "title": FormalVerificationRequest.request_snapshot["title"].astext,
            "sources": FormalVerificationRequest.sources,
        },
    ),
    ActivitySource(
        FormalVerificationRequest,
        "verification_request",
        (
            "verification.handoff.offer",
            "verification.handoff.accept",
            "verification.handoff.return",
        ),
        "handoff",
        "验证交接记录",
        columns={
            "title": FormalVerificationRequest.request_snapshot["title"].astext,
            "sources": FormalVerificationRequest.sources,
        },
    ),
    ActivitySource(
        ActualMethodBatch,
        "verification_actual_method",
        ("verification.actual_method.prepare",),
        "handoff",
        "实际方法核对",
        columns={"sources": ActualMethodBatch.sources},
    ),
    ActivitySource(
        VerificationRunVersion,
        "test_run",
        (
            "test.run.plan",
            "test.run.start",
            "test.run.void",
        ),
        "launch",
        "测试计划与开测记录",
        columns={"sources": VerificationRunVersion.sources},
    ),
    ActivitySource(
        VerificationRunVersion,
        "test_run",
        (
            "test.results.import",
            "test.run.review",
            "test.disposition.decide",
        ),
        "results",
        "测试结果与处置记录",
        columns={"sources": VerificationRunVersion.sources},
    ),
    ActivitySource(
        TestResultProjection,
        "test_result_projection",
        ("test.result.compute",),
        "results",
        "结果计算记录",
        columns={"sources": TestResultProjection.sources},
    ),
    ActivitySource(
        TestResourceFact,
        "test_resource_fact",
        ("test.resources.import",),
        "launch",
        "受控测试资源事实",
        columns={"sources": TestResourceFact.sources},
    ),
    ActivitySource(
        QualityIssueVersion,
        "quality_issue",
        (
            "quality.issue.create",
            "quality.issue.from_feedback",
            "quality.issue.merge",
            "quality.issue.triage",
            "quality.issue.containment.record",
            "quality.capa.draft",
            "quality.issue.root_cause.decide",
            "quality.capa.actions.complete",
            "quality.capa.action.reassign",
            "quality.issue.close_no_action",
            "quality.issue.recheck",
        ),
        "quality",
        "问题及整改记录",
        columns={
            "title": QualityIssueVersion.issue_snapshot["title"].astext,
            "sources": QualityIssueVersion.sources,
        },
    ),
    ActivitySource(
        RemediationLinkRecord,
        "capa_remediation_link",
        ("quality.capa.followup.link",),
        "quality",
        "整改输出回链",
        columns={"sources": RemediationLinkRecord.sources},
    ),
    ActivitySource(
        CapaVerificationEvidence,
        "capa_verification_candidate",
        ("quality.capa.verification.candidate.record",),
        "quality",
        "整改有效性候选",
        columns={"sources": CapaVerificationEvidence.sources},
    ),
    ActivitySource(
        RuleFact,
        "capa_verification_rule",
        ("quality.capa.verification.rule.import",),
        "quality",
        "受控整改验证规则",
        columns={"sources": RuleFact.sources},
    ),
    ActivitySource(
        ObservationFact,
        "capa_observation",
        ("quality.capa.observation.record",),
        "quality",
        "整改观察记录",
        columns={"sources": ObservationFact.sources},
    ),
    ActivitySource(
        NamedReviewRecord,
        "capa_named_verification_review",
        ("quality.capa.verification.review",),
        "quality",
        "整改有效性具名核对",
        columns={"sources": NamedReviewRecord.sources},
    ),
    ActivitySource(
        QualityPolicyFact,
        "quality_policy_fact",
        ("quality.policy.import",),
        "quality",
        "受控质量政策记录",
        columns={"sources": QualityPolicyFact.sources},
    ),
    ActivitySource(
        ProfessionalFact,
        "professional_authority_fact",
        ("professional.authority.import",),
        "professional",
        "受控专业事实登记",
        columns={"sources": ProfessionalFact.sources},
    ),
    ActivitySource(
        ChangeRequestVersion,
        "change_request",
        (
            "change.request.create",
            "change.impact.compute",
            "change.order.prepare",
            "change.order.approve",
            "change.implementation.record",
            "change.effectivity.record",
            "change.verification.record",
            "change.close",
            "change.request.withdraw",
            "change.order.void",
            "change.order.reassess",
            "change.order.renew",
            "change.order.rescope",
            "change.verification.retry",
        ),
        "quality",
        "变更记录",
        columns={
            "title": ChangeRequestVersion.request_snapshot["title"].astext,
            "sources": ChangeRequestVersion.sources,
        },
    ),
    ActivitySource(
        ChangePolicyFact,
        "change_policy_fact",
        ("change.policy.import",),
        "quality",
        "受控变更政策",
        columns={"sources": ChangePolicyFact.sources},
    ),
    ActivitySource(
        ChangeCoverageFact,
        "change_coverage_fact",
        ("change.coverage.import",),
        "quality",
        "受控变更覆盖事实",
        columns={"sources": ChangeCoverageFact.sources},
    ),
    ActivitySource(
        ChangeSelectionFact,
        "change_selection_fact",
        ("change.selection.decide",),
        "quality",
        "变更选定范围决定",
        columns={"sources": ChangeSelectionFact.sources},
    ),
    ActivitySource(
        PreparationVersion,
        "work_instruction",
        ("npi.work_instruction.record",),
        "build",
        "作业指导记录",
        columns={"title": PreparationVersion.title, "sources": PreparationVersion.sources},
    ),
    ActivitySource(
        PreparationVersion,
        "control_plan",
        ("npi.control_plan.record",),
        "build",
        "控制计划记录",
        columns={"title": PreparationVersion.title, "sources": PreparationVersion.sources},
    ),
    ActivitySource(
        PreparationVersion,
        "manufacturing_baseline",
        ("npi.manufacturing_baseline.record",),
        "build",
        "制造准备基线记录",
        columns={"title": PreparationVersion.title, "sources": PreparationVersion.sources},
    ),
    ActivitySource(
        ManufacturingBaselinePublication,
        "manufacturing_publication",
        ("npi.manufacturing_baseline.publish",),
        "build",
        "制造发布记录",
        columns={"sources": ManufacturingBaselinePublication.sources},
    ),
    ActivitySource(
        NativePilotRun,
        "pilot_run",
        ("npi.pilot.create",),
        "build",
        "试产建立记录",
        columns={"sources": NativePilotRun.sources},
    ),
    ActivitySource(
        NativePilotObservation,
        "pilot_observation",
        ("npi.pilot.result.record",),
        "build",
        "试产原值记录",
        columns={"sources": NativePilotObservation.sources},
    ),
    ActivitySource(
        ReleasePackage,
        "release_package",
        ("release.package.assemble",),
        "build",
        "固定发布包",
        columns={"sources": ReleasePackage.sources},
    ),
    ActivitySource(
        ReleaseDisposition,
        "release_disposition",
        ("release.lifecycle.record",),
        "packages",
        "撤回或退役记录",
        subject_revision=literal(ReleaseDisposition.revision),
        columns={
            "summary": case(
                {"withdrawn": "撤回了", "retired": "退役了"}, value=ReleaseDisposition.status,
            ) + case(
                {
                    "release_package": "发布包",
                    "release_decision": "放行决定",
                    "manufacturing_baseline": "制造准备基线",
                    "manufacturing_publication": "制造发布记录",
                },
                value=ReleaseDisposition.target_kind,
            ),
        },
    ),
    ActivitySource(
        CertificateVersion,
        "product_certificate",
        ("certificate.record",),
        "packages",
        "市场证书",
        columns={
            "title": func.concat_ws(
                " · ", CertificateVersion.market, CertificateVersion.scheme,
                CertificateVersion.body["certificate_number"].astext,
            ),
            "sources": CertificateVersion.sources,
        },
    ),
    ActivitySource(
        ReleaseDecision,
        "release_decision",
        ("release.engineering.approve", "release.manufacturing.approve"),
        "build",
        "专业放行决定",
        columns={"sources": ReleaseDecision.sources},
    ),
    ActivitySource(
        ReleaseExceptionDecision,
        "release_exception",
        ("release.exception.decide", "release.exception.withdraw"),
        "build",
        "有限例外决定",
        columns={"sources": ReleaseExceptionDecision.sources},
    ),
    ActivitySource(
        ReleasePolicyFact,
        "release_policy_fact",
        ("release.policy.import",),
        "build",
        "受控发布政策",
        columns={"sources": ReleasePolicyFact.sources},
    ),
    ActivitySource(
        ExternalHandoffAuthorization,
        "external_handoff",
        ("integration.handoff.authorize",),
        "build",
        "固定外部移交授权",
        columns={"sources": ExternalHandoffAuthorization.sources},
    ),
    ActivitySource(
        ExternalReceipt,
        "external_receipt",
        ("integration.receipt.record",),
        "build",
        "外部结果回执",
        columns={"sources": ExternalReceipt.sources, "occurred_at": ExternalReceipt.occurred_at},
    ),
    ActivitySource(
        ExternalWaitVersion,
        "external_wait",
        ("work.external_wait.record",),
        "plan",
        "外部等待登记",
        columns={
            "title": ExternalWaitVersion.body["title"].astext,
            "sources": ExternalWaitVersion.sources,
        },
    ),
    ActivitySource(
        WorkTaskVersion,
        "work_task",
        (
            "work.task.create",
            "work.task.assign",
            "work.task.revise",
            "work.task.accept",
            "work.task.start",
            "work.task.submit",
            "work.task.review",
        ),
        "plan",
        "项目行动记录",
        on_behalf_of=case((
            WorkTaskVersion.operation == "work.task.review",
            WorkTaskVersion.body["review"]["on_behalf_of"].astext,
        )),
        columns={
            "title": WorkTaskVersion.body["title"].astext,
            "sources": WorkTaskVersion.sources,
            **{
                key: case(
                    (
                        WorkTaskVersion.operation == "work.task.start",
                        WorkTaskVersion.body["actual_start"][field].astext,
                    ),
                    (
                        WorkTaskVersion.operation == "work.task.submit",
                        WorkTaskVersion.body["submission"]["time"][field].astext,
                    ),
                    (
                        WorkTaskVersion.operation == "work.task.review",
                        WorkTaskVersion.body["review"]["time"][field].astext,
                    ),
                )
                for key, field in (
                    ("occurred_at", "actual_at"),
                    ("original_timezone", "original_timezone"),
                )
            },
        },
    ),
    ActivitySource(
        ProjectStatusUpdate,
        "project_status_update",
        ("work.status_update.create",),
        "plan",
        "具名项目周报",
        columns={
            "summary": ProjectStatusUpdate.fact_summary,
            "next_steps": ProjectStatusUpdate.next_steps,
            "task_refs": ProjectStatusUpdate.task_refs,
            "sources": ProjectStatusUpdate.sources,
        },
    ),
    ActivitySource(
        ProjectStatusWithdrawal,
        "project_status_withdrawal",
        ("work.status_update.withdraw",),
        "plan",
        "项目周报撤回",
        subject_revision=literal(1),
        columns={"summary": ProjectStatusWithdrawal.reason},
    ),
)


OPERATION_LABELS = MappingProxyType(
    {
        "product.definition.review": "核对了规格",
        "product.definition.publish": "冻结了规格",
        "work.external_wait.record": "登记了外部等待",
        "supply.commitment.record": "登记了供应商承诺",
        "proposal.g0.decide": "批准立项",
        "project.close": "关闭了项目",
        "project.owner.transfer": "移交了项目负责人职责",
        "project.sustaining.open": "开启了售后持续工程",
        "work.outcome.bind": "为阶段成果指定了证据",
        "work.stage.condition.resolve": "处理了阶段遗留条件",
        "work.stage.risk.cosign": "会签了阶段风险",
        "work.baseline.approve": "批准了计划基线",
        "work.stage.decide": "作出了阶段决定",
        "change.request.withdraw": "撤回了变更请求",
        "change.order.void": "作废了变更单",
        "change.order.reassess": "将变更单退回重评",
        "change.order.renew": "重新送审了变更单",
        "change.order.rescope": "缩小了变更单的生效范围",
        "change.verification.retry": "重新发起了变更验证",
        "quality.capa.action.reassign": "改派了整改措施负责人",
        "quality.issue.close_no_action": "按无需措施关闭了问题",
        "quality.issue.recheck": "重新核对了质量问题",
        "build.deviation.accept": "接受了试制实际配置偏差",
        "build.end": "结束了本轮试制",
        "build.kit.confirm": "具名确认了本轮齐套",
        "work.status_update.withdraw": "撤回了项目周报",
        "test.run.void": "作废了本次测试",
        "certificate.record": "登记了市场证书",
        "release.lifecycle.record": "办理了撤回或退役",
        "work.plan.propose": "起草了计划",
        "work.plan.apply": "采用了计划",
        "engineering.bom.revise": "关联了 BOM 版本",
        "engineering.configuration.create": "关联了工程配置",
        "npi.process.revise": "关联了制造配置",
        "build.create": "安排了试制",
        "build.readiness.compute": "计算了开工条件",
        "build.engineering.authorize": "工程批准开工",
        "build.manufacturing.authorize": "制造批准开工",
        "build.start": "试制开工",
        "build.operational_facts.import": "导入了生产执行数据",
        "build.configuration.actual.record": "记录了实际配置",
        "build.output.record": "记录了产出批次",
        "build.sample.allocate": "分配了样件",
        "build.sample.readiness.record": "确认样件就绪",
        "supply.snapshot.record": "更新了物料供给",
        "supply.kit.compute": "计算了物料齐套",
        "cost.inputs.record": "更新了成本数据",
        "cost.estimate.compute": "计算了成本",
        "verification.preparation.record": "准备了验证",
        "verification.request.create": "提交了验证请求",
        "verification.method.prepare": "准备了验证方法",
        "verification.schedule.propose": "提议了验证时间",
        "verification.actual_method.prepare": "确认了实际验证方法",
        "verification.handoff.offer": "交出样件",
        "verification.handoff.accept": "品质接收样件",
        "verification.handoff.return": "退回样件",
        "test.run.plan": "安排了测试",
        "test.run.start": "开始测试",
        "test.results.import": "导入了测试数据",
        "test.result.compute": "计算了测试结果",
        "test.run.review": "复核了测试",
        "test.disposition.decide": "决定了测试处置",
        "test.resources.import": "导入了测试资源",
        "quality.issue.create": "新建了问题",
        "quality.issue.from_feedback": "从现场反馈新建了问题",
        "quality.issue.merge": "合并了问题",
        "quality.issue.triage": "分诊了问题",
        "quality.issue.containment.record": "记录了遏制措施",
        "quality.capa.draft": "起草了整改",
        "quality.issue.root_cause.decide": "确定了根因",
        "quality.capa.actions.complete": "完成了整改措施",
        "quality.capa.followup.link": "关联了整改结果",
        "quality.capa.verification.candidate.record": "提交了整改效果核对",
        "quality.capa.verification.rule.import": "导入了整改验证规则",
        "quality.capa.observation.record": "记录了整改观察",
        "quality.capa.verification.review": "确认了整改效果",
        "quality.policy.import": "导入了质量规则",
        "professional.authority.import": "导入了专业资料",
        "change.request.create": "提交了变更请求",
        "change.impact.compute": "计算了变更影响",
        "change.order.prepare": "起草了变更单",
        "change.order.approve": "批准了变更",
        "change.implementation.record": "记录了变更实施",
        "change.effectivity.record": "记录了变更生效",
        "change.verification.record": "复核了变更",
        "change.close": "关闭了变更",
        "change.policy.import": "导入了变更规则",
        "change.coverage.import": "导入了变更范围",
        "change.selection.decide": "选定了变更范围",
        "npi.work_instruction.record": "更新了作业指导书",
        "npi.control_plan.record": "更新了控制计划",
        "npi.manufacturing_baseline.record": "保存了制造准备基线",
        "npi.manufacturing_baseline.publish": "发布了制造基线",
        "npi.pilot.create": "安排了试产",
        "npi.pilot.result.record": "记录了试产结果",
        "release.package.assemble": "整理了发布包",
        "release.engineering.approve": "工程批准发布",
        "release.manufacturing.approve": "制造批准发布",
        "release.exception.decide": "批准了例外",
        "release.exception.withdraw": "撤回了例外",
        "release.policy.import": "导入了发布规则",
        "integration.handoff.authorize": "批准外部移交",
        "integration.receipt.record": "记录了外部结果",
        "work.task.create": "新建了任务",
        "work.task.assign": "分派了任务",
        "work.task.revise": "修改了任务",
        "work.task.change.propose": "提出了任务变更",
        "work.task.change.decide": "回复了任务变更",
        "work.task.accept": "接受了任务",
        "work.task.start": "开始任务",
        "work.task.submit": "提交了成果",
        "work.task.review": "验收了成果",
        "work.status_update.create": "发布了项目周报",
    }
)
