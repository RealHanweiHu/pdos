"""Persist named category professional grants and bind downstream signatures (P277 D950)."""

# ruff: noqa: E501 -- frozen PostgreSQL definitions and role policies
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1005"
down_revision = "s0_1004"
branch_labels = depends_on = None

TABLES = ("professional_grants", "professional_grant_current")

DDL = """
CREATE TABLE professional_grants (
	category_id UUID NOT NULL,
	series_id UUID NOT NULL,
	subject_id UUID NOT NULL,
	kind VARCHAR(16) NOT NULL,
	role VARCHAR(32) NOT NULL,
	operations JSONB NOT NULL,
	purposes JSONB NOT NULL,
	valid_from TIMESTAMP WITH TIME ZONE NOT NULL,
	valid_until TIMESTAMP WITH TIME ZONE NOT NULL,
	state VARCHAR(16) NOT NULL,
	granted_by UUID NOT NULL,
	self_granted BOOLEAN NOT NULL,
	reason TEXT NOT NULL,
	evidence_ref UUID,
	revision INTEGER NOT NULL,
	receipt_id UUID NOT NULL,
	fact_sha256 VARCHAR(64) NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (tenant_id, category_id, series_id, revision),
	UNIQUE (tenant_id, category_id, series_id, id),
	UNIQUE (receipt_id),
	CHECK (revision <> 1 OR self_granted = (subject_id = granted_by)),
	CHECK (NOT self_granted OR reason ~ '[^[:space:]]'),
	FOREIGN KEY(tenant_id, subject_id) REFERENCES principals (tenant_id, id),
	FOREIGN KEY(tenant_id, granted_by) REFERENCES principals (tenant_id, id),
	FOREIGN KEY(tenant_id, receipt_id) REFERENCES action_receipts (tenant_id, id),
	FOREIGN KEY(evidence_ref) REFERENCES uploaded_originals (id),
	CHECK (kind IN ('duty','qualification') AND role IN ('engineering','quality','manufacturing','knowledge')),
	CHECK (valid_until > valid_from AND revision > 0 AND state IN ('active','revoked')),
	CONSTRAINT fk_professional_grants_category FOREIGN KEY(tenant_id, category_id) REFERENCES categories (tenant_id, id)
);
CREATE INDEX ix_professional_grants_category_id ON professional_grants (category_id);
CREATE INDEX ix_professional_grants_tenant_id ON professional_grants (tenant_id);
CREATE TABLE professional_grant_current (
	category_id UUID NOT NULL,
	version_id UUID NOT NULL,
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(tenant_id, category_id, id, version_id) REFERENCES professional_grants (tenant_id, category_id, series_id, id),
	CONSTRAINT fk_professional_grant_current_category FOREIGN KEY(tenant_id, category_id) REFERENCES categories (tenant_id, id)
);
CREATE INDEX ix_professional_grant_current_category_id ON professional_grant_current (category_id);
CREATE INDEX ix_professional_grant_current_tenant_id ON professional_grant_current (tenant_id);
"""

PROTECT_HISTORY = """
CREATE TRIGGER professional_grant_immutable BEFORE UPDATE OR DELETE ON professional_grants
 FOR EACH ROW EXECUTE FUNCTION public.protect_next_snapshot();
CREATE FUNCTION advance_professional_grant_current() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v professional_grants; previous professional_grants;
BEGIN
 IF TG_OP='DELETE' THEN
  RAISE EXCEPTION 'Recorded grant pointer is retained' USING ERRCODE='23514';
 END IF;
 SELECT * INTO STRICT v FROM professional_grants WHERE id=NEW.version_id AND series_id=NEW.id
  AND tenant_id=NEW.tenant_id AND category_id=NEW.category_id
  AND xmin=pg_current_xact_id()::text::xid;
 IF TG_OP='INSERT' THEN
  IF v.revision=1 AND v.state='active' AND v.id=NEW.id THEN RETURN NEW; END IF;
 ELSE
  SELECT * INTO STRICT previous FROM professional_grants WHERE id=OLD.version_id;
  IF (OLD.id,OLD.tenant_id,OLD.category_id,OLD.created_at) IS NOT DISTINCT FROM
      (NEW.id,NEW.tenant_id,NEW.category_id,NEW.created_at)
   AND v.revision=previous.revision+1 AND previous.state='active' AND v.state='revoked'
   THEN RETURN NEW; END IF;
 END IF;
 RAISE EXCEPTION 'Grant pointer must advance to its new signed version' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION advance_professional_grant_current() FROM PUBLIC;
CREATE TRIGGER professional_grant_advance BEFORE INSERT OR UPDATE OR DELETE ON professional_grant_current
 FOR EACH ROW EXECUTE FUNCTION advance_professional_grant_current();
"""

