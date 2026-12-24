"""BDD tests for inviting friends and choosing how many play
(app/invites.py), and for rematches (app/rematch.py), through the API."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app import email_sender, invites as invitations, presence, push
from app.api import app
from app.db import db
from tests.accounts import register

scenarios("features/invites.feature", "features/rematch.feature")

_client = TestClient(app)


def _send(ctx, name, method, path, body=None):
    ctx["resp"] = _client.request(
        method, path, json=body, cookies={"userjwt": ctx[name]["token"]}
    )
    return ctx["resp"]


def _ok(resp):
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _real(ctx, text: str) -> str:
    """Scenario names stand for players with longer, unique ones."""
    for name in ("Ann", "Bob", "Cat", "Dan"):
        text = text.replace(name, ctx[name]["username"])
    return text


def _told(ctx, name) -> list[str]:
    return [body for to, body in ctx["pushes"] if to == ctx[name]["endpoint"]]


def _game(ctx) -> dict:
    game = db.get_game(UUID(ctx["game"]))
    assert game is not None
    return game.to_dict()


@pytest.fixture(autouse=True)
def nobody_looking():
    presence.clear()


@given(parsers.parse('the players "{a}", "{b}", "{c}" and "{d}"'), target_fixture="ctx")
def players(a, b, c, d, monkeypatch):
    ctx = {"pushes": [], "emails": []}
    for name in (a, b, c, d):
        username = f"{name}-{uuid4().hex[:12]}"
        resp = register(_client, username, f"{username}@bdd.test")
        assert resp.status_code == 200, resp.text
        ctx[name] = {
            "id": resp.json()["id"],
            "username": username,
            "token": resp.cookies["userjwt"],
            "endpoint": f"https://push.example.com/{username}",
        }

    def send_push(subscription_info, title, body, url, tag=None):
        ctx["pushes"].append((subscription_info["endpoint"], body))
        return True

    def send_email(to_email, to_name, subject, html, text):
        ctx["emails"].append(to_name)
        return True

    monkeypatch.setattr(push, "send_push", send_push)
    monkeypatch.setattr(email_sender, "send_email", send_email)
    return ctx


@given("everyone has turned on notifications")
def all_notifications(ctx):
    for name in ("Ann", "Bob", "Cat", "Dan"):
        db.save_push_subscription(
            UUID(ctx[name]["id"]), ctx[name]["endpoint"], "FAKEP256DH", "FAKEAUTH"
        )


@given(parsers.parse('"{name}" has no notifications'))
def no_notifications(ctx, name):
    db.delete_push_subscription(ctx[name]["endpoint"])


@given(parsers.parse('"{name}" makes a game for {seats:d} players'))
def makes_game_for(ctx, name, seats):
    ctx["game"] = _ok(_send(ctx, name, "POST", "/v1/games", {"seats": seats}))["id"]


@given(parsers.parse('"{name}" makes a game'))
def makes_game(ctx, name):
    ctx["game"] = _ok(_send(ctx, name, "POST", "/v1/games"))["id"]


@when(parsers.parse('"{name}" tries to make a game for {seats:d} players'))
def tries_to_make_game(ctx, name, seats):
    _send(ctx, name, "POST", "/v1/games", {"seats": seats})


@when(parsers.parse('"{host}" invites "{friend}"'))
def invites(ctx, host, friend):
    _send(
        ctx,
        host,
        "POST",
        f"/v1/games/{ctx['game']}/invites",
        # However they type the capitals
        {"username": ctx[friend]["username"].upper()},
    )


@given(parsers.parse('"{host}" has invited "{friend}"'))
def has_invited(ctx, host, friend):
    invites(ctx, host, friend)
    _ok(ctx["resp"])


@when(parsers.parse('"{host}" invites nobody we know'))
def invites_nobody(ctx, host):
    _send(
        ctx,
        host,
        "POST",
        f"/v1/games/{ctx['game']}/invites",
        {"username": f"nobody-{uuid4().hex[:8]}"},
    )


@when(parsers.parse('"{name}" joins the game'))
def joins(ctx, name):
    _send(ctx, name, "POST", f"/v1/games/{ctx['game']}/join")


@given(parsers.parse('"{name}" has joined the game'))
def has_joined(ctx, name):
    joins(ctx, name)
    _ok(ctx["resp"])


@when(parsers.parse('"{name}" adds a bot'))
def adds_bot(ctx, name):
    _ok(
        _send(
            ctx,
            name,
            "POST",
            f"/v1/games/{ctx['game']}/add-bot",
            {"strategy": "random"},
        )
    )


@when(parsers.parse('"{name}" starts the game'))
def starts(ctx, name):
    _ok(_send(ctx, name, "POST", f"/v1/games/{ctx['game']}/start"))


@given(parsers.parse('"{name}" is looking at the game'))
def looking(ctx, name):
    presence.mark_watching(ctx["game"], ctx[name]["id"])


@when(parsers.parse('"{name}" says no to the invitation'))
def says_no(ctx, name):
    takes_back(ctx, name, name)


@when(parsers.parse('"{name}" takes back "{friend}"\'s invitation'))
def takes_back(ctx, name, friend):
    path = f"/v1/games/{ctx['game']}/invites/{ctx[friend]['id']}"
    _send(ctx, name, "DELETE", path)


@when(parsers.parse('"{name}"\'s account is deleted'))
def account_deleted(ctx, name):
    assert db.delete_user(UUID(ctx[name]["id"]))


@when(parsers.parse('"{name}" changes it to {seats:d} players'))
def changes_seats(ctx, name, seats):
    _send(ctx, name, "PATCH", f"/v1/games/{ctx['game']}/seats", {"seats": seats})


@then(parsers.parse("the response status should be {status:d}"))
def status_is(ctx, status):
    assert ctx["resp"].status_code == status, ctx["resp"].text


@then("the game should have started")
def game_started(ctx):
    game = _game(ctx)
    assert game["status"] == "STARTED"
    assert set(game["game_state"]["player_states"]) == set(game["players"])


@then("the game should be waiting to start")
def game_waiting(ctx):
    assert _game(ctx)["status"] == "NEW"


@then(parsers.re(r'"(?P<name>\w+)" should be told "(?P<text>.+)"'))
def should_be_told(ctx, name, text):
    told = _told(ctx, name)
    assert any(t.startswith(_real(ctx, text)) for t in told), told


@then(parsers.parse('"{name}" should not be told the game has started'))
def not_told_started(ctx, name):
    assert not [t for t in _told(ctx, name) if "has started" in t]


@then(parsers.parse('"{name}" should have been told {count:d} thing'))
def told_count(ctx, name, count):
    assert len(_told(ctx, name)) == count, _told(ctx, name)


@then(parsers.parse('the friend should have been told by "{how}"'))
def told_by(ctx, how):
    assert _ok(ctx["resp"])["notified"] == how


@then(parsers.parse('"{name}" should have been emailed {count:d} time'))
def emailed(ctx, name, count):
    assert ctx["emails"].count(ctx[name]["username"]) == count


@then(parsers.parse('"{name}" should have an invitation from "{host}"'))
def has_invitation(ctx, name, host):
    [invite] = _ok(_send(ctx, name, "GET", "/v1/invites"))["invites"]
    assert invite["game_id"] == ctx["game"]
    assert invite["host_username"] == ctx[host]["username"]


@then(parsers.parse('"{name}" should have no invitations'))
def no_invitations(ctx, name):
    assert _ok(_send(ctx, name, "GET", "/v1/invites"))["invites"] == []


@then(parsers.parse('"{name}"\'s friends should be "{friend}"'))
def friends_are(ctx, name, friend):
    friends = _ok(_send(ctx, name, "GET", "/v1/friends"))["friends"]
    assert friends == [{"id": ctx[friend]["id"], "username": ctx[friend]["username"]}]


@then(parsers.parse('"{name}" should have no friends'))
def no_friends(ctx, name):
    assert _ok(_send(ctx, name, "GET", "/v1/friends"))["friends"] == []


@then(parsers.parse('"{name}" should see {count:d} kept seat but not whose'))
def kept_seats(ctx, name, count):
    game = _ok(_send(ctx, name, "GET", f"/v1/games/{ctx['game']}"))
    assert game["invited_count"] == count
    assert game["invited"] is False
    assert "invites" not in game


# ─── Rematches ───────────────────────────────────────────────────────────────


def _start(ctx, *names, ai_bot_of=None):
    """Starts a game between the players. ctx["old"] is its ID."""
    host, *others = names
    seats = {"seats": len(names) + bool(ai_bot_of)}
    ctx["old"] = game = _ok(_send(ctx, host, "POST", "/v1/games", seats))["id"]
    for name in others:
        if name == ai_bot_of:
            bot = _ok(
                _send(
                    ctx,
                    name,
                    "POST",
                    "/v1/ai-bots",
                    {"name": f"Robo {uuid4().hex[:6]}"},
                )
            )
            ctx["ai_bot"] = bot["id"]
        _ok(_send(ctx, name, "POST", f"/v1/games/{game}/join"))
    if ai_bot_of:
        body = {"bot_id": ctx["ai_bot"]}
        _ok(_send(ctx, ai_bot_of, "POST", f"/v1/games/{game}/add-ai-bot", body))


def _finish(ctx, winner):
    old = db.get_game(UUID(ctx["old"]))
    old.game_state.winner = UUID(ctx[winner]["id"])
    db.update_game_state(old.id, old.game_state)
    ctx["pushes"].clear()


@given(parsers.parse('"{a}" and "{b}" are playing a game'))
def playing(ctx, a, b):
    _start(ctx, a, b)


@given(parsers.re(r'"(?P<a>\w+)" and "(?P<b>\w+)" have finished a game'))
def two_finished(ctx, a, b):
    _start(ctx, a, b)
    _finish(ctx, a)


@given(parsers.re(r'"(?P<a>\w+)", "(?P<b>\w+)" and "(?P<c>\w+)" have finished a game'))
def three_finished(ctx, a, b, c):
    _start(ctx, a, b, c)
    _finish(ctx, a)


@given(
    parsers.re(
        r'"(?P<a>\w+)" and "(?P<b>\w+)" have finished a game '
        r'with "(?P<owner>\w+)"\'s AI bot'
    )
)
def finished_with_ai_bot(ctx, a, b, owner):
    _start(ctx, a, b, ai_bot_of=owner)
    _finish(ctx, a)


@given(parsers.parse('"{name}" has finished a game with a bot'))
def finished_with_bot(ctx, name):
    ctx["old"] = _ok(_send(ctx, name, "POST", "/v1/games", {"seats": 2}))["id"]
    path = f"/v1/games/{ctx['old']}/add-bot"
    _ok(_send(ctx, name, "POST", path, {"strategy": "random"}))
    _finish(ctx, name)


@given(parsers.parse('"{name}" called a game off before it started'))
def called_off_in_lobby(ctx, name):
    ctx["old"] = _ok(_send(ctx, name, "POST", "/v1/games"))["id"]
    _ok(_send(ctx, name, "POST", f"/v1/games/{ctx['old']}/cancel"))


@given(parsers.parse('"{name}" is looking at the finished game'))
def looking_at_finished(ctx, name):
    presence.mark_watching(ctx["old"], ctx[name]["id"])


@given(parsers.parse('"{name}"\'s account has been deleted'))
def account_gone(ctx, name):
    assert db.delete_user(UUID(ctx[name]["id"]))


@given(parsers.parse('"{name}" has no invitations left today'))
def none_left(ctx, name, monkeypatch):
    monkeypatch.setattr(invitations, "MAX_A_DAY", 0)


@when(parsers.parse('"{name}" asks for a rematch'))
def asks(ctx, name):
    resp = _send(ctx, name, "POST", f"/v1/games/{ctx['old']}/rematch")
    if resp.status_code == 200:
        ctx["before"], ctx["game"] = ctx.get("game"), resp.json()["id"]


@when(parsers.parse('"{name}" calls the rematch off'))
def calls_off(ctx, name):
    _ok(_send(ctx, name, "POST", f"/v1/games/{ctx['game']}/cancel"))


@when(parsers.parse('"{host}" starts it with "{friend}" but not "{other}"'))
def starts_without(ctx, host, friend, other):
    game = f"/v1/games/{ctx['game']}"
    _ok(_send(ctx, friend, "POST", f"{game}/join"))
    _ok(_send(ctx, host, "DELETE", f"{game}/invites/{ctx[other]['id']}"))
    _ok(_send(ctx, host, "POST", f"{game}/start"))


@then(
    parsers.parse('it should be a new game for {seats:d} players, hosted by "{host}"')
)
def new_game_for(ctx, seats, host):
    _ok(ctx["resp"])
    assert ctx["game"] not in (ctx["old"], ctx["before"])
    game = _game(ctx)
    assert game["seats"] == seats
    assert game["host"] == ctx[host]["id"]


@then("it should be the same rematch")
def same_rematch(ctx):
    _ok(ctx["resp"])
    assert ctx["game"] == ctx["before"]


@then("there should be no rematch")
def no_rematch(ctx):
    assert db.get_rematch(UUID(ctx["old"])) is None


@then(parsers.parse('"{name}"\'s AI bot should be seated'))
def ai_bot_seated(ctx, name):
    assert ctx["ai_bot"] in _game(ctx)["players"]


@then(parsers.parse('"{name}"\'s AI bot should not be seated'))
def ai_bot_not_seated(ctx, name):
    assert ctx["ai_bot"] not in _game(ctx)["players"]


@then(parsers.parse('"{name}" should have been told {count:d} things'))
def told_things(ctx, name, count):
    assert len(_told(ctx, name)) == count, _told(ctx, name)


@then(parsers.parse('"{name}" should see that "{host}" wants a rematch'))
def sees_rematch(ctx, name, host):
    old = _ok(_send(ctx, name, "GET", f"/v1/games/{ctx['old']}"))
    assert old["rematch"] == {
        "id": ctx["game"],
        "host": ctx[host]["id"],
        "status": "NEW",
        "joined": False,
    }
