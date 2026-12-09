"""The MCP server (app/mcp_server.py), with an in-memory stand-in for the
database, so a whole game can be played through it without Supabase.

An AI bot plays a built-in bot: the "AI" here is a playtesting strategy
choosing among what get_valid_actions offers, sending every move through
take_action as a real AI would.
"""

import asyncio
import json
import random
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from app import bot_player, gameManager as gm_module
from app.ai_bots import AI_STRATEGY, Principal
from app.game import Game, Status
from app.gameManager import GameManager
from app.GameState import GameState
from app.Ingredient import Ingredient
from app.mcp_server import McpServer, table_view
from app.user import User


class FakeDb:
    def __init__(self):
        self.games: dict[UUID, dict] = {}
        self.users: dict[UUID, User] = {}
        self.moves: list[dict] = []

    # users
    def get_user_by_id(self, i):
        return self.users.get(i)

    def get_users_by_ids(self, ids):
        return [self.users[i] for i in ids if i in self.users]

    def get_bot_users_by_ids(self, ids):
        return [u for u in self.get_users_by_ids(ids) if u.is_bot]

    # games
    def put_game(self, game: Game):
        self.games[game.id] = {
            "id": str(game.id),
            "host": str(game.host),
            "players": [str(p) for p in game.players],
            "status": game.status.name,
            "latest_state": game.game_state.to_dict(),
            "created_at": datetime.now().isoformat(),
        }

    def get_game(self, game_id):
        row = self.games.get(game_id)
        if row is None:
            return None
        return Game(
            id=UUID(row["id"]),
            host=UUID(row["host"]),
            players={UUID(p) for p in row["players"]},
            status=Status[row["status"]],
            game_state=GameState.from_dict(json.loads(json.dumps(row["latest_state"]))),
            created=row["created_at"],
        )

    def get_games(self, page=1, page_size=20, status=None, player_id=None):
        games = [self.get_game(i) for i in self.games]
        if status:
            games = [g for g in games if g.status.name in status]
        if player_id:
            games = [g for g in games if player_id in g.players]
        return games, len(games)

    def update_game_state(self, game_id, gs):
        self.games[game_id]["latest_state"] = gs.to_dict()
        if gs.winner is not None:
            self.games[game_id]["status"] = "ENDED"
        return True

    def end_game(self, game_id, gs):
        self.games[game_id]["latest_state"] = gs.to_dict()
        self.games[game_id]["status"] = "ENDED"
        return True

    # moves
    def get_next_move_number(self, game_id, turn_number):
        n = [
            m["move_number"]
            for m in self.moves
            if m["game_id"] == game_id and m["turn_number"] == turn_number
        ]
        return max(n) + 1 if n else 1

    def add_game_move(self, game_id, turn, move, player_id, action_type, payload, _):
        self.moves.append(
            {
                "game_id": game_id,
                "turn_number": turn,
                "move_number": move,
                "player_id": str(player_id),
                "action": json.loads(
                    json.dumps({"type": action_type, **payload}, default=str)
                ),
            }
        )
        return True

    def get_game_moves(self, game_id):
        return [m for m in self.moves if m["game_id"] == game_id]

    def reject_pending_undo(self, game_id):
        pass


def _user(name, bot_strategy=None, owner=None):
    u = User.new_bot(name, bot_strategy or "")
    u.is_bot = bot_strategy is not None
    u.bot_strategy = bot_strategy
    u.owner_id = owner
    u.blocked_at = None
    return u


@pytest.fixture
def world(monkeypatch):
    random.seed(7)  # the bag and decks are shuffled as the game starts
    db = FakeDb()
    monkeypatch.setattr(gm_module, "db", db)
    monkeypatch.setattr(bot_player, "db", db)
    owner = _user("Kyle")
    ai = _user("Claude Bot", AI_STRATEGY, owner.id)
    randy = _user("Randy Random", "random")
    stranger = _user("Stranger")
    for u in (owner, ai, randy, stranger):
        db.users[u.id] = u
    players = [ai.id, randy.id]
    game = Game(
        id=uuid4(),
        host=owner.id,
        players=set(players),
        status=Status.STARTED,
        game_state=GameState.start_game(players),
        created=datetime.now(),
    )
    # The AI goes first, so the test starts on its turn.
    game.game_state.turn_order = players
    game.game_state.player_turn = ai.id
    db.put_game(game)
    other = Game.new_game(stranger.id)
    db.put_game(other)

    async def no_sleep(_):
        return None

    notified = []
    server = McpServer(
        GameManager(),
        db,
        after_action=lambda gid, old: notified.append((gid, old)),
        sleep=no_sleep,
    )
    return {
        "db": db,
        "server": server,
        "ai": ai,
        "owner": owner,
        "game": game,
        "other": other,
        "notified": notified,
    }


def _principal(bot, scopes=("games:read", "games:play")):
    return Principal(
        bot_id=bot.id,
        bot_name=bot.username,
        owner_id=bot.owner_id,
        scopes=frozenset(scopes),
        token_id=uuid4(),
    )


