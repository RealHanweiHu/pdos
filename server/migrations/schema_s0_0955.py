"""Cloud user self-registration, workspace invite codes, and default onboarding budgets (P227).

Extends s0_0856 without weakening tenant isolation, category-owner authority, or
administrator self-rules:

- ``workspace_invites`` stores shareable, bounded (<= 168 h, <= 200 uses), revocable
  workspace invite codes carrying preset category IDs and member roles. Only SHA-256
  hashes are stored; ``pdos_next_app`` cannot read ``token_hash``; ``pdos_agent`` and
  ``pdos_next_dispatch`` get nothing.
- ``pdos_next_auth`` gets three new SECURITY DEFINER functions (workspace self-register,
  workspace invite inspect, workspace invite register) with database-enforced rate
  limiting, and an updated ``auth_invitation_accept`` that provisions a default
  personal Xiaopai budget when the invited member does not yet have one.
"""

from migrations.schema_s0_0856 import (
    ADMIN,
    DEFINER,
    EVENT,
    IDLE_SECONDS,
    RUNTIME_ROLES,
    SESSION,
    SESSION_DAYS,
    TENANT,
)
from migrations.schema_s0_0856 import (
    FUNCTIONS as S0856_FUNCTIONS,
)

REGISTER_WINDOW_MINUTES = 60
REGISTER_SOURCE_ATTEMPTS = 10

DEFAULT_BUDGET_MICRO_USD = 5_000_000
DEFAULT_BUDGET_INPUT_TOKENS = 2_000_000
DEFAULT_BUDGET_OUTPUT_TOKENS = 500_000
DEFAULT_BUDGET_CALLS = 500

DEFAULT_BUDGET_INSERT = (
    "INSERT INTO public.agent_validation_budgets("
    "id,tenant_id,created_at,requester_id,active,development_unlimited,"
    "limit_micro_usd,input_token_limit,output_token_limit,call_limit,"
    "calls,held_micro_usd,spent_micro_usd,held_input_tokens,used_input_tokens,"
    "held_output_tokens,used_output_tokens,revision,receipt_id) VALUES ("
    f"gen_random_uuid(),{{tenant}},now(),{{principal}},true,false,"
    f"{DEFAULT_BUDGET_MICRO_USD},{DEFAULT_BUDGET_INPUT_TOKENS},"
    f"{DEFAULT_BUDGET_OUTPUT_TOKENS},{DEFAULT_BUDGET_CALLS},"
    "0,0,0,0,0,0,0,1,NULL)"
)

OLD_EVENT_KINDS = (
    "'account.create','invitation.issue','invitation.accept','password.reset',"
    "'password.set','account.deactivate','account.reactivate','sessions.revoke',"
    "'administrator.grant','administrator.revoke','sign_in','sign_out'"
)
NEW_EVENT_KINDS = (
    "'account.create','account.self_register','account.invite_register',"
    "'invitation.issue','invitation.accept','workspace_invite.issue','workspace_invite.revoke',"
    "'password.reset','password.set','account.deactivate','account.reactivate',"
    "'sessions.revoke','administrator.grant','administrator.revoke','sign_in','sign_out'"
)

TABLE_SQL = [
    """CREATE TABLE public.workspace_invites (
 id UUID NOT NULL, tenant_id UUID NOT NULL, created_at TIMESTAMP WITH TIME ZONE NOT NULL,
 token_hash VARCHAR(64) NOT NULL, label VARCHAR(120) NOT NULL, role VARCHAR(24) NOT NULL,
 category_ids JSONB NOT NULL, max_uses INTEGER NOT NULL, used_count INTEGER DEFAULT 0 NOT NULL,
 expires_at TIMESTAMP WITH TIME ZONE NOT NULL, revoked_at TIMESTAMP WITH TIME ZONE,
 created_by UUID NOT NULL,
 PRIMARY KEY (id), UNIQUE (tenant_id, id), UNIQUE (token_hash),
 FOREIGN KEY (tenant_id, created_by) REFERENCES public.principals (tenant_id, id),
 CONSTRAINT workspace_invite_token_hash CHECK (token_hash ~ '^[0-9a-f]{64}$'),
 CONSTRAINT workspace_invite_role CHECK (role IN ('member_read','member_write','product_manager')),
 CONSTRAINT workspace_invite_categories CHECK (jsonb_typeof(category_ids) = 'array'),
 CONSTRAINT workspace_invite_uses
  CHECK (max_uses >= 1 AND max_uses <= 200 AND used_count >= 0 AND used_count <= max_uses),
 CONSTRAINT workspace_invite_lifetime
  CHECK (expires_at > created_at AND expires_at <= created_at + interval '168 hours')
)""",
    "CREATE INDEX ix_workspace_invites_tenant_id ON public.workspace_invites (tenant_id)",
    "CREATE INDEX ix_workspace_invites_created_by "
    "ON public.workspace_invites (tenant_id, created_by)",
    "ALTER TABLE public.account_events DROP CONSTRAINT account_event_kind",
    f"ALTER TABLE public.account_events ADD CONSTRAINT account_event_kind "
    f"CHECK (kind IN ({NEW_EVENT_KINDS}))",
]

