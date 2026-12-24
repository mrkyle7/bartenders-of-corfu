"""The MCP server: lets an AI play Bartenders of Corfu as one of a player's AI
bots (app/ai_bots.py).

It speaks the Model Context Protocol's Streamable HTTP transport at ``/mcp``
(api.py), statelessly: each POST carries one JSON-RPC message and gets one
JSON answer (or 202 for a notification). No sessions, no server-sent events.

Every request carries a personal access token (``Authorization: Bearer
bocpat_...``), which names the one bot the AI plays as and its scopes:

- ``games:read``: ``list_games``, ``get_game``, ``get_valid_actions``,
  ``wait_for_turn``, ``get_history``, ``get_rules``
- ``games:play``: ``take_action``

The AI only sees and plays games its bot has a seat in, and sees the table as
a player at it does: the decks' order and the bag's order are left out.
Moves go through the same ``GameManager`` calls as the game page's, so the
rules, turn order, server bots and notifications all work the same.
"""

import asyncio
import json
import logging
import time
from collections import Counter
from pathlib import Path
from uuid import UUID

from app.ai_bots import Principal
from app.card_text import annotate_cards
from app.game import GameException, Status
from app.mcp_rules import AGENT_RULES
from app.valid_actions_view import valid_actions_view

logger = logging.getLogger(__name__)

SERVER_NAME = "bartenders-of-corfu"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
RULES_PATH = Path(__file__).resolve().parent.parent / "Game Rules.md"
WAIT_POLL_SECONDS = 2.0
WAIT_MAX_SECONDS = 50

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

INSTRUCTIONS = """\
You are playing Bartenders of Corfu, a drinks-mixing board game, as an AI bot \
seated at a table with other players. Read the rules once with get_rules.

How to play:
1. list_games shows the games your bot is seated in.
2. wait_for_turn(game_id) waits until it's your turn (or the game ends).
3. get_game(game_id) shows the table; get_valid_actions(game_id) lists the \
moves you can make right now, each with its action_type and params.
4. take_action(game_id, action_type, params) makes a move. Copy params from \
a listed action (sell_cup, drink_cup, claim_card, refresh_card_row, ...).
5. A turn is one main action plus any free actions. Keep going until it is \
no longer your turn: if can_end_turn is true and you want to stop, use \
action_type "end_turn".

Taking ingredients (the take_ingredients action) is the one move you build \
yourself. Its listed params say how many you still have to take ("remaining"). \
Take them from the open display or the specials display with take_ingredients \
and params {"assignments": [...]}, one entry per ingredient: \
{"source": "display" or "specials", "ingredient": "GIN", "display_index": 2, \
"disposition": "cup" or "drink", "cup_index": 0 or 1}. Or draw blind with \
draw_from_bag and params {"count": n}, then place each drawn ingredient with \
take_ingredients using "source": "pending" and its "ingredient" name (each \
assignment goes to the drawn ingredient it names, in any order). Every ingredient you take must go \
in a cup or be drunk. The turn moves on once you have taken them all.

Be a good sport: the other players are people (and their bots).\
"""


def _rpc_error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _rpc_result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


class ToolError(Exception):
    """A tool call that can't be done, said for the AI."""


# ─── Tool definitions ─────────────────────────────────────────────────────────

_GAME_ID = {
    "type": "string",
    "description": "The game's id, from list_games.",
}

ACTION_TYPES = (
    "take_ingredients",
    "draw_from_bag",
    "sell_cup",
    "drink_cup",
    "go_for_a_wee",
    "claim_card",
    "drink_stored_spirit",
    "use_stored_spirit",
    "refresh_card_row",
    "reserve_order",
    "end_turn",
)

