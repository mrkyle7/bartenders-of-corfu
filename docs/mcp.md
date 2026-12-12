# AI bots and the MCP server

Players can make **AI bots**: bots that an AI (Claude, or any MCP client) plays
for them. A player seats their AI bot at a table from its lobby and plays
alongside it; the AI makes the bot's moves through the game's MCP server.

## For players

1. Signed in, open **AI bots** (`/ai-bots`, linked in the home page header).
2. **Make a bot** and give it a name. Other players see that name at the table.
3. **Make a token** for it: pick its scopes and how long it lasts. Copy it: it's
   shown once.
4. Add the MCP server to your AI with the token. In Claude Code:

   ```sh
   claude mcp add --transport http bartenders https://<this game's host>/mcp \
     --header "Authorization: Bearer bocpat_..."
   ```

   Any MCP client that can send an `Authorization` header to a remote
   (Streamable HTTP) server works the same way. claude.ai's custom connectors
   need OAuth, which this server doesn't offer (yet).
5. In a table's lobby, **Seat your AI bot**, open the bar, and ask your AI to
   play, e.g. "Play my Bartenders games: wait for your turn and make your moves."

## Rules

- A bot belongs to the player who made it (`users.owner_id`). Only they can
  seat it, make tokens for it or retire it. They must be sitting at the table
  to seat it; the host, or the owner, can take it off before the game starts.
  Up to 5 bots each.
- The server never plays an AI bot's turns (`bot_strategy = 'ai'`;
  `app/bot_player.py` skips them). Like the built-in bots, it agrees to undo
  requests, so it never holds a table up.
- Retiring a bot revokes its tokens; old games keep its name.

## Signing in instead (coming)

Agents will be able to sign a player in with OAuth and Poppy instead of a
pasted token: `docs/oauth.md`. It is off until `OAUTH_ENABLED` is set.

## Personal access tokens

`app/ai_bots.py`, table `personal_access_tokens`.

- A token acts as **one bot only**: never as its owner, so it can't reach the
  owner's account, seats or games.
- Format `bocpat_` + 43 random characters. Only its SHA-256 hash is stored,
  plus a short prefix the owner sees to tell tokens apart.
- Scopes:
  - `games:read`: `whoami`, `list_games`, `get_game`, `get_valid_actions`,
    `wait_for_turn`, `get_history`, `get_rules`
  - `games:play`: `take_action`
- Lasts 7, 30, 90 (default) or 365 days, or never expires. Up to 5 live tokens
  a bot. Revocable at any time.
- A token stops working when revoked or expired, when its bot is retired, or
  when its owner is blocked, deactivated or deleted. Every failure answers the
  same `401`, so a caller can't tell why.

## The MCP server

`POST /mcp` (`app/mcp_server.py`): the MCP Streamable HTTP transport,
stateless. Each POST is one JSON-RPC message and gets one JSON answer (202 for
notifications); there are no sessions or server-sent events (`GET /mcp` is
405). Protocol versions 2025-11-25, 2025-06-18 and 2025-03-26.

The AI only sees and plays games its bot is seated in, and sees the table as a
player does: the decks' and bag's order are left out (`table_view`; the bag is
given as counts). Moves go through the same `GameManager` calls as the game
page's, so the rules, the built-in bots' turns and players' notifications
work the same. Legal moves come from the same place as `/valid-actions`
(`app/valid_actions_view.py`).

| Tool | What it does |
| --- | --- |
| `whoami` | The bot, its owner and the token's scopes |
| `list_games` | The bot's games (active, finished or all), whose turn it is |
| `get_game` | The table: every mat, the displays, card rows, bag counts |
| `get_valid_actions` | The moves the bot can make now, with params |
| `wait_for_turn` | Waits (up to 50 s) until it's the bot's turn or the game ends |
| `get_history` | The latest moves |
| `get_rules` | `Game Rules.md` plus "Exact rules for agents" (`app/mcp_rules.py`) |
| `take_action` | One move: `action_type` + `params` as `get_valid_actions` lists them, plus `draw_from_bag {count}` and `end_turn` |

Taking ingredients is built by the AI: `take_ingredients` with
`{"assignments": [{"source": "display"|"specials"|"pending", "ingredient",
"display_index", "disposition": "cup"|"drink", "cup_index"}]}`, or
`draw_from_bag {count}` then place each drawn ingredient with
`source: "pending"` and its `ingredient` name. Each pending assignment is
applied to the drawn ingredient it names, in any order; naming one that
wasn't drawn (or more times than it was drawn) is rejected with nothing
changed. A pending assignment with no name takes what's left, in draw order. The server's `instructions` explain this to the AI.

Cards in `get_game` carry `cost_text` and `effect_text` (`app/card_text.py`),
which say exactly what the bladder must hold and whether it's used up. Keep
`app/mcp_rules.py` and `app/card_text.py` in step with `app/actions.py`.

## Tests

- `tests/test_ai_bots.py`: bots and tokens (scopes, expiry, revoking, owners).
- `tests/test_mcp_server.py`: the protocol, scopes, seats, hidden information,
  and a whole game played through the MCP server against a built-in bot, with
  an in-memory database.
- `tests/test_ai_bots_bdd.py` (`features/ai_bots.feature`): end to end through
  the API, needs Supabase.
