"""P279 / P283 / D974: the pilot does not compute inventory; the owner confirms kit by name.

- ``build_kit_confirmations``: append-only versions (1, 2, 3 ... per trial) of the named
  "kit is complete enough" confirmation with the shortage list and the supplier commitments
  it relies on. The current one is the highest revision; a new one must follow exactly the
  previous revision (unique per build), so concurrent confirmations cannot both land. Only
  the trial's owner or the project's current owner, in person, may confirm, and only before
  the trial starts or ends.
- ``protect_build_start_binding()`` now also requires the start to bind the current kit
  confirmation of the same trial revision and to reserve nothing (``allocation`` =
  ``unmanaged``, no material holds, no resource reservations).
- Material holds become read-only history (no INSERT for the app); resource occupancies may
  still be written, but only for test runs (verification launch keeps them).
"""

# ruff: noqa: E501
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

# Whole-run undo must not withdraw a run's supplier commitment that a named kit confirmation
# cites (agy D974 round 2): the citation joins the consumed-reference scan.
ORIGINALS = "public.revert_originals_consumed(uuid,uuid,jsonb,uuid[])"
ORIGINALS_BEFORE = "'export_audits']; first_version"
ORIGINALS_AFTER = "'export_audits','build_kit_confirmations']; first_version"

revision = "s0_1030"
down_revision = "s0_1029"
branch_labels = depends_on = None

TABLE = """
CREATE TABLE build_kit_confirmations (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, build_id uuid NOT NULL, build_revision integer NOT NULL,
 revision integer NOT NULL, previous_confirmation_id uuid REFERENCES build_kit_confirmations(id),
 actor_id uuid NOT NULL, visibility varchar(16) NOT NULL,
 shortages jsonb NOT NULL, commitments jsonb NOT NULL, note text, created_at timestamptz NOT NULL,
 CONSTRAINT fk_build_kit_confirmations_category
   FOREIGN KEY(tenant_id,category_id) REFERENCES categories(tenant_id,id),
 CONSTRAINT fk_build_kit_confirmations_category_product
   FOREIGN KEY(tenant_id,category_id,product_id) REFERENCES products(tenant_id,category_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id,build_id) REFERENCES builds(tenant_id,product_id,project_id,id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
 UNIQUE(build_id,revision),
 CHECK((revision=1 AND previous_confirmation_id IS NULL) OR (revision>1 AND previous_confirmation_id IS NOT NULL)),
 CHECK(jsonb_typeof(shortages)='array' AND jsonb_array_length(shortages)<=200),
 CHECK(jsonb_typeof(commitments)='array' AND jsonb_array_length(commitments)<=100),
 CHECK(note IS NULL OR length(note)<=2000)
);
CREATE INDEX ix_build_kit_confirmations_tenant_id ON build_kit_confirmations(tenant_id);
CREATE INDEX ix_build_kit_confirmations_category_id ON build_kit_confirmations(category_id);
ALTER TABLE build_kit_confirmations ENABLE ROW LEVEL SECURITY;
ALTER TABLE build_kit_confirmations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON build_kit_confirmations FROM PUBLIC,pdos_agent;
GRANT SELECT,INSERT ON build_kit_confirmations TO pdos_next_app;
CREATE POLICY aggregate_owner ON build_kit_confirmations FOR SELECT TO pdos_next_owner USING (true);
CREATE POLICY readable ON build_kit_confirmations FOR SELECT TO pdos_next_app USING (
 category_access(tenant_id,category_id,false)
 AND EXISTS(SELECT FROM builds b WHERE b.id=build_id AND b.category_id=build_kit_confirmations.category_id));
CREATE POLICY named_confirmation ON build_kit_confirmations FOR INSERT TO pdos_next_app WITH CHECK (
 category_access(tenant_id,category_id,true) AND actor_id=scope_actor() AND actor_id=scope_requester()
 AND EXISTS(SELECT FROM principals h WHERE h.id=actor_id AND h.active AND h.kind='human')
 AND EXISTS(SELECT FROM builds b JOIN projects pr ON pr.tenant_id=b.tenant_id AND pr.id=b.project_id
   WHERE b.id=build_id AND b.category_id=build_kit_confirmations.category_id AND b.project_id=build_kit_confirmations.project_id
    AND b.revision=build_revision AND b.visibility=build_kit_confirmations.visibility AND b.status='planned'
    AND pr.status='active' AND (b.owner_id=actor_id OR pr.owner_id=actor_id))
 AND NOT EXISTS(SELECT FROM build_starts x WHERE x.build_id=build_kit_confirmations.build_id)
 AND NOT EXISTS(SELECT FROM build_lifecycle_decisions d WHERE d.build_id=build_kit_confirmations.build_id
   AND d.actual_configuration_id IS NULL));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON build_kit_confirmations FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();
CREATE FUNCTION require_build_kit_confirmation() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 -- One chain per trial: 1, 2, 3 ... each following exactly its predecessor.
 -- Fixed at the start: no confirmation after the trial started or ended (owner privileges,
 -- so a start the confirmer cannot see still counts).
 IF EXISTS(SELECT FROM build_starts x WHERE x.tenant_id=NEW.tenant_id AND x.build_id=NEW.build_id)
  OR EXISTS(SELECT FROM build_lifecycle_decisions d WHERE d.tenant_id=NEW.tenant_id AND d.build_id=NEW.build_id
   AND d.actual_configuration_id IS NULL) THEN
  RAISE EXCEPTION 'Kit confirmation after the trial started or ended' USING ERRCODE='23514';
 END IF;
 IF (NEW.revision>1 AND NOT EXISTS(SELECT FROM build_kit_confirmations p WHERE p.id=NEW.previous_confirmation_id
    AND p.tenant_id=NEW.tenant_id AND p.build_id=NEW.build_id AND p.revision=NEW.revision-1)) THEN
  RAISE EXCEPTION 'Kit confirmation must follow its exact predecessor' USING ERRCODE='23514';
 END IF;
 IF NOT EXISTS(SELECT FROM action_receipts r WHERE r.tenant_id=NEW.tenant_id AND r.category_id=NEW.category_id
    AND r.product_id=NEW.product_id AND r.subject_id=NEW.id AND r.subject_type='build_kit_confirmation'
    AND r.operation='build.kit.confirm' AND r.actor_id=NEW.actor_id AND r.requester_id=NEW.actor_id
    AND r.subject_revision=NEW.revision AND r.xmin=pg_current_xact_id()::text::xid
    AND r.run_id IS NULL AND r.agent_run_id IS NULL
    AND EXISTS(SELECT FROM confirmations c WHERE c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
      AND c.product_id=r.product_id AND c.category_id=r.category_id
      AND c.operation=r.operation AND c.actor_id=r.actor_id AND c.consumed
      AND c.xmin=pg_current_xact_id()::text::xid)) THEN
  RAISE EXCEPTION 'Kit confirmation requires its named receipt' USING ERRCODE='23514';
 END IF;
 -- Supplier commitments it relies on belong to this very trial.
 IF EXISTS(SELECT FROM jsonb_array_elements(NEW.commitments) c(v)
    WHERE jsonb_typeof(v)<>'object' OR NOT EXISTS(SELECT FROM supply_commitment_versions sv
     WHERE sv.tenant_id=NEW.tenant_id AND sv.product_id=NEW.product_id AND sv.build_id=NEW.build_id
      AND sv.commitment_id::text=v->>'commitment_id' AND sv.revision::text=v->>'revision')) THEN
  RAISE EXCEPTION 'Kit confirmation cites a supplier commitment outside its trial' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION require_build_kit_confirmation() FROM PUBLIC,pdos_agent;
CREATE CONSTRAINT TRIGGER named_receipt AFTER INSERT ON build_kit_confirmations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_build_kit_confirmation();
"""

