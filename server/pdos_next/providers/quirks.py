"""Provider quirks adapters: route-selected repairs of a model's documented wire defects.

The core wire (.agent_wire, .agent_client) names no model and no tool. A route
selects the registered QuirkProfiles that match its codec and model; their union
decides how tool definitions are written out and how returned arguments are
repaired before the domain call is recorded (P206).

Argument repair walks the tool's own registered input_schema. It only rewrites a
value that the declared schema can never accept (an object where only an array
or a string is allowed, a string where only an object or an array is), so no
valid argument is ever changed and the domain still validates every result.
Where a tool deliberately leaves an object open (``additionalProperties: true``
whose shape the domain picks by a sibling ``kind``), a profile may declare an
OpenObjectOverlay naming the array fields of each kind; nothing else is inferred.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from .client import json_value

MINIMAX_CODEC = "minimax-functions/v1"

# Argument repair rules, in the order they are tried at one node.
EMPTY_TEXT_ARRAY = "empty_text_array"  # "" where only an array is allowed -> []
EMPTY_OBJECT_NULL = "empty_object_null"  # {} where null but no object is allowed -> None
EMPTY_OBJECT_ARRAY = "empty_object_array"  # {} where an array but no object/null -> []
ITEM_ENVELOPE = "item_envelope"  # {"item": x} where only an array is allowed -> list
JSON_CONTAINER = "json_container"  # JSON text where only an object/array is allowed
ALL_RULES = (EMPTY_TEXT_ARRAY, EMPTY_OBJECT_NULL, EMPTY_OBJECT_ARRAY, ITEM_ENVELOPE,
             JSON_CONTAINER)
# What ledgers written before the empty-field repair recorded (replay only).
ENVELOPE_RULES = (ITEM_ENVELOPE,)


@dataclass(frozen=True)
class OpenObjectOverlay:
    """Array fields of an open object whose shape the domain selects by a sibling key.

    ``path`` addresses the parent object (``*`` for any array element); ``field``
    is its open property and ``discriminator`` the sibling naming the variant.
    """

    tool: str
    path: tuple[str, ...]
    discriminator: str
    field: str
    arrays: Mapping[str, tuple[str, ...]]

    def schema(self, kind):
        names = self.arrays.get(kind) if isinstance(kind, str) else None
        if not names:
            return {}
        return {"type": "object", "additionalProperties": True,
                "properties": {name: {"type": "array"} for name in names}}


@dataclass(frozen=True)
class QuirkProfile:
    """One documented defect set. ``models`` empty means every model on the codec."""

    key: str
    codec: str
    models: frozenset[str] = frozenset()
    inline_schema_refs: bool = False
    optional_objects_as_objects: bool = False
    protocol_example: bool = False
    argument_rules: tuple[str, ...] = ()
    overlays: tuple[OpenObjectOverlay, ...] = ()

    def applies(self, route):
        return (getattr(route, "agent_response_codec", None) == self.codec
                and (not self.models or getattr(route, "model", None) in self.models))


@dataclass(frozen=True)
class Quirks:
    """The union of the profiles a route selects; empty for an ordinary route."""

    keys: tuple[str, ...] = ()
    inline_schema_refs: bool = False
    optional_objects_as_objects: bool = False
    protocol_example: bool = False
    argument_rules: tuple[str, ...] = ()
    overlays: tuple[OpenObjectOverlay, ...] = field(default=())

    def wire_schemas(self, tools, output_schema):
        """Tool definitions and the output schema as this route sends them."""
        if not (self.inline_schema_refs or self.optional_objects_as_objects):
            return tools, output_schema

        def written(schema):
            if self.inline_schema_refs:
                schema = inline_refs(schema)
            if self.optional_objects_as_objects:
                schema = optional_objects(schema)
            return schema

        return [
            {**tool, "parameters": written(tool["parameters"])}
            if isinstance(tool, dict) and "parameters" in tool else tool
            for tool in tools or []
        ], written(output_schema)

    def decode_arguments(self, name, arguments, schema, *, rules=None):
        """Repair a business call's arguments against its registered input_schema."""
        rules = self.argument_rules if rules is None else tuple(
            rule for rule in rules if rule in self.argument_rules)
        if not rules or not isinstance(arguments, dict) or not isinstance(schema, dict):
            return arguments
        overlays = {overlay.path: overlay for overlay in self.overlays if overlay.tool == name}
        return _decode(arguments, inline_refs(schema), (), overlays, rules)


def _json_type(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object" if isinstance(value, dict) else None


def allowed_types(schema):
    """The JSON types a schema admits, or None when it admits anything."""
    if not isinstance(schema, dict):
        return None
    branches = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(branches, list):
        result = set()
        for branch in branches:
            admitted = allowed_types(branch)
            if admitted is None:
                return None
            result |= admitted
        return result
    declared = schema.get("type")
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list):
        return set(declared)
    if "enum" in schema and isinstance(schema["enum"], list):
        return {_json_type(item) for item in schema["enum"]}
    if "const" in schema:
        return {_json_type(schema["const"])}
    if "properties" in schema:
        return {"object"}
    if "items" in schema:
        return {"array"}
    return None


