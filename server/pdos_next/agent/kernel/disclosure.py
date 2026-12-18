"""Per-call tool disclosure derived from the one registry; only the server authors it.

A loaded skill already decides which skill-gated commands 小Pai may *call*
(``ToolRegistry.authorize``). Disclosure applies the same server fact one step
earlier, to what it may *see*: an undisclosed command never reaches the model's
context instead of being refused after it asks. Both sides read the same
``ToolSpec.requires_loaded_skill``, so visibility cannot drift from callability.

Anything callable without a loaded skill therefore stays disclosed: core reads
and research. Specialist compute/read tools with ``skill_gated=True`` follow the
same rule as writes (P202). What a run stops seeing is exactly the set it would
have been refused for asking.

Nothing here reads model output. Callers pass the operation names the server
itself resolved from verified SkillBindings, never a set the model proposed.
Without ``previous_order``, order follows ``ToolRegistry.definitions`` (``rank``
then name with facade primitives, plain name order otherwise) so the digest is
stable across worker processes. With ``previous_order``
(P202), already-disclosed eligible tools stay in their exact prior prefix order
and newly disclosed tools append at the tail in registry alphabetical order.
"""

from collections.abc import Iterable, Mapping

from pdos_next.errors import DomainError

from .prompts import capabilities

# Always disclosed: without it 小Pai could never ask for a skill to be loaded.
CORE = frozenset({"skill.load"})


def uses_facade_primitives(versions: Mapping | None, isolation: str) -> bool:
    """Whether the prompt recorded on ``versions`` for ``isolation`` uses D792 facades."""
    if isolation != "main" or not isinstance(versions, Mapping):
        return False
    identities = versions.get("prompt_identities")
    if not isinstance(identities, Mapping):
        return False
    entry = identities.get(isolation)
    version = entry.get("version") if isinstance(entry, Mapping) else None
    return capabilities(version).facade_primitives


def _ordered(registry, isolation, *, scope=None, facade_primitives: bool = False):
    """The isolation's full disclosable list, in the registry's own order."""
    return registry.definitions(
        isolation, scope=scope, facade_primitives=facade_primitives,
    )


def skill_operations(skills: Iterable) -> frozenset[str]:
    """Union the ``operations`` of already-resolved skills.

    Takes Skill objects the caller loaded from the catalog for the current
    scope, not keys from the model and not raw ``allowed_operations`` metadata.
    """
    names: set[str] = set()
    for skill in skills:
        operations = getattr(skill, "operations", None)
        if operations is None or isinstance(operations, (str, bytes, Mapping)):
            raise DomainError("VALIDATION_FAILED", "技能操作集合须来自已解析的技能包。")
        for name in operations:
            if not isinstance(name, str) or not name:
                raise DomainError("VALIDATION_FAILED", "技能操作名须为登记的工具名。")
            names.add(name)
    return frozenset(names)


def disclosure(
    registry,
    isolation="main",
    operations: Iterable[str] = (),
    scope=None,
    *,
    previous_order: Iterable[str] = (),
    facade_primitives: bool = False,
):
    """Return the tool definitions this model call may see.

    ``operations`` is the union of the loaded skills' allowed operations. An
    operation that this isolation may not disclose at all (an isolated
    original-text read, say) is skipped rather than widening the child's list;
    ``ToolRegistry.definitions`` remains the only source of what is disclosable.
    With ``scope``, a tool the run's bound scope can never satisfy is not disclosed
    (P76 item 4a), by the same ``ToolSpec.available_in`` that authorization checks.
    When ``previous_order`` is given (P202), already-disclosed eligible tools keep
    their exact earlier positions and newly disclosed tools are appended at the
    tail in registry alphabetical order.
    When ``facade_primitives`` is True (D792), compact Layer-0 facade primitives
    replace superseded fine-grained read/search tools while keeping all underlying
    specs registered in the registry.
    """
    if isinstance(operations, (str, bytes, Mapping)):
        raise DomainError("VALIDATION_FAILED", "披露须按操作名集合推导。")
    if isinstance(previous_order, (str, bytes, Mapping)):
        raise DomainError("VALIDATION_FAILED", "原披露顺序须为工具名序列。")
    allowed = frozenset(operations or ())
    if any(not isinstance(name, str) or not name for name in allowed):
        raise DomainError("VALIDATION_FAILED", "技能操作名须为登记的工具名。")
    prior = tuple(previous_order or ())
    if any(not isinstance(name, str) or not name for name in prior):
        raise DomainError("VALIDATION_FAILED", "技能操作名须为登记的工具名。")
    use_facades = bool(facade_primitives) and isolation == "main"
    eligible = [
        item
        for item in _ordered(
            registry, isolation, scope=scope, facade_primitives=use_facades,
        )
        if registry.get(item["name"]).available_in(scope)
        and (
            item["name"] in CORE
            or not registry.get(item["name"]).requires_loaded_skill
            or item["name"] in allowed
        )
    ]
    if not prior:
        return eligible
    by_name = {item["name"]: item for item in eligible}
    ordered = []
    seen: set[str] = set()
    for name in prior:
        if name in by_name and name not in seen:
            ordered.append(by_name[name])
            seen.add(name)
    ordered.extend(item for item in eligible if item["name"] not in seen)
    return ordered


def disclosed_names(
    registry,
    isolation="main",
    operations: Iterable[str] = (),
    scope=None,
    *,
    previous_order: Iterable[str] = (),
    facade_primitives: bool = False,
):
    return tuple(
        item["name"]
        for item in disclosure(
            registry,
            isolation,
            operations,
            scope,
            previous_order=previous_order,
            facade_primitives=facade_primitives,
        )
    )