# A category-readable administrator need not hold ordinary product editing rights.
# Scope only these two named decisions and their own receipt satellites.
MANAGER_POLICIES = """
CREATE FUNCTION professional_grant_manager(t uuid,c uuid) RETURNS boolean
 LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT scope_actor()=scope_requester() AND category_access(t,c)
 AND EXISTS(SELECT 1 FROM principals WHERE tenant_id=t AND id=scope_actor() AND kind='human' AND active)
 AND (account_administrator() OR EXISTS(SELECT 1 FROM categories WHERE tenant_id=t AND id=c AND owner_id=scope_actor()))
$$;
REVOKE ALL ON FUNCTION professional_grant_manager(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION professional_grant_manager(uuid,uuid) TO pdos_next_app;
CREATE POLICY professional_grant_preview ON confirmations FOR INSERT TO pdos_next_app WITH CHECK (
 professional_grant_manager(tenant_id,category_id) AND actor_id=scope_actor() AND product_id IS NULL
 AND operation IN ('professional.grant.record','professional.grant.revoke') AND NOT consumed
 AND subject_type='category' AND subject_id=category_id AND snapshot->>'operation'=operation);
CREATE POLICY professional_grant_consume ON confirmations FOR UPDATE TO pdos_next_app USING (
 professional_grant_manager(tenant_id,category_id) AND actor_id=scope_actor() AND product_id IS NULL
 AND operation IN ('professional.grant.record','professional.grant.revoke') AND NOT consumed
 AND subject_type='category' AND subject_id=category_id) WITH CHECK (
 professional_grant_manager(tenant_id,category_id) AND actor_id=scope_actor() AND product_id IS NULL
 AND operation IN ('professional.grant.record','professional.grant.revoke') AND consumed
 AND subject_type='category' AND subject_id=category_id AND snapshot->>'operation'=operation);
CREATE POLICY professional_grant_receipt ON action_receipts FOR INSERT TO pdos_next_app WITH CHECK (
 professional_grant_manager(tenant_id,category_id) AND actor_id=scope_actor() AND requester_id=actor_id
 AND operation IN ('professional.grant.record','professional.grant.revoke') AND subject_type='professional_grant'
 AND product_id IS NULL AND run_id IS NULL AND agent_run_id IS NULL AND visibility='category'
 AND EXISTS(SELECT 1 FROM confirmations c WHERE c.id=confirmation_id AND c.tenant_id=action_receipts.tenant_id
  AND c.category_id=action_receipts.category_id AND c.operation=action_receipts.operation AND c.actor_id=scope_actor()
  AND c.product_id IS NULL AND c.subject_id=c.category_id AND c.subject_type='category' AND c.consumed
  AND c.xmin=pg_current_xact_id()::text::xid));
CREATE POLICY professional_grant_audit ON audit_entries FOR INSERT TO pdos_next_app WITH CHECK (
 actor_id=scope_actor() AND operation IN ('professional.grant.record','professional.grant.revoke')
 AND EXISTS(SELECT 1 FROM action_receipts r WHERE r.id=receipt_id AND r.tenant_id=audit_entries.tenant_id
  AND r.category_id=audit_entries.category_id AND r.actor_id=scope_actor() AND r.requester_id=scope_requester()
  AND r.xmin=pg_current_xact_id()::text::xid
  AND r.subject_type='professional_grant' AND r.operation=audit_entries.operation AND r.confirmation_id IS NOT NULL));
CREATE POLICY professional_grant_outbox ON outbox_events FOR INSERT TO pdos_next_app WITH CHECK (
 actor_id=scope_actor() AND EXISTS(SELECT 1 FROM action_receipts r WHERE r.id=receipt_id
  AND r.tenant_id=outbox_events.tenant_id AND r.category_id=outbox_events.category_id AND r.actor_id=scope_actor()
  AND r.xmin=pg_current_xact_id()::text::xid
  AND r.requester_id=scope_requester() AND r.subject_type='professional_grant' AND r.confirmation_id IS NOT NULL
  AND (r.operation,outbox_events.type) IN (('professional.grant.record','professional.grant_recorded'),
    ('professional.grant.revoke','professional.grant_revoked'))
  AND r.subject_id=outbox_events.subject_id AND r.subject_revision=outbox_events.subject_revision));
"""