TOOLS: list[dict] = [
    {
        "name": "whoami",
        "title": "Who am I",
        "description": "The AI bot this token plays as, and the token's scopes.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
        "scope": None,
    },
    {
        "name": "list_games",
        "title": "List my games",
        "description": (
            "The games your bot is seated in: who is playing, whose turn it "
            "is, and whether it's yours."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["active", "finished", "all"],
                    "description": "Waiting to start or in play (default), finished, or all.",
                }
            },
        },
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "get_game",
        "title": "Look at the table",
        "description": (
            "The whole table of one game as a player sees it: every player's "
            "mat (cups, bladder, Drunk Level, points, cards), the open "
            "display, the specials, the card rows, what's left in the bag, "
            "and whose turn it is. Player ids are mapped to names in "
            "`players`; `you` is your bot's id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"game_id": _GAME_ID},
            "required": ["game_id"],
        },
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "get_valid_actions",
        "title": "What can I do",
        "description": (
            "The moves your bot can make right now, each with action_type, "
            "params, whether it's a free action, and a description. Empty "
            "when it isn't your turn. Pass a listed action's action_type and "
            "params to take_action."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"game_id": _GAME_ID},
            "required": ["game_id"],
        },
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "wait_for_turn",
        "title": "Wait for my turn",
        "description": (
            "Waits until it is your bot's turn in a game, the game ends, or "
            "the timeout passes, then says which. Call it again if it timed "
            "out."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "game_id": _GAME_ID,
                "timeout_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": WAIT_MAX_SECONDS,
                    "description": f"How long to wait (default 30, at most {WAIT_MAX_SECONDS}).",
                },
            },
            "required": ["game_id"],
        },
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "get_history",
        "title": "What happened",
        "description": "The latest moves in a game, oldest first: who did what.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game_id": _GAME_ID,
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "description": "How many of the latest moves (default 30).",
                },
            },
            "required": ["game_id"],
        },
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "get_rules",
        "title": "Read the rules",
        "description": "The Bartenders of Corfu rulebook, in Markdown.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
        "scope": "games:read",
    },
    {
        "name": "take_action",
        "title": "Make a move",
        "description": (
            "Make one move for your bot. action_type is one of the "
            "get_valid_actions types, plus draw_from_bag and end_turn; params "
            "are as listed there. take_ingredients takes {assignments: [...]} "
            "and draw_from_bag takes {count}: see the server instructions. "
            "Answers with what happened and whether it is still your turn."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "game_id": _GAME_ID,
                "action_type": {"type": "string", "enum": list(ACTION_TYPES)},
                "params": {
                    "type": "object",
                    "description": "The move's params, as get_valid_actions lists them.",
                },
            },
            "required": ["game_id", "action_type"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
        "scope": "games:play",
    },
]

_TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


def tools_for_listing() -> list[dict]:
    """The tools as MCP lists them (without our ``scope`` bookkeeping)."""
    return [{k: v for k, v in t.items() if k != "scope"} for t in TOOLS]


# ─── The server ───────────────────────────────────────────────────────────────


def table_view(state: dict) -> dict:
    """A game state as a player at the table sees it: no deck or bag order."""
    view = {
        k: v
        for k, v in state.items()
        if k not in ("deck", "order_deck", "bag_contents", "bag_redraws")
    }
    bag = state.get("bag_contents") or []
    view["bag_size"] = len(bag)
    view["bag_counts"] = dict(sorted(Counter(bag).items()))
    annotate_cards(view)
    return view


