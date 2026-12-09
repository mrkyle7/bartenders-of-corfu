"""BDD tests for AI bots and the MCP server, end to end through the API."""

import uuid

from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app.api import app
from tests.accounts import register

scenarios("features/ai_bots.feature")

_client = TestClient(app)


def _player(name: str) -> dict:
    username = f"ai_{name.lower()}_{uuid.uuid4().hex[:6]}"
    resp = register(_client, username, f"{username}@example.com")
    assert resp.status_code == 200, resp.text
    return {"id": resp.json()["id"], "cookie": resp.cookies["userjwt"]}


def _as(ctx, name):
    return {"userjwt": ctx[name]["cookie"]}


def _mcp(ctx, body, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    ctx["resp"] = _client.post("/mcp", json=body, headers=headers)
    return ctx["resp"]


def _rpc(method, params=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


# ── Steps ──────────────────────────────────────────────────────


@given(parsers.parse('a player "{name}" with an AI bot "{bot}"'), target_fixture="ctx")
def player_with_bot(name, bot):
    ctx = {name: _player(name), "resp": None}
    resp = _client.post(
        "/v1/ai-bots",
        json={"name": f"{bot} {uuid.uuid4().hex[:6]}"},
        cookies=_as(ctx, name),
    )
    assert resp.status_code == 201, resp.text
    ctx["bot"] = resp.json()
    ctx["owner"] = name
    return ctx


@given(parsers.parse('another player "{name}"'))
def another_player(ctx, name):
    ctx[name] = _player(name)


@given(parsers.parse('"{name}" makes a token for the bot with scopes "{scopes}"'))
def make_token(ctx, name, scopes):
    resp = _client.post(
        f"/v1/ai-bots/{ctx['bot']['id']}/tokens",
        json={"name": "laptop", "scopes": scopes.split(","), "expires_in_days": 30},
        cookies=_as(ctx, name),
    )
    assert resp.status_code == 201, resp.text
    ctx["token"] = resp.json()["token"]
    ctx["token_id"] = resp.json()["id"]


def _host(ctx, name):
    resp = _client.post("/v1/games", cookies=_as(ctx, name))
    assert resp.status_code == 200, resp.text
    ctx["game"] = resp.json()["id"]
    ctx[f"{name}_game"] = ctx["game"]


@given(parsers.parse('"{name}" hosts a table and seats the bot'))
def host_and_seat(ctx, name):
    _host(ctx, name)
    resp = _client.post(
        f"/v1/games/{ctx['game']}/add-ai-bot",
        json={"bot_id": ctx["bot"]["id"]},
        cookies=_as(ctx, name),
    )
    assert resp.status_code == 200, resp.text


@when(parsers.parse('"{name}" hosts a table'))
def host_only(ctx, name):
    _host(ctx, name)


@when(parsers.parse('"{name}" hosts a table and tries to seat the bot'))
def host_and_try_seat(ctx, name):
    _host(ctx, name)
    ctx["resp"] = _client.post(
        f"/v1/games/{ctx['game']}/add-ai-bot",
        json={"bot_id": ctx["bot"]["id"]},
        cookies=_as(ctx, name),
    )


@when(parsers.parse('"{name}" tries to seat the bot at "{host}"\'s table'))
def try_seat_elsewhere(ctx, name, host):
    ctx["resp"] = _client.post(
        f"/v1/games/{ctx[f'{host}_game']}/add-ai-bot",
        json={"bot_id": ctx["bot"]["id"]},
        cookies=_as(ctx, name),
    )


@when(parsers.parse('"{name}" revokes the token'))
def revoke(ctx, name):
    resp = _client.delete(
        f"/v1/ai-bots/{ctx['bot']['id']}/tokens/{ctx['token_id']}",
        cookies=_as(ctx, name),
    )
    assert resp.status_code == 200, resp.text


@when("the AI connects to the MCP server with the token")
def connect(ctx):
    _mcp(ctx, _rpc("initialize", {"protocolVersion": "2025-06-18"}), ctx["token"])


@when("the AI connects to the MCP server without a token")
def connect_without(ctx):
    _mcp(ctx, _rpc("initialize", {"protocolVersion": "2025-06-18"}))


@when("the AI tries to make a move with the token")
def try_move(ctx):
    _mcp(
        ctx,
        _rpc(
            "tools/call",
            {
                "name": "take_action",
                "arguments": {"game_id": ctx["game"], "action_type": "end_turn"},
            },
        ),
        ctx["token"],
    )


@when(parsers.parse('"{name}" tries to make a token for "{owner}"\'s bot'))
def try_token(ctx, name, owner):
    ctx["resp"] = _client.post(
        f"/v1/ai-bots/{ctx['bot']['id']}/tokens",
        json={"name": "mine now"},
        cookies=_as(ctx, name),
    )


@then(parsers.parse("the response status should be {status:d}"))
def status_is(ctx, status):
    assert ctx["resp"].status_code == status, ctx["resp"].text


@then("the MCP server says it offers the game's tools")
def offers_tools(ctx):
    assert ctx["resp"].status_code == 200, ctx["resp"].text
    assert ctx["resp"].json()["result"]["capabilities"]["tools"] is not None
    tools = _mcp(ctx, _rpc("tools/list"), ctx["token"]).json()["result"]["tools"]
    assert {"list_games", "get_game", "take_action"} <= {t["name"] for t in tools}


@then("the AI sees the table among its bot's games")
def sees_table(ctx):
    resp = _mcp(
        ctx, _rpc("tools/call", {"name": "list_games", "arguments": {}}), ctx["token"]
    )
    result = resp.json()["result"]
    assert not result["isError"], result
    assert ctx["game"] in [g["game_id"] for g in result["structuredContent"]["games"]]


@then(parsers.parse('the tool answers with an error mentioning "{text}"'))
def tool_error(ctx, text):
    result = ctx["resp"].json()["result"]
    assert result["isError"] and text in result["content"][0]["text"]


@then(parsers.parse('"{name}" has no AI bots'))
def no_bots(ctx, name):
    resp = _client.get("/v1/ai-bots", cookies=_as(ctx, name))
    assert resp.status_code == 200 and resp.json()["bots"] == []


@then(parsers.parse('"{name}"\'s list of bots shows the token without its secret'))
def token_listed(ctx, name):
    resp = _client.get("/v1/ai-bots", cookies=_as(ctx, name))
    text = resp.text
    assert ctx["token"] not in text and "token_hash" not in text
    bot = next(b for b in resp.json()["bots"] if b["id"] == ctx["bot"]["id"])
    assert bot["tokens"][0]["state"] == "active"
