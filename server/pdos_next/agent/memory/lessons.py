"""品质问题关闭后的知识候选预填 (P160; D692; memory design §7.5, §14.6; T22, T25, T26).

The system rule ``distill_issue_closed`` leaves the issue owner one review item that
holds references only (issue, closing revision, event). This module turns it into a
candidate when that owner reads it, from the closed issue version they can read now.
No model is called and nothing is stored here:

* **content**: 现象 (the issue title), the named root cause, the corrective and
  preventive actions, the effectiveness conclusion.
* **applicability (T22)**: one lock per failure on 型号 (the product), Build (name,
  type, revision) and 工况 (test item, with the measured conditions and environment
  when recorded). A single issue is a case record, never a method candidate, and is
  never ``verified``.
* **evidence (T25, T26)**: the original artifacts the issue record cites, counted once
  per artifact. An artifact a non-human principal owns is 小Pai output and does not
  count; CAPA review records and command receipts are listed but are no root source.
  ``distillation.admit`` makes the final call, the same check a drafting run gets.
* **confirmation**: the owner submits ``knowledge.candidate.create`` themself (T0,
  shared with the category by default when the project is, P263) with ``draft`` as
  the starting point, then marks the item adopted with the candidate's id. ``adopt``
  only checks that this candidate is theirs, on this issue's product and project, and
  built from this issue's evidence.
"""

from sqlalchemy import select

from pdos_next.errors import DomainError

from .distillation import admit

OPERATION = "knowledge.candidate.create"
GENERATED = "derived"  # an artifact a non-human principal owns (distillation.GENERATED_SOURCES)


def _deny(code, key, message, status=409):
    raise DomainError(code, message, status, detail={"reason_key": key})


def _version(session, row):
    from pdos_next.domain.quality.execution.models import QualityIssueVersion

    return session.scalar(select(QualityIssueVersion).where(
        QualityIssueVersion.issue_id == row.object_id,
        QualityIssueVersion.revision == row.recorded_version,
        QualityIssueVersion.status == "closed"))


def _refs(value):
    """Every artifact reference in the issue snapshot, in document order."""
    if isinstance(value, dict):
        if value.get("kind") == "artifact" and {"id", "revision", "position"} <= set(value):
            yield value
        for child in value.values():
            yield from _refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from _refs(child)


def _records(value):
    """Business-record references (CAPA reviews, receipts): shown, never counted."""
    if isinstance(value, dict):
        if value.get("kind") in {"domain", "command"} and {"id", "revision"} <= set(value):
            yield value
        for child in value.values():
            yield from _records(child)
    elif isinstance(value, list):
        for child in value:
            yield from _records(child)


def roots(snapshot, readable):
    """Evidence by root source (T25) and origin (T26).

    ``readable`` maps an artifact id the reader can see to (title, owner principal kind).
    """
    by_id = {}
    for ref in _refs(snapshot):
        by_id.setdefault(ref["id"], []).append(ref)
    out = []
    for identity, refs in by_id.items():
        # One root per artifact; keep the newest cited revision and its positions.
        revision = max(ref["revision"] for ref in refs)
        found = readable.get(identity)
        state = ("unreadable" if found is None else
                 "original" if found[1] == "human" else "generated")
        positions = sorted({ref["position"] for ref in refs if ref["revision"] == revision})
        out.append({"id": identity, "revision": revision, "positions": positions,
                    "title": found[0] if found else None, "state": state})
    return out


def _evidence(session, snapshot):
    from pdos_next.core.models import Artifact, Principal

    ids = list({ref["id"] for ref in _refs(snapshot)})
    rows = session.scalars(select(Artifact).where(Artifact.id.in_(ids))).all() if ids else []
    kinds = {row.id: row.kind for row in session.scalars(select(Principal).where(
        Principal.id.in_([row.owner_id for row in rows])))} if rows else {}
    return roots(snapshot, {str(row.id): (row.title, kinds.get(row.owner_id)) for row in rows})


