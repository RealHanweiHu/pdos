"""P251 items 7 and 9 (D821): the project owner adjusts started tasks directly, accepts for
an unavailable recipient, and may name a weekly-report delegate.

- ``assert_work_revision``: an accepted or in-progress task may be edited, cancelled or
  split by the project owner as a person (not 小Pai's automatic NPI path), besides its
  executor and an approved change request. Merging still needs the change request.
- ``work_task_objections``: the executor objects to such a change, once per changed
  revision; the owner may answer by keeping it. Checked after insert by
  ``assert_work_task_objection``; append-only; read by the owner and the executor.
- ``work_recipient_unavailable(t, project, person)``: the person is deactivated, or was on
  the project team and has left it. ``assert_work_task`` lets the project owner review a
  submitted task for such a recipient, recording ``review.on_behalf_of``; the recipient's
  own review never carries it.
- ``project_status_delegations`` and ``project_status_delegate(t, project)``: the owner
  names one active team member, or clears it; ``assert_project_status_update`` accepts a
  status update published by that delegate as well as by the owner.

Numbered on s0_0986 (another session's knowledge run undo), the real head when written
(不可协商项 3).
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0987"
down_revision = "s0_0986"
branch_labels = depends_on = None

OBJECTIONS = "work_task_objections"
DELEGATIONS = "project_status_delegations"
_REVOKED = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
_TENANT = "tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid"
_HUMAN = (
    "public.scope_actor()=public.scope_requester() AND EXISTS(SELECT 1 FROM public.principals h"
    " WHERE h.tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid"
    " AND h.id=public.scope_actor() AND h.kind='human' AND h.active)"
)

# Filled from the exact reviewed ORM tables (pdos_next.domain.projects.work.relief_models).
TABLE_SQL = (
    "\nCREATE TABLE work_task_objections (\n\tproduct_id UUID NOT NULL, \n\tproject_id UUID NOT NULL, \n\ttask_id UUID NOT NULL, \n\ttask_revision INTEGER NOT NULL, \n\tkind VARCHAR(16) NOT NULL, \n\tobjection_id UUID, \n\towner_id UUID NOT NULL, \n\tobjector_id UUID NOT NULL, \n\tauthor_id UUID NOT NULL, \n\treason TEXT NOT NULL, \n\trequest_key UUID NOT NULL, \n\trequest_sha256 VARCHAR(64) NOT NULL, \n\tid UUID NOT NULL, \n\ttenant_id UUID NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tcategory_id UUID NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (tenant_id, id), \n\tUNIQUE (tenant_id, author_id, request_key), \n\tFOREIGN KEY(tenant_id, product_id, project_id) REFERENCES projects (tenant_id, product_id, id), \n\tFOREIGN KEY(tenant_id, owner_id) REFERENCES principals (tenant_id, id), \n\tFOREIGN KEY(tenant_id, objector_id) REFERENCES principals (tenant_id, id), \n\tFOREIGN KEY(tenant_id, author_id) REFERENCES principals (tenant_id, id), \n\tCONSTRAINT work_task_objection_answer_fk FOREIGN KEY(tenant_id, objection_id) REFERENCES work_task_objections (tenant_id, id), \n\tCONSTRAINT work_task_objection_shape CHECK (task_revision>1 AND char_length(reason) BETWEEN 1 AND 500 AND request_sha256 ~ '^[0-9a-f]{64}$' AND ((kind='objection' AND objection_id IS NULL AND author_id=objector_id) OR (kind='kept' AND objection_id IS NOT NULL AND author_id=owner_id)))\n)\n\n",
    "CREATE UNIQUE INDEX work_task_objection_answer_once ON work_task_objections (tenant_id, objection_id) WHERE kind='kept'",
    "CREATE INDEX ix_work_task_objections_tenant_id ON work_task_objections (tenant_id)",
    "CREATE UNIQUE INDEX work_task_objection_once ON work_task_objections (tenant_id, task_id, task_revision) WHERE kind='objection'",
    "CREATE INDEX ix_work_task_objections_category_id ON work_task_objections (category_id)",
    "\nCREATE TABLE project_status_delegations (\n\tproduct_id UUID NOT NULL, \n\tproject_id UUID NOT NULL, \n\trevision INTEGER NOT NULL, \n\tdelegate_id UUID, \n\tauthor_id UUID NOT NULL, \n\trequest_key UUID NOT NULL, \n\trequest_sha256 VARCHAR(64) NOT NULL, \n\tid UUID NOT NULL, \n\ttenant_id UUID NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tcategory_id UUID NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (tenant_id, id), \n\tUNIQUE (tenant_id, project_id, revision), \n\tUNIQUE (tenant_id, author_id, request_key), \n\tFOREIGN KEY(tenant_id, product_id, project_id) REFERENCES projects (tenant_id, product_id, id), \n\tFOREIGN KEY(tenant_id, delegate_id) REFERENCES principals (tenant_id, id), \n\tFOREIGN KEY(tenant_id, author_id) REFERENCES principals (tenant_id, id), \n\tCONSTRAINT project_status_delegation_shape CHECK (revision>0 AND request_sha256 ~ '^[0-9a-f]{64}$' AND (delegate_id IS NULL OR delegate_id<>author_id))\n)\n\n",
    "CREATE INDEX ix_project_status_delegations_tenant_id ON project_status_delegations (tenant_id)",
    "CREATE INDEX ix_project_status_delegations_category_id ON project_status_delegations (category_id)",
)

UNAVAILABLE = """CREATE FUNCTION public.work_recipient_unavailable(t uuid, p_project uuid, p_person uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT t = nullif(current_setting('pdos.tenant_id',true),'')::uuid AND (
  NOT EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=t AND a.id=p_person AND a.active)
  OR (EXISTS(SELECT 1 FROM public.project_members m WHERE m.tenant_id=t AND m.project_id=p_project AND m.principal_id=p_person)
   AND NOT EXISTS(SELECT 1 FROM public.project_members m WHERE m.tenant_id=t AND m.project_id=p_project
    AND m.principal_id=p_person AND m.left_at IS NULL)))