def rpc(server, principal, method, params=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return asyncio.run(server.handle(msg, principal))


def call(server, principal, tool, **args):
    answer = rpc(server, principal, "tools/call", {"name": tool, "arguments": args})
    return answer["result"]


# ── The protocol ───────────────────────────────────────────────


def test_initialize_negotiates_a_version_and_offers_tools(world):
    p = _principal(world["ai"])
    res = rpc(world["server"], p, "initialize", {"protocolVersion": "2025-06-18"})[
        "result"
    ]
    assert res["protocolVersion"] == "2025-06-18"
    assert "tools" in res["capabilities"]
    assert "take_action" in res["instructions"]
    res = rpc(world["server"], p, "initialize", {"protocolVersion": "1999-01-01"})
    assert res["result"]["protocolVersion"] == "2025-11-25"


def test_tools_list_has_schemas_and_no_internal_fields(world):
    tools = rpc(world["server"], _principal(world["ai"]), "tools/list")["result"][
        "tools"
    ]
    names = {t["name"] for t in tools}
    assert {"list_games", "get_game", "get_valid_actions", "take_action"} <= names
    for t in tools:
        assert t["inputSchema"]["type"] == "object"
        assert "scope" not in t


def test_notifications_get_no_answer(world):
    msg = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert asyncio.run(world["server"].handle(msg, _principal(world["ai"]))) is None


def test_unknown_methods_and_tools_are_errors(world):
    p = _principal(world["ai"])
    assert rpc(world["server"], p, "resources/list")["error"]["code"] == -32601
    assert (
        rpc(world["server"], p, "tools/call", {"name": "hack"})["error"]["code"]
        == -32602
    )
    bad = asyncio.run(world["server"].handle({"id": 1}, p))
    assert bad["error"]["code"] == -32600


def test_ping(world):
    assert rpc(world["server"], _principal(world["ai"]), "ping")["result"] == {}


# ── Scopes and seats ───────────────────────────────────────────


def test_a_read_only_token_cannot_move(world):
    p = _principal(world["ai"], scopes=("games:read",))
    res = call(
        world["server"],
        p,
        "take_action",
        game_id=str(world["game"].id),
        action_type="go_for_a_wee",
    )
    assert res["isError"] and "games:play" in res["content"][0]["text"]
    # ...but it can look.
    assert not call(world["server"], p, "get_game", game_id=str(world["game"].id))[
        "isError"
    ]


def test_a_play_only_token_cannot_look(world):
    p = _principal(world["ai"], scopes=("games:play",))
    res = call(world["server"], p, "get_game", game_id=str(world["game"].id))
    assert res["isError"]


def test_the_bot_only_sees_games_it_sits_in(world):
    p = _principal(world["ai"])
    listed = call(world["server"], p, "list_games")["structuredContent"]["games"]
    assert [g["game_id"] for g in listed] == [str(world["game"].id)]
    for tool in ("get_game", "get_valid_actions", "get_history", "wait_for_turn"):
        res = call(world["server"], p, tool, game_id=str(world["other"].id))
        assert res["isError"], tool
    res = call(
        world["server"],
        p,
        "take_action",
        game_id=str(world["other"].id),
        action_type="end_turn",
    )
    assert res["isError"]
    assert call(world["server"], p, "get_game", game_id="not-a-uuid")["isError"]


def test_the_table_hides_the_decks_and_bag_order(world):
    p = _principal(world["ai"])
    res = call(world["server"], p, "get_game", game_id=str(world["game"].id))
    data = res["structuredContent"]
    assert data["your_turn"] is True and data["you"] == str(world["ai"].id)
    state = data["state"]
    for hidden in ("deck", "order_deck", "bag_contents", "bag_redraws"):
        assert hidden not in state
    assert state["bag_size"] == sum(state["bag_counts"].values())
    names = {pl["name"] for pl in data["players"]}
    assert names == {"Claude Bot", "Randy Random"}
    # The text content is the same JSON.
    assert json.loads(res["content"][0]["text"]) == data


def test_table_view_counts_the_bag():
    view = table_view({"bag_contents": ["GIN", "GIN", "RUM"], "deck": [1]})
    assert view == {"bag_size": 3, "bag_counts": {"GIN": 2, "RUM": 1}}


def test_whoami_and_rules(world):
    p = _principal(world["ai"])
    me = call(world["server"], p, "whoami")["structuredContent"]
    assert me["bot_name"] == "Claude Bot" and me["owner_name"] == "Kyle"
    rules = call(world["server"], p, "get_rules")["structuredContent"]["rules"]
    assert "Bartenders of Corfu" in rules


def test_bad_params_are_tool_errors_not_crashes(world):
    p = _principal(world["ai"])
    gid = str(world["game"].id)
    for action_type, params in [
        ("sell_cup", {}),
        ("sell_cup", {"cup_index": "zero"}),
        ("take_ingredients", {"assignments": "all of them"}),
        ("draw_from_bag", {"count": True}),
        ("fly_away", {}),
    ]:
        res = call(
            world["server"],
            p,
            "take_action",
            game_id=gid,
            action_type=action_type,
            params=params,
        )
        assert res["isError"], (action_type, params)


def test_wait_for_turn_answers_at_once_on_your_turn(world):
    p = _principal(world["ai"])
    res = call(world["server"], p, "wait_for_turn", game_id=str(world["game"].id))
    assert res["structuredContent"]["reason"] == "your_turn"


def test_wait_for_turn_times_out_when_its_someone_elses_turn(world):
    db = world["db"]
    row = db.games[world["game"].id]
    other = [p for p in row["players"] if p != str(world["ai"].id)][0]
    row["latest_state"]["player_turn"] = other
    p = _principal(world["ai"])
    res = call(
        world["server"],
        p,
        "wait_for_turn",
        game_id=str(world["game"].id),
        timeout_seconds=1,
    )
    assert res["structuredContent"]["reason"] == "timeout"


# ── Playing a whole game ───────────────────────────────────────


def _take(server, p, gid, db, me, strategy):
    """Build take_ingredients moves as an AI would: from the display, then
    blind from the bag, placing what comes out."""
    for i in range(10):
        game = db.get_game(UUID(gid))
        gs = game.game_state
        if (
            game.status != Status.STARTED
            or gs.player_turn != me
            or (i and gs.main_action_taken_this_turn)
        ):
            return
        remaining = gs.player_states[me].take_count - gs.ingredients_taken_this_turn
        if remaining <= 0:
            return
        picks = strategy.choose_take_assignments(gs, me, remaining)
        if picks:
            res = call(
                server,
                p,
                "take_action",
                game_id=gid,
                action_type="take_ingredients",
                params={"assignments": picks},
            )
            assert not res["isError"], res
            continue
        res = call(
            server,
            p,
            "take_action",
            game_id=gid,
            action_type="draw_from_bag",
            params={"count": remaining},
        )
        if res["isError"]:
            return
        drawn = [Ingredient[i] for i in res["structuredContent"]["drawn"]]
        gs = db.get_game(UUID(gid)).game_state
        placed = strategy.choose_pending_assignments(gs, me, drawn)
        res = call(
            server,
            p,
            "take_action",
            game_id=gid,
            action_type="take_ingredients",
            params={"assignments": placed},
        )
        assert not res["isError"], res


def test_an_ai_bot_plays_a_whole_game_through_the_mcp_server(world):
    from playtesting.strategy import STRATEGY_CLASSES

    server, db, me = world["server"], world["db"], world["ai"].id
    p = _principal(world["ai"])
    gid = str(world["game"].id)
    strategy = STRATEGY_CLASSES["safe"]()
    moves = 0
    for _ in range(3000):
        waited = call(server, p, "wait_for_turn", game_id=gid)["structuredContent"]
        if waited["reason"] == "game_over":
            break
        assert waited["reason"] == "your_turn"
        valid = call(server, p, "get_valid_actions", game_id=gid)["structuredContent"]
        options = valid["actions"]
        gs = db.get_game(UUID(gid)).game_state
        free = [a for a in options if a["is_free"]]
        main = [a for a in options if not a["is_free"]]
        chosen = None
        if free and random.random() < 0.3:
            chosen = random.choice(free)
        elif main:
            from playtesting.valid_actions import Action

            pick = strategy.choose_action(gs, me, [Action(**a) for a in main])
            chosen = {"action_type": pick.action_type, "params": pick.params}
        if chosen is None:
            if valid["can_end_turn"]:
                chosen = {"action_type": "end_turn", "params": {}}
            else:
                pytest.fail(f"Nothing to do: {valid}")
        if chosen["action_type"] == "take_ingredients":
            _take(server, p, gid, db, me, strategy)
        else:
            res = call(
                server,
                p,
                "take_action",
                game_id=gid,
                action_type=chosen["action_type"],
                params=chosen["params"],
            )
            assert not res["isError"], (chosen, res)
        moves += 1
    game = db.get_game(UUID(gid))
    assert game.status == Status.ENDED, "the game should finish"
    assert moves >= 1
    movers = {m["player_id"] for m in db.moves}
    assert str(me) in movers
    assert world["notified"], "moves send notifications like the game page's"
    history = call(server, p, "get_history", game_id=gid, limit=5)
    assert len(history["structuredContent"]["moves"]) == 5
    finished = call(server, p, "list_games", status="finished")["structuredContent"]
    assert [g["game_id"] for g in finished["games"]] == [gid]


def test_the_server_never_plays_an_ai_bots_turn(world, monkeypatch):
    called = []
    monkeypatch.setattr(
        bot_player, "_execute_bot_turn", lambda *a, **k: called.append(a)
    )
    bot_player.process_bot_turns(GameManager(), world["game"].id)
    assert called == []