SECURITY_SQL = [
    "ALTER TABLE public.workspace_invites ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.workspace_invites FORCE ROW LEVEL SECURITY",
    "CREATE POLICY owner_internal ON public.workspace_invites TO pdos_next_owner "
    "USING (true) WITH CHECK (true)",
    f"REVOKE ALL ON public.workspace_invites FROM {RUNTIME_ROLES}",
    f"CREATE POLICY workspace_invite_read ON public.workspace_invites FOR SELECT TO pdos_next_app "
    f"USING ({TENANT} AND {ADMIN})",
    "CREATE POLICY workspace_invite_create ON public.workspace_invites FOR INSERT "
    f"TO pdos_next_app WITH CHECK ({TENANT} AND {ADMIN} AND created_by=public.scope_actor() "
    "AND used_count=0 AND revoked_at IS NULL)",
    "CREATE POLICY workspace_invite_revoke ON public.workspace_invites FOR UPDATE "
    f"TO pdos_next_app USING ({TENANT} AND {ADMIN}) "
    f"WITH CHECK ({TENANT} AND {ADMIN} AND revoked_at IS NOT NULL)",
    "GRANT SELECT (id,tenant_id,created_at,label,role,category_ids,max_uses,used_count,"
    "expires_at,revoked_at,created_by) ON public.workspace_invites TO pdos_next_app",
    "GRANT INSERT ON public.workspace_invites TO pdos_next_app",
    "GRANT UPDATE (revoked_at) ON public.workspace_invites TO pdos_next_app",
]

