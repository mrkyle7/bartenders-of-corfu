-- Storage for the shared sign-in for AI agents (OAuth 2.1 and the Personal
-- Agent Protocol, "Poppy"). The authorization server is a separate service,
-- auth.cheetahmoongames.com (mrkyle7/cheetahmoongames, auth/), and keeps its
-- codes, sessions, grants and refresh tokens here, beside the accounts. See
-- docs/oauth.md.
--
-- It connects as its own role, oauth_server, which can reach this one table
-- and nothing else in the database. The table is in its own schema, which
-- Supabase's REST API doesn't serve, and has row level security with no
-- policies, so only its owner (oauth_server) and roles that bypass row level
-- security (this server's service role) can touch it.

-- The authorization server's login. No password here: the owner sets one by
-- hand (docs/oauth.md, "Owner steps") and gives its connection string to the
-- auth service as a secret. NOINHERIT: it gets nothing from other roles.
CREATE ROLE oauth_server LOGIN NOINHERIT;
-- Lets migrations (run as postgres) alter the table oauth_server owns, and
-- the cleanup job below delete from it.
GRANT oauth_server TO postgres;

-- oauth_server owns the schema (Postgres needs the owner of a table to be
-- able to create in its schema) and nothing outside it.
CREATE SCHEMA oauth AUTHORIZATION oauth_server;
REVOKE ALL ON SCHEMA oauth FROM PUBLIC;
GRANT USAGE ON SCHEMA oauth TO service_role;

-- One row per thing the authorization server (panva's oidc-provider) stores:
-- `model` is its kind (Session, Interaction, AuthorizationCode, RefreshToken,
-- DeviceCode, Grant, ReplayDetection, ...), `id` its id and `payload` what
-- the library keeps. The other columns are copied out of the payload so they
-- can be searched: `grant_id` (to revoke everything from one grant),
-- `user_code` (device sign-in), `uid` (sessions), `account_id` (the player's
-- users.id, to list and forget their agents) and `client_id` (the agent).
--
-- `expires_at` is real: a row past it counts as missing in code, and the job
-- below deletes it.
CREATE TABLE oauth.artifacts (
    model        TEXT        NOT NULL,
    id           TEXT        NOT NULL,
    payload      JSONB       NOT NULL,
    grant_id     TEXT,
    user_code    TEXT,
    uid          TEXT,
    account_id   UUID,
    client_id    TEXT,
    expires_at   TIMESTAMPTZ NOT NULL,
    consumed_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (model, id)
);

CREATE INDEX idx_oauth_artifacts_grant_id ON oauth.artifacts(grant_id) WHERE grant_id IS NOT NULL;
CREATE INDEX idx_oauth_artifacts_user_code ON oauth.artifacts(user_code) WHERE user_code IS NOT NULL;
CREATE INDEX idx_oauth_artifacts_uid ON oauth.artifacts(uid) WHERE uid IS NOT NULL;
CREATE INDEX idx_oauth_artifacts_account_id ON oauth.artifacts(account_id) WHERE account_id IS NOT NULL;
CREATE INDEX idx_oauth_artifacts_expires_at ON oauth.artifacts(expires_at);

ALTER TABLE oauth.artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE oauth.artifacts OWNER TO oauth_server;

-- This server reads grants (every MCP call checks its token's grant is still
-- there, so Disconnect works at once) and deletes a player's rows when their
-- account goes. It never writes them otherwise.
GRANT SELECT, DELETE ON oauth.artifacts TO service_role;

-- What the server calls, through the REST API, with the service role. Not
-- SECURITY DEFINER: they run as the caller, and the public roles can't run
-- them (no grant, and 20261105000001 took the default one away).

-- The grant an access token names, if it still stands.
CREATE FUNCTION public.oauth_grant(p_grant_id TEXT)
RETURNS TABLE (account_id UUID, client_id TEXT, payload JSONB, expires_at TIMESTAMPTZ)
LANGUAGE sql STABLE
SET search_path = ''
AS $$
    SELECT a.account_id, a.client_id, a.payload, a.expires_at
    FROM oauth.artifacts a
    WHERE a.model = 'Grant' AND a.id = p_grant_id AND a.expires_at > now();
$$;

-- Forget every agent a player connected: grants, tokens, codes, sessions.
-- Returns how many rows went.
CREATE FUNCTION public.oauth_forget_account(p_account_id UUID)
RETURNS INTEGER
LANGUAGE sql VOLATILE
SET search_path = ''
AS $$
    WITH gone AS (
        DELETE FROM oauth.artifacts a
        WHERE a.account_id = p_account_id
           OR a.grant_id IN (
               SELECT g.id FROM oauth.artifacts g
               WHERE g.model = 'Grant' AND g.account_id = p_account_id
           )
        RETURNING 1
    )
    SELECT count(*)::INTEGER FROM gone;
$$;

REVOKE ALL ON FUNCTION public.oauth_grant(TEXT) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.oauth_forget_account(UUID) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.oauth_grant(TEXT) TO service_role;
GRANT EXECUTE ON FUNCTION public.oauth_forget_account(UUID) TO service_role;

-- Delete expired rows every hour. Code treats them as missing already; this
-- keeps the table small.
CREATE EXTENSION IF NOT EXISTS pg_cron WITH SCHEMA pg_catalog;
GRANT USAGE ON SCHEMA cron TO postgres;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA cron TO postgres;

SELECT cron.schedule(
    'oauth-artifacts-cleanup',
    '17 * * * *',
    $$DELETE FROM oauth.artifacts WHERE expires_at < now() - interval '1 hour'$$
);
