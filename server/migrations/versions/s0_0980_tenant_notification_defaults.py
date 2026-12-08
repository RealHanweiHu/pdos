"""D391 / D414: tenant notification defaults, and working days from the tenant's own calendar.

- ``tenant_notification_defaults``: append-only versions of the two P41-9 defaults a tenant
  may change: the notification merge window (minutes, 1–1440) and 小Pai's mention cooldown
  (working days, 1–5). Every active principal of the tenant reads them; only an active human
  tenant administrator acting for themself writes (``account_administrator()``), a new
  revision directly after the current one. ``pdos_agent``, auth and dispatch get nothing.
- ``notification_defaults(tenant)``: the current values, or 10 minutes and 1 working day
  when none were saved. A definer function answering only for the session's own tenant, so
  every caller (小Pai included) reads the same defaults without reading the table.
- ``agent_mention_notify`` loses its ``p_cooldown`` argument: the cooldown is now decided
  here, as the tenant's working days (``work_calendar_add`` over the current factory
  calendar, Monday to Friday in Asia/Shanghai without one), not by the caller.
- ``notify_deactivated_handover`` merges with the tenant's window instead of a fixed 600 s;
  the Python callers of ``notification_emit`` pass the same value.
- ``tenant_work_timezone(tenant)``: the factory calendar's time zone (Asia/Shanghai without
  one); the spot-check sample's weeks (Monday to Sunday) now begin in it (D414).

Numbered on the real head s0_0979 (不可协商项 3).
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0980"
down_revision = "s0_0979"
branch_labels = depends_on = None

TABLE = "tenant_notification_defaults"
_REVOKED = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
_TENANT = "tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid"

# Filled from the exact reviewed ORM table (pdos_next.domain.my_work.notifications.models).
TABLE_SQL = (
    "\nCREATE TABLE tenant_notification_defaults (\n\trevision INTEGER NOT NULL, \n\tmerge_window_minutes INTEGER NOT NULL, \n\tmention_cooldown_days INTEGER NOT NULL, \n\treason VARCHAR(200) NOT NULL, \n\tauthor_id UUID NOT NULL, \n\trequest_key UUID NOT NULL, \n\trequest_sha256 VARCHAR(64) NOT NULL, \n\tid UUID NOT NULL, \n\ttenant_id UUID NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (tenant_id, id), \n\tUNIQUE (tenant_id, revision), \n\tUNIQUE (tenant_id, request_key), \n\tCONSTRAINT tenant_notification_default_author_fk FOREIGN KEY(tenant_id, author_id) REFERENCES principals (tenant_id, id), \n\tCONSTRAINT tenant_notification_default_shape CHECK (revision > 0 AND merge_window_minutes BETWEEN 1 AND 1440 AND mention_cooldown_days BETWEEN 1 AND 5 AND char_length(reason) BETWEEN 1 AND 200 AND request_sha256 ~ '^[0-9a-f]{64}$')\n)\n\n",
    "CREATE INDEX ix_tenant_notification_defaults_tenant_id ON tenant_notification_defaults (tenant_id)",
)

# A policy cannot read its own table, so the next revision comes from a definer function
# that answers only for the session's own tenant (as work_calendar_next_revision, s0_0870).
NEXT_REVISION = """CREATE FUNCTION public.tenant_notification_defaults_next_revision(p_tenant uuid) RETURNS integer
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT 1 + coalesce(max(d.revision), 0) FROM public.tenant_notification_defaults d
 WHERE p_tenant = nullif(current_setting('pdos.tenant_id',true),'')::uuid AND d.tenant_id=p_tenant
$$"""

DEFAULTS = """CREATE FUNCTION public.notification_defaults(p_tenant uuid)
 RETURNS TABLE(merge_window_seconds integer, mention_cooldown_days integer, revision integer)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF p_tenant IS DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid THEN
  RAISE EXCEPTION 'Notification defaults are read for the session tenant only' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT d.merge_window_minutes*60, d.mention_cooldown_days, d.revision
  FROM public.tenant_notification_defaults d WHERE d.tenant_id=p_tenant ORDER BY d.revision DESC LIMIT 1;
 IF NOT FOUND THEN
  -- P41-9 defaults until an administrator saves the tenant's own.
  RETURN QUERY SELECT 600, 1, 0;
 END IF;
END $$"""

TIMEZONE = """CREATE FUNCTION public.tenant_work_timezone(p_tenant uuid) RETURNS text
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT coalesce((SELECT v.timezone FROM public.work_calendar_versions v JOIN public.work_calendars c
   ON c.tenant_id=v.tenant_id AND c.id=v.calendar_id
  WHERE p_tenant = nullif(current_setting('pdos.tenant_id',true),'')::uuid
   AND c.tenant_id=p_tenant AND c.kind='factory'
  ORDER BY v.revision DESC LIMIT 1), 'Asia/Shanghai')
