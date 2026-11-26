"""Validate the installed skill packages and their host-owned preload and row contracts."""
from pdos_next.agent.enterprise_search.assistant_schemas import ComparedEvidence, ExtractedEvidence
from pdos_next.agent.kernel.skills import SkillCatalog as Catalog

from .answer_schema import BusinessAnswer

# What the server itself can tell about a run bound to a proposal (P76 item 4c): whether
# the requester is reviewing the current G0 submission or working on the draft, and
# whether the run read a parsed, clean customer original of that proposal.
PRELOAD_VIEWS = frozenset({"drafting", "reviewing"})
PRELOAD_SOURCES = frozenset({"customer_original"})


def preload_conditions(key, declared):
    """Validate ``preload_when``: only conditions the server checks itself.

    An empty list means the server never preloads the skill; the page that needs it
    requests it, an automation rule names it, or 小Pai loads it with ``skill.load``.
    """
    if not isinstance(declared, list):
        raise ValueError(f"Skill {key} preload_when must be a list of conditions")
    for item in declared:
        if (
            not isinstance(item, dict)
            or not {"object", "view", "order"} <= set(item) <= {"object", "view", "source", "order"}
            or item["object"] != "proposal"
            or item["view"] not in PRELOAD_VIEWS
            or item.get("source", "customer_original") not in PRELOAD_SOURCES
            or type(item["order"]) is not int
        ):
            raise ValueError(f"Skill {key} declares a preload condition the server cannot check")
    return declared


class SkillCatalog(Catalog):
    answer_type = BusinessAnswer
    evidence_types = {"assistant_extract": ExtractedEvidence, "assistant_compare": ComparedEvidence}

    def __init__(self, directory=None, *, prompt_version=None):
        from pdos_next.agent.memory.scope_assemble import validate_recipe
        from pdos_next.agent.session.context_projection import load_contracts
        from pdos_next.agent.subtasks.extract_schemas import draft_registry

        super().__init__(directory, prompt_version=prompt_version, context_loader=load_contracts)
        rows = draft_registry()
        for skill in self._skills.values():
            if "x-memory" in skill.metadata["context_schema"]:
                validate_recipe(skill.metadata["context_schema"]["x-memory"])
            preload_conditions(skill.key, skill.metadata["preload_when"])
            for declaration in skill.row_schemas:
                try:
                    rows.rows_model(declaration)
                except ValueError:
                    raise ValueError(
                        f"Skill {skill.key} declares an unregistered extraction row contract"
                    ) from None

    def preloaded(self, view, sources=()):
        """Skills the server preloads for a proposal run in ``view``, in declared order."""
        matched = []
        for skill in self._skills.values():
            for condition in skill.metadata["preload_when"]:
                if condition["view"] == view and condition.get("source", None) in {
                    None, *sources,
                }:
                    matched.append((condition["order"], skill.key))
                    break
        return tuple(key for _, key in sorted(matched))

    def deterministic_finish(self, loaded_keys, turns, goal, results, scope):
        """Short-circuit standard progress intake when every extracted row has a candidate."""
        if set(loaded_keys) != {"progress_intake"} or turns != 2:
            return None
        from pdos_next.agent.subtasks.extracted_progress_summary import GOALS, summary

        if goal not in GOALS:
            return None
        return summary(results, scope.project_id)

