-- Provision the API login role. Cluster-wide; run outside migrations (make db-roles,
-- infrastructure in deployed environments). Idempotent.
--
-- Inputs (set per session by scripts/provision_roles.py before running this file):
--   forma.app_role      login role name (default forma_api)
--   forma.app_password  its password (from the secrets manager outside local/CI)
--
-- The role logs in but holds no privileges itself (NOINHERIT): every transaction must
-- SET LOCAL ROLE forma_app or forma_auth, which migrations 0001/0002 create.
DO $$
DECLARE
  app_role text := current_setting('forma.app_role');
BEGIN
  IF app_role IN ('forma_app', 'forma_auth') OR app_role !~ '^[a-z_][a-z0-9_]{0,62}$' THEN
    RAISE EXCEPTION 'invalid app role name';
  END IF;
  -- Never repurpose the account running this script or any privileged role.
  IF app_role = current_user OR EXISTS (
       SELECT 1 FROM pg_roles WHERE rolname = app_role
       AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication)) THEN
    RAISE EXCEPTION 'refusing to provision a privileged role as the app login';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role) THEN
    EXECUTE format('CREATE ROLE %I LOGIN', app_role);
  END IF;
  EXECUTE format(
    'ALTER ROLE %I LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    app_role, current_setting('forma.app_password'));
  -- Since PostgreSQL 16, inheritance is a property of each membership grant, not only of
  -- the role: state it explicitly (re-granting updates an existing membership's options).
  EXECUTE format('GRANT forma_app TO %I WITH INHERIT FALSE, SET TRUE, ADMIN FALSE', app_role);
  EXECUTE format('GRANT forma_auth TO %I WITH INHERIT FALSE, SET TRUE, ADMIN FALSE', app_role);
END $$;
