"""P264 / D859 part 3: retire forecast refresh — the forecast is computed from the tasks.

`work.forecast.refresh` stored a refreshed forecast per project; since P258 (D858 step 2b) the
task page and every reader compute it on read from the tasks (`work/forecast.py`). This drops
the two refresh tables and their guard functions, removes the refresh join from the task time
projection (`work_execution_times`) and the refresh consumer check from the planning
withdrawal guard. The downgrade restores the live definitions as they were at s0_0981 (empty
tables); it refuses nothing because no refresh can be recorded after this revision.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0982"
down_revision = "s0_0981"
branch_labels = depends_on = None

_CONSUMERS = (
    "\n   OR EXISTS(SELECT 1 FROM work_forecast_refreshes f WHERE f.tenant_id=NEW.tenant_id"
    " AND f.project_id=p.id AND f.plan_id::text=NEW.body->>'withdraw_plan_id')"
)

_TIMES = (
    (
        """            'forecast_finish',CASE WHEN f.id IS NULL
                THEN task.forecast->'latest_finish'
                ELSE forecast.value #> '{finish,latest}' END,
            'forecast_id',f.id,'forecast_at',f.as_of,
            'calendar',coalesce(f.result->'calendar',
                               d.input_snapshot->'calendar_basis')""",
        """            'forecast_finish',task.forecast->'latest_finish',
            'forecast_id',NULL::uuid,'forecast_at',NULL::timestamptz,
            'calendar',d.input_snapshot->'calendar_basis'""",
    ),
    (
        """        LEFT JOIN work_forecast_currents fc ON fc.tenant_id=p.tenant_id AND fc.project_id=p.id
        LEFT JOIN work_forecast_refreshes f ON f.tenant_id=fc.tenant_id AND f.id=fc.version_id
            AND f.plan_id=p.current_plan_id
        LEFT JOIN LATERAL jsonb_array_elements(f.result->'tasks') forecast
            ON forecast.value->>'key'=original.key
""",
        "",
    ),
)

_FUNCTIONS = (
    "protect_work_forecast_current()",
    "require_work_forecast_current()",
    "require_work_forecast_refresh()",
)

# Live definitions at s0_0981 (pg_get_functiondef / pg_dump --schema-only), for the downgrade.
_RESTORE_FUNCTIONS = r"""
CREATE OR REPLACE FUNCTION public.protect_work_forecast_current()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
BEGIN
 IF TG_OP='INSERT' AND NEW.revision=1 THEN RETURN NEW;
 ELSIF TG_OP='UPDATE' AND (to_jsonb(NEW)-ARRAY['version_id','revision']) IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['version_id','revision'])
  AND NEW.revision=OLD.revision+1 AND EXISTS(SELECT 1 FROM public.work_forecast_refreshes v WHERE v.tenant_id=NEW.tenant_id
   AND v.id=NEW.version_id AND v.revision=NEW.revision AND v.previous_id=OLD.version_id AND v.previous_revision=OLD.revision) THEN RETURN NEW;
 END IF;
 RAISE EXCEPTION 'work_forecast_currents requires one exact Current CAS' USING ERRCODE='23514';
END
$function$
;
CREATE OR REPLACE FUNCTION public.require_work_forecast_current()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
DECLARE cur public.work_forecast_currents; cx xid; vx xid;
BEGIN
 SELECT * INTO STRICT cur FROM public.work_forecast_currents WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT xmin INTO cx FROM public.work_forecast_currents WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT xmin INTO vx FROM public.work_forecast_refreshes WHERE tenant_id=NEW.tenant_id AND id=cur.version_id;
 IF vx IS DISTINCT FROM cx THEN RAISE EXCEPTION 'Work Current requires its new same-transaction immutable version' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END