def _admits(admitted, kind):
    return admitted is None or kind in admitted or (kind == "integer" and "number" in admitted)


def _repair(value, admitted, rules):
    """The value a certainly invalid input stands for, or the input unchanged."""
    if admitted is None or _admits(admitted, _json_type(value)):
        return value
    if EMPTY_TEXT_ARRAY in rules and value == "" and "array" in admitted:
        return []
    if value == {}:
        if EMPTY_OBJECT_NULL in rules and "null" in admitted:
            return None
        if EMPTY_OBJECT_ARRAY in rules and "array" in admitted:
            return []
    if (ITEM_ENVELOPE in rules and isinstance(value, dict) and value.keys() == {"item"}
            and "array" in admitted):
        item = value["item"]
        return item if isinstance(item, list) else [item]
    if JSON_CONTAINER in rules and isinstance(value, str) and admitted & {"object", "array"}:
        try:
            decoded = json_value(value)
        except (ValueError, RecursionError):
            return value
        if _json_type(decoded) in admitted & {"object", "array"}:
            return decoded
    return value


def _branch(schema, value):
    """The subschema that describes this value, for walking into it."""
    if not isinstance(schema, dict):
        return {}
    branches = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(branches, list):
        kind = _json_type(value)
        return next((_branch(branch, value) for branch in branches
                     if _admits(allowed_types(branch), kind)), {})
    return schema


def _decode(value, schema, path, overlays, rules):
    value = _repair(value, allowed_types(schema), rules)
    schema = _branch(schema, value)
    if isinstance(value, list):
        items = schema.get("items")
        if not isinstance(items, dict):
            return value
        return [_decode(item, items, (*path, "*"), overlays, rules) for item in value]
    if not isinstance(value, dict):
        return value
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    extra = schema.get("additionalProperties", True)
    overlay = overlays.get(path)
    result = {}
    for key, child in value.items():
        if overlay is not None and key == overlay.field:
            child_schema = overlay.schema(value.get(overlay.discriminator))
        elif key in properties:
            child_schema = properties[key]
        elif isinstance(extra, dict):
            child_schema = extra
        else:
            # Undeclared or open: nothing is known about this value, so it stays.
            result[key] = child
            continue
        result[key] = _decode(child, child_schema, (*path, key), overlays, rules)
    return result


def decimal_text(arguments, schema):
    """Numbers with a fraction written as text wherever the schema declares a decimal.

    Not a provider defect: a recorded call must be provable in PostgreSQL, whose read
    guard accepts whole numbers and text only, because jsonb cannot give back how a
    float was written (schema_s0_0743, D1022). A Decimal field is declared as
    ``anyOf [number, string with a pattern]`` and takes both forms, so the text means
    the same value. A number of more than 15 significant digits may already have lost
    some in parsing and is left for the domain to refuse.
    """
    if not isinstance(arguments, dict) or not isinstance(schema, dict):
        return arguments
    return _decimals(arguments, inline_refs(schema))


def _leaves(schema):
    """Every alternative of a value, an optional field's nested ones included."""
    if not isinstance(schema, dict):
        return []
    branches = schema.get("anyOf") or schema.get("oneOf")
    if not isinstance(branches, list):
        return [schema]
    return [leaf for branch in branches for leaf in _leaves(branch)]


def _decimals(value, schema):
    if isinstance(value, float):
        branches = _leaves(schema)
        texts = [b for b in branches if b.get("type") == "string"]
        if not (texts and all("pattern" in b for b in texts)
                and any(b.get("type") == "number" for b in branches)):
            return value
        exact = Decimal(repr(value))
        if not exact.is_finite() or len(exact.as_tuple().digits) > 15 or abs(
                exact.adjusted()) > 30:
            return value
        return format(exact, "f")
    schema = _branch(schema, value)
    if isinstance(value, list):
        items = schema.get("items")
        return [_decimals(item, items) for item in value] if isinstance(items, dict) else value
    if isinstance(value, dict):
        declared = schema.get("properties") or {}
        extra = schema.get("additionalProperties")
        return {key: _decimals(child, declared.get(key, extra)) for key, child in value.items()}
    return value


