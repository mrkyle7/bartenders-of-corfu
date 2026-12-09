-- AI bots: players make their own bots, played by an AI over the MCP server
-- (/mcp, app/mcp_server.py), and seat them at their tables (app/ai_bots.py).
--
-- An AI bot is a row in users like the built-in bots (is_bot, no email or
-- password, so nobody can sign in to it), with bot_strategy 'ai' so the
-- server never plays its turns, and owner_id naming the player who made it.
ALTER TABLE users ADD COLUMN owner_id UUID REFERENCES users(id);
CREATE INDEX idx_users_owner_id ON users(owner_id) WHERE owner_id IS NOT NULL;

-- Personal access tokens: what an AI shows the MCP server to play as one AI
-- bot. Only a SHA-256 hash of each token is kept (the token is shown once,
-- when it's made); `token_prefix` is its first few characters, so the owner
-- can tell their tokens apart. `scopes` limit what it can do
-- (app/ai_bots.py SCOPES).
CREATE TABLE personal_access_tokens (
    id            UUID        PRIMARY KEY,
    bot_id        UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_id      UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name          TEXT        NOT NULL,
    token_hash    TEXT        NOT NULL UNIQUE,
    token_prefix  TEXT        NOT NULL,
    scopes        TEXT[]      NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at    TIMESTAMPTZ,
    last_used_at  TIMESTAMPTZ,
    revoked_at    TIMESTAMPTZ
);

CREATE INDEX idx_personal_access_tokens_bot_id ON personal_access_tokens(bot_id);

-- Only the server (service role) reads or writes tokens: row level security
-- on, and no policies or grants for the public roles.
ALTER TABLE personal_access_tokens ENABLE ROW LEVEL SECURITY;