# Category owners can only see their own administrator row under normal RLS.
# Return just the scoped eligibility bit, including any other active tenant administrator.
SOLE_MANAGER = """
CREATE FUNCTION professional_grant_sole_manager(t uuid,c uuid) RETURNS boolean
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
  AND c=nullif(current_setting('pdos.category_id',true),'')::uuid
  AND professional_grant_manager(t,c)
  AND NOT EXISTS(SELECT FROM tenant_administrators a JOIN principals p
   ON p.tenant_id=a.tenant_id AND p.id=a.principal_id
   WHERE a.tenant_id=t AND a.active AND p.active AND p.kind='human' AND p.id<>scope_actor())
  AND NOT EXISTS(SELECT FROM categories cat JOIN principals p
   ON p.tenant_id=cat.tenant_id AND p.id=cat.owner_id
   WHERE cat.tenant_id=t AND cat.id=c AND p.active AND p.kind='human' AND p.id<>scope_actor())
$$;
REVOKE ALL ON FUNCTION professional_grant_sole_manager(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION professional_grant_sole_manager(uuid,uuid) TO pdos_next_app;
"""

APPLY = """
CREATE FUNCTION apply_professional_grant(target uuid) RETURNS void LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE
 r action_receipts; c confirmations; d jsonb; v professional_grants; person uuid;
BEGIN
 SELECT * INTO STRICT r FROM action_receipts WHERE id=target
  AND tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
  AND category_id=nullif(current_setting('pdos.category_id',true),'')::uuid
  AND xmin=pg_current_xact_id()::text::xid
  AND operation IN ('professional.grant.record','professional.grant.revoke')
  AND actor_id=scope_actor() AND actor_id=scope_requester() AND requester_id=actor_id
  AND run_id IS NULL AND agent_run_id IS NULL AND product_id IS NULL
  AND subject_type='professional_grant';
 SELECT * INTO STRICT c FROM confirmations WHERE id=r.confirmation_id AND consumed
  AND xmin=pg_current_xact_id()::text::xid
  AND tenant_id=r.tenant_id AND category_id=r.category_id AND product_id IS NULL
  AND operation=r.operation AND actor_id=r.actor_id AND subject_type='category'
  AND subject_id=r.category_id AND snapshot->>'operation'=r.operation;
 IF NOT professional_grant_manager(r.tenant_id,r.category_id)
 THEN RAISE EXCEPTION 'Named grant manager required' USING ERRCODE='42501'; END IF;
 d=c.snapshot->'decision';
 person=(c.snapshot->>'subject_id')::uuid;
 PERFORM pg_advisory_xact_lock(hashtextextended('professional-grant:'||r.category_id||':'||person,0));
 IF r.operation='professional.grant.record' THEN
  v.self_granted=(person=r.actor_id);
  IF v.self_granted THEN
   -- Serialize with the account management commands and with category owner changes.
   PERFORM pg_advisory_xact_lock_shared(hashtextextended('accounts:'||r.tenant_id,0));
   PERFORM 1 FROM categories WHERE tenant_id=r.tenant_id AND id=r.category_id FOR SHARE;
   IF NOT professional_grant_sole_manager(r.tenant_id,r.category_id) THEN
    RAISE EXCEPTION 'Another active grant manager exists' USING ERRCODE='42501'; END IF;
   IF jsonb_typeof(d->'reason') IS DISTINCT FROM 'string' OR d->>'reason' !~ '[^[:space:]]' THEN
    RAISE EXCEPTION 'Self-grants require a reason' USING ERRCODE='23514'; END IF;
  END IF;
  IF person IS DISTINCT FROM (d->>'subject_id')::uuid
   OR ((d->'purposes') ? '*' AND d->'purposes' <> '["*"]'::jsonb)
   OR NOT EXISTS(SELECT 1 FROM principals p JOIN grants g
    ON g.tenant_id=p.tenant_id AND g.principal_id=p.id
    WHERE p.tenant_id=r.tenant_id AND p.id=person AND p.active AND p.kind='human'
    AND g.category_id=r.category_id AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp()))
   OR (d->>'evidence_ref' IS NOT NULL AND NOT EXISTS(SELECT 1 FROM uploaded_originals u
    WHERE u.id=(d->>'evidence_ref')::uuid AND u.tenant_id=r.tenant_id
     AND u.category_id=r.category_id AND u.visibility='category'))
   THEN RAISE EXCEPTION 'Invalid category grant subject or evidence' USING ERRCODE='23514'; END IF;
  v.series_id=r.subject_id; v.subject_id=person; v.kind=d->>'kind'; v.role=d->>'role';
  v.operations=d->'operations'; v.purposes=d->'purposes';
  v.valid_from=(d->>'valid_from')::timestamptz; v.valid_until=(d->>'valid_until')::timestamptz;
  v.evidence_ref=(d->>'evidence_ref')::uuid; v.state='active'; v.revision=1; v.id=v.series_id;
 ELSE
  SELECT g.* INTO STRICT v FROM professional_grants g JOIN professional_grant_current p
   ON p.version_id=g.id WHERE p.tenant_id=r.tenant_id AND p.category_id=r.category_id
   AND p.id=r.subject_id AND p.id=(d->>'grant_id')::uuid AND g.subject_id=person
   AND g.revision=(d->>'expected_revision')::int AND g.state='active' FOR UPDATE OF p;
  v.revision=v.revision+1; v.id=gen_random_uuid(); v.state='revoked';
 END IF;
 IF c.snapshot->'self_granted' IS DISTINCT FROM to_jsonb(v.self_granted)
  OR r.result->'self_granted' IS DISTINCT FROM to_jsonb(v.self_granted)
  OR v.revision IS DISTINCT FROM r.subject_revision OR v.state IS DISTINCT FROM r.result->>'status'
 THEN RAISE EXCEPTION 'Grant receipt does not match decision' USING ERRCODE='23514'; END IF;
 v.tenant_id=r.tenant_id; v.category_id=r.category_id; v.granted_by=r.actor_id;
 v.receipt_id=r.id; v.created_at=r.created_at; v.fact_sha256=r.intent_digest; v.reason=d->>'reason';
 INSERT INTO professional_grants SELECT v.*;
 IF v.revision=1 THEN
  INSERT INTO professional_grant_current(id,tenant_id,category_id,version_id,created_at)
  VALUES(v.series_id,r.tenant_id,r.category_id,v.id,v.created_at);
 ELSE
  UPDATE professional_grant_current SET version_id=v.id WHERE id=v.series_id;
 END IF;
END $$;
REVOKE ALL ON FUNCTION apply_professional_grant(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION apply_professional_grant(uuid) TO pdos_next_app;
"""

