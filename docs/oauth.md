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
| Storage for the authorization server | this repo, `20261210000001_oauth_storage.sql` | this change |
| The authorization server, consent page, connected agents | `auth.cheetahmoongames.com`, mrkyle7/cheetahmoongames `auth/` | next |
| `/mcp` takes OAuth access tokens and checks Poppy sessions | this repo | later |
| Discovery documents and `/.well-known/poppy.json` | this repo and the auth service | last |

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
