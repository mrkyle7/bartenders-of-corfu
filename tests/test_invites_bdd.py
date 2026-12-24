"""BDD tests for inviting friends and choosing how many play
(app/invites.py), through the API."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app import email_sender, presence, push
from app.api import app
from app.db import db
from tests.accounts import register

scenarios("features/invites.feature")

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
