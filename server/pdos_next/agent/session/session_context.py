"""SessionBindings for the worker and HTTP host."""

from uuid import UUID

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Category, UploadedOriginal
from pdos_next.core.service import require_access, source_for
from pdos_next.errors import DomainError

from .models import AgentRun


class SessionBindings:
    def project_context(self, scope, goal, fields=None):
        with tenant_session(
            self.engine, scope.tenant_id, actor_id=scope.writer_id,
            requester_id=scope.requester_id, category_id=scope.category_id, read_snapshot=True,
        ) as session:
            self.store.authority(session, scope)
            run = session.get(AgentRun, scope.run_id)
            from pdos_next.agent.domain_bindings.execution import check_run_binding

            check_run_binding(run, scope, for_write=False)
            value = {"goal": goal, "sources": run.read_sources}
            if scope.isolation == "main" and run.versions.get("category_research_required"):
                from pdos_next.agent.domain_bindings.category_interview import (
                    RESEARCH_INSTRUCTION,
                    research_requested,
                )

                if not research_requested(goal):
                    value["goal"] += "\n\n" + RESEARCH_INSTRUCTION
            if scope.category_id:
                category = session.get(Category, scope.category_id)
                value["category"] = {
                    "id": str(category.id),
                    "name": category.name,
                    "purpose": category.purpose,
                }
            if scope.product_id:
                product = require_access(session, self.commands.context(scope), scope.product_id)
                value["product"] = {
                    "id": str(product.id),
                    "name": product.name,
                    "revision": product.revision,
                    "visibility": product.visibility,
                }
            if scope.proposal_id:
                from pdos_next.agent.domain_bindings.proposal_context import bound_head, validate
                from pdos_next.domain.categories.preproject.access import proposal
                from pdos_next.domain.categories.preproject.views import read

                bound_head(run, proposal(session, self.commands.context(scope), scope.proposal_id))
                if fields is None or "proposal" in fields:
                    value["proposal"] = read(
                        session, self.commands.context(scope), scope.proposal_id,
                    )
                    validate(session, scope, run, extra_value=value["proposal"])
                else:
                    validate(session, scope, run)
            if getattr(scope, "project_id", None) is not None and (
                fields is None or "project" in fields
            ):
                from pdos_next.agent.domain_bindings.project_scope import require_project

                actual_project = require_project(
                    session, self.commands.context(scope), scope.project_id, scope.product_id
                )
                value["project"] = {
                    "id": str(actual_project.id),
                    "name": actual_project.name,
                    "revision": actual_project.revision,
                    "visibility": actual_project.visibility,
                }
            has_history = run.continued_from_id is not None
            # Read while the run is still bound to this transaction (D34).
            npi_g0 = bool(run.versions.get("npi_g0"))
            revision = run.versions.get("category_revision") if scope.isolation == "main" else None
        if revision:
            from pdos_next.agent.domain_bindings.category_revision import (
                CategoryRevision,
                revision_context,
            )
            from pdos_next.core.service import Context

            with tenant_session(self.engine, scope.tenant_id, actor_id=scope.requester_id,
                                requester_id=scope.requester_id, read_snapshot=True) as reader:
                ctx = Context(scope.tenant_id, scope.requester_id, scope.requester_id)
                value["goal"] += revision_context(
                    reader, ctx, CategoryRevision.model_validate(revision)
                )
        if scope.project_id is not None and (fields is None or "project" in fields):
            from pdos_next.agent.domain_bindings.project_current_context import (
                read as current_project_facts,
            )

            if npi_g0:
                from pdos_next.domain.projects.npi.planning import read as read_npi
                from pdos_next.domain.projects.service import _project

                with self.store.transaction(scope) as (session, _run):
                    ctx = self.commands.context(scope)
                    project, link, _ = _project(session, ctx, scope.product_id, scope.project_id)
                    npi = read_npi(session, ctx, project, link)
                    npi.pop("generation", None)
                    npi.pop("standard_plan", None)
                    npi["roles"] = {
                        role: "unique" if len(people) == 1 else "ambiguous" if people else "missing"
                        for role, people in npi.get("roles", {}).items()
                    }
                    value["project"]["npi_planning"] = npi
            current_facts = current_project_facts(self.store, scope)
            if current_facts is not None:
                value["project"]["current_facts"] = current_facts
        if has_history:
            from pdos_next.agent.kernel.prompts import (
                NATIVE_OUTPUT_VERSIONS,
                RECALL_VERSIONS,
                PromptCatalog,
                dated,
            )
            from pdos_next.core.service import digest

            from .conversation import memory

            with self.store.transaction(scope, lock=True) as (session, current):
                frozen = current.versions.get("conversation_memory")
                if frozen is None:
                    access = {}
                    version = (
                        current.versions.get("prompt_identities", {}).get("main", {}).get("version")
                    )
                    if version is None:
                        version = PromptCatalog().active.version
                    frozen = memory(
                        session, current, readers=getattr(self, "_history_readers", {}),
                        access_out=access, dated=dated(version),
                        recall=version in RECALL_VERSIONS,
                        boundaries=version in NATIVE_OUTPUT_VERSIONS,
                    )
                    if current.state in {"queued", "running", "waiting_input"}:
                        current.versions = {
                            **current.versions, "conversation_memory": frozen,
                            "conversation_memory_digest": digest(frozen),
                            "conversation_access": access,
                        }
                value["conversation"] = frozen
        if scope.isolation == "main":
            from .work_state import sent as sent_state

            with self.store.transaction(scope, lock=True) as (session, current):
                if current.trigger == "conversation":
                    value["work_state"] = sent_state(
                        session, current, self.commands.context(scope)
                    )
        return value

    def check_conversation(self, scope):
        from pdos_next.agent.domain_bindings.project_current_context import (
            check as check_current_project,
        )

        from .conversation_acl import (
            classify,
            has_project_roots,
            manifests,
            upgrade_project_roots,
        )

        check_current_project(self.store, scope)
        try:
            with self.store.transaction(scope) as (session, run):
                from .work_state import check_frozen

                if run.versions.get("work_state"):
                    check_frozen(session, run, self.commands.context(scope))
                from pdos_next.agent.memory.assemble import recheck as recheck_notes
                from pdos_next.agent.memory.recall import recheck_frozen

                recheck_frozen(session, run)
                recheck_notes(session, run)
                from pdos_next.agent.memory.session_deletion import recheck as recheck_deleted

                recheck_deleted(session, run)
                from pdos_next.agent.memory.scope_assemble import recheck as recheck_scope

                recheck_scope(session, run)
                frozen = run.versions.get("conversation_memory")
                if run.continued_from_id is None or frozen is None:
                    return
                access = run.versions.get("conversation_access")
                pages = run.versions.get("conversation_history_pages", {})
                cached = [*(access or {}).values(), *(manifest for page in pages.values()
                           for manifest in page.get("access", {}).values())]
                if (access is None or any("access" not in page for page in pages.values())
                        or any(not has_project_roots(value) for value in cached)):
                    # Upgrade only the active consumer. Immutable project roots
                    # supplement old caches without replacing their READ roots.
                    from .conversation import lineage

                    ancestors = lineage(session, run)
                    by_id = {str(row.id): row for row in ancestors}
                    visible = {turn["run_id"] for turn in frozen["turns"]
                               if turn["outcome_state"] != "hidden"}
                    requested = visible | set(access or {})
                    for page in pages.values():
                        if "access" in page:
                            requested.update(page["access"])
                            continue
                        before = page.get("before")
                        start = next((index + 1 for index, row in enumerate(ancestors)
                                      if str(row.id) == before), 0) if before else 0
                        requested.update(str(row.id) for row in
                                         ancestors[start:start + page["page_size"]]
                                         if str(row.id) not in page.get("hidden", []))
                    if not requested <= by_id.keys():
                        raise DomainError(
                            "CONVERSATION_HISTORY_REVOKED", "会话中引用的资料已无权读取或已撤回。")
                    legacy = manifests(session, [by_id[identity] for identity in requested],
                                       ancestors=ancestors, consumer=run)

                    def upgraded(values):
                        return {identity: (value if has_project_roots(value) else
                                upgrade_project_roots(value, legacy[identity]))
                                for identity, value in values.items()}

                    access = upgraded(access) if access is not None else {
                        identity: value for identity, value in legacy.items()
                        if identity in visible}
                    pages = {key: {**page, "access": upgraded(page["access"])
                                   if "access" in page else legacy}
                             for key, page in pages.items()}
                    if run.state in {"queued", "running", "waiting_input"}:
                        run.versions = {**run.versions, "conversation_access": access,
                                        "conversation_history_pages": pages}
                merged = dict(access)
                for page in pages.values():
                    merged.update(page["access"])
                hidden = {identity for identity, state in classify(
                    session, merged, consumer=run).items()
                          if state == "hidden"}
                if hidden:
                    raise DomainError(
                        "CONVERSATION_HISTORY_REVOKED", "会话中引用的资料已无权读取或已撤回。",
                        detail={"run_ids": sorted(hidden)},
                    )
        except DomainError as error:
            if error.code == "FORBIDDEN_SCOPE" and error.reason != "CONVERSATION_HISTORY_REVOKED":
                raise DomainError(
                    "CONVERSATION_HISTORY_REVOKED", "会话中引用的资料已无权读取或已撤回。"
                ) from None
            raise

    def conversation_history(self, scope, arguments):
        from pdos_next.agent.kernel.prompts import (
            NATIVE_OUTPUT_VERSIONS,
            RECALL_VERSIONS,
            PromptCatalog,
            dated,
        )
        from pdos_next.core.service import digest

        from .conversation import HistoryInput, memory
        payload = tool_arguments(HistoryInput, arguments)
        if payload.session_id is not None and payload.session_id != scope.session_id:
            from pdos_next.agent.memory.session_deletion import read_other_session

            return read_other_session(
                self.store, scope, payload, getattr(self, "_history_readers", {}))
        with self.store.transaction(scope, lock=True) as (session, run):
            access = {}
            version = run.versions.get("prompt_identities", {}).get("main", {}).get("version")
            if version is None:
                version = PromptCatalog().active.version
            value = memory(session, run, readers=getattr(self, "_history_readers", {}),
                           before=payload.before, page_size=payload.page_size,
                           include_research_rows=payload.include_research_rows, layered=False,
                           access_out=access, dated=dated(version),
                           recall=version in RECALL_VERSIONS,
                           boundaries=version in NATIVE_OUTPUT_VERSIONS)
            key = f"{payload.before or ''}:{payload.page_size}:{payload.include_research_rows}"
            pages = run.versions.get("conversation_history_pages", {})
            access = {**pages.get(key, {}).get("access", {}), **access}
            descriptor = {
                "before": str(payload.before) if payload.before else None,
                "page_size": payload.page_size, "digest": digest(value),
                "hidden": [t["run_id"] for t in value["turns"] if t["outcome_state"] == "hidden"],
                "include_research_rows": payload.include_research_rows,
                "access": access,
            }
            if run.state in {"queued", "running", "waiting_input"}:
                run.versions = {**run.versions,
                                "conversation_history_pages": {**pages, key: descriptor}}
            return value

    def default_preload(self, scope):
        if scope.isolation != "main":
            return ()
        with self.store.transaction(scope) as (session, run):
            self.store.authority(session, scope)
            if scope.category_id is None:
                # Free conversation starts with the catalog; page actions request skills.
                return ()
            if scope.proposal_id is None:
                # P76 item 4c: proposal_drafting is preloaded only for a run bound to a
                # proposal. A category or project run starts from the skill catalog, and
                # skill.load decides under the server's own scope check; W1 found this
                # preload cost about 3.8k tokens on every category run regardless of topic.
                return ()
            from pdos_next.domain.categories.preproject.models import Proposal, ProposalSubmission

            proposal = session.get(Proposal, scope.proposal_id)
            if not proposal:
                raise DomainError("FORBIDDEN_SCOPE", "立项提案不可读。")
            submission = session.get(ProposalSubmission, proposal.current_submission_id) \
                if proposal.current_submission_id else None
            # Which skills each view preloads is declared by the skills' preload_when.
            if (proposal.status == "in_review" and submission
                    and submission.reviewer_id == scope.requester_id):
                return self.catalog.preloaded("reviewing")
            original_versions = {
                (UUID(ref["id"]), ref["version"]) for ref in proposal.source_refs
                if ref.get("type") == "original"
            }
            customer_original = False
            for ref in run.read_sources:
                identity, version = UUID(ref["artifact_id"]), ref["expected_revision"]
                if (identity, version) not in original_versions:
                    continue
                try:
                    artifact = source_for(
                        session, self.commands.context(scope), scope.product_id, identity, version
                    )
                except DomainError:
                    continue
                original = (
                    session.get(UploadedOriginal, artifact.original_id)
                    if artifact.original_id else None
                )
                if (
                    artifact and artifact.tenant_id == scope.tenant_id
                    and artifact.category_id == scope.category_id
                    and artifact.status == "active"
                    and artifact.revision == version
                    and original and original.tenant_id == scope.tenant_id
                    and original.category_id == scope.category_id
                    and original.product_id == artifact.product_id
                    and original.status == "parsed" and original.scan_status == "clean"
                ):
                    customer_original = True
                    break
            return self.catalog.preloaded(
                "drafting", ("customer_original",) if customer_original else ()
            )