class McpServer:
    """Answers MCP JSON-RPC messages for one authenticated bot at a time.

    ``game_manager`` and ``store`` are the app's (or stand-ins in tests).
    ``after_action(game_id, old_turn)`` sends the notifications a move
    causes, as the game page's moves do.
    """

    def __init__(self, game_manager, store, after_action=None, sleep=asyncio.sleep):
        self.games = game_manager
        self.store = store
        self.after_action = after_action
        self._sleep = sleep

    # ── JSON-RPC ──

    async def handle(self, message, principal: Principal):
        """One JSON-RPC message (or a batch) in; its answer out, or None for
        notifications."""
        if isinstance(message, list):
            if not message:
                return _rpc_error(None, INVALID_REQUEST, "Empty batch")
            answers = [await self._handle_one(m, principal) for m in message]
            answers = [a for a in answers if a is not None]
            return answers or None
        return await self._handle_one(message, principal)

    async def _handle_one(self, msg, principal: Principal):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _rpc_error(None, INVALID_REQUEST, "Not a JSON-RPC 2.0 message")
        method = msg.get("method")
        msg_id = msg.get("id")
        is_notification = "id" not in msg
        if not isinstance(method, str):
            # A response from the client (we never ask it anything), or junk.
            return (
                None
                if is_notification
                else _rpc_error(msg_id, INVALID_REQUEST, "No method")
            )
        if is_notification:
            return None  # notifications/initialized, cancelled, ...
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _rpc_error(msg_id, INVALID_PARAMS, "params must be an object")

        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return _rpc_result(
                msg_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "title": "Bartenders of Corfu",
                        "version": SERVER_VERSION,
                    },
                    "instructions": INSTRUCTIONS,
                },
            )
        if method == "ping":
            return _rpc_result(msg_id, {})
        if method == "tools/list":
            return _rpc_result(msg_id, {"tools": tools_for_listing()})
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name not in _TOOLS_BY_NAME:
                return _rpc_error(msg_id, INVALID_PARAMS, f"Unknown tool: {name}")
            if not isinstance(args, dict):
                return _rpc_error(msg_id, INVALID_PARAMS, "arguments must be an object")
            return _rpc_result(msg_id, await self.call_tool(name, args, principal))
        return _rpc_error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")

    async def call_tool(self, name: str, args: dict, principal: Principal) -> dict:
        """A ``tools/call`` result: the answer as JSON text (and structured),
        or ``isError`` with a message the AI can act on."""
        scope = _TOOLS_BY_NAME[name]["scope"]
        try:
            if scope and not principal.can(scope):
                raise ToolError(
                    f"This token doesn't have the {scope} scope. Its owner can "
                    "make one that does on the AI bots page."
                )
            data = await getattr(self, f"_tool_{name}")(args, principal)
        except ToolError as e:
            return _tool_error(str(e))
        except GameException as e:
            return _tool_error(str(e))
        except KeyError as e:
            return _tool_error(f"Missing parameter: {e.args[0]}")
        except (TypeError, ValueError):
            return _tool_error("Those parameters don't fit this move")
        except Exception:
            logger.exception("MCP tool %s failed for bot %s", name, principal.bot_id)
            return _tool_error("Something went wrong: try again")
        return {
            "content": [{"type": "text", "text": json.dumps(data)}],
            "structuredContent": data,
            "isError": False,
        }

    # ── Helpers ──

    def _game(self, args: dict, principal: Principal):
        raw = args.get("game_id")
        try:
            game_id = UUID(str(raw))
        except (TypeError, ValueError):
            raise ToolError("game_id isn't a game id: use one from list_games")
        game = self.games.get_game_by_id(game_id)
        if game is None or principal.bot_id not in game.players:
            # Not saying which: games the bot isn't in are none of its business.
            raise ToolError("No such game among your bot's games")
        return game

    def _names(self, ids) -> dict[str, dict]:
        users = self.store.get_users_by_ids(set(ids)) if ids else []
        return {
            str(u.id): {"name": u.username or "Unknown", "is_bot": bool(u.is_bot)}
            for u in users
        }

    @staticmethod
    def _seat_order(game) -> list:
        gs = game.game_state
        if gs is not None and gs.turn_order:
            return list(gs.turn_order)
        return sorted(game.players, key=str)

    def _summary(self, game, principal: Principal, names=None) -> dict:
        gs = game.game_state
        order = self._seat_order(game)
        names = names if names is not None else self._names(order)
        turn = gs.player_turn if gs is not None else None
        winner = gs.winner if gs is not None else None
        return {
            "game_id": str(game.id),
            "status": game.status.name,
            "players": [
                {
                    "id": str(pid),
                    **names.get(str(pid), {"name": "Unknown", "is_bot": False}),
                    "is_you": pid == principal.bot_id,
                    "is_host": pid == game.host,
                }
                for pid in order
            ],
            "whose_turn": str(turn) if turn and game.status == Status.STARTED else None,
            "your_turn": bool(
                game.status == Status.STARTED
                and winner is None
                and turn == principal.bot_id
            ),
            "winner": str(winner) if winner else None,
            "turn_number": gs.turn_number if gs is not None else None,
        }

    # ── Tools ──

    async def _tool_whoami(self, args, principal: Principal) -> dict:
        owner = self._names([principal.owner_id]).get(str(principal.owner_id), {})
        return {
            "bot_id": str(principal.bot_id),
            "bot_name": principal.bot_name,
            "owner_name": owner.get("name"),
            "scopes": sorted(principal.scopes),
        }

    async def _tool_list_games(self, args, principal: Principal) -> dict:
        status = args.get("status") or "active"
        statuses = {
            "active": ["NEW", "STARTED"],
            "finished": ["ENDED"],
            "all": None,
        }
        if status not in statuses:
            raise ToolError("status is active, finished or all")
        games, total = self.games.list_games(
            page=1, page_size=50, status=statuses[status], player_id=principal.bot_id
        )
        ids = {pid for g in games for pid in g.players}
        names = self._names(ids)
        return {
            "games": [self._summary(g, principal, names) for g in games],
            "total": total,
        }

    async def _tool_get_game(self, args, principal: Principal) -> dict:
        game = self._game(args, principal)
        out = self._summary(game, principal)
        out["you"] = str(principal.bot_id)
        if game.game_state is not None:
            out["state"] = table_view(game.game_state.to_dict())
        return out

    async def _tool_get_valid_actions(self, args, principal: Principal) -> dict:
        game = self._game(args, principal)
        out = valid_actions_view(game, principal.bot_id)
        out["your_turn"] = self._summary(game, principal, names={})["your_turn"]
        gs = game.game_state
        if gs is not None and gs.bag_draw_pending and out["your_turn"]:
            out["bag_draw_pending"] = [i.name for i in gs.bag_draw_pending]
            out["note"] = (
                "Place each ingredient you drew with take_ingredients, "
                'source "pending", before anything else.'
            )
        return out

    async def _tool_wait_for_turn(self, args, principal: Principal) -> dict:
        timeout = args.get("timeout_seconds", 30)
        if not isinstance(timeout, int) or isinstance(timeout, bool):
            raise ToolError("timeout_seconds is a whole number of seconds")
        timeout = max(1, min(WAIT_MAX_SECONDS, timeout))
        deadline = time.monotonic() + timeout
        while True:
            game = self._game(args, principal)
            summary = self._summary(game, principal)
            if summary["your_turn"]:
                return {**summary, "reason": "your_turn"}
            if game.status == Status.ENDED or summary["winner"]:
                return {**summary, "reason": "game_over"}
            if time.monotonic() >= deadline:
                return {**summary, "reason": "timeout"}
            await self._sleep(
                min(WAIT_POLL_SECONDS, max(0.0, deadline - time.monotonic()))
            )

    async def _tool_get_history(self, args, principal: Principal) -> dict:
        game = self._game(args, principal)
        limit = args.get("limit", 30)
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ToolError("limit is a whole number")
        limit = max(1, min(200, limit))
        moves = self.games.get_history(game.id)[-limit:]
        ids = {m.get("player_id") for m in moves if m.get("player_id")}
        names = self._names({UUID(str(i)) for i in ids})
        return {
            "moves": [
                {
                    "turn_number": m.get("turn_number"),
                    "move_number": m.get("move_number"),
                    "player_id": m.get("player_id"),
                    "player_name": names.get(str(m.get("player_id")), {}).get("name"),
                    "action_type": (m.get("action") or {}).get("type"),
                    "details": {
                        k: v for k, v in (m.get("action") or {}).items() if k != "type"
                    },
                }
                for m in moves
            ]
        }

    async def _tool_get_rules(self, args, principal: Principal) -> dict:
        try:
            return {"rules": RULES_PATH.read_text(encoding="utf-8") + AGENT_RULES}
        except OSError:
            raise ToolError("The rulebook isn't available right now")

    async def _tool_take_action(self, args, principal: Principal) -> dict:
        action_type = args.get("action_type")
        if action_type not in ACTION_TYPES:
            raise ToolError(f"action_type is one of: {', '.join(ACTION_TYPES)}")
        p = args.get("params") or {}
        if not isinstance(p, dict):
            raise ToolError("params is an object")
        game = self._game(args, principal)
        if game.status != Status.STARTED:
            raise ToolError("This game isn't being played right now")
        old_turn = game.game_state.player_turn if game.game_state else None
        gm, me = self.games, principal.bot_id

        if action_type == "take_ingredients":
            assignments = p["assignments"]
            if not isinstance(assignments, list) or not all(
                isinstance(a, dict) for a in assignments
            ):
                raise ToolError("assignments is a list of objects")
            state, payload = gm.take_ingredients(game, me, assignments)
        elif action_type == "draw_from_bag":
            state, payload = gm.draw_from_bag(game, me, _int(p, "count"))
        elif action_type == "sell_cup":
            state, payload = gm.sell_cup(
                game,
                me,
                _int(p, "cup_index"),
                list(p.get("declared_specials") or []),
                additional_cups=p.get("additional_cups"),
            )
        elif action_type == "drink_cup":
            state, payload = gm.drink_cup(game, me, _int(p, "cup_index"))
        elif action_type == "go_for_a_wee":
            state, payload = gm.go_for_a_wee(game, me)
        elif action_type == "claim_card":
            state, payload = gm.claim_card(
                game,
                me,
                str(p["card_id"]),
                cup_index=_int(p, "cup_index")
                if p.get("cup_index") is not None
                else None,
                spirit_type=p.get("spirit_type"),
            )
        elif action_type == "drink_stored_spirit":
            state, payload = gm.drink_stored_spirit(
                game, me, _int(p, "store_card_index"), _int(p, "count")
            )
        elif action_type == "use_stored_spirit":
            state, payload = gm.use_stored_spirit(
                game, me, _int(p, "store_card_index"), _int(p, "cup_index")
            )
        elif action_type == "refresh_card_row":
            state, payload = gm.refresh_card_row(game, me, _int(p, "row_position"))
        elif action_type == "reserve_order":
            state, payload = gm.reserve_order(game, me, str(p["card_id"]))
        else:  # end_turn
            state, payload = gm.end_turn(game, me)

        if self.after_action is not None:
            try:
                self.after_action(game.id, old_turn)
            except Exception:
                logger.exception("Notifying after an MCP move failed")
        fresh = self.games.get_game_by_id(game.id) or game
        summary = self._summary(fresh, principal)
        out = {
            "ok": True,
            "action_type": action_type,
            "result": _jsonable(payload),
            "your_turn": summary["your_turn"],
            "whose_turn": summary["whose_turn"],
            "status": summary["status"],
            "winner": summary["winner"],
        }
        if action_type == "draw_from_bag":
            out["drawn"] = _jsonable(payload.get("drawn"))
            out["note"] = (
                "Now place each drawn ingredient with take_ingredients, "
                'source "pending".'
            )
        return out


def _int(params: dict, key: str) -> int:
    value = params[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{key} is a whole number")
    return value


def _jsonable(value):
    """Payloads hold UUIDs and enums here and there: make them JSON."""
    return json.loads(json.dumps(value, default=str))


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}