def disclosure_digest(
    registry,
    isolation="main",
    operations: Iterable[str] = (),
    scope=None,
    *,
    previous_order: Iterable[str] = (),
    facade_primitives: bool = False,
):
    """Digest of this call's disclosure, comparable with the recorded binding.

    Deliberately ``digest`` of the same definition list the gateway sends, so a
    run whose loaded skills cover every gated tool keeps today's digest.
    """
    # Deferred like Skill.digest: pdos_next.core.service imports this module through
    # contracts -> snapshot_command, so a module-level import would be circular.
    from pdos_next.core.service import digest

    return digest(
        disclosure(
            registry,
            isolation,
            operations,
            scope,
            previous_order=previous_order,
            facade_primitives=facade_primitives,
        )
    )


def binding_operations(catalog, bindings: Iterable):
    """Operations the skills recorded on a model binding allowed, at their pinned version.

    Re-derives from the catalog instead of trusting a stored operation list, so a
    skill file edited after the call is a ``VERSION_CONFLICT`` rather than a
    silently wider disclosure. Enablement stays with ``validate_skill_load`` and
    ``ToolRegistry.authorize``; this answers only what the call could see.
    """
    operations = set()
    for binding in bindings:
        skill = catalog.configuration(getattr(binding, "key", None))
        if (
            skill is None
            or skill.version != getattr(binding, "version", None)
            or skill.digest != getattr(binding, "digest", None)
        ):
            raise DomainError("VERSION_CONFLICT", "原已加载技能内容或版本已变化。")
        operations.update(skill.visible_operations(getattr(binding, "tool_groups", ())))
    return frozenset(operations)


CHAIN_KEY = "tool_disclosures"


def recorded_order(versions: Mapping | None, isolation: str) -> tuple[str, ...]:
    """The recorded append-only tool name order for this isolation, or empty."""
    if not isinstance(versions, Mapping):
        return ()
    entry = (versions.get(CHAIN_KEY) or {}).get(isolation) or {}
    names = entry.get("names")
    return tuple(names) if isinstance(names, (list, tuple)) else ()


def record_disclosure(
    versions: Mapping,
    isolation: str,
    names: Iterable[str],
    value: str,
    *,
    preserve_order: bool = False,
):
    """Return the versions patch for one call's disclosure, enforcing growth.

    The run keeps the latest digest where it always kept it, plus an append-only
    chain so an earlier model call's narrower disclosure stays verifiable after a
    skill load widens it. Nothing is ever removed or rewritten.
    """
    chain = dict(versions.get(CHAIN_KEY) or {})
    entry = dict(chain.get(isolation) or {})
    current = tuple(names)
    check_growth(entry.get("names") or (), current, preserve_order=preserve_order)
    digests = list(entry.get("chain") or ())
    if value not in digests:
        digests.append(value)
    chain[isolation] = {"names": list(current), "chain": digests}
    return chain


def disclosed_in_run(versions: Mapping, isolation: str, value: str):
    """Whether this digest was a disclosure this run actually made.

    Accepts the run's current disclosure and any earlier one in the chain: a run
    that loaded a skill mid-way must not invalidate the proofs of the calls it
    already made under the narrower list.
    """
    if not isinstance(versions, Mapping):
        return False
    latest = (versions.get("tool_definitions") or {}).get(isolation)
    if value and value == latest:
        return True
    entry = (versions.get(CHAIN_KEY) or {}).get(isolation) or {}
    return bool(value) and value in tuple(entry.get("chain") or ())


def check_growth(
    previous: Iterable[str],
    current: Iterable[str],
    *,
    preserve_order: bool = False,
):
    """Disclosure may only grow within a run, and only by loading skills.

    A shrinking or diverging list would let a later call claim a narrower
    surface than the one an earlier reply was actually produced against.
    When ``preserve_order`` is True (P202), already-disclosed tools must keep
    their exact prefix positions so newly disclosed tools append only.
    """
    prev_tuple = tuple(previous or ())
    curr_tuple = tuple(current or ())
    before, after = frozenset(prev_tuple), frozenset(curr_tuple)
    if not before <= after:
        raise DomainError(
            "VERSION_CONFLICT",
            "原运行已披露的工具不能收回或替换。",
            detail={"reason_key": "disclosure_not_monotonic"},
        )
    if preserve_order and curr_tuple[: len(prev_tuple)] != prev_tuple:
        raise DomainError(
            "VERSION_CONFLICT",
            "原运行已披露的工具顺序不能改变。",
            detail={"reason_key": "disclosure_order_changed"},
        )
    return tuple(sorted(after - before))


def incomplete_views(results):
    """Only a child which received every fragment may verify the original page."""
    pending = []
    for entry in results:
        view = entry.get("model_view", {})
        if entry.get("tool") == "result.read" or not view:
            continue
        handle, total = view["result_handle"], view["total_pages"]
        received = {view["page"]}
        for other in results:
            page = other.get("value", {})
            if (other.get("tool") == "result.read" and page.get("result_handle") == handle
                    and not page.get("error") and page.get("total_pages") == total):
                received.add(page["page"])
        missing = sorted(set(range(1, total + 1)) - received)
        if missing:
            pending.append({"handle": handle, "missing_pages": missing[:40],
                            "remaining_pages": len(missing), "tool": "result.read"})
    return pending