$$"""

DELEGATE = """CREATE FUNCTION public.project_status_delegate(t uuid, p_project uuid) RETURNS uuid
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT d.delegate_id FROM public.project_status_delegations d
 WHERE t = nullif(current_setting('pdos.tenant_id',true),'')::uuid AND d.tenant_id=t AND d.project_id=p_project
  AND d.revision=(SELECT max(x.revision) FROM public.project_status_delegations x WHERE x.tenant_id=t AND x.project_id=p_project)
  AND EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=t AND a.id=d.delegate_id AND a.active AND a.kind='human')
  AND EXISTS(SELECT 1 FROM public.project_members m WHERE m.tenant_id=t AND m.project_id=p_project
   AND m.principal_id=d.delegate_id AND m.left_at IS NULL)
  AND EXISTS(SELECT 1 FROM public.projects p WHERE p.tenant_id=t AND p.id=p_project AND p.owner_id=d.author_id)
$$"""

ASSERT_OBJECTION = """CREATE FUNCTION public.assert_work_task_objection() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE o public.work_task_objections; p public.projects; v public.work_task_versions; prior public.work_task_versions; asked public.work_task_objections;
BEGIN
 SELECT * INTO STRICT o FROM public.work_task_objections WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT * INTO STRICT p FROM public.projects WHERE tenant_id=o.tenant_id AND id=o.project_id;
 IF ROW(p.category_id,p.product_id,p.owner_id) IS DISTINCT FROM ROW(o.category_id,o.product_id,o.owner_id)
  OR o.author_id IS DISTINCT FROM public.scope_actor() OR public.scope_actor() IS DISTINCT FROM public.scope_requester()
  OR NOT EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=o.tenant_id AND a.id=o.author_id AND a.kind='human' AND a.active)
  OR o.owner_id=o.objector_id THEN
  RAISE EXCEPTION 'Task objection needs the project owner and the task executor themselves' USING ERRCODE='23514'; END IF;
 IF o.kind='objection' THEN
  SELECT * INTO v FROM public.work_task_versions WHERE tenant_id=o.tenant_id AND project_id=o.project_id AND task_id=o.task_id AND revision=o.task_revision;
  IF v.id IS NULL OR NOT EXISTS(SELECT 1 FROM public.work_task_currents c WHERE c.tenant_id=o.tenant_id AND c.task_id=o.task_id AND c.version_id=v.id) THEN
   RAISE EXCEPTION 'An objection answers the task''s current change' USING ERRCODE='23514'; END IF;
  SELECT * INTO STRICT prior FROM public.work_task_versions WHERE tenant_id=o.tenant_id AND id=v.previous_id;
  IF v.operation<>'work.task.revise' OR v.command #>> '{envelope,payload,action}' NOT IN ('edit','cancel','split')
   OR v.actor_id<>o.owner_id OR prior.state NOT IN ('accepted','in_progress')
   OR prior.body->>'assignee_id' IS DISTINCT FROM o.objector_id::text THEN
   RAISE EXCEPTION 'Only the executor objects to the owner''s direct change of their started task' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO asked FROM public.work_task_objections WHERE tenant_id=o.tenant_id AND id=o.objection_id;
  IF asked.id IS NULL OR asked.kind<>'objection' OR ROW(asked.project_id,asked.task_id,asked.task_revision,asked.owner_id,asked.objector_id)
   IS DISTINCT FROM ROW(o.project_id,o.task_id,o.task_revision,o.owner_id,o.objector_id) THEN
   RAISE EXCEPTION 'Keeping a change answers its own objection' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$"""

ASSERT_DELEGATION = """CREATE FUNCTION public.assert_project_status_delegation() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE d public.project_status_delegations; p public.projects;
BEGIN
 SELECT * INTO STRICT d FROM public.project_status_delegations WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 SELECT * INTO STRICT p FROM public.projects WHERE tenant_id=d.tenant_id AND id=d.project_id;
 IF ROW(p.category_id,p.product_id,p.owner_id) IS DISTINCT FROM ROW(d.category_id,d.product_id,d.author_id)
  OR d.author_id IS DISTINCT FROM public.scope_actor() OR public.scope_actor() IS DISTINCT FROM public.scope_requester()
  OR NOT EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=d.tenant_id AND a.id=d.author_id AND a.kind='human' AND a.active)
  OR d.revision<>1+coalesce((SELECT max(x.revision) FROM public.project_status_delegations x WHERE x.tenant_id=d.tenant_id AND x.project_id=d.project_id AND x.id<>d.id),0)
  OR (d.delegate_id IS NOT NULL AND (
   NOT EXISTS(SELECT 1 FROM public.principals a WHERE a.tenant_id=d.tenant_id AND a.id=d.delegate_id AND a.kind='human' AND a.active)
   OR NOT EXISTS(SELECT 1 FROM public.project_members m WHERE m.tenant_id=d.tenant_id AND m.project_id=d.project_id
    AND m.principal_id=d.delegate_id AND m.left_at IS NULL))) THEN
  RAISE EXCEPTION 'The project owner names an active team member as weekly-report delegate' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$"""


def _policies(table, check):
    visible = (
        f"{_TENANT} AND public.category_access(tenant_id,category_id) AND EXISTS(SELECT 1 FROM public.projects p"
        f" WHERE p.tenant_id={table}.tenant_id AND p.id={table}.project_id AND p.product_id={table}.product_id)"
    )
    return (
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY owner_internal ON public.{table} TO pdos_next_owner USING(true) WITH CHECK(true)",
        f"REVOKE ALL ON public.{table} FROM {_REVOKED}",
        f"GRANT SELECT,INSERT ON public.{table} TO pdos_next_app",
        f"CREATE POLICY {table}_read ON public.{table} FOR SELECT TO pdos_next_app USING({visible}{check[0]})",
        f"CREATE POLICY {table}_insert ON public.{table} FOR INSERT TO pdos_next_app WITH CHECK({visible}"
        f" AND public.category_access(tenant_id,category_id,true) AND {_HUMAN}"
        f" AND category_id=nullif(current_setting('pdos.category_id',true),'')::uuid{check[1]})",
        f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON public.{table} "
        "FOR EACH ROW EXECUTE FUNCTION public.kernel_append_only()",
    )


SCHEMA_SQL = (
    *TABLE_SQL,
    *_policies(
        OBJECTIONS,
        (
            " AND public.scope_actor() IN (owner_id,objector_id)",
            " AND author_id=public.scope_actor()",
        ),
    ),
    *_policies(DELEGATIONS, ("", " AND author_id=public.scope_actor()")),
    ASSERT_OBJECTION,
    ASSERT_DELEGATION,
    f"REVOKE ALL ON FUNCTION public.assert_work_task_objection() FROM {_REVOKED}",
    f"REVOKE ALL ON FUNCTION public.assert_project_status_delegation() FROM {_REVOKED}",
    f"CREATE CONSTRAINT TRIGGER {OBJECTIONS}_assert AFTER INSERT ON public.{OBJECTIONS} "
    "DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.assert_work_task_objection()",
    f"CREATE CONSTRAINT TRIGGER {DELEGATIONS}_assert AFTER INSERT ON public.{DELEGATIONS} "
    "DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.assert_project_status_delegation()",
    UNAVAILABLE,
    DELEGATE,
    *(
        statement
        for signature in (
            "work_recipient_unavailable(uuid,uuid,uuid)",
            "project_status_delegate(uuid,uuid)",
        )
        for statement in (
            f"REVOKE ALL ON FUNCTION public.{signature} FROM {_REVOKED}",
            f"GRANT EXECUTE ON FUNCTION public.{signature} TO pdos_next_app",
        )
    ),
)

DOWNGRADE_SQL = (
    f"DROP TABLE public.{OBJECTIONS}",
    f"DROP TABLE public.{DELEGATIONS}",
    "DROP FUNCTION public.assert_work_task_objection()",
    "DROP FUNCTION public.assert_project_status_delegation()",
    "DROP FUNCTION public.work_recipient_unavailable(uuid,uuid,uuid)",
    "DROP FUNCTION public.project_status_delegate(uuid,uuid)",
)

_REVISION_OLD = "OR (prior.state IN ('accepted','in_progress') AND prior.body->>'assignee_id'<>v.actor_id::text AND NOT work_change_approved(t,target))"
_REVISION_NEW = (
    "OR (prior.state IN ('accepted','in_progress') AND prior.body->>'assignee_id'<>v.actor_id::text AND NOT work_change_approved(t,target)"
    " AND NOT (v.actor_id=p.owner_id AND v.requester_id=p.owner_id AND declaration->>'action' IN ('edit','cancel','split')"
    " AND NOT public.npi_automatic_receipt(t,v.receipt_id,v.project_id,v.operation)))"
)
_REVIEW_OLD = "ELSIF v.action='review' AND prior.state='submitted' AND prior.body->>'recipient_id'=v.actor_id::text\n"
_REVIEW_NEW = (
    "ELSIF v.action='review' AND prior.state='submitted' AND ((prior.body->>'recipient_id'=v.actor_id::text AND v.body->'review'->'on_behalf_of' IS NULL)"
    " OR (v.actor_id=v.owner_id AND v.requester_id=v.owner_id AND v.body->'review'->>'on_behalf_of'=prior.body->>'recipient_id'"
    " AND public.work_recipient_unavailable(t,v.project_id,(prior.body->>'recipient_id')::uuid)))\n"
)
_STATUS_OLD = "  OR v.actor_id<>v.owner_id\n"
_STATUS_NEW = "  OR (v.actor_id<>v.owner_id AND v.actor_id IS DISTINCT FROM public.project_status_delegate(t,v.project_id))\n"

CHANGES = (
    ("assert_work_revision(uuid,uuid)", _REVISION_OLD, _REVISION_NEW),
    ("assert_work_task(uuid,uuid)", _REVIEW_OLD, _REVIEW_NEW),
    ("assert_project_status_update(uuid,uuid)", _STATUS_OLD, _STATUS_NEW),
)


def _replace_fn(regprocedure: str, before: str, after: str) -> None:
    bind = op.get_bind()
    body = bind.exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()
    if body.count(before) != 1:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    bind.exec_driver_sql(
        body.replace(before, after, 1),
        execution_options={"no_parameters": True},
    )


def upgrade() -> None:
    ordinary_owner()
    for statement in SCHEMA_SQL:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    for signature, before, after in CHANGES:
        _replace_fn(signature, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    # The guards go back first: they call the two functions dropped below.
    for signature, before, after in CHANGES:
        _replace_fn(signature, after, before)
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
    op.execute("SET LOCAL ROLE NONE")
