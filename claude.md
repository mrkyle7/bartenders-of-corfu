# Project: bartenders of corfu
Python FastAPI backend, Supabase DB, HTML/JS frontend, k3s deployment, uv for dependency management, ruff for formatting and linting.

## Useful Commands
- Start supabase: `supabase start --network-id k3s-net`
- Run tests: `uv run pytest`
- Run locally: `./run-local.sh`
- Lint/Format: `uv run ruff check && uv run ruff format`
- Test local k3s deployment: `./k-apply.sh`

## Code Style & Standards
- Backend: Use type hints in FastAPI; follow PEP8
- Database: Supabase logic stays in `app/db.py`
- UI: Keep JS and HTML files in `static/`
- Testing: BDD end-to-end via API. Every feature needs a positive and at least one negative scenario.
- API changes are non-breaking: add optional fields only, never remove or rename
- UI: WCAG 2.1 AA; responsive ≥320 px mobile and ≥1280 px desktop; no raw API errors shown to users; all interactive elements have descriptive `aria-label` attributes

## Working with the User
- Push back when a request looks wrong for the domain. If the user asks for something that conflicts with how the game/UI is naturally structured (e.g. sorting players alphabetically when turn order is the obvious ordering, hiding a control that's needed mid-turn, removing a guardrail), ask a clarifying question before implementing. Cheap to ask, expensive to undo.

## Database security
Supabase serves every table in `public` over its REST API, and the project's publishable key (the `anon` role) is not a secret: cheetahmoongames.com's games are given it to read login keys. So nothing in the database may be public except the public keys:
- **Every table has row level security**, enabled in the same migration that creates it. Never disable it.
- **The public roles (`anon`, `authenticated`) get no grants** on tables, sequences or functions; `20261105000001_public_keys_readable.sql` took Supabase's default ones away and stopped new objects getting them. The server uses the service role key, which needs none of this.
- **The one exception is `public_keys`:** `anon` may read it (one `SELECT` policy and grant), so games can check a login cookie without waiting for this server to start. Public keys aren't secret. Never let anyone else write to it, and never add another policy or grant for a public role, on any table.
- **No `SECURITY DEFINER` functions:** they run as their owner, past row level security.
- **`oauth.artifacts` is the auth service's,** in a schema the REST API doesn't serve, reached by its own role `oauth_server` (which may touch nothing else) and read or deleted here only through `oauth_grant` and `oauth_forget_account`. See `docs/oauth.md`.
- **`poppy_sessions` is server-only** (row level security on, no policies): only a hash of each Poppy session, its player and timestamps. Deleted with the player's account and cleaned by the hourly `oauth-artifacts-cleanup` job.
- `tests/test_database_security.py` enforces this: on the migrations, and against the local Supabase with its publishable key (every other table refuses to be read or written, every function refuses to run, `public_keys` can only be read). Don't weaken or skip it; a new table that fails it needs fixing, not an exception.

## Architecture
- `/app` — FastAPI routes (`api.py`), business logic (`actions.py`, `gameManager.py`), domain models (`GameState.py`, `PlayerState.py`, `card.py`, `cocktails.py`)
- `/static` — frontend assets. Signing in and the account page (email, password) are on cheetahmoongames.com: `/login` and `/profile` here only redirect there. The game page is the bar top, `/bar` (`bar.html`, `bar/`, `css/bar.css`); old `/game` and `/play` links (the classic and table views, now removed) redirect to it. The bar top is the physical box on a table: every mat, card and token on show; you act by touching the piece. The drinks menu and rules open in a panel from the turn bar. As your turn starts, the same panel says what the others did since your last turn (from `/history` and the states at `/history/{turn}`), once a turn; each changed mat says so until your first move. Legality comes from `/valid-actions`.
- AI bots and the MCP server: players make bots an AI plays (`app/ai_bots.py`, page `/ai-bots`), authenticated by scoped personal access tokens, through `POST /mcp` (`app/mcp_server.py`). See `docs/mcp.md`. OAuth sign-in for agents (Poppy) is being added, dark behind `OAUTH_ENABLED`: `/mcp` auth is `app/mcp_auth.py` (`docs/oauth.md`). Keep the personal access token path and its answers unchanged with the flag off, look the grant up on every OAuth call, and never echo a token, session or grant id in an answer or log (`tests/test_mcp_auth.py`). A token acts only as its one bot; never let it reach the owner's account or games the bot isn't seated in. The server never plays an AI bot's turns (`bot_strategy = 'ai'`). New moves or game state fields: keep `take_action` and `table_view` (which hides deck and bag order) in step.
- The login cookie (`userjwt`) goes to every game's server, so treat holding it as playing, not as proof of who owns the account. Anything that could take over, delete or lock someone out of an account needs a click on a link sent to its email (`app/email_verification.py`). Admin powers need the browser unlocked by emailed link (`app/admin_unlock.py`, a cookie with no domain, for 12 hours or 90 days on a trusted device; `/v1/admin/lock` ends them all): put `_admin_locked` on every new admin endpoint. Renewing a login never extends it past 30 days from the real sign-in, and a password reset ends logins, notifications and AI tokens (`db.cut_off_access`).
- Break reminders: every page players play on loads `https://cheetahmoongames.com/break.js` (it reminds them to take a break after a stretch of play, across all the games). This server keeps each player's settings (`app/breaks.py`, table `break_settings`, `/v1/breaks`), which a parent sets for their children (`/v1/family/breaks`; `/v1/family` shows each child's). Keep the tag on any new page players play on.
- Inviting friends (`app/invites.py`, tables `game_invites` and `games.seats`): the host chooses 2 to 4 players and the game starts by itself when the last one sits down (`GameManager._start_if_all_here`); `seats` null means only the host starts it. A pending invitation keeps a seat, enforced in the `add_player_to_game` database function. The public games list says how many are invited, never who. cheetahmoongames.com's "Your games" reads `games.seats` too.
- Rematches (`app/rematch.py`, `games.rematch_of`): the end screen's button makes a new game with the same people (invited, so their seats are kept) and bots, and it starts by itself once they're all back. A unique index allows one unfinished rematch per game, so whoever presses second joins the first one's. AI bots are seated only when their owner comes back.
- Usage: the same script reports how long signed-in players play each game, through the home page to `/v1/usage` (`app/usage.py`, table `play_sessions`: one row per sitting, merged by the `record_play` function). Admins see it at `https://cheetahmoongames.com/admin/usage`, which reads `/v1/admin/usage` and needs its own emailed unlock (`page: "usage"`). It's players' activity, children's included: never show it to anyone but an unlocked admin, and delete it with the account (`db.delete_user`). The one public part is `/v1/usage/popular`, for the home page's Hot filter: the names of the games played in the last 7 and 30 days, hottest first (share of playing time plus share of sittings). Never add times, counts or players to it.
- `/tests` — BDD tests (`features/*.feature` + `test_game_actions_bdd.py`), UI tests (`ui/`)
- `/specs` — allium specs (source of truth for game rules, see below)

