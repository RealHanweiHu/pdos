"""Self-owned onboarding UI state (D90, P230): human-only writes, no agent access."""

TABLE_SQL = """CREATE TABLE public.personal_onboarding (
 owner_id UUID NOT NULL, revision INTEGER NOT NULL,
 welcomed_at TIMESTAMP WITH TIME ZONE,
 dismissed_tracks TEXT[] NOT NULL, seen_hints TEXT[] NOT NULL,
 updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
 id UUID NOT NULL, tenant_id UUID NOT NULL, created_at TIMESTAMP WITH TIME ZONE NOT NULL,
 PRIMARY KEY (id), UNIQUE (tenant_id,owner_id),
 FOREIGN KEY (tenant_id,owner_id) REFERENCES public.principals (tenant_id,id),
 CONSTRAINT personal_onboarding_revision CHECK (revision > 0),
 CONSTRAINT personal_onboarding_sizes
  CHECK (cardinality(dismissed_tracks) <= 10 AND cardinality(seen_hints) <= 50)
)"""

SCOPE = """tenant_id=NULLIF(current_setting('pdos.tenant_id',true),'')::uuid
 AND owner_id=scope_requester() AND scope_actor()=scope_requester()
 AND EXISTS(SELECT 1 FROM public.principals p
   WHERE p.tenant_id=personal_onboarding.tenant_id AND p.id=scope_requester()
   AND p.kind='human' AND p.active)"""

GUARD_SQL = """CREATE FUNCTION public.guard_personal_onboarding() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
 BEGIN
  IF TG_OP='INSERT' THEN
   IF NEW.revision<>1 THEN
    RAISE EXCEPTION 'First onboarding revision must be one' USING ERRCODE='23514';
   END IF;
  ELSIF ROW(NEW.id,NEW.tenant_id,NEW.owner_id,NEW.created_at)
    IS DISTINCT FROM ROW(OLD.id,OLD.tenant_id,OLD.owner_id,OLD.created_at)
    OR NEW.revision<>OLD.revision+1 THEN
   RAISE EXCEPTION 'Invalid personal onboarding transition' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
 END $$"""

SCHEMA_SQL = [
    TABLE_SQL,
    "CREATE INDEX ix_personal_onboarding_tenant_id ON public.personal_onboarding (tenant_id)",
    "ALTER TABLE public.personal_onboarding ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.personal_onboarding FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY onboarding_read ON public.personal_onboarding FOR SELECT "
    f"TO pdos_next_app USING ({SCOPE})",
    f"CREATE POLICY onboarding_insert ON public.personal_onboarding FOR INSERT "
    f"TO pdos_next_app WITH CHECK ({SCOPE})",
    f"CREATE POLICY onboarding_update ON public.personal_onboarding FOR UPDATE "
    f"TO pdos_next_app USING ({SCOPE}) WITH CHECK ({SCOPE})",
    "REVOKE ALL ON public.personal_onboarding "
    "FROM PUBLIC,pdos_agent,pdos_next_auth,pdos_next_dispatch,pdos_next_app",
    "GRANT SELECT,INSERT,UPDATE ON public.personal_onboarding TO pdos_next_app",
    GUARD_SQL,
    "REVOKE ALL ON FUNCTION public.guard_personal_onboarding() FROM PUBLIC,pdos_agent",
    "CREATE TRIGGER personal_onboarding_guard BEFORE INSERT OR UPDATE "
    "ON public.personal_onboarding FOR EACH ROW "
    "EXECUTE FUNCTION public.guard_personal_onboarding()",
]

# UI state only: dropping it loses no business fact, so downgrade needs no data guard.
DOWNGRADE_SQL = [
    "DROP TABLE public.personal_onboarding",
    "DROP FUNCTION public.guard_personal_onboarding()",
]