# Both views preserve the predicates of the downstream DB guards, including the
# exact project and signer. They only project a grant onto actual projects of its category.
VIEWS = """
CREATE VIEW professional_scope_facts WITH (security_invoker=true) AS
 SELECT id,tenant_id,category_id,product_id,project_id,subject_id,series_id,revision,
  kind,role,operations,purposes,state,valid_from,valid_until,nature,issuer_key,issuer_version,
  fact_sha256,required_source_read_set
 FROM professional_authority_facts
 UNION ALL
 SELECT g.id,g.tenant_id,g.category_id,p.product_id,p.id,g.subject_id,g.series_id,g.revision,
  g.kind,g.role,g.operations,g.purposes,g.state,g.valid_from,g.valid_until,
  'real','category_grant','1',g.fact_sha256,'[]'::jsonb
 FROM professional_grants g JOIN projects p ON p.tenant_id=g.tenant_id AND p.category_id=g.category_id;

CREATE VIEW professional_scope_current WITH (security_invoker=true) AS
 SELECT tenant_id,category_id,product_id,project_id,subject_id,kind,series_id,fact_id,fact_revision,epoch
 FROM professional_authority_current
 UNION ALL
 SELECT g.tenant_id,g.category_id,p.product_id,p.id,g.subject_id,g.kind,g.series_id,g.id,g.revision,g.revision
 FROM professional_grant_current c JOIN professional_grants g ON g.id=c.version_id
 JOIN projects p ON p.tenant_id=g.tenant_id AND p.category_id=g.category_id;
"""