$$"""

SCHEMA_SQL = (
    *TABLE_SQL,
    f"ALTER TABLE public.{TABLE} ENABLE ROW LEVEL SECURITY",
    f"ALTER TABLE public.{TABLE} FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY owner_internal ON public.{TABLE} TO pdos_next_owner USING(true) WITH CHECK(true)",
    f"REVOKE ALL ON public.{TABLE} FROM {_REVOKED}",
    f"""CREATE POLICY {TABLE}_read ON public.{TABLE} FOR SELECT TO pdos_next_app USING({_TENANT}
 AND EXISTS(SELECT 1 FROM public.principals p WHERE p.tenant_id={TABLE}.tenant_id
   AND p.id=public.scope_actor() AND p.active))""",
    NEXT_REVISION,
    f"REVOKE ALL ON FUNCTION public.tenant_notification_defaults_next_revision(uuid) FROM {_REVOKED}",
    "GRANT EXECUTE ON FUNCTION public.tenant_notification_defaults_next_revision(uuid) TO pdos_next_app",
    f"""CREATE POLICY {TABLE}_save ON public.{TABLE} FOR INSERT TO pdos_next_app
 WITH CHECK({_TENANT} AND public.account_administrator() AND author_id=public.scope_actor()
  AND revision=public.tenant_notification_defaults_next_revision(tenant_id))""",
    f"CREATE TRIGGER {TABLE}_append_only BEFORE UPDATE OR DELETE ON public.{TABLE} "
    "FOR EACH ROW EXECUTE FUNCTION public.kernel_append_only()",
    f"GRANT SELECT,INSERT ON public.{TABLE} TO pdos_next_app",
    DEFAULTS,
    TIMEZONE,
    *(statement for signature in ("notification_defaults(uuid)", "tenant_work_timezone(uuid)") for statement in (
        f"REVOKE ALL ON FUNCTION public.{signature} FROM {_REVOKED}",
        f"GRANT EXECUTE ON FUNCTION public.{signature} TO pdos_next_app",
    )),
)

DOWNGRADE_SQL = (
    "DROP FUNCTION public.tenant_work_timezone(uuid)",
    "DROP FUNCTION public.notification_defaults(uuid)",
    f"DROP TABLE public.{TABLE}",
    "DROP FUNCTION public.tenant_notification_defaults_next_revision(uuid)",
)

OLD_MENTION = "public.agent_mention_notify(uuid,uuid,text,uuid,text,uuid,uuid,jsonb,integer)"
NEW_MENTION = "public.agent_mention_notify(uuid,uuid,text,uuid,text,uuid,uuid,jsonb)"
_MENTION_CHANGES = (
    ("p_latest jsonb, p_cooldown integer)", "p_latest jsonb)"),
    (
        "DECLARE proj projects; category text; mkey text; created uuid;",
        "DECLARE proj projects; category text; mkey text; created uuid; cooldown integer;",
    ),
    ("  OR p_cooldown NOT BETWEEN 86400 AND 432000 OR jsonb_typeof(p_latest)<>'object' THEN",
     "  OR jsonb_typeof(p_latest)<>'object' THEN"),
    (
        " -- Same object, same reason: one within the cooldown, read or not (P34-5, P41-9).\n",
        " -- Same object, same reason: one within the cooldown, read or not (P34-5, P41-9): the\n"
        " -- tenant's own number of working days on its factory calendar (D391, s0_0980).\n"
        " SELECT d.mention_cooldown_days INTO cooldown FROM public.notification_defaults(t) d;\n",
    ),
    (
        "AND n.first_at>=statement_timestamp()-make_interval(secs=>p_cooldown)",
        "AND statement_timestamp()<public.work_calendar_add(n.first_at,cooldown)",
    ),
)

SAMPLE = "public.kernel_skill_spot_check_sample(uuid,varchar,varchar,varchar,timestamptz,integer)"
_SAMPLE_CHANGES = (
    (
        "date_trunc('week',runs.s_at AT TIME ZONE 'Asia/Shanghai')::date AS s_week,",
        "date_trunc('week',runs.s_at AT TIME ZONE public.tenant_work_timezone(p_tenant))::date AS s_week,",
    ),
)


HANDOVER = "public.notify_deactivated_handover(uuid,uuid)"
_HANDOVER_CHANGES = (
    (
        "'member_handover', person, NULL, counts, 600) IS NOT NULL THEN",
        "'member_handover', person, NULL, counts,\n    (SELECT d.merge_window_seconds FROM public.notification_defaults(t) d)) IS NOT NULL THEN",
    ),
)


def _definition(regprocedure: str) -> str:
    return op.get_bind().exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()


def _changed(body: str, changes, regprocedure: str) -> str:
    for before, after in changes:
        if body.count(before) != 1:
            raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
        body = body.replace(before, after, 1)
    return body


def _execute(*statements: str) -> None:
    for sql in statements:
        op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def _swap_mention(old: str, new: str, changes) -> None:
    body = _changed(_definition(old), changes, old)
    _execute(
        f"DROP FUNCTION {old}",
        body,
        f"REVOKE ALL ON FUNCTION {new} FROM {_REVOKED}",
        f"GRANT EXECUTE ON FUNCTION {new} TO pdos_next_app",
    )


def upgrade():
    ordinary_owner()
    _execute(*SCHEMA_SQL)
    _swap_mention(OLD_MENTION, NEW_MENTION, _MENTION_CHANGES)
    _execute(_changed(_definition(SAMPLE), _SAMPLE_CHANGES, SAMPLE))
    _execute(_changed(_definition(HANDOVER), _HANDOVER_CHANGES, HANDOVER))
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _execute(
        f"""DO $$ BEGIN IF EXISTS(SELECT 1 FROM public.{TABLE}) THEN
     RAISE EXCEPTION 'Tenant notification defaults require s0_0980'; END IF; END $$"""
    )
    _execute(_changed(_definition(HANDOVER), [(a, b) for b, a in _HANDOVER_CHANGES], HANDOVER))
    _execute(_changed(_definition(SAMPLE), [(a, b) for b, a in _SAMPLE_CHANGES], SAMPLE))
    _swap_mention(NEW_MENTION, OLD_MENTION, [(a, b) for b, a in reversed(_MENTION_CHANGES)])
    _execute(*DOWNGRADE_SQL)
    op.execute("SET LOCAL ROLE NONE")
