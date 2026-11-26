"""P198: a mapped spec item takes its key, value type and unit from the parameter version.

D680: proposal_drafting wrote fourteen spec items with invented field names and no
``key``/``parameter``/``value_type``, and the whole ``proposal.create`` was refused. A
spec item that names ``parameter_id`` and ``parameter_version`` now only needs its value
and its own judgement; what the dictionary already fixes is filled in from the version
before validation. A value the model did write must agree with the version, and the
filled item is an ordinary item, so every domain check still applies.
"""

from copy import deepcopy
from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.categories.preproject.access import fail

# Model-facing corrections. They name fields only, so the D245 echo filter keeps them.
PARAMETER_UNREADABLE = (
    "parameter_id 填 category.parameters.list 每项的 parameter_id（不是该项的 id），"
    "parameter_version 填它的 version；字典里没有对应参数就不写这两项，"
    "写成待映射条目（key、parameter、value_type 自己写全）。"
)
DISAGREES = (
    "映射到字典参数的规格条目，key、value_type 和 unit 由服务器按参数版本补全，可以省略；"
    "写了就要与参数版本一致。原文单位与字典不同时不要带 parameter_id，写成待映射条目。"
)
# Fields the parameter version fixes; ``parameter`` is the display name and is only
# filled when missing, since the domain does not bind it to the version.
CHECKED = ("key", "value_type", "unit")


def fill_spec_parameters(session, run, operation, arguments):
    """Arguments with each mapped spec item completed from its parameter version."""
    located = _items(operation, arguments)
    if not located:
        return arguments
    filled = deepcopy(arguments)
    for path, item in _items(operation, filled):
        content = item.get("content")
        if not isinstance(content, dict) or content.get("parameter_id") in (None, ""):
            continue
        identity, version = _identity(content)
        if identity is None:
            continue  # Field validation reports the malformed value with its path.
        parameter = _parameter(session, run, identity, version, path)
        expected = {
            "key": parameter.key,
            "value_type": parameter.value_type,
            "unit": parameter.unit,
        }
        for field in CHECKED:
            given = content.get(field)
            if given is None or (field != "unit" and given == ""):
                content[field] = expected[field]
            elif given != expected[field]:
                fail(
                    "VALIDATION_FAILED",
                    "spec_parameter_mismatch",
                    f"{path}.content.{field}：{DISAGREES}",
                    fields=[{"path": f"{path}.content.{field}", "type": "spec_parameter_mismatch"}],
                )
        if not content.get("parameter"):
            content["parameter"] = parameter.name
        # D749 run 1: a boolean written as JSON true/false; the DTO keeps "true"/"false".
        if content.get("value_type") == "boolean" and type(content.get("text_value")) is bool:
            content["text_value"] = "true" if content["text_value"] else "false"
    return filled


def _items(operation, arguments):
    if not isinstance(arguments, dict):
        return []
    if operation == "proposal.item.patch":
        rows, prefix = arguments.get("ops"), "ops"
    elif operation == "proposal.create":
        groups = arguments.get("groups")
        rows, prefix = (groups.get("items") if isinstance(groups, dict) else None), "groups.items"
    else:
        return []
    if not isinstance(rows, list):
        return []
    return [
        (f"{prefix}.{index}", row)
        for index, row in enumerate(rows)
        if isinstance(row, dict) and row.get("kind") == "spec"
        and row.get("op", "upsert") != "remove"
    ]


def _identity(content):
    try:
        identity = UUID(str(content["parameter_id"]))
        version = content.get("parameter_version")
        if isinstance(version, str) and version.isascii() and version.isdecimal():
            version = int(version)
        if type(version) is not int or version < 1:
            return None, None
    except (ValueError, TypeError, AttributeError):
        return None, None
    return identity, version


def _parameter(session, run, identity, version, path):
    from pdos_next.domain.categories.preproject.category_models import ParameterVersion

    row = session.scalar(
        select(ParameterVersion).where(
            ParameterVersion.tenant_id == run.tenant_id,
            ParameterVersion.category_id == run.category_id,
            ParameterVersion.parameter_id == identity,
            ParameterVersion.version == version,
        )
    )
    if row is None:
        fail(
            "VALIDATION_FAILED",
            "parameter_unreadable",
            f"{path}.content.parameter_id：{PARAMETER_UNREADABLE}",
            fields=[{"path": f"{path}.content.parameter_id", "type": "parameter_unreadable"}],
        )
    return row
