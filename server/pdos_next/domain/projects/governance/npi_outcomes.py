"""Evidence for framework outputs comes from actual task and definition facts."""

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from pdos_next.domain.projects.models import ProjectTask
from pdos_next.domain.projects.work.owner import current_task_query, sources_current
from pdos_next.errors import DomainError

EXACT_DOMAIN_OUTCOMES = {
    "bom_v1",
    "initial_bom_suppliers",
    "evt_samples",
    "dvt_samples",
    "work_instructions",
    "performance_report",
    "reliability_report",
    "software_test_report",
}
BINDABLE_OUTCOMES = EXACT_DOMAIN_OUTCOMES | {
    "mold_t1_samples",
    "pfmea_fixture_acceptance",
    "first_production_release",
}
SOURCE_IDS = {
    "domain_bom": "bom_id",
    "domain_build": "build_id",
    "domain_tool_trial": "trial_id",
    "domain_fixture_acceptance": "fixture_acceptance_id",
    "domain_work_instruction": "preparation_id",
    "domain_release_package": "release_package_id",
    "domain_test_run": "projection_id",
}
SOURCE_ERRORS = {
    "FORBIDDEN_SCOPE",
    "SOURCE_UNAVAILABLE",
    "SOURCE_STALE",
    "VERSION_CONFLICT",
    "RECHECK_REQUIRED",
}


def _current_builds(ctx, project, definition_id, configuration):
    """Only this project's visible builds on the fixed definition and current configuration."""
    from pdos_next.domain.builds.configurations.models import (
        BomRevision,
        EngineeringConfiguration,
        ProcessRevision,
    )
    from pdos_next.domain.builds.models import Build

    q = (
        select(Build.id)
        .join(
            EngineeringConfiguration,
            EngineeringConfiguration.id == Build.engineering_configuration_id,
        )
        .join(ProcessRevision, ProcessRevision.id == Build.manufacturing_configuration_id)
        .join(BomRevision, BomRevision.id == EngineeringConfiguration.bom_id)
        .where(
            Build.tenant_id == ctx.tenant_id,
            Build.product_id == project.product_id,
            Build.project_id == project.id,
        )
    )
    for model in (EngineeringConfiguration, ProcessRevision, BomRevision):
        successor = aliased(model)
        q = q.where(~select(successor.id).where(successor.previous_id == model.id).exists())
    if project.visibility != "private":
        q = q.where(Build.visibility == "category")
    if definition_id:
        q = q.where(EngineeringConfiguration.definition_id == UUID(definition_id))
    if configuration:
        q = q.where(
            Build.engineering_configuration_id
            == UUID(configuration["engineering_configuration"]["id"]),
            Build.manufacturing_configuration_id
            == UUID(configuration["manufacturing_configuration"]["id"]),
        )
    return q.correlate(None)