GUARDS = (
    "assert_knowledge_professional(uuid,uuid)",
    "assert_release_decision(uuid,uuid)",
    "assert_manufacturing_publication_atom(uuid,uuid)",
    "assert_native_pilot_common(uuid,uuid,text)",
    "assert_external_handoff_authorization(uuid,uuid)",
    "assert_release_policy_atom(uuid,uuid)",
    "assert_release_exception_authority(uuid,uuid)",
)
RELATIONS = (
    ("public.professional_authority_facts", "public.professional_scope_facts"),
    ("public.professional_authority_current", "public.professional_scope_current"),
)


# A legacy issuer can have an arbitrary key. A wildcard must trace to the
# immutable native grant version, under the reader's category RLS.
PURPOSE_MATCHER = """
CREATE FUNCTION public.professional_purpose_matches(target text, allowed jsonb, issuer text, version_id text)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT CASE
  WHEN target IS NULL OR btrim(target)='' THEN false
  WHEN target <> '*' AND allowed @> jsonb_build_array(target) THEN true
  WHEN issuer='category_grant' AND allowed='["*"]'::jsonb AND pg_input_is_valid(version_id,'uuid')
   THEN EXISTS(SELECT 1 FROM public.professional_grants g WHERE g.id=version_id::uuid AND g.purposes=allowed)
  ELSE false END
$$;
REVOKE ALL ON FUNCTION professional_purpose_matches(text,jsonb,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION professional_purpose_matches(text,jsonb,text,text) TO pdos_next_app;
"""