$function$
;
CREATE OR REPLACE FUNCTION public.require_work_forecast_refresh()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
DECLARE r public.action_receipts; p public.principals; cur public.work_forecast_currents;
BEGIN
 SELECT * INTO r FROM public.action_receipts WHERE tenant_id=NEW.tenant_id AND id=NEW.receipt_id;
 IF NOT FOUND OR r.operation<>'work.forecast.refresh' OR r.subject_type<>'forecast_refresh' OR r.subject_id<>NEW.id
  OR r.subject_revision<>NEW.revision OR r.actor_id<>NEW.actor_id OR r.requester_id<>NEW.requester_id
  OR r.command_id<>NEW.command_id OR r.category_id<>NEW.category_id OR r.product_id IS DISTINCT FROM NEW.product_id
  OR r.visibility<>NEW.visibility OR r.request_digest<>NEW.request_digest THEN
  RAISE EXCEPTION 'Forecast refresh requires its exact common receipt' USING ERRCODE='23514'; END IF;
 SELECT * INTO STRICT p FROM public.principals WHERE tenant_id=NEW.tenant_id AND id=NEW.actor_id;
 IF (p.kind='human' AND (NEW.actor_id<>NEW.requester_id OR r.agent_run_id IS NOT NULL OR r.run_id IS NOT NULL))
  OR (p.kind<>'human' AND r.agent_run_id IS NULL) THEN
  RAISE EXCEPTION 'Forecast refresh requires a named person or a bound run' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.projects pr WHERE pr.tenant_id=NEW.tenant_id AND pr.id=NEW.project_id
  AND pr.current_plan_id=NEW.plan_id) THEN
  RAISE EXCEPTION 'Forecast refresh must use the current applied plan' USING ERRCODE='23514'; END IF;
 SELECT * INTO cur FROM public.work_forecast_currents WHERE tenant_id=NEW.tenant_id AND product_id=NEW.product_id AND project_id=NEW.project_id;
 IF NOT FOUND OR cur.version_id<>NEW.id OR cur.revision<>NEW.revision THEN
  RAISE EXCEPTION 'Forecast refresh requires its exact Current' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END
$function$
;
"""

_RESTORE_TABLES = r"""

CREATE TABLE public.work_forecast_currents (
    version_id uuid NOT NULL,
    revision integer NOT NULL,
    product_id uuid NOT NULL,
    project_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    visibility character varying(16) NOT NULL,
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    category_id uuid NOT NULL,
    CONSTRAINT work_forecast_current_revision CHECK ((revision > 0)),
    CONSTRAINT work_forecast_currents_visibility_check CHECK (((visibility)::text = ANY ((ARRAY['private'::character varying, 'category'::character varying, 'audience'::character varying])::text[])))
);

ALTER TABLE ONLY public.work_forecast_currents FORCE ROW LEVEL SECURITY;

CREATE TABLE public.work_forecast_refreshes (
    revision integer NOT NULL,
    previous_id uuid,
    previous_revision integer,
    plan_id uuid NOT NULL,
    plan_revision integer NOT NULL,
    as_of timestamp with time zone NOT NULL,
    input_sha256 character varying(64) NOT NULL,
    algorithm_version character varying(80) NOT NULL,
    status character varying(16) NOT NULL,
    result jsonb NOT NULL,
    result_sha256 character varying(64) NOT NULL,
    writer_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    requester_id uuid NOT NULL,
    operation character varying(80) NOT NULL,
    command_id uuid NOT NULL,
    request_digest character varying(64) NOT NULL,
    receipt_id uuid NOT NULL,
    product_id uuid NOT NULL,
    project_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    visibility character varying(16) NOT NULL,
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    category_id uuid NOT NULL,
    CONSTRAINT work_forecast_refresh_chain CHECK ((((revision = 1) AND (previous_id IS NULL) AND (previous_revision IS NULL)) OR ((revision > 1) AND (previous_id IS NOT NULL) AND (previous_id <> id) AND (previous_revision = (revision - 1))))),
    CONSTRAINT work_forecast_refresh_result CHECK (((jsonb_typeof(result) = 'object'::text) AND ((result ->> 'input_sha256'::text) = (input_sha256)::text) AND ((result ->> 'algorithm_version'::text) = (algorithm_version)::text) AND ((result ->> 'status'::text) = (status)::text) AND ((input_sha256)::text ~ '^[a-f0-9]{64}$'::text) AND ((result_sha256)::text ~ '^[a-f0-9]{64}$'::text) AND ((request_digest)::text ~ '^[a-f0-9]{64}$'::text))),
    CONSTRAINT work_forecast_refresh_status CHECK (((status)::text = ANY ((ARRAY['complete'::character varying, 'partial'::character varying, 'invalid'::character varying])::text[]))),
    CONSTRAINT work_forecast_refresh_t0_engine CHECK ((((operation)::text = 'work.forecast.refresh'::text) AND (writer_id = actor_id) AND (plan_revision > 0) AND (as_of <= created_at))),
    CONSTRAINT work_forecast_refreshes_visibility_check CHECK (((visibility)::text = ANY ((ARRAY['private'::character varying, 'category'::character varying, 'audience'::character varying])::text[])))
);

