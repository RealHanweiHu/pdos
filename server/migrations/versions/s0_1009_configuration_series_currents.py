"""Pin new consumption to the heads of the three configuration series (P277 D958)."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1009"
down_revision = "s0_1008"
branch_labels = depends_on = None

SERIES = (
    ("bom_revisions", "bom_revision_currents"),
    ("engineering_configurations", "engineering_configuration_currents"),
    ("process_revisions", "process_revision_currents"),
)


def upgrade():
    # Exclude inserts between the historical backfill and trigger installation.
    ordinary_owner()
    for source, _ in SERIES:
        op.execute(f"LOCK TABLE {source} IN SHARE ROW EXCLUSIVE MODE")
    for source, target in SERIES:
        op.execute(f"""
            CREATE TABLE {target} (
                id uuid PRIMARY KEY, tenant_id uuid NOT NULL, product_id uuid NOT NULL,
                version_id uuid NOT NULL UNIQUE, revision integer NOT NULL,
                FOREIGN KEY (tenant_id, product_id, version_id, revision)
                    REFERENCES {source}(tenant_id, product_id, id, revision)
            )
        """)
        # Existing owner_internal policies include historical private revisions in every tenant.
        op.execute(f"""
            INSERT INTO {target} (id, tenant_id, product_id, version_id, revision)
            SELECT DISTINCT ON (series_id) series_id, tenant_id, product_id, id, revision
              FROM {source} ORDER BY series_id, revision DESC
        """)
        op.execute(f"ALTER TABLE {target} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {target} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {target} FROM PUBLIC, pdos_next_app, pdos_agent")
        op.execute(f"GRANT SELECT ON {target} TO pdos_next_app")
        op.execute(
            f"CREATE POLICY internal ON {target} TO pdos_next_owner USING (true) WITH CHECK (true)"
        )
        op.execute(f"""
            CREATE POLICY visible_version ON {target} FOR SELECT TO pdos_next_app
            USING (tenant_id = nullif(current_setting('pdos.tenant_id',true),'')::uuid
                   AND EXISTS (SELECT FROM {source} v WHERE v.id = version_id
                               AND v.tenant_id = {target}.tenant_id
                               AND v.product_id = {target}.product_id))
        """)
        op.execute(f"""
            CREATE FUNCTION advance_{target}() RETURNS trigger LANGUAGE plpgsql
            SECURITY DEFINER SET search_path = pg_catalog,public,pg_temp AS $$
            BEGIN
                IF NEW.previous_id IS NULL THEN
                    INSERT INTO public.{target} (id, tenant_id, product_id, version_id, revision)
                    VALUES (NEW.series_id, NEW.tenant_id, NEW.product_id, NEW.id, NEW.revision);
                ELSE
                    UPDATE public.{target} SET version_id = NEW.id, revision = NEW.revision
                    WHERE id = NEW.series_id AND tenant_id = NEW.tenant_id
                      AND product_id = NEW.product_id AND version_id = NEW.previous_id
                      AND revision = NEW.expected_previous_revision;
                    IF NOT FOUND THEN RAISE EXCEPTION 'configuration series has advanced'; END IF;
                END IF;
                RETURN NEW;
            END $$
        """)
        op.execute(f"REVOKE ALL ON FUNCTION advance_{target}() FROM PUBLIC")
        op.execute(
            f"CREATE TRIGGER advance_series_current AFTER INSERT ON {source} "
            f"FOR EACH ROW EXECUTE FUNCTION advance_{target}()"
        )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for source, target in reversed(SERIES):
        op.execute(f"DROP TRIGGER advance_series_current ON {source}")
        op.execute(f"DROP FUNCTION advance_{target}()")
        op.execute(f"DROP TABLE {target}")
    op.execute("SET LOCAL ROLE NONE")