CAPTURE_GUARDS = (
    "capture_authority_time_current(jsonb,timestamptz)",
    "quality_capture_time_current(jsonb,jsonb,timestamptz)",
)
KNOWLEDGE_PURPOSE = (
    "fact.purposes @> jsonb_build_array(v.body->'applicability'->>'purpose')",
    "public.professional_purpose_matches(v.body->'applicability'->>'purpose',fact.purposes,fact.issuer_key,fact.id::text)",
)
RELEASE_PURPOSE = (
    "(f->'purposes') @> jsonb_build_array(v.purpose)",
    "public.professional_purpose_matches(v.purpose,f->'purposes',f->>'issuer_key',f->>'id')",
)
CAPTURE_PURPOSES = tuple(
    (
        f"{kind}->'purposes' @> jsonb_build_array(authority->>'purpose')",
        f"public.professional_purpose_matches(authority->>'purpose',{kind}->'purposes',{kind}->>'issuer_key',{kind}->>'id')",
    )
    for kind in ("duty", "qualification")
)
PURPOSE_CHECKS = {
    "assert_knowledge_professional(uuid,uuid)": (KNOWLEDGE_PURPOSE,),
    "assert_external_handoff_authorization(uuid,uuid)": (RELEASE_PURPOSE,),
    "assert_release_policy_atom(uuid,uuid)": (RELEASE_PURPOSE,),
    "assert_release_exception_authority(uuid,uuid)": (RELEASE_PURPOSE,),
    **dict.fromkeys(CAPTURE_GUARDS, CAPTURE_PURPOSES),
}


def project_guards(up):
    conn = op.get_bind()
    for signature in (*GUARDS, *CAPTURE_GUARDS):
        definition = conn.exec_driver_sql(
            "SELECT pg_get_functiondef(%s::regprocedure)", (signature,)
        ).scalar_one()
        purpose_checks = PURPOSE_CHECKS.get(signature, ())
        for original, projected in (*RELATIONS, *purpose_checks):
            old, new = (original, projected) if up else (projected, original)
            if new in definition:
                raise RuntimeError(f"Unexpected professional authority definition in {signature}")
            if (original, projected) in purpose_checks and old not in definition:
                raise RuntimeError(f"Missing professional purpose predicate in {signature}")
            definition = definition.replace(old, new)
        conn.exec_driver_sql(definition, execution_options={"no_parameters": True})


# The grant adopts exactly one original. Its reason and other UUID-looking text
# are not evidence. Include every immutable version, including revoked history.
LIFECYCLE_LINKS = "  WHEN 'artifact_versions' THEN ARRAY['original_id']"
LIFECYCLE_NODES = " FOREACH name IN ARRAY CASE WHEN identities IS NULL THEN"
LIFECYCLE_DEFINITIONS = {
    "m3_lifecycle_source_links(uuid,uuid,text,jsonb)": (
        LIFECYCLE_LINKS,
        "  WHEN 'professional_grants' THEN ARRAY['evidence_ref']\n" + LIFECYCLE_LINKS,
    ),
    "m3_lifecycle_nodes(uuid,uuid,uuid[])": (
        LIFECYCLE_NODES,
        """ RETURN QUERY SELECT 'professional_grants'::text,g.id,ARRAY[g.evidence_ref]
 FROM public.professional_grants g WHERE g.tenant_id=t AND g.category_id=c
 AND g.evidence_ref IS NOT NULL AND (identities IS NULL OR g.id=ANY(identities));
""" + LIFECYCLE_NODES,
    ),
}


def register_grant_evidence(conn, up):
    for signature, (original, amended) in LIFECYCLE_DEFINITIONS.items():
        definition = conn.exec_driver_sql(
            "SELECT pg_get_functiondef(%s::regprocedure)", (signature,)
        ).scalar_one()
        old, new = (original, amended) if up else (amended, original)
        if definition.count(old) != 1 or (up and amended in definition):
            raise RuntimeError(f"Unexpected lifecycle definition in {signature}")
        conn.exec_driver_sql(definition.replace(old, new), execution_options={"no_parameters": True})
    for trigger, function in (
        ("category_lifecycle_clock", "m3_lifecycle_reference_clock"),
        ("lifecycle_reference", "m3_lifecycle_reference_gate"),
    ):
        if up:
            conn.exec_driver_sql(
                f"CREATE TRIGGER {trigger} BEFORE INSERT ON public.professional_grants "
                f"FOR EACH ROW WHEN (NEW.evidence_ref IS NOT NULL) EXECUTE FUNCTION public.{function}()"
            )
        else:
            conn.exec_driver_sql(f"DROP TRIGGER {trigger} ON public.professional_grants")