def inline_refs(schema):
    """The same JSON Schema with its local ``#/$defs/...`` references written out.

    MiniMax-M3 does not resolve ``$ref`` in function parameters. An array under a
    referenced object comes back as ``{"item": ...}`` and the arguments stop there,
    mid-object, in an otherwise complete reply (2026-11-18: 8 of 8 replayed final
    outputs with question options were cut; 0 of 6 once the references were written
    out; evidence: pdos-next-prompt-layout-ab-20261117/diagnosis.md). A schema that
    refers to itself, or to anything but its own ``$defs``, is returned unchanged.
    """
    if not isinstance(schema, dict):
        return schema
    definitions = schema.get("$defs") or {}

    def expand(node, open_names):
        if isinstance(node, list):
            return [expand(item, open_names) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            prefix, _, name = str(node["$ref"]).rpartition("/")
            if prefix != "#/$defs" or name not in definitions or name in open_names:
                raise LookupError(node["$ref"])
            return {
                **expand(definitions[name], open_names | {name}),
                **{key: expand(value, open_names) for key, value in node.items()
                   if key != "$ref"},
            }
        return {key: expand(value, open_names) for key, value in node.items()
                if key != "$defs"}

    try:
        return expand(schema, frozenset())
    except LookupError:
        return schema


def optional_objects(schema):
    """Optional object parameters declared as ``anyOf [object, null]`` sent as the object.

    MiniMax-M3 drops a large object under such a parameter: the model writes it (the
    output tokens are billed) and the arguments come back with ``null`` in its place.
    2026-11-22, D652: a 22-task plan draft under ``work.plan.apply`` came back null 3
    of 5 times with the null branch and 0 of 5 without it, at the same output budget
    (evidence: pdos-next-context-d642-20261122). Only a property that defaults to
    null is changed, so leaving it out still means the same thing to the server, and
    the registered schema it validates against is not touched.
    """
    if isinstance(schema, list):
        return [optional_objects(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    value = {key: optional_objects(item) for key, item in schema.items()}
    properties = value.get("properties")
    if isinstance(properties, dict):
        for name, item in properties.items():
            branches = item.get("anyOf") if isinstance(item, dict) else None
            if (not isinstance(branches, list) or len(branches) != 2
                    or {"type": "null"} not in branches or "default" not in item
                    or item["default"] is not None):
                continue
            kept = next(branch for branch in branches if branch != {"type": "null"})
            if not isinstance(kept, dict) or kept.get("type") != "object":
                continue
            properties[name] = {
                **{key: part for key, part in item.items() if key not in {"anyOf", "default"}},
                **kept,
            }
    return value


# category.create leaves each knowledge row's ``content`` open: the domain validates
# it by ``kind`` (domain/categories/preproject/category_schemas.CONTENT_TYPES). These
# are that mapping's top-level list fields; a test derives the same set from the
# domain models, so a new list field fails the test instead of silently not decoding.
CATEGORY_CONTENT_ARRAYS = OpenObjectOverlay(
    tool="category.create", path=("groups", "knowledge", "*"), discriminator="kind",
    field="content", arrays={
        "boundary": ("includes", "excludes", "criteria", "edge_cases"),
        "segment": ("jtbd", "buying_criteria", "channels", "regions"),
        "competitor": ("metrics", "features", "prices", "segment_refs"),
        "voice": ("representative_refs",),
    },
)

PROFILES: list[QuirkProfile] = [
    # Every model behind the MiniMax endpoint: written-out $ref and optional objects.
    QuirkProfile(key="minimax-functions", codec=MINIMAX_CODEC, inline_schema_refs=True,
                 optional_objects_as_objects=True),
    # MiniMax-M3 also returns arrays as {"item": ...}, JSON text for containers and
    # {} / "" for empty fields (D610/D652 captures), and keeps a protocol example.
    QuirkProfile(key="minimax-m3", codec=MINIMAX_CODEC, models=frozenset({"MiniMax-M3"}),
                 protocol_example=True, argument_rules=ALL_RULES,
                 overlays=(CATEGORY_CONTENT_ARRAYS,)),
    # Qwen3.8 models occasionally serialize array/object tool arguments as JSON strings
    # (2026-12-16 P06 capture: citation_ids='["..."]', params='{"..."}').
    QuirkProfile(key="qwen38-functions", codec="openai-functions/v1",
                 models=frozenset({"qwen3.8-flash", "qwen3.8-max"}),
                 argument_rules=(JSON_CONTAINER,)),
    QuirkProfile(key="qwen38-native", codec="native-schema/v1",
                 models=frozenset({"qwen3.8-flash", "qwen3.8-max"}),
                 argument_rules=(JSON_CONTAINER,)),
]


def register(profile: QuirkProfile):
    """Add a profile (tests, or a newly documented provider defect)."""
    if any(existing.key == profile.key for existing in PROFILES):
        raise ValueError(f"Duplicate quirk profile {profile.key}")
    PROFILES.append(profile)


def quirks_for(route, profiles: Iterable[QuirkProfile] | None = None) -> Quirks:
    selected = [profile for profile in (PROFILES if profiles is None else profiles)
                if profile.applies(route)]
    if not selected:
        return Quirks()
    rules = [rule for rule in ALL_RULES
             if any(rule in profile.argument_rules for profile in selected)]
    return Quirks(
        keys=tuple(profile.key for profile in selected),
        inline_schema_refs=any(profile.inline_schema_refs for profile in selected),
        optional_objects_as_objects=any(
            profile.optional_objects_as_objects for profile in selected),
        protocol_example=any(profile.protocol_example for profile in selected),
        argument_rules=tuple(rules),
        overlays=tuple(overlay for profile in selected for overlay in profile.overlays),
    )