ALTER TABLE ONLY public.work_forecast_refreshes FORCE ROW LEVEL SECURITY;

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_id_key UNIQUE (tenant_id, id);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_product_id_project_id_key UNIQUE (tenant_id, product_id, project_id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_category_id_product_id_pr_key UNIQUE (tenant_id, category_id, product_id, project_id, owner_id, visibility, id, revision);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_command_id_key UNIQUE (tenant_id, command_id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_id_key UNIQUE (tenant_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_product_id_project_id_rev_key UNIQUE (tenant_id, product_id, project_id, revision);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_receipt_id_key UNIQUE (tenant_id, receipt_id);

CREATE INDEX ix_work_forecast_currents_category_id ON public.work_forecast_currents USING btree (category_id);

CREATE INDEX ix_work_forecast_currents_tenant_id ON public.work_forecast_currents USING btree (tenant_id);

CREATE INDEX ix_work_forecast_refreshes_category_id ON public.work_forecast_refreshes USING btree (category_id);

CREATE INDEX ix_work_forecast_refreshes_tenant_id ON public.work_forecast_refreshes USING btree (tenant_id);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_category_id_product_id_fkey FOREIGN KEY (tenant_id, category_id, product_id) REFERENCES public.products(tenant_id, category_id, id);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_category_id_product_id_pr_fkey FOREIGN KEY (tenant_id, category_id, product_id, project_id, owner_id, visibility, version_id, revision) REFERENCES public.work_forecast_refreshes(tenant_id, category_id, product_id, project_id, owner_id, visibility, id, revision);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.principals(tenant_id, id);

ALTER TABLE ONLY public.work_forecast_currents
    ADD CONSTRAINT work_forecast_currents_tenant_id_product_id_project_id_fkey FOREIGN KEY (tenant_id, product_id, project_id) REFERENCES public.projects(tenant_id, product_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_actor_id_fkey FOREIGN KEY (tenant_id, actor_id) REFERENCES public.principals(tenant_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_category_id_product_id_fkey FOREIGN KEY (tenant_id, category_id, product_id) REFERENCES public.products(tenant_id, category_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_category_id_product_id_p_fkey FOREIGN KEY (tenant_id, category_id, product_id, project_id, owner_id, visibility, previous_id, previous_revision) REFERENCES public.work_forecast_refreshes(tenant_id, category_id, product_id, project_id, owner_id, visibility, id, revision);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.principals(tenant_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_product_id_project_id_fkey FOREIGN KEY (tenant_id, product_id, project_id) REFERENCES public.projects(tenant_id, product_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_product_id_project_id_pl_fkey FOREIGN KEY (tenant_id, product_id, project_id, plan_id) REFERENCES public.plan_revisions(tenant_id, product_id, project_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_receipt_id_fkey FOREIGN KEY (tenant_id, receipt_id) REFERENCES public.action_receipts(tenant_id, id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_requester_id_fkey FOREIGN KEY (tenant_id, requester_id) REFERENCES public.principals(tenant_id, id);

ALTER TABLE ONLY public.work_forecast_refreshes
    ADD CONSTRAINT work_forecast_refreshes_tenant_id_writer_id_fkey FOREIGN KEY (tenant_id, writer_id) REFERENCES public.principals(tenant_id, id);

CREATE POLICY owner_internal ON public.work_forecast_currents TO pdos_next_owner USING (true) WITH CHECK (true);

CREATE POLICY owner_internal ON public.work_forecast_refreshes TO pdos_next_owner USING (true) WITH CHECK (true);

CREATE POLICY work_forecast_advance ON public.work_forecast_currents FOR UPDATE TO pdos_next_app USING ((public.category_access(tenant_id, category_id, true) AND public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_currents.tenant_id) AND (p.category_id = work_forecast_currents.category_id) AND (p.product_id = work_forecast_currents.product_id) AND (p.id = work_forecast_currents.project_id) AND (p.owner_id = work_forecast_currents.owner_id) AND ((p.visibility)::text = (work_forecast_currents.visibility)::text)))))) WITH CHECK ((public.category_access(tenant_id, category_id, true) AND public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_currents.tenant_id) AND (p.category_id = work_forecast_currents.category_id) AND (p.product_id = work_forecast_currents.product_id) AND (p.id = work_forecast_currents.project_id) AND (p.owner_id = work_forecast_currents.owner_id) AND ((p.visibility)::text = (work_forecast_currents.visibility)::text))))));

ALTER TABLE public.work_forecast_currents ENABLE ROW LEVEL SECURITY;

CREATE POLICY work_forecast_insert ON public.work_forecast_currents FOR INSERT TO pdos_next_app WITH CHECK ((public.category_access(tenant_id, category_id, true) AND public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_currents.tenant_id) AND (p.category_id = work_forecast_currents.category_id) AND (p.product_id = work_forecast_currents.product_id) AND (p.id = work_forecast_currents.project_id) AND (p.owner_id = work_forecast_currents.owner_id) AND ((p.visibility)::text = (work_forecast_currents.visibility)::text))))));

