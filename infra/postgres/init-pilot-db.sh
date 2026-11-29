#!/usr/bin/env bash
# Idempotent PostgreSQL 16 + pgvector bootstrap for D210 Pilot Light-Cloud Compose.
#
# Runs automatically on first container initialization (/docker-entrypoint-initdb.d/)
# and can also be re-run safely on an existing postgres container to reconcile roles
# or rotate passwords from /etc/pdos/pilot.env without touching business data.
#
# Enforces PDOS Next least-privilege role separation:
# - pdos_next_owner:    NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB
# - pdos_agent:         NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB
# - pdos_next_app:      LOGIN   NOSUPERUSER NOBYPASSRLS (never member of owner)
# - pdos_next_auth:     LOGIN   NOSUPERUSER NOBYPASSRLS (never member of owner)
# - pdos_next_dispatch: LOGIN   NOSUPERUSER NOBYPASSRLS (never member of owner)
# - pdos_next_migrate:  LOGIN   NOSUPERUSER NOBYPASSRLS (member of pdos_next_owner;
#                       used ONLY during manual release migration runs)
# - temporal_app:       LOGIN   NOSUPERUSER NOBYPASSRLS (owns temporal & visibility DBs)
set -euo pipefail

PG_SUPERUSER="${POSTGRES_USER:-postgres}"
BUSINESS_DB="${POSTGRES_DB:-pdos_next}"
TEMPORAL_USER="${TEMPORAL_POSTGRES_USER:-temporal_app}"
TEMPORAL_DB_NAME="${TEMPORAL_DB:-temporal}"
TEMPORAL_VIS_DB="${TEMPORAL_VISIBILITY_DB:-temporal_visibility}"

require_var() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "init-pilot-db.sh: missing required environment variable: ${name}" >&2
    exit 1
  fi
}

require_var PDOS_APP_PASSWORD
require_var PDOS_AUTH_PASSWORD
require_var PDOS_DISPATCH_PASSWORD
require_var TEMPORAL_POSTGRES_PASSWORD

psql_admin() {
  psql -v ON_ERROR_STOP=1 --username "${PG_SUPERUSER}" "$@"
}

ensure_nologin_role() {
  local role="$1"
  psql_admin --dbname postgres -v role="${role}" <<'SQL'
SELECT format(
  'CREATE ROLE %I NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB',
  :'role'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec

SELECT format(
  'ALTER ROLE %I NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB',
  :'role'
) \gexec
SQL
}

ensure_login_role() {
  local role="$1"
  local password="$2"
  psql_admin --dbname postgres -v role="${role}" -v pwd="${password}" <<'SQL'
SELECT format(
  'CREATE ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB PASSWORD %L',
  :'role', :'pwd'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec

SELECT format(
  'ALTER ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB PASSWORD %L',
  :'role', :'pwd'
) \gexec
SQL
}

ensure_database() {
  local dbname="$1"
  local owner="$2"
  psql_admin --dbname postgres -v dbname="${dbname}" -v owner="${owner}" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER %I', :'dbname', :'owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'dbname') \gexec

SELECT format('ALTER DATABASE %I OWNER TO %I', :'dbname', :'owner') \gexec
SQL
}

# 1. Roles (ordinary owner & agent NOLOGIN; least-privilege runtime LOGIN; zero pg_auth_members rows on pdos_next_owner)
ensure_nologin_role "pdos_next_owner"
ensure_nologin_role "pdos_agent"
ensure_login_role "pdos_next_app" "${PDOS_APP_PASSWORD}"
ensure_login_role "pdos_next_auth" "${PDOS_AUTH_PASSWORD}"
ensure_login_role "pdos_next_dispatch" "${PDOS_DISPATCH_PASSWORD}"
ensure_login_role "${TEMPORAL_USER}" "${TEMPORAL_POSTGRES_PASSWORD}"

# Enforce s0_0727 runtime_memberships invariant: zero pg_auth_members entries referencing pdos_next_owner.
psql_admin --dbname postgres <<'SQL'
REVOKE pdos_next_owner FROM pdos_next_app, pdos_next_auth, pdos_next_dispatch, pdos_agent;
SQL

# 2. Business database schema hardening & pgvector (>= 0.8.6)
ensure_database "${BUSINESS_DB}" "${PG_SUPERUSER}"

psql_admin --dbname "${BUSINESS_DB}" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO pdos_next_owner;
GRANT USAGE ON SCHEMA public TO pdos_next_app, pdos_next_auth, pdos_next_dispatch, pdos_agent;
CREATE EXTENSION IF NOT EXISTS vector;
DO $$
BEGIN
  IF (SELECT string_to_array(extversion, '.')::int[] FROM pg_extension WHERE extname = 'vector')
     < ARRAY[0, 8, 6] THEN
    RAISE EXCEPTION 'Verified pgvector 0.8.6 or newer is required';
  END IF;
END $$;
SQL

# 3. Temporal databases on the same PG16 instance (P78 / D88)
ensure_database "${TEMPORAL_DB_NAME}" "${TEMPORAL_USER}"
ensure_database "${TEMPORAL_VIS_DB}" "${TEMPORAL_USER}"

echo "init-pilot-db.sh: verified roles, pgvector extension, and Temporal databases."