START = "protect_build_start_binding()"
START_ANCHOR = (
    "          THEN RAISE EXCEPTION 'Start requires current matching approvals and actual occurrence'; END IF;\n"
    "        RETURN NEW;"
)
START_KIT = (
    "          THEN RAISE EXCEPTION 'Start requires current matching approvals and actual occurrence'; END IF;\n"
    "        -- P279 / D974: bind the current named kit confirmation of this trial revision; reserve nothing.\n"
    "        IF NEW.reservations->>'allocation' IS DISTINCT FROM 'unmanaged'\n"
    "          OR NEW.reservations->'material_holds' IS DISTINCT FROM '[]'::jsonb\n"
    "          OR NEW.reservations->'resource_reservations' IS DISTINCT FROM '[]'::jsonb\n"
    "          OR NOT EXISTS (SELECT 1 FROM build_kit_confirmations k\n"
    "            JOIN builds b ON b.tenant_id=k.tenant_id AND b.id=k.build_id\n"
    "            JOIN projects pr ON pr.tenant_id=b.tenant_id AND pr.id=b.project_id\n"
    "            JOIN principals h ON h.tenant_id=k.tenant_id AND h.id=k.actor_id\n"
    "            WHERE k.tenant_id=NEW.tenant_id AND k.product_id=NEW.product_id AND k.build_id=NEW.build_id\n"
    "              AND k.build_revision=NEW.build_revision AND h.kind='human'\n"
    "              AND (k.actor_id=b.owner_id OR k.actor_id=pr.owner_id)\n"
    "              AND k.id::text=NEW.reservations#>>'{kit_confirmation,id}'\n"
    "              AND k.revision::text=NEW.reservations#>>'{kit_confirmation,revision}'\n"
    "              AND NOT EXISTS (SELECT 1 FROM build_kit_confirmations later\n"
    "                WHERE later.build_id=k.build_id AND later.revision>k.revision))\n"
    "          OR EXISTS (SELECT 1 FROM build_lifecycle_decisions d WHERE d.build_id=NEW.build_id\n"
    "            AND d.actual_configuration_id IS NULL)\n"
    "          THEN RAISE EXCEPTION 'Start requires the current named kit confirmation and no reservation' USING ERRCODE='23514'; END IF;\n"
    "        RETURN NEW;"
)


def upgrade():
    ordinary_owner()
    op.execute(TABLE)
    _function(START, START_ANCHOR, START_KIT)
    _function(ORIGINALS, ORIGINALS_BEFORE, ORIGINALS_AFTER)
    # Material holds are read-only history; occupancies only for test runs (P279).
    op.execute("REVOKE INSERT ON operational_material_holds FROM pdos_next_app")
    op.execute(
        "CREATE POLICY test_run_only ON operational_resource_occupancies AS RESTRICTIVE "
        "FOR INSERT TO pdos_next_app WITH CHECK (owner_kind='test_run')"
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("LOCK TABLE build_kit_confirmations,build_starts IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM build_kit_confirmations)
        OR EXISTS(SELECT FROM build_starts WHERE reservations ? 'kit_confirmation')
        THEN RAISE EXCEPTION 'Preserve named kit confirmations and the starts bound to them'; END IF; END $$""")
    op.execute("DROP POLICY test_run_only ON operational_resource_occupancies")
    op.execute("GRANT INSERT ON operational_material_holds TO pdos_next_app")
    _function(ORIGINALS, ORIGINALS_AFTER, ORIGINALS_BEFORE)
    _function(START, START_KIT, START_ANCHOR)
    op.drop_table("build_kit_confirmations")
    op.execute("DROP FUNCTION require_build_kit_confirmation()")
    op.execute("SET LOCAL ROLE NONE")
