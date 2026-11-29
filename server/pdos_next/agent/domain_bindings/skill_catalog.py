"""Validate the installed skill packages and their host-owned preload and row contracts."""
from pdos_next.agent.enterprise_search.assistant_schemas import ComparedEvidence, ExtractedEvidence
from pdos_next.agent.kernel.skills import SkillCatalog as Catalog

from .answer_schema import BusinessAnswer

# What the server itself can tell about a run bound to a proposal/project/category (P76/D781):
# views and sources remain server-validated; skill packages declare data only.
PRELOAD_OBJECTS = frozenset({"proposal", "project", "category"})
PRELOAD_VIEWS = frozenset({"drafting", "reviewing", "intake", "planning"})
PRELOAD_SOURCES = frozenset({"customer_original", "project_original", "public_snapshot"})
PRELOAD_TRIGGERS = frozenset({"conversation", "page_action", "event", "schedule"})

# D781 (P219): verifiers and deterministic finish policies live in host server code
# and are referenced by ID from pure-data skill manifests.
VERIFIER_IDS = frozenset(
    {
        "artifact_sources_required",
        "citation_grounded",
        "proposal_human_protected",
        "deterministic_compute_only",
    }
)


def _progress_intake_finish(turns, goal, results, scope):
    if turns != 2:
        return None
    from pdos_next.agent.subtasks.extracted_progress_summary import GOALS, summary

    if goal not in GOALS:
        return None
    return summary(results, scope.project_id)


FINISH_POLICIES = {
    "progress_intake_v1": _progress_intake_finish,
}


def preload_conditions(key, declared):
    """Validate ``preload_when``: only conditions the server checks itself.

    An empty list means the server never preloads the skill; the page that needs it
    requests it, an automation rule names it, or 小Pai loads it with ``skill.load``.
    """
    if not isinstance(declared, list):
        raise ValueError(f"Skill {key} preload_when must be a list of conditions")
    allowed_keys = {"object", "view", "source", "trigger_source", "order"}
    for item in declared:
        if (
            not isinstance(item, dict)
            or not {"object", "view", "order"} <= set(item) <= allowed_keys
            or item["object"] not in PRELOAD_OBJECTS
            or item["view"] not in PRELOAD_VIEWS
            or item.get("source", "customer_original") not in PRELOAD_SOURCES
            or (
                "trigger_source" in item
                and item["trigger_source"] not in PRELOAD_TRIGGERS
            )
            or type(item["order"]) is not int
        ):
            raise ValueError(f"Skill {key} declares a preload condition the server cannot check")
        if item["object"] == "proposal" and item["view"] not in {"drafting", "reviewing"}:
            raise ValueError(f"Skill {key} declares a preload condition the server cannot check")
    return declared


class SkillCatalog(Catalog):
    answer_type = BusinessAnswer
    evidence_types = {"assistant_extract": ExtractedEvidence, "assistant_compare": ComparedEvidence}

    def __init__(self, directory=None, *, prompt_version=None, require_rubrics: bool | None = None):
        from pdos_next.agent.memory.scope_assemble import validate_recipe
        from pdos_next.agent.session.context_projection import load_contracts
        from pdos_next.agent.subtasks.extract_schemas import draft_registry
        from pdos_next.agent.subtasks.ref_projections import default_ref_projections

        super().__init__(
            directory,
            prompt_version=prompt_version,
            context_loader=load_contracts,
            require_rubrics=require_rubrics,
        )
        rows = draft_registry()
        projections = default_ref_projections()
        for skill in self._skills.values():
            if "x-memory" in skill.metadata["context_schema"]:
                validate_recipe(skill.metadata["context_schema"]["x-memory"])
            preload_conditions(skill.key, skill.metadata["preload_when"])
            policy_id = skill.metadata.get("finish_policy")
            if policy_id is not None and policy_id not in FINISH_POLICIES:
                raise ValueError(f"Skill {skill.key} declares unregistered finish_policy")
            verifier_ids = skill.metadata.get("verifier_ids")
            if verifier_ids is not None:
                if not isinstance(verifier_ids, list) or any(
                    not isinstance(v, str) or v not in VERIFIER_IDS for v in verifier_ids
                ):
                    raise ValueError(f"Skill {skill.key} declares unregistered verifier_ids")
            ref_ids = skill.metadata.get("ref_projections")
            if ref_ids is not None:
                if not isinstance(ref_ids, list) or any(
                    not isinstance(rid, str) or rid not in projections.ids for rid in ref_ids
                ):
                    raise ValueError(f"Skill {skill.key} declares unregistered ref_projections")
            for declaration in skill.row_schemas:
                try:
                    rows.rows_model(declaration)
                except ValueError:
                    raise ValueError(
                        f"Skill {skill.key} declares an unregistered extraction row contract"
                    ) from None

    def preloaded(self, view, sources=(), *, object_kind="proposal", trigger_source=None):
        """Skills the server preloads for ``object_kind`` in ``view``, in declared order."""
        matched = []
        for skill in self._skills.values():
            for condition in skill.metadata["preload_when"]:
                if (
                    condition["object"] == object_kind
                    and condition["view"] == view
                    and condition.get("source", None) in {None, *sources}
                    and (
                        condition.get("trigger_source") is None
                        or condition.get("trigger_source") == trigger_source
                    )
                ):
                    matched.append((condition["order"], skill.key))
                    break
        return tuple(key for _, key in sorted(matched))

    def deterministic_finish(self, loaded_keys, turns, goal, results, scope):
        """Dispatch registered host finish_policy when the sole loaded skill declares one."""
        keys = tuple(loaded_keys)
        if len(keys) != 1:
            return None
        skill = self.configuration(keys[0])
        if skill is None:
            return None
        policy_id = skill.metadata.get("finish_policy")
        handler = FINISH_POLICIES.get(policy_id) if policy_id else None
        if handler is None:
            return None
        return handler(turns, goal, results, scope)