def _locks(session, version, issue):
    from pdos_next.core.models import Product
    from pdos_next.domain.builds.models import Build
    from pdos_next.domain.verification.results.models import MeasurementRecord

    product = session.get(Product, version.product_id)
    builds = {row.id: row for row in session.scalars(select(Build).where(
        Build.product_id == version.product_id,
        Build.id.in_([failure.build.id for failure in issue.failures])))}
    locks, seen = [], set()
    for failure in issue.failures:
        build = builds.get(failure.build.id)
        measured = session.scalar(select(MeasurementRecord).where(
            MeasurementRecord.product_id == version.product_id,
            MeasurementRecord.run_id == failure.run.id,
            MeasurementRecord.sample_id == failure.coverage.sample_id,
            MeasurementRecord.item_id == failure.coverage.item_id))
        values = (measured.measurement or {}) if measured is not None else {}
        condition = "；".join(part for part in (
            f"测试项 {failure.coverage.item_id}",
            f"条件 {values['conditions']}" if values.get("conditions") else None,
            f"环境 {values['environment']}" if values.get("environment") else None,
        ) if part)
        lock = {
            "model": product.name[:80] if product is not None else "",
            "build": (f"{build.name}（{build.type}，第 {failure.build.revision} 版）"[:80]
                      if build is not None else ""),
            "condition": condition[:200],
            "product_id": str(version.product_id),
            "build_id": str(failure.build.id),
            "build_revision": failure.build.revision,
            "item_id": failure.coverage.item_id,
        }
        key = (lock["build_id"], lock["build_revision"], lock["condition"])
        if key not in seen:
            seen.add(key)
            locks.append(lock)
    return product, locks


def _lines(issue):
    actions = [f"{'纠正' if action.kind == 'corrective' else '预防'}：{action.text}"
               for action in issue.capa.actions]
    effect = issue.capa.effectiveness
    return actions, {"result": effect.result, "text": effect.text,
                     "decided_at": effect.at.isoformat()}


def _draft(version, issue, product, locks, originals, actions, effectiveness, shared=False):
    where = "；".join(f"型号 {lock['model']}，Build {lock['build']}，工况 {lock['condition']}"
                     for lock in locks)
    lesson = "\n".join((
        f"现象：{issue.title}",
        f"已确认根因：{issue.root_cause.text}",
        "措施：" + "；".join(actions),
        f"有效性：{'有效' if effectiveness['result'] == 'effective' else '无效'}。"
        f"{effectiveness['text']}",
    ))
    sources = [{"id": item["id"], "revision": item["revision"], "kind": "artifact",
                "position": position}
               for item in originals for position in item["positions"]]
    return {
        "operation": OPERATION,
        "category_id": None,  # filled by the caller from the item's scope
        "product_id": str(version.product_id),
        "expected_revision": product.revision,
        "source_read_set": [{"artifact_id": item["id"], "expected_revision": item["revision"]}
                            for item in originals],
        "payload": {
            "candidate": None,
            "project_id": str(version.project_id),
            # P263: shared with the category by default when the project and model are; the owner
            # can still keep it to themself, and the server re-checks the scope on submit.
            "visibility": "category" if shared else "private",
            "title": f"案例：{issue.title}"[:200],
            "lesson": lesson[:4000],
            "evidence_summary": (
                f"问题第 {version.revision} 版关闭，有效性具名判定；问题记录引用原件 "
                f"{len(originals)} 份（同一原件只计一次）。"),
            "applicability_hypothesis": (
                f"单个案例，只适用于：{where}。未在其他型号、Build 或工况验证，不作通则。")[:4000],
            "result_receipts": [],
            "sources": sources,
            "reason": "品质问题关闭后由问题记录预填（P160、P263），问题负责人核对后提交。",
        },
    }