NEW_FUNCTIONS = {
    "auth_register_workspace(text,text,text,text,text,text,text)": f"""CREATE FUNCTION
 public.auth_register_workspace(
  p_login_key text, p_source_key text, p_display_name text, p_login_name text,
  p_password_hash text, p_workspace_name text, p_session_hash text)
 RETURNS TABLE(reg_state text, session_tenant uuid, session_principal uuid,
  session_expires timestamptz, session_idle integer)
 {DEFINER} AS $$
DECLARE
 t uuid := gen_random_uuid();
 p uuid := gen_random_uuid();
 c uuid := gen_random_uuid();
 since timestamptz := now() - interval '{REGISTER_WINDOW_MINUTES} minutes';
 cat_name text := COALESCE(NULLIF(btrim(p_workspace_name), ''), '默认品类');
BEGIN
 IF p_login_key !~ '^[0-9a-f]{{64}}$' OR p_source_key !~ '^[0-9a-f]{{64}}$'
  OR p_password_hash NOT LIKE 'scrypt$%' OR p_session_hash !~ '^[0-9a-f]{{64}}$'
  OR btrim(COALESCE(p_display_name, '')) = '' THEN
  RAISE EXCEPTION 'Invalid registration material' USING ERRCODE='22023';
 END IF;
 DELETE FROM public.sign_in_attempts WHERE created_at < now() - interval '1 day';
 IF (SELECT count(*) FROM public.sign_in_attempts a
     WHERE a.source_key=p_source_key AND a.created_at>=since) >= {REGISTER_SOURCE_ATTEMPTS} THEN
  RETURN QUERY SELECT 'throttled'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 BEGIN
  INSERT INTO public.principals(id,tenant_id,created_at,name,kind,active,access_epoch)
   VALUES (p,t,now(),btrim(p_display_name),'human',true,1);
  INSERT INTO public.tenant_administrators(id,tenant_id,created_at,principal_id,active)
   VALUES (gen_random_uuid(),t,now(),p,true);
  INSERT INTO public.human_credentials(
   id,tenant_id,created_at,principal_id,login_name,password_hash,password_changed_at,created_by)
   VALUES (gen_random_uuid(),t,now(),p,p_login_name,p_password_hash,now(),p);
  INSERT INTO public.categories(
   id,tenant_id,created_at,key,name,purpose,owner_id,revision,status,lifecycle_epoch)
   VALUES (c,t,now(),'category-'||replace(c::text,'-',''),cat_name,cat_name,p,1,'active',1);
  INSERT INTO public.grants(
   id,tenant_id,created_at,category_id,principal_id,can_write,product_manager,expires_at,access_epoch)
   VALUES (gen_random_uuid(),t,now(),c,p,true,true,NULL,1);
  {DEFAULT_BUDGET_INSERT.format(tenant="t", principal="p")};
  {SESSION.format(hash="p_session_hash", tenant="t", principal="p")};
  {
        EVENT.format(
            tenant="t",
            principal="p",
            kind="'account.self_register'",
            detail="jsonb_build_object('login_name', p_login_name, 'category_id', c)",
        )
    };
 EXCEPTION WHEN unique_violation THEN
  INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
   VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,false);
  RETURN QUERY SELECT 'login_taken'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END;
 INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
  VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,true);
 RETURN QUERY SELECT 'registered'::text, t, p,
  now() + interval '{SESSION_DAYS} days', {IDLE_SECONDS};
END $$""",
    "auth_workspace_invite_view(text)": """CREATE FUNCTION public.auth_workspace_invite_view(
 p_token_hash text)
 RETURNS TABLE(invite_state text, invite_label text, invite_role text,
  category_names jsonb, invite_expires timestamptz, remaining_uses integer)
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE
 inv public.workspace_invites%ROWTYPE;
 creator_ok boolean;
 state text;
 names jsonb;
BEGIN
 SELECT * INTO inv FROM public.workspace_invites w WHERE w.token_hash=p_token_hash;
 IF NOT FOUND THEN
  RETURN QUERY SELECT 'missing'::text, NULL::text, NULL::text, '[]'::jsonb,
   NULL::timestamptz, 0;
  RETURN;
 END IF;
 SELECT EXISTS(
  SELECT 1 FROM public.tenant_administrators a JOIN public.principals p
   ON p.tenant_id=a.tenant_id AND p.id=a.principal_id
   WHERE a.tenant_id=inv.tenant_id AND a.principal_id=inv.created_by
    AND a.active AND p.active AND p.kind='human'
 ) INTO creator_ok;
 state := CASE
  WHEN inv.revoked_at IS NOT NULL THEN 'revoked'
  WHEN NOT COALESCE(creator_ok, false) THEN 'inactive'
  WHEN inv.expires_at <= now() THEN 'expired'
  WHEN inv.used_count >= inv.max_uses THEN 'exhausted'
  ELSE 'valid' END;
 IF state <> 'valid' THEN
  RETURN QUERY SELECT state, NULL::text, NULL::text, '[]'::jsonb, inv.expires_at, 0;
  RETURN;
 END IF;
 SELECT COALESCE(jsonb_agg(c.name ORDER BY c.created_at, c.id), '[]'::jsonb) INTO names
  FROM public.categories c
  WHERE c.tenant_id=inv.tenant_id AND c.status='active' AND c.owner_id=inv.created_by
   AND c.id::text IN (SELECT jsonb_array_elements_text(inv.category_ids));
 RETURN QUERY SELECT 'valid'::text, inv.label::text, inv.role::text, names,
  inv.expires_at, GREATEST(inv.max_uses - inv.used_count, 0);
END $$""",
    "auth_workspace_invite_register(text,text,text,text,text,text,text)": f"""CREATE FUNCTION
 public.auth_workspace_invite_register(
  p_login_key text, p_source_key text, p_token_hash text, p_display_name text,
  p_login_name text, p_password_hash text, p_session_hash text)
 RETURNS TABLE(reg_state text, session_tenant uuid, session_principal uuid,
  session_expires timestamptz, session_idle integer)
 {DEFINER} AS $$
DECLARE
 inv public.workspace_invites%ROWTYPE;
 creator_ok boolean;
 state text;
 p uuid := gen_random_uuid();
 since timestamptz := now() - interval '{REGISTER_WINDOW_MINUTES} minutes';
 granted_count integer := 0;
BEGIN
 IF p_login_key !~ '^[0-9a-f]{{64}}$' OR p_source_key !~ '^[0-9a-f]{{64}}$'
  OR p_token_hash !~ '^[0-9a-f]{{64}}$' OR p_password_hash NOT LIKE 'scrypt$%'
  OR p_session_hash !~ '^[0-9a-f]{{64}}$' OR btrim(COALESCE(p_display_name, '')) = '' THEN
  RAISE EXCEPTION 'Invalid registration material' USING ERRCODE='22023';
 END IF;
 DELETE FROM public.sign_in_attempts WHERE created_at < now() - interval '1 day';
 IF (SELECT count(*) FROM public.sign_in_attempts a
     WHERE a.source_key=p_source_key AND a.created_at>=since) >= {REGISTER_SOURCE_ATTEMPTS} THEN
  RETURN QUERY SELECT 'throttled'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 SELECT * INTO inv FROM public.workspace_invites w WHERE w.token_hash=p_token_hash FOR UPDATE;
 IF NOT FOUND THEN
  INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
   VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,false);
  RETURN QUERY SELECT 'missing'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 SELECT EXISTS(
  SELECT 1 FROM public.tenant_administrators a JOIN public.principals pr
   ON pr.tenant_id=a.tenant_id AND pr.id=a.principal_id
   WHERE a.tenant_id=inv.tenant_id AND a.principal_id=inv.created_by
    AND a.active AND pr.active AND pr.kind='human'
 ) INTO creator_ok;
 state := CASE
  WHEN inv.revoked_at IS NOT NULL THEN 'revoked'
  WHEN NOT COALESCE(creator_ok, false) THEN 'inactive'
  WHEN inv.expires_at <= now() THEN 'expired'
  WHEN inv.used_count >= inv.max_uses THEN 'exhausted'
  END;
 IF state IS NOT NULL THEN
  INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
   VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,false);
  RETURN QUERY SELECT state, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 BEGIN
  INSERT INTO public.principals(id,tenant_id,created_at,name,kind,active,access_epoch)
   VALUES (p,inv.tenant_id,now(),btrim(p_display_name),'human',true,1);
  INSERT INTO public.human_credentials(
   id,tenant_id,created_at,principal_id,login_name,password_hash,password_changed_at,created_by)
   VALUES (gen_random_uuid(),inv.tenant_id,now(),p,p_login_name,p_password_hash,now(),
    inv.created_by);
  INSERT INTO public.grants(
   id,tenant_id,created_at,category_id,principal_id,can_write,product_manager,expires_at,access_epoch)
   SELECT gen_random_uuid(),inv.tenant_id,now(),c.id,p,
    inv.role IN ('member_write','product_manager'), inv.role='product_manager', NULL, 1
   FROM public.categories c
   WHERE c.tenant_id=inv.tenant_id AND c.status='active' AND c.owner_id=inv.created_by
    AND c.id::text IN (SELECT jsonb_array_elements_text(inv.category_ids));
  GET DIAGNOSTICS granted_count = ROW_COUNT;
  {DEFAULT_BUDGET_INSERT.format(tenant="inv.tenant_id", principal="p")};
  UPDATE public.workspace_invites SET used_count=used_count+1 WHERE id=inv.id;
  {SESSION.format(hash="p_session_hash", tenant="inv.tenant_id", principal="p")};
  {
        EVENT.format(
            tenant="inv.tenant_id",
            principal="p",
            kind="'account.invite_register'",
            detail="jsonb_build_object('workspace_invite_id', inv.id, 'login_name', p_login_name, "
            "'role', inv.role, 'granted_categories', granted_count)",
        )
    };
 EXCEPTION WHEN unique_violation THEN
  INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
   VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,false);
  RETURN QUERY SELECT 'login_taken'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END;
 INSERT INTO public.sign_in_attempts(id,created_at,login_key,source_key,succeeded)
  VALUES (gen_random_uuid(),now(),p_login_key,p_source_key,true);
 RETURN QUERY SELECT 'registered'::text, inv.tenant_id, p,
  now() + interval '{SESSION_DAYS} days', {IDLE_SECONDS};
END $$""",
}