def _domain_facts(
    s,
    ctx,
    project,
    wanted,
    *,
    definition_id=None,
    configuration=None,
    stage_key=None,
    sample_build_id=None,
    pinned=None,
):
    """Find candidate evidence. An explicit pin checks that same record again on every read."""
    from pdos_next.domain.builds.models import Build

    found = {}
    builds_in_scope = _current_builds(ctx, project, definition_id, configuration)
    if wanted & {"initial_bom_suppliers", "bom_v1"}:
        from pdos_next.domain.builds.configurations.models import (
            BomLine,
            BomRevision,
            EngineeringConfiguration,
        )

        query = select(BomRevision).where(
            BomRevision.tenant_id == ctx.tenant_id,
            BomRevision.product_id == project.product_id,
            select(BomLine.id)
            .where(
                BomLine.tenant_id == BomRevision.tenant_id,
                BomLine.product_id == BomRevision.product_id,
                BomLine.bom_id == BomRevision.id,
            )
            .exists(),
        )
        query = query.where(
            BomRevision.id.in_(
                select(EngineeringConfiguration.bom_id)
                .join(Build, Build.engineering_configuration_id == EngineeringConfiguration.id)
                .where(Build.id.in_(builds_in_scope))
            )
        )
        if pinned:
            query = query.where(BomRevision.id == pinned.id)
        if project.visibility != "private":
            query = query.where(BomRevision.visibility == "category")
        bom = s.scalar(
            query.order_by(BomRevision.revision.desc(), BomRevision.created_at.desc()).limit(1)
        )
        if bom is not None:
            ref = {
                "bom_id": str(bom.id),
                "revision": bom.revision,
                "source": "domain_bom",
                "name": bom.name,
            }
            for key in wanted & {"initial_bom_suppliers", "bom_v1"}:
                found[key] = ref

    if wanted & {"evt_samples", "dvt_samples"}:
        from pdos_next.domain.builds.execution.models import BuildLot
        from pdos_next.domain.builds.start.models import BuildStart

        active_build = or_(
            select(BuildStart.id)
            .where(
                BuildStart.tenant_id == Build.tenant_id,
                BuildStart.product_id == Build.product_id,
                BuildStart.project_id == Build.project_id,
                BuildStart.build_id == Build.id,
            )
            .exists(),
            select(BuildLot.id)
            .where(
                BuildLot.tenant_id == Build.tenant_id,
                BuildLot.product_id == Build.product_id,
                BuildLot.project_id == Build.project_id,
                BuildLot.build_id == Build.id,
            )
            .exists(),
        )
        query = select(Build).where(
            Build.tenant_id == ctx.tenant_id,
            Build.product_id == project.product_id,
            Build.project_id == project.id,
            Build.id.in_(builds_in_scope),
            active_build,
        )
        if getattr(project, "visibility", "category") != "private":
            query = query.where(Build.visibility == "category")
        if pinned:
            query = query.where(Build.id == pinned.id)
        builds = list(s.scalars(query.order_by(Build.created_at)))
        for build in builds:
            label = f"{build.name} {build.purpose}".lower()
            ref = {
                "build_id": str(build.id),
                "revision": build.revision,
                "source": "domain_build",
                "name": build.name,
            }
            if "evt_samples" in wanted and "evt_samples" not in found and build.type == "prototype":
                found["evt_samples"] = ref
            if (
                "dvt_samples" in wanted
                and "dvt_samples" not in found
                and build.type in {"prototype", "tool_trial"}
                and (
                    (pinned is not None and build.type == "prototype")
                    or build.type == "tool_trial"
                    or build.previous_build_id is not None
                    or "dvt" in label
                )
            ):
                found["dvt_samples"] = ref

    if "mold_t1_samples" in wanted:
        from pdos_next.domain.manufacturing.tool_trials.models import (
            ToolTrialCurrent,
            ToolTrialVersion,
        )
        from pdos_next.domain.verification.results.models import TestResultActionFact

        trials = list(
            s.scalars(
                select(ToolTrialVersion)
                .join(
                    ToolTrialCurrent,
                    (ToolTrialCurrent.tenant_id == ToolTrialVersion.tenant_id)
                    & (ToolTrialCurrent.version_id == ToolTrialVersion.id),
                )
                .where(
                    ToolTrialVersion.tenant_id == ctx.tenant_id,
                    ToolTrialVersion.product_id == project.product_id,
                    ToolTrialVersion.project_id == project.id,
                )
            )
        )
        eligible_trials = [
            trial
            for trial in trials
            if getattr(project, "visibility", "category") == "private"
            or trial.visibility == "category"
        ]
        request_ids = {trial.request_id for trial in eligible_trials if trial.request_id}
        latest_actions = (
            {
                action.request_id: action
                for action in s.scalars(
                    select(TestResultActionFact)
                    .where(
                        TestResultActionFact.tenant_id == ctx.tenant_id,
                        TestResultActionFact.product_id == project.product_id,
                        TestResultActionFact.request_id.in_(request_ids),
                        TestResultActionFact.operation == "test.disposition.decide",
                    )
                    .distinct(TestResultActionFact.request_id)
                    .order_by(
                        TestResultActionFact.request_id,
                        TestResultActionFact.created_at.desc(),
                    )
                )
            }
            if request_ids
            else {}
        )
        for trial in eligible_trials:
            if pinned and trial.record_id != pinned.id:
                continue
            action = latest_actions.get(trial.request_id)
            if action and (action.input_snapshot or {}).get("outcome") == "accept":
                found["mold_t1_samples"] = {
                    "trial_id": str(trial.record_id),
                    "revision": trial.revision,
                    "receipt_id": str(trial.receipt_id),
                    "source": "domain_tool_trial",
                }
                break

    if "pfmea_fixture_acceptance" in wanted:
        from pdos_next.domain.manufacturing.fixture_acceptance.models import (
            FixtureAcceptanceCurrent,
        )

        query = select(FixtureAcceptanceCurrent).where(
            FixtureAcceptanceCurrent.tenant_id == ctx.tenant_id,
            FixtureAcceptanceCurrent.product_id == project.product_id,
            FixtureAcceptanceCurrent.project_id == project.id,
        )
        if getattr(project, "visibility", "category") != "private":
            query = query.where(FixtureAcceptanceCurrent.visibility == "category")
        fixtures = list(s.scalars(query))
        accepted_rows = [row for row in fixtures if row.state == "accepted"]
        rejected_rows = [row for row in fixtures if row.state != "accepted"]
        if pinned:
            accepted_rows = [r for r in accepted_rows if r.version_id == pinned.id]
        if accepted_rows and not rejected_rows:
            row = accepted_rows[0]
            found["pfmea_fixture_acceptance"] = {
                "fixture_acceptance_id": str(row.version_id),
                "revision": row.revision,
                "source": "domain_fixture_acceptance",
            }

    if "work_instructions" in wanted:
        from pdos_next.domain.manufacturing.baseline.models import PreparationCurrent

        query = select(PreparationCurrent).where(
            PreparationCurrent.tenant_id == ctx.tenant_id,
            PreparationCurrent.product_id == project.product_id,
            PreparationCurrent.project_id == project.id,
            PreparationCurrent.kind == "work_instruction",
        )
        if getattr(project, "visibility", "category") != "private":
            query = query.where(PreparationCurrent.visibility == "category")
        if pinned:
            query = query.where(PreparationCurrent.version_id == pinned.id)
        wi = s.scalar(query.order_by(PreparationCurrent.revision.desc()).limit(1))
        if wi is not None:
            found["work_instructions"] = {
                "preparation_id": str(wi.version_id),
                "revision": wi.revision,
                "source": "domain_work_instruction",
            }

    if "first_production_release" in wanted:
        from pdos_next.domain.manufacturing.release.models import (
            ReleaseDecision,
            ReleasePackageCurrent,
        )

        query = select(ReleasePackageCurrent).where(
            ReleasePackageCurrent.tenant_id == ctx.tenant_id,
            ReleasePackageCurrent.product_id == project.product_id,
            ReleasePackageCurrent.project_id == project.id,
        )
        if getattr(project, "visibility", "category") != "private":
            query = query.where(ReleasePackageCurrent.visibility == "category")
        if pinned:
            query = query.where(ReleasePackageCurrent.version_id == pinned.id)
        pkgs = list(s.scalars(query.order_by(ReleasePackageCurrent.revision.desc())))
        if pkgs:
            disciplines_by_pkg: dict[tuple[UUID, int], set[str]] = {}
            for pkg_id, pkg_rev, discipline in s.execute(
                select(
                    ReleaseDecision.package_id,
                    ReleaseDecision.package_revision,
                    ReleaseDecision.discipline,
                ).where(
                    ReleaseDecision.tenant_id == ctx.tenant_id,
                    ReleaseDecision.product_id == project.product_id,
                    ReleaseDecision.project_id == project.id,
                    ReleaseDecision.package_id.in_([pkg.version_id for pkg in pkgs]),
                    ReleaseDecision.status == "approved",
                )
            ):
                disciplines_by_pkg.setdefault((pkg_id, pkg_rev), set()).add(discipline)
            for pkg in pkgs:
                if {"engineering", "manufacturing"} <= disciplines_by_pkg.get(
                    (pkg.version_id, pkg.revision), set()
                ):
                    from .service import release_evidence

                    try:
                        release, _ = release_evidence(
                            s,
                            ctx,
                            project.product_id,
                            project.id,
                            {"id": str(pkg.version_id), "revision": pkg.revision},
                        )
                    except DomainError as error:
                        if error.code not in SOURCE_ERRORS:
                            raise
                        continue
                    if not release["current_for_stage"] or not {"engineering", "manufacturing"} <= {
                        d["discipline"]
                        for d in release["decisions"]
                        if d["applicability"] == "current"
                    }:
                        continue
                    found["first_production_release"] = {
                        "release_package_id": str(pkg.version_id),
                        "revision": pkg.revision,
                        "source": "domain_release_package",
                    }
                    break

    report_keys = wanted & {"performance_report", "reliability_report", "software_test_report"}
    if report_keys:
        from pdos_next.domain.verification.preparation.models import FormalVerificationRequest
        from pdos_next.domain.verification.results.models import TestResultProjection
        from pdos_next.domain.verification.results.service import stage_projection

        keyword_rules = {
            "performance_report": (
                "性能",
                "performance",
                "温升",
                "噪音",
                "功耗",
                "续航",
                "射频",
                "流量",
                "压力",
                "functional",
                "功能",
            ),
            "reliability_report": (
                "可靠",
                "reliability",
                "寿命",
                "老化",
                "跌落",
                "环境",
                "高低温",
                "冷热冲击",
                "振动",
                "防水",
                "盐雾",
                "alt",
                "halt",
            ),
            "software_test_report": (
                "软件",
                "固件",
                "firmware",
                "software",
                "ota",
                "app",
                "协议",
                "通讯",
                "ble",
                "wifi",
                "蓝牙",
                "联调",
            ),
        }
        if sample_build_id:
            builds_in_scope = builds_in_scope.where(Build.id == sample_build_id)
        if stage_key == "evt":
            builds_in_scope = builds_in_scope.where(Build.type == "prototype")
        elif stage_key in {"dvt", "tool_trial"}:
            builds_in_scope = builds_in_scope.where(Build.type.in_(("prototype", "tool_trial")))
        newer = aliased(TestResultProjection)
        projections = list(
            s.scalars(
                select(TestResultProjection)
                .where(
                    TestResultProjection.tenant_id == ctx.tenant_id,
                    TestResultProjection.product_id == project.product_id,
                    TestResultProjection.project_id == project.id,
                    TestResultProjection.build_id.in_(builds_in_scope),
                    TestResultProjection.result == "pass",
                    ~select(newer.id)
                    .where(
                        newer.tenant_id == TestResultProjection.tenant_id,
                        newer.request_id == TestResultProjection.request_id,
                        newer.result != "pass",
                        newer.created_at >= TestResultProjection.created_at,
                    )
                    .exists(),
                    TestResultProjection.id == pinned.id if pinned else True,
                )
                .order_by(TestResultProjection.created_at.desc(), TestResultProjection.id)
                .limit(100)
            )
        )
        soft_errors = SOURCE_ERRORS | {"INTEGRATION_REQUIRED", "QUALIFICATION_REQUIRED"}
        for proj in projections:
            try:
                proj_view = stage_projection(s, ctx, project, proj.id, proj.revision)
            except DomainError as error:
                if error.code not in soft_errors:
                    raise
                continue
            if not proj_view.get("final") or proj_view.get("result") != "pass":
                continue
            req = s.scalar(
                select(FormalVerificationRequest)
                .where(
                    FormalVerificationRequest.tenant_id == ctx.tenant_id,
                    FormalVerificationRequest.product_id == project.product_id,
                    FormalVerificationRequest.project_id == project.id,
                    FormalVerificationRequest.request_id == proj.request_id,
                )
                .order_by(FormalVerificationRequest.revision.desc())
                .limit(1)
            )
            snapshot = (req.request_snapshot or {}) if req is not None else {}
            item_parts = [
                f"{item.get('feature', '')} {item.get('name', '')} {item.get('item_id', '')}"
                for item in (snapshot.get("items") or ())
                if isinstance(item, dict)
            ]
            cov_parts = [
                str((entry.get("coverage") or {}).get("item_id", ""))
                for entry in (proj_view.get("computed_results") or ())
                if isinstance(entry, dict)
            ]
            haystack = " ".join(
                [
                    getattr(req, "purpose", "") or "",
                    str(snapshot.get("title", "")),
                    *item_parts,
                    *cov_parts,
                ]
            ).lower()
            ref = {
                "projection_id": str(proj.id),
                "run_id": str(proj.run_id),
                "revision": proj.revision,
                "source": "domain_test_run",
            }
            for rkey in sorted(report_keys):
                if rkey not in found and (
                    pinned or any(kw in haystack for kw in keyword_rules[rkey])
                ):
                    found[rkey] = ref
            if report_keys <= found.keys():
                break
    return {
        key: {**ref, "id": ref[SOURCE_IDS[ref["source"]]]}
        for key, ref in found.items()
        if not pinned or ref["revision"] == pinned.revision
    }