def build(version, issue, product, locks, evidence, category_id, shared=False):
    """The prefilled candidate from facts already read; deterministic, no model."""
    originals = [item for item in evidence if item["state"] == "original"]
    actions, effectiveness = _lines(issue)
    complete = bool(locks) and all(lock["model"] and lock["build"] and lock["condition"]
                                   for lock in locks)
    accepted, rejected = admit([{
        "kind": "case_record",
        "statement": issue.root_cause.text[:300],
        "applicability": {key: locks[0][key] for key in ("model", "build", "condition")}
        if complete else None,
        "evidence": [{"root_source_id": item["id"],
                      "source_type": GENERATED if item["state"] == "generated" else "artifact"}
                     for item in evidence if item["state"] != "unreadable"],
        "counter_examples": [],
        "epistemic": "stated",
    }])
    blocked = None
    if not complete:
        blocked = "applicability_incomplete"
    elif rejected:
        blocked = rejected[0]["reason"]
    records = sorted({(ref["kind"], ref["id"], ref["revision"])
                      for ref in _records(version.issue_snapshot)})
    value = {
        "kind": accepted[0]["kind"] if accepted else "case_record",
        "status": "candidate",
        "epistemic": "stated",
        "issue": {"id": str(issue.id), "revision": version.revision, "title": issue.title,
                  "product_id": str(version.product_id), "project_id": str(version.project_id)},
        "phenomenon": issue.title,
        "root_cause": issue.root_cause.text,
        "actions": actions,
        "effectiveness": effectiveness,
        "applicability": locks,
        "evidence": evidence,
        "records": [{"kind": kind, "id": identity, "revision": revision}
                    for kind, identity, revision in records],
        "evidence_count": accepted[0]["evidence_count"] if accepted else 0,
        "blocked": blocked,
        "draft": None,
    }
    if blocked is None:
        draft = _draft(version, issue, product, locks, originals, actions, effectiveness, shared)
        draft["category_id"] = str(category_id)
        value["draft"] = draft
    return value


def shared_with_category(issue_visibility, project_visibility, product_visibility):
    """P263 shares a closed issue's lesson with the category by default; D887: only when the
    issue itself, its project and its model are all category-visible. A private issue, or one
    kept to named people (``audience``), stays private: the default must not widen who reads it.
    """
    return issue_visibility == project_visibility == product_visibility == "category"


def prefill(session, row):
    """The candidate for one lesson item, or None when its issue is no longer readable."""
    from pdos_next.schemas.quality_issues.contracts import Issue

    version = _version(session, row)
    if version is None:
        return None
    issue = Issue.model_validate(version.issue_snapshot)
    if issue.root_cause is None or issue.capa is None or issue.capa.effectiveness is None:
        return None
    product, locks = _locks(session, version, issue)
    if product is None:
        return None
    from pdos_next.domain.projects.models import Project

    project_visibility = session.scalar(
        select(Project.visibility).where(Project.id == version.project_id))
    shared = shared_with_category(
        version.visibility, project_visibility, getattr(product, "visibility", "category"))
    return build(version, issue, product, locks, _evidence(session, version.issue_snapshot),
                 row.category_id, shared)


def adopt(session, ctx, row, candidate_id):
    """Mark adopted only after the owner's own knowledge candidate from this issue exists."""
    from pdos_next.core.models import Principal
    from pdos_next.domain.knowledge.models import KnowledgeCandidateVersion

    if candidate_id is None:
        _deny("VALIDATION_FAILED", "lesson_adopt_needs_candidate",
              "请先以本人身份把这条预填提交为知识候选，再标为已采纳。", 422)
    value = prefill(session, row)
    if value is None or value["blocked"] is not None:
        _deny("VALIDATION_FAILED", "lesson_not_confirmable",
              "这条预填现在不能入库：问题不可读，或适用条件、证据不全。", 422)
    candidate = session.scalar(select(KnowledgeCandidateVersion).where(
        KnowledgeCandidateVersion.candidate_id == candidate_id).order_by(
        KnowledgeCandidateVersion.revision.desc()).limit(1))
    person = session.get(Principal, ctx.requester_id)
    originals = {item["id"] for item in value["evidence"] if item["state"] == "original"}
    cited = {str(item.get("id")) for item in (candidate.source_basis or {}).get(
        "artifacts", [])} if candidate is not None else set()
    if (candidate is None or person is None or person.kind != "human"
            or {candidate.writer_id, candidate.actor_id, candidate.requester_id,
                candidate.owner_id} != {ctx.requester_id}
            or str(candidate.product_id) != value["issue"]["product_id"]
            or str(candidate.project_id) != value["issue"]["project_id"]
            or candidate.created_at < row.created_at
            or not cited or not cited <= originals):
        _deny("VALIDATION_FAILED", "lesson_candidate_mismatch",
              "这条知识候选不是你本人按这个问题的证据提交的。", 422)
    return {"knowledge_candidate_id": str(candidate.candidate_id),
            "revision": candidate.revision, "receipt_id": str(candidate.receipt_id)}