UPDATED_ACCEPT = f"""CREATE OR REPLACE FUNCTION public.auth_invitation_accept(
 p_token_hash text, p_password_hash text, p_session_hash text)
 RETURNS TABLE(invitation_state text, session_tenant uuid, session_principal uuid,
  session_expires timestamptz, session_idle integer)
 {DEFINER} AS $$
DECLARE i public.account_invitations%ROWTYPE; person_ready boolean; state text;
BEGIN
 IF p_password_hash NOT LIKE 'scrypt$%' OR p_session_hash !~ '^[0-9a-f]{{64}}$' THEN
  RAISE EXCEPTION 'Invalid sign-in material' USING ERRCODE='22023';
 END IF;
 SELECT * INTO i FROM public.account_invitations a WHERE a.token_hash=p_token_hash;
 IF NOT FOUND THEN
  RETURN QUERY SELECT 'missing'::text, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 SELECT p.active AND p.kind='human' INTO person_ready FROM public.principals p
  WHERE p.tenant_id=i.tenant_id AND p.id=i.principal_id FOR UPDATE;
 SELECT * INTO i FROM public.account_invitations a WHERE a.id=i.id FOR UPDATE;
 state := CASE WHEN i.used_at IS NOT NULL THEN 'used' WHEN i.revoked_at IS NOT NULL THEN 'revoked'
  WHEN NOT COALESCE(person_ready, false) THEN 'inactive'
  WHEN i.expires_at <= now() THEN 'expired' END;
 IF state IS NOT NULL THEN
  RETURN QUERY SELECT state, NULL::uuid, NULL::uuid, NULL::timestamptz, NULL::integer;
  RETURN;
 END IF;
 UPDATE public.account_invitations SET used_at=now() WHERE id=i.id;
 UPDATE public.account_invitations SET revoked_at=now()
  WHERE tenant_id=i.tenant_id AND principal_id=i.principal_id AND id<>i.id
   AND used_at IS NULL AND revoked_at IS NULL;
 UPDATE public.human_credentials SET password_hash=p_password_hash, password_changed_at=now()
  WHERE tenant_id=i.tenant_id AND principal_id=i.principal_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'Invitation has no credential' USING ERRCODE='23503'; END IF;
 IF i.purpose='invite' AND NOT EXISTS(
  SELECT 1 FROM public.agent_validation_budgets b
   WHERE b.tenant_id=i.tenant_id AND b.requester_id=i.principal_id
 ) THEN
  {DEFAULT_BUDGET_INSERT.format(tenant="i.tenant_id", principal="i.principal_id")};
 END IF;
 UPDATE public.login_sessions SET revoked=true
  WHERE tenant_id=i.tenant_id AND principal_id=i.principal_id AND NOT revoked;
 {SESSION.format(hash="p_session_hash", tenant="i.tenant_id", principal="i.principal_id")};
 {
    EVENT.format(
        tenant="i.tenant_id",
        principal="i.principal_id",
        kind="CASE WHEN i.purpose='invite' THEN 'invitation.accept' ELSE 'password.set' END",
        detail="jsonb_build_object('invitation_id', i.id)",
    )
};
 RETURN QUERY SELECT 'accepted'::text, i.tenant_id, i.principal_id,
  now() + interval '{SESSION_DAYS} days', {IDLE_SECONDS};
END $$"""