def evidence_scope(stage, definition, bindings, configuration):
    sample_key = {"evt": "evt_samples", "dvt": "dvt_samples"}.get(stage.get("key"))
    sample = (bindings.get(sample_key) or {}).get("evidence")
    return {
        "definition_id": definition.get("id"),
        "configuration": configuration,
        "stage_key": stage.get("key"),
        "sample_build_id": UUID(sample["id"]) if sample else None,
    }


def evaluate(s, ctx, project, stage, definition, bindings=None, configuration=None):
    from .schemas import Ref

    evidence_plan_id = stage.get("evidence_plan_id")
    plan_id = UUID(evidence_plan_id) if evidence_plan_id else project.current_plan_id
    accepted = {}
    rows = list(s.scalars(current_task_query(ctx.tenant_id, project.id, states=("completed",))))
    tasks = (
        {
            str(identity): forecast
            for identity, forecast in s.execute(
                select(ProjectTask.id, ProjectTask.forecast).where(
                    ProjectTask.project_id == project.id, ProjectTask.plan_id == plan_id
                )
            )
        }
        if rows
        else {}
    )
    for row in rows:
        refs = [(str(row.task_id), row.body.get("plan_task") or {})]
        refs.extend(
            (item["task"]["id"], item["source_basis"]["npi_plan_task"]["task"])
            for item in row.source_basis.get("merge_sources", ())
            if item["source_basis"].get("npi_plan_task")
        )
        links = {
            (item["task"]["id"], item["source_key"]): item["target_key"]
            for item in row.body.get("merged_outcome_links", ())
        }
        mapped = {
            (key, links.get((origin, key), key))
            for origin, ref in refs
            for key in tasks.get(ref.get("id"), {}).get("outcome_keys", ())
        }
        if not mapped:
            continue
        try:
            sources_current(s, ctx, project.product_id, row.source_basis)
        except DomainError as error:
            if error.code not in SOURCE_ERRORS:
                raise
            continue
        review = row.body.get("review") or {}
        checked = {
            item["key"] for item in review.get("checks", ()) if item.get("decision") == "accepted"
        }
        for outcome, result_key in mapped:
            if result_key in checked and outcome not in EXACT_DOMAIN_OUTCOMES:
                accepted[outcome] = {
                    "task_id": str(row.task_id),
                    "revision": row.revision,
                    "receipt_id": str(row.receipt_id),
                }
    freeze_error = None
    if definition["status"] == "published" and definition["source_status"] == "current":
        from pdos_next.domain.categories.preproject.baseline import validate_sources

        try:
            validate_sources(s, ctx, definition)
        except DomainError as error:
            if error.code not in SOURCE_ERRORS:
                raise
            freeze_error = error.message
        else:
            accepted["specification_freeze"] = {
                "definition_id": definition["id"],
                "revision": definition["revision"],
                "receipt_id": definition["publication_receipt_id"],
                "source_rule_version": "fixed_definition_tree@1",
            }
    from pdos_next.domain.projects.npi.models import FrameworkRevision
    from pdos_next.domain.projects.npi.waivers import current as current_waivers

    framework = s.get(FrameworkRevision, project.framework_id) if project.framework_id else None
    waived = current_waivers(s, project, framework, definition) if framework else {}
    for key, decision in waived.items():
        accepted[key] = {"waiver": decision}
    remaining = {outcome["key"] for outcome in stage["outcomes"]} - set(accepted)
    bindings = bindings or {}
    pending = remaining - bindings.keys()
    scope = evidence_scope(stage, definition, bindings, configuration)
    suggestions = (
        _domain_facts(s, ctx, project, pending, **scope)
        if isinstance(s, Session) and pending
        else {}
    )
    for key in remaining & bindings.keys():
        binding = bindings[key]
        pin = Ref.model_validate(binding["evidence"])
        if ref := _domain_facts(s, ctx, project, {key}, pinned=pin, **scope).get(key):
            accepted[key] = {
                **ref,
                "actor_id": binding["actor_id"],
                "receipt_id": binding["receipt_id"],
            }
        else:
            suggestions.update(_domain_facts(s, ctx, project, {key}, **scope))
    return [
        {
            "key": outcome["key"],
            "label": outcome["name"],
            "state": "READY" if outcome["key"] in accepted else "UNKNOWN",
            "detail": freeze_error
            if outcome["key"] == "specification_freeze" and freeze_error
            else "项目负责人已对本版条件成果具名豁免"
            if outcome["key"] in waived
            else "具名绑定的领域记录已核对"
            if outcome["key"] in bindings and outcome["key"] in accepted
            else "已有当前验收或规格冻结记录"
            if outcome["key"] in accepted
            else "尚缺当前成果依据",
            "ref": accepted.get(outcome["key"]),
            **(
                {"bindable": True}
                if outcome["key"] in BINDABLE_OUTCOMES and outcome["key"] not in accepted
                else {}
            ),
            **(
                {"suggestion": suggestions[outcome["key"]]} if outcome["key"] in suggestions else {}
            ),
        }
        for outcome in stage["outcomes"]
    ]