CREATE POLICY work_forecast_insert ON public.work_forecast_refreshes FOR INSERT TO pdos_next_app WITH CHECK ((public.category_access(tenant_id, category_id, true) AND public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_refreshes.tenant_id) AND (p.category_id = work_forecast_refreshes.category_id) AND (p.product_id = work_forecast_refreshes.product_id) AND (p.id = work_forecast_refreshes.project_id) AND (p.owner_id = work_forecast_refreshes.owner_id) AND ((p.visibility)::text = (work_forecast_refreshes.visibility)::text))))));

CREATE POLICY work_forecast_read ON public.work_forecast_currents FOR SELECT TO pdos_next_app USING ((public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_currents.tenant_id) AND (p.category_id = work_forecast_currents.category_id) AND (p.product_id = work_forecast_currents.product_id) AND (p.id = work_forecast_currents.project_id) AND (p.owner_id = work_forecast_currents.owner_id) AND ((p.visibility)::text = (work_forecast_currents.visibility)::text))))));

CREATE POLICY work_forecast_read ON public.work_forecast_refreshes FOR SELECT TO pdos_next_app USING ((public.category_access(tenant_id, category_id) AND (EXISTS ( SELECT 1
   FROM public.projects p
  WHERE ((p.tenant_id = work_forecast_refreshes.tenant_id) AND (p.category_id = work_forecast_refreshes.category_id) AND (p.product_id = work_forecast_refreshes.product_id) AND (p.id = work_forecast_refreshes.project_id) AND (p.owner_id = work_forecast_refreshes.owner_id) AND ((p.visibility)::text = (work_forecast_refreshes.visibility)::text))))));

ALTER TABLE public.work_forecast_refreshes ENABLE ROW LEVEL SECURITY;

GRANT SELECT,INSERT ON TABLE public.work_forecast_currents TO pdos_next_app;

GRANT UPDATE(version_id) ON TABLE public.work_forecast_currents TO pdos_next_app;

GRANT UPDATE(revision) ON TABLE public.work_forecast_currents TO pdos_next_app;

GRANT SELECT,INSERT ON TABLE public.work_forecast_refreshes TO pdos_next_app;

"""

_RESTORE_TRIGGERS = r"""
CREATE CONSTRAINT TRIGGER work_forecast_atom AFTER INSERT ON public.work_forecast_refreshes DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_work_forecast_refresh();
CREATE CONSTRAINT TRIGGER work_forecast_current_atom AFTER INSERT OR UPDATE ON public.work_forecast_currents DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_work_forecast_current();
CREATE TRIGGER work_forecast_current_guard BEFORE INSERT OR DELETE OR UPDATE ON public.work_forecast_currents FOR EACH ROW EXECUTE FUNCTION public.protect_work_forecast_current();
CREATE TRIGGER work_forecast_immutable BEFORE DELETE OR UPDATE ON public.work_forecast_refreshes FOR EACH ROW EXECUTE FUNCTION public.kernel_append_only();
"""


def _replace_fn(regprocedure: str, before: str, after: str) -> None:
    bind = op.get_bind()
    body = bind.exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()
    if body.count(before) != 1:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    bind.exec_driver_sql(
        body.replace(before, after, 1), execution_options={"no_parameters": True}
    )


def upgrade():
    ordinary_owner()
    _replace_fn("assert_planning_withdrawal()", _CONSUMERS, "")
    for before, after in _TIMES:
        _replace_fn("work_execution_times(uuid,uuid)", before, after)
    op.execute("DROP TABLE public.work_forecast_currents")
    op.execute("DROP TABLE public.work_forecast_refreshes")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    bind = op.get_bind()
    # Tables first (the guard functions use their row type), then functions, then triggers.
    for sql in (_RESTORE_TABLES, _RESTORE_FUNCTIONS, _RESTORE_TRIGGERS):
        bind.exec_driver_sql(sql, execution_options={"no_parameters": True})
    for before, after in reversed(_TIMES):
        if after:
            _replace_fn("work_execution_times(uuid,uuid)", after, before)
        else:
            _replace_fn(
                "work_execution_times(uuid,uuid)",
                "        LEFT JOIN LATERAL (\n            SELECT body FROM project_governance_events e",
                before
                + "        LEFT JOIN LATERAL (\n            SELECT body FROM project_governance_events e",
            )
    _replace_fn(
        "assert_planning_withdrawal()",
        "OR EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.operation='work.baseline.approve')",
        "OR EXISTS(SELECT 1 FROM project_governance_events e WHERE e.tenant_id=NEW.tenant_id AND e.project_id=p.id AND e.operation='work.baseline.approve')"
        + _CONSUMERS,
    )
    op.execute("SET LOCAL ROLE NONE")
