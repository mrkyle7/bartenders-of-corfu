-- Poppy Sessions the MCP server has seen (Personal Agent Protocol 1.0,
-- 5.3-5.5; app/poppy_sessions.py). There is no end-session request: a
-- session starts with its first request and ends after 24 hours idle, or
-- when the same session arrives with another player's access token. An ended
-- session is remembered for 7 days, so it can't start again, then cleaned up.
--
-- `key` is a SHA-256 hash of (agent client_id, sid, the agent's user id), so
-- the raw values aren't stored. `player_id` is the player it acts for.
CREATE TABLE poppy_sessions (
    key           TEXT        PRIMARY KEY,
    player_id     UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at      TIMESTAMPTZ,
    expires_at    TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_poppy_sessions_player_id ON poppy_sessions(player_id);
CREATE INDEX idx_poppy_sessions_expires_at ON poppy_sessions(expires_at);

-- Only the server (service role) reads or writes it: row level security on,
-- no policies, no grants for the public roles.
ALTER TABLE poppy_sessions ENABLE ROW LEVEL SECURITY;

-- The existing hourly cleanup now clears expired sessions too.
SELECT cron.schedule(
    'oauth-artifacts-cleanup',
    '17 * * * *',
    $$WITH artifacts AS (
        DELETE FROM oauth.artifacts WHERE expires_at < now() - interval '1 hour'
      )
      DELETE FROM public.poppy_sessions WHERE expires_at < now()$$
);