## Domain Model
Formal specs live in `specs/game.allium` and `specs/cards.allium`. Use the `spec-reader` agent to extract rules before implementing game logic. Key rules to know:

**Winning:** reaching the target (40 / 35 / 30 pts for 2 / 3 / 4 players) starts a last round, most points then wins; OR 3 karaoke cards claimed (instant; each needs Drunk Level 3+ and 2 of its spirit, both only checked); OR last player standing
**Elimination:** `drunk_level > 5` → hospitalised; `bladder.count > bladder_capacity` → wet
**Turn:** one MAIN action (take ingredients, sell one or both cups, drink a cup, wee) plus FREE actions, each once a turn: claim a card (always free), clear the orders row (Drunk Level 2+), swipe the ability row (Drunk Level 3+), and the action a free-action card makes free (take, sell or wee: never repeated as the main action, and done first it may stand in for the main action, so the turn can end). A free action only holds the turn open while it could be used. `TakeIngredients` may span multiple API batches — the turn only advances when the cumulative total reaches `take_count`. The open display is refilled when the next turn starts (`_advance_turn`), not when a take completes, so the taker never sees what comes out before their free actions.
**Market:** row 2 = 3 drink orders (serve one by selling a matching drink for its bonus); row 3 = 5 cards off the ability deck, which holds the 22 ability cards (3 of them Ice Buckets) and all 5 karaoke cards shuffled together (`ABILITY_ROW_SIZE`). New games have no row 1; games dealt with a karaoke row keep it and a 3-card ability row (`_row_size`). Cleared or served cards go on their deck's discard pile (`order_discard`, `discard`), which is shuffled to make a new deck once the deck runs out (`_replace_card`).
**Reserving an order:** a free action once a turn (`reserve_order` in `app/actions.py`): an order moves from row 2 to `PlayerState.reserved_order` and the row is refilled. One at a time; `_sell_one_cup` serves it before any table order and then clears it. Clearing the orders row leaves it alone; elimination discards it.
**Cards:** claiming only checks the cost: the ingredients stay in the bladder (`card_payment` in `app/actions.py`); a Store then moves all of its spirit onto the card. An Ice Bucket (costs 2 of any one spirit, like a cup doubler's 3) holds 2 `ice_tokens`; each lets one cup holding exactly two of one non-tequila spirit and nothing else sell "on the rocks" for 3 (`is_on_the_rocks`, `drink_points(..., with_ice=)`), then it's gone. Four "X on the Rocks" orders (+2) want that drink. `cards.allium` rules supersede same-named rules in `game.allium`.
**Specials:** ingredients in the bag, 2 each of bitters/cointreau/lemon/sugar/vermouth (`Ingredient.BITTERS`…). One drawn while refilling the display goes to `specials_display` and the refill carries on (`draw_token`), so the display holds 5 spirits/mixers. A blind draw (`draw_blind`: `draw_from_bag` or a direct bag draw) hands you whatever comes out, specials included, to put in a glass or drink. Taking one (source `"specials"`) counts toward the take: into a cup (max 2 per cup, on top of its 5) or drunk (lemon/sugar sober like a mixer; bitters/cointreau/vermouth count as spirits, `BOOZY_SPECIALS`). Specials never count toward card costs. Cocktails read specials from the cup. Games started with the old special dice (`Ingredient.SPECIAL`, mat specials, `app/specials.py`) keep those rules.
**Print and play:** the home page offers `static/print/bartenders-print-and-play.pdf` (cards, boards, mats, crib sheets), made by `uv run python print/make_print_pdf.py`. It holds its own copy of the cards, recipes and rules: when any of those change, update the script, run it and commit the new PDF (`tests/test_print_pdf.py` checks the cards and recipes). Cards are 62 × 87 mm to stick on playing cards; chip spaces fit 25 mm chips.
**Rules text:** `Game Rules.md` is the player-facing rulebook and the bar top view shows the same rules (`static/bar/data.js`); keep all three in step with the specs.

## Definition of Done
A task is complete when:
1. Targeted tests pass — the PostToolUse hook runs them automatically after every file edit
2. `uv run ruff check && uv run ruff format --check` is clean
3. BDD feature file updated if any observable behaviour changed
4. No breaking API changes introduced

## Subagents
- `spec-reader` — reads allium specs and returns a precise rule briefing; invoke before implementing any game logic to avoid misreading the spec
- `bdd-test-writer` — writes BDD scenarios and step definitions matching project style; invoke when adding test coverage for new behaviour
- `ui-developer` — builds and modifies UI components; enforces the board-game interaction model (clickable elements, state at a glance, guided turn flow), mobile/desktop layout, WCAG 2.1 AA, and the colour rules in `.claude/agents/ui-developer.md` ("Colours and contrast"): there are no colour themes, and the game and home pages share the bar top's tokens.