# Original non-expiring confirmation operations at s0_1004, in database order.
PREVIOUS_T2 = (
    "ai.skill.qualify",
    "build.engineering.authorize",
    "build.manufacturing.authorize",
    "change.close",
    "change.order.approve",
    "change.selection.decide",
    "change.verification.record",
    "integration.handoff.authorize",
    "knowledge.rule.publish",
    "mcp.connector.allow",
    "npi.manufacturing_baseline.publish",
    "proposal.g0.decide",
    "quality.capa.verification.review",
    "quality.issue.root_cause.decide",
    "release.engineering.approve",
    "release.exception.decide",
    "release.exception.withdraw",
    "release.manufacturing.approve",
    "test.disposition.decide",
    "test.run.review",
    "work.baseline.approve",
    "work.stage.decide",
    "npi.fixture.accept",
    "quality.capa.effectiveness.decide",
    "supply.alternate.approve",
    "customer.sample.send",
    "customer.acceptance.record",
    "evidence.source.withdraw",
    "work.framework.publish",
    "work.outcome.waive",
    "product.definition.publish",
)


def deadline(up):
    operations = PREVIOUS_T2 + (
        ("professional.grant.record", "professional.grant.revoke") if up else ()
    )
    op.execute("ALTER TABLE confirmations DROP CONSTRAINT ck_confirmations_decision_deadline")
    op.execute(
        "ALTER TABLE confirmations ADD CONSTRAINT ck_confirmations_decision_deadline "
        "CHECK (expires_at IS NOT NULL OR operation IN ("
        + ",".join(repr(operation) for operation in operations)
        + "))"
    )


def upgrade():
    ordinary_owner()
    op.execute(DDL)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY owner_internal ON {table} TO pdos_next_owner USING(true) WITH CHECK(true)"
        )
        op.execute(
            f"REVOKE ALL ON {table} FROM PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"
        )
        op.execute(f"GRANT SELECT ON {table} TO pdos_next_app")
        op.execute(
            f"CREATE POLICY category_read ON {table} FOR SELECT TO pdos_next_app USING("
            "tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid "
            "AND category_access(tenant_id,category_id))"
        )
    op.execute(PROTECT_HISTORY)
    op.execute(MANAGER_POLICIES)
    op.execute(SOLE_MANAGER)
    op.execute(APPLY)
    op.execute(VIEWS)
    op.execute(PURPOSE_MATCHER)
    register_grant_evidence(op.get_bind(), True)
    project_guards(True)
    deadline(True)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM professional_grants) OR EXISTS("
            "SELECT 1 FROM confirmations WHERE operation IN ('professional.grant.record','professional.grant.revoke'))"
        )
        .scalar()
    ):
        raise RuntimeError("Restore the pre-grant snapshot before downgrading named decisions")
    ordinary_owner()
    deadline(False)
    register_grant_evidence(op.get_bind(), False)
    project_guards(False)
    op.execute("DROP FUNCTION professional_purpose_matches(text,jsonb,text,text)")
    for policy, table in (
        ("professional_grant_outbox", "outbox_events"),
        ("professional_grant_audit", "audit_entries"),
        ("professional_grant_receipt", "action_receipts"),
        ("professional_grant_consume", "confirmations"),
        ("professional_grant_preview", "confirmations"),
    ):
        op.execute(f"DROP POLICY {policy} ON {table}")
    op.execute("DROP VIEW professional_scope_current, professional_scope_facts")
    op.execute("DROP FUNCTION apply_professional_grant(uuid)")
    op.execute("DROP FUNCTION professional_grant_sole_manager(uuid,uuid)")
    op.execute("DROP FUNCTION professional_grant_manager(uuid,uuid)")
    op.execute("DROP TABLE professional_grant_current, professional_grants")
    op.execute("DROP FUNCTION advance_professional_grant_current()")
    op.execute("SET LOCAL ROLE NONE")
