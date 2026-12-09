# Signing AI agents in with OAuth (and Poppy)

AI agents (Meta's Muse, Claude, any MCP client) will be able to sign a player
in and use the MCP server (`docs/mcp.md`) without a hand-made personal access
token. The sign-in follows OAuth 2.1 with PKCE and the
[Personal Agent Protocol 1.0](https://personalagentprotocol.org/docs/1.0/spec)
("Poppy"). Personal access tokens keep working as they are.

It is being built in steps and is **dark**: nothing uses it until it's turned
on.

| Step | Where | State |
| --- | --- | --- |
| Storage for the authorization server | this repo, `20261210000001_oauth_storage.sql` | done |
| The authorization server, consent page, connected agents | `auth.cheetahmoongames.com`, mrkyle7/cheetahmoongames `auth/` | done (dark) |
| `/mcp` takes OAuth access tokens and checks Poppy sessions | this repo, `app/mcp_auth.py` | done (dark: `OAUTH_ENABLED`) |
| Discovery documents and `/.well-known/poppy.json` | this repo, `app/discovery.py` | done (dark: `OAUTH_ENABLED`, then `POPPY_ENABLED`) |

## One authorization server for every game

Every Cheetah Moon game shares the accounts in this database, so one
authorization server (one issuer, `https://auth.cheetahmoongames.com`) signs
players in for every game's MCP server. Poppy lets several domains share one
issuer as one company, as long as the issuer lists each in its
`protected_resources`.

## Storage

`oauth.artifacts`, in its own schema, which Supabase's REST API doesn't serve.
One row per thing the authorization server (panva's `oidc-provider`) keeps:
sessions, sign-in codes, device codes, refresh tokens, grants (one per player
and agent). `expires_at` is real: code treats a row past it as missing, and a
pg_cron job (`oauth-artifacts-cleanup`, hourly) deletes it.

- **Who can touch it.** The authorization server connects as its own role,
  `oauth_server`, which owns the schema and the table and has no rights on
  anything else. This server's service role can only read and delete rows,
  through two functions: `oauth_grant(grant_id)` (is an access token's grant
  still there) and `oauth_forget_account(account_id)`. The public roles can't
  reach any of it. `tests/test_database_security.py` checks all of this.
- **Players leaving.** Deleting, deactivating or blocking an account forgets
  every agent it connected (`Db.forget_oauth_agents`, called from
  `delete_user`, `deactivate_user` and `block_user`).

## How `/mcp` checks a signed-in agent

`app/mcp_auth.py`, only while `OAUTH_ENABLED=true` (off by default; with it
off, a JWT is just a bad token and every answer is exactly what personal
access tokens always got). Personal access tokens (`bocpat_...`) go the way
they always did either way.

1. **The access token** (`app/oauth_tokens.py`): a JWT, header `alg` ES256 and
   `typ` at+jwt, signed by a key from `<issuer>/oauth/jwks` (cached 10
   minutes), `iss` the issuer (`OAUTH_ISSUER`), `aud` exactly `MCP_URL` (one
   string, not a list), not expired, no `cnf` (proof-of-possession tokens are
   refused), with `sub` (the player), `client_id` (the agent), `grant_id`,
   `scope` and `bot_id` (the player's AI bot it plays as).
2. **A Poppy session** (`app/poppy_session.py`), required when the agent
   signed in with `private_key_jwt` (the token's `client_auth`), and checked
   whenever one is sent: `Poppy-Version: 1.0`; a `poppy-session+jwt` (ES256)
   from the token's agent, signed by the key its `poppy_dlg` delegation
   (`poppy-delegation+jwt`, ES256 or PS384, at most 24 hours, signed by a key
   the agent publishes at its own host's `jwks_uri`) names in `cnf.jwk`, never
   by a published key itself; `aud` the issuer or
   `https://bartenders.cheetahmoongames.com`; `htm` POST and `htu` `MCP_URL`;
   `iat` within 60 seconds; `ath` the token's hash; each `jti` once; one
   delegated key for one `sub`. Agents' documents are fetched by
   `app/safe_fetch.py`: https on port 443 only, public addresses only (checked
   after resolving, then connected to by that address), no redirects, 64 KB,
   5 seconds.
3. **The grant**, looked up on every call (`Db.get_oauth_grant`, through
   `oauth_grant`): still there, for the same player and agent. Disconnect
   works at once.
4. **The bot and its owner**, as for a personal access token.
5. **The Poppy session** (`app/poppy_sessions.py`, table `poppy_sessions`):
   there's no end-session request, so a session (agent, `sid`, agent's user)
   starts with its first request, for the player whose token came with it,
   and ends after 24 hours idle or when it arrives with another player's
   token. Ended: 400 `session_ended`, remembered 7 days, then the hourly
   cleanup deletes it. Only a hash of the three values is stored; each
   instance caches a minute and writes `last_used_at` at most every 10
   minutes. Deleted with the player's account. If it can't be read: 503.
6. **Rate limits** per minute (in memory, per instance): 120 per grant, 1200
   per agent, 120 per Poppy session, 300 per player.

| Answer | When |
| --- | --- |
| 401, `WWW-Authenticate: Bearer ... resource_metadata="https://bartenders.cheetahmoongames.com/.well-known/oauth-protected-resource/mcp"` (with no token: no `error`, and `scope` naming what the call needs: the tool's scope for a `tools/call`, else `games:read`) | no token, or a bad, expired or disconnected one |
| 400 `{"error": "invalid_session"}` | a missing or bad Poppy session |
| 400 `{"error": "version_unsupported"}` | a session without `Poppy-Version: 1.x` |
| 400 `{"error": "session_ended"}` | a Poppy session idle for a day, or used with another player's token |
| 403 `{"error": "insufficient_scope"}`, `WWW-Authenticate` naming the scope | a tool the token's scopes don't cover (a personal access token still gets a tool error) |
| 429 with `Retry-After` | over a rate limit |

Tests: `tests/test_mcp_auth.py` (personal access tokens first).

## Discovery

`app/discovery.py`. Each answers 404 until its flag is on, then serves JSON
with `Access-Control-Allow-Origin: *`.

| Path | Flag | What |
| --- | --- | --- |
| `/.well-known/oauth-protected-resource` | `OAUTH_ENABLED` | RFC 9728 for the domain: `resource` `https://bartenders.cheetahmoongames.com`, the issuer |
| `/.well-known/oauth-protected-resource/mcp` | `OAUTH_ENABLED` | the same for the MCP server: `resource` exactly `MCP_URL`. The 401 from `/mcp` points here |
| `/.well-known/poppy.json` | `OAUTH_ENABLED` and `POPPY_ENABLED` | Poppy 1.0: organization (domain = this host), the issuer, scopes and scope hints, the MCP server |

The scopes and hints copy the issuer's (cheetahmoongames `auth/src/scopes.js`):
change both together. The issuer must list `https://bartenders.cheetahmoongames.com`
in its `protected_resources` and the MCP URL in its resources (cheetahmoongames
`oauth_resources`).

## Owner steps

Once, after this migration has been applied by a deploy:

1. In the Supabase dashboard for the Bartenders project, SQL editor, give the
   new role a password (a long random one, kept nowhere but the next step):

   ```sql
   ALTER ROLE oauth_server PASSWORD '...';
   ```

2. Build its connection string from Project Settings → Database → Connection
   string (the pooler, "Session" mode), with user `oauth_server.<project
   ref>` and that password. It is a secret for the auth service; the
   cheetahmoongames change that adds the service says where it goes.

pg_cron is turned on by the migration itself.