FUNCTION_SQL = [UPDATED_ACCEPT]
for signature, body in NEW_FUNCTIONS.items():
    FUNCTION_SQL += [
        body,
        f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION public.{signature} TO pdos_next_auth",
    ]

UP_SQL = TABLE_SQL + SECURITY_SQL + FUNCTION_SQL

HISTORY_SQL = """DO $cloud_registration_history$
BEGIN
 IF EXISTS(SELECT 1 FROM public.workspace_invites)
  OR EXISTS(SELECT 1 FROM public.account_events WHERE kind IN (
   'account.self_register','account.invite_register',
   'workspace_invite.issue','workspace_invite.revoke')) THEN
  RAISE EXCEPTION 'Cloud user registration history exists; preserve it before downgrading s0_0955'
   USING ERRCODE='23514';
 END IF;
END $cloud_registration_history$"""

RESTORE_ACCEPT = S0856_FUNCTIONS["auth_invitation_accept(text,text,text)"].replace(
    "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1
)

DOWN_SQL = [
    HISTORY_SQL,
    *(f"DROP FUNCTION public.{signature}" for signature in NEW_FUNCTIONS),
    RESTORE_ACCEPT,
    "ALTER TABLE public.account_events DROP CONSTRAINT account_event_kind",
    f"ALTER TABLE public.account_events ADD CONSTRAINT account_event_kind "
    f"CHECK (kind IN ({OLD_EVENT_KINDS}))",
    "DROP TABLE public.workspace_invites",
]
