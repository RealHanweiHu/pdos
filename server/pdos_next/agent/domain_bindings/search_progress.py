"""Identify fixed sources from completed retrievals. Protocol citation IDs change per call."""

from pdos_next.core.service import digest

_ITEM_KEYS = {
    "assistant.search": ("source_type", "source_id", "source_revision"),
    "evidence.search": ("artifact_id", "revision"),
    "category.knowledge.list": ("lineage_id", "version"),
    "category.parameters.list": ("parameter_id", "version"),
    "memory.search": ("run_id",),
}


def source_keys(call, value):
    """None means the batch cannot establish lack of progress, including incomplete coverage."""
    from pdos_next.errors import DomainError

    from .primitive_facades import unwrap_facade_request

    try:
        name, arguments = unwrap_facade_request(call.name, call.arguments)
    except DomainError:
        return None
    keys = _ITEM_KEYS.get(name)
    if (not keys or not isinstance(value, dict) or "error" in value
            or any(arguments.get(k) for k in ("cursor", "offset"))
            or value.get("truncated") or value.get("next_cursor") or value.get("next_offset")):
        return None
    if name == "assistant.search":
        coverage = value.get("coverage")
        if not isinstance(coverage, dict) or coverage.get("status") != "current":
            return None
    groups = [("items", keys)]
    if name == "memory.search":
        if (value.get("status") != "completed" or value.get("unavailable_kinds")
                or any(value.get(k, "completed") != "completed"
                       for k in ("notes_status", "scope_notes_status"))):
            return None
        groups.extend((field, ("note_id", "revision"))
                      for field in ("notes", "scope_notes") if field in value)
    identities = set()
    for field, fields in groups:
        rows = value.get(field)
        if not isinstance(rows, list):
            return None
        for row in rows:
            if not isinstance(row, dict) or any(row.get(key) is None for key in fields):
                return None
            identities.add(digest([name, field, *(row[key] for key in fields)]))
    return identities
