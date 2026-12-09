-- Provision the API login role. Cluster-wide; run outside migrations (make db-roles,
-- infrastructure in deployed environments). Idempotent.
--
-- Inputs (set per session by scripts/provision_roles.py before running this file):
--   forma.app_role      login role name (default forma_api)
--   forma.app_password  its password (from the secrets manager outside local/CI)
--
-- The role logs in but holds no privileges itself (NOINHERIT): every transaction must
-- SET LOCAL ROLE forma_app or forma_auth, which migrations 0001/0002 create.
-- Memberships of the login, direct and transitive. Only forma_app and forma_auth are
-- allowed: anything else (the owner, a superuser, pg_* roles) would let the login
-- SET ROLE beyond the two scoped roles.
CREATE OR REPLACE FUNCTION pg_temp.forma_unexpected_memberships(login text) RETURNS text
LANGUAGE sql STABLE AS $f$
  WITH RECURSIVE up(oid) AS (
    SELECT am.roleid FROM pg_auth_members am
      JOIN pg_roles m ON m.oid = am.member WHERE m.rolname = login
    UNION
    SELECT am.roleid FROM pg_auth_members am JOIN up ON am.member = up.oid
  )
  SELECT string_agg(r.rolname, ', ' ORDER BY r.rolname)
  FROM up JOIN pg_roles r ON r.oid = up.oid
  WHERE r.rolname NOT IN ('forma_app', 'forma_auth')
$f$;

DO $$
DECLARE
  app_role text := current_setting('forma.app_role');
  unexpected text;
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
  -- Before changing anything: an existing login must not already reach other roles.
  unexpected := pg_temp.forma_unexpected_memberships(app_role);
  IF unexpected IS NOT NULL THEN
    RAISE EXCEPTION 'refusing to provision %: it is a member of other roles (%)', app_role, unexpected;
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
  -- And after: forma_app / forma_auth themselves must not lead anywhere else.
  unexpected := pg_temp.forma_unexpected_memberships(app_role);
  IF unexpected IS NOT NULL THEN
    RAISE EXCEPTION 'refusing to provision %: it would reach other roles (%)', app_role, unexpected;
  END IF;
END $$;
