"""Reuse plans for the scalar SELECTs called by native row policies."""

from hashlib import sha256

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0947"
down_revision = "s0_0946"
branch_labels = depends_on = None

# Pin the predecessor's single-row, single-boolean SELECTs. PostgreSQL keeps
# the function OID, owner, dependent policies and EXECUTE privileges on replace.
_PREDICATES = {
    "category_access(uuid,uuid,boolean)": (
        "664b51d2b17d4a78072e8012b8947d05a39dd1155022adbdd932900c556cb607"
    ),
    "definition_sources_visible(uuid,uuid,uuid,uuid)": (
        "2d853d1e9d8559ce00407696c2f5b4b41810651f7585cd8efd7664d6f36469ef"
    ),
    "direct_source_set_visible(uuid,uuid,uuid,jsonb)": (
        "7dc0c33566705299c54c88060104ff4d62d90e5b24b1a7a175a3f3248169910b"
    ),
    "m3_g0_result_reader(uuid,uuid,text,uuid)": (
        "5f87a0e5a49e8df8240f6093b024720afa16d60bf470d360bfbc86310f1e1dcf"
    ),
    "m3_result_access(uuid,uuid,text,uuid)": (
        "e25f4e6e74c614385ace09cc19769d6e9fc500a45d6aa89d5a9cf7944606c69f"
    ),
    "m3_reviewer(uuid,uuid,uuid)": (
        "273fa8240f6f5a2822ceff2d4e36a5d65e16a092371c547ecb382418e0808dd0"
    ),
    "project_definition_visible(uuid,uuid,uuid,uuid)": (
        "a93b635c3ad89ca6f1a6761ce6bdba1cc0c748ef4652c9e5a6fb1cd150a3eab8"
    ),
    "source_object_audience(uuid,uuid,text,uuid,uuid,text)": (
        "b7c30552bc1d5af49de5b486104acc737c537f3339df880d3eda6f5288b16d02"
    ),
}
# SQL functions give a column priority over a same-named argument.
_PREFIX = "#variable_conflict use_column\nBEGIN\n RETURN ("
_SUFFIX = ");\nEND;"


def _replace(*, upgrade):
    ordinary_owner()
    connection = op.get_bind()
    for signature, digest in _PREDICATES.items():
        body, definition = connection.execute(
            text(
                "SELECT prosrc, pg_catalog.pg_get_functiondef(oid) FROM pg_catalog.pg_proc "
                "WHERE oid=pg_catalog.to_regprocedure(:signature) AND prosecdef "
                "AND proowner=current_user::regrole AND provolatile='s' "
                "AND prorettype='boolean'::regtype AND NOT proretset"
            ),
            {"signature": "public." + signature},
        ).one()
        scalar = body if upgrade else body.removeprefix(_PREFIX).removesuffix(_SUFFIX)
        if sha256(scalar.encode()).hexdigest() != digest:
            raise RuntimeError(f"Unexpected predicate definition for {signature}")
        old, new = ("sql", "plpgsql") if upgrade else ("plpgsql", "sql")
        language = f" LANGUAGE {old}\n"
        expected = scalar if upgrade else _PREFIX + scalar + _SUFFIX
        header, separator, source = definition.partition("AS $function$")
        if language not in header or not separator or source != expected + "$function$\n":
            raise RuntimeError(f"Unexpected predicate DDL for {signature}")
        replacement = _PREFIX + scalar + _SUFFIX if upgrade else scalar
        # Use the original header (including defaults and fixed search_path).
        # The body is parameter-free DDL and can contain literal SQL colons.
        connection.exec_driver_sql(
            header.replace(language, f" LANGUAGE {new}\n")
            + separator + replacement + "$function$",
            execution_options={"no_parameters": True},
        )
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    _replace(upgrade=True)


def downgrade():
    _replace(upgrade=False)
