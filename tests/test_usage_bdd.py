"""BDD tests for the usage tracker (app/usage.py), through the API."""

import re
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app import admin_unlock
from app.api import app
from app.db import db
from tests.test_family_bdd import _get, _player, _post

scenarios("features/usage.feature")

_client = TestClient(app)


def _usage(cookies, headers=None):
    return _client.get("/v1/admin/usage?days=1", cookies=cookies, headers=headers or {})


def _unlocked(ctx, name) -> dict:
    """An admin's cookies, once they've used the link to the usage page."""
    if "unlock" not in ctx:
        with patch("app.email_sender.send_email", return_value=True) as send:
            assert (
                _post(ctx, name, "/v1/admin/unlock", {"page": "usage"}).status_code
                == 202
            )
        link = re.search(
            r"https://cheetahmoongames\.com/admin/usage#unlock=([\w\-]+)",
            send.call_args.args[4],
        )
        resp = _post(ctx, name, "/v1/admin/unlock/confirm", {"token": link.group(1)})
        assert resp.status_code == 200, resp.text
        ctx["unlock"] = resp.cookies[admin_unlock.COOKIE_NAME]
        _client.cookies.clear()
    return {
        "userjwt": ctx[name]["cookie"],
        admin_unlock.COOKIE_NAME: ctx["unlock"],
    }


@given(
    parsers.parse('an admin "{admin}" and a player "{player}"'), target_fixture="ctx"
)
def admin_and_player(admin, player):
    ctx = {admin: _player(admin), player: _player(player), "resp": None}
    _client.cookies.clear()
    db.supabase.table("users").update({"is_admin": True}).eq(
        "id", ctx[admin]["id"]
    ).execute()
    return ctx


@when(
    parsers.parse(
        '"{name}" plays "{game}" for {seconds:d} seconds, ending {ago:d} seconds ago'
    )
)
def plays(ctx, name, game, seconds, ago):
    _post(
        ctx,
        name,
        "/v1/usage",
        {"game": game, "seconds": seconds, "since": seconds + ago, "until": ago},
    )


@when(parsers.parse('"{name}" asks to see usage'))
@when(parsers.parse('"{name}" asks to see usage without unlocking the browser'))
def asks(ctx, name):
    ctx["resp"] = _get(ctx, name, "/v1/admin/usage")


@when(parsers.parse('another game\'s page asks to see usage as "{name}"'))
def another_page(ctx, name):
    ctx["resp"] = _usage(
        _unlocked(ctx, name), {"Origin": "https://snap.cheetahmoongames.com"}
    )


@when("someone signed out asks to see usage")
def signed_out_asks(ctx):
    ctx["resp"] = TestClient(app).get("/v1/admin/usage")


@when("someone signed out asks which games are popular")
def signed_out_asks_popular(ctx):
    ctx["resp"] = TestClient(app).get("/v1/usage/popular")


@then(parsers.parse('"{first}" is more popular than "{second}" this week and month'))
def more_popular(ctx, first, second):
    for games in ctx["resp"].json().values():
        assert games.index(first) < games.index(second)


@then("the answer is only the names of games")
def only_names(ctx):
    got = ctx["resp"].json()
    assert set(got) == {"week", "month"}
    for games in got.values():
        assert all(re.fullmatch(r"[a-z0-9-]+", game) for game in games)


@when(parsers.parse('someone signed out plays "{game}"'))
def signed_out_plays(ctx, game):
    ctx["resp"] = TestClient(app).post(
        "/v1/usage", json={"game": game, "seconds": 60, "since": 60}
    )


@when(parsers.parse('"{name}"\'s account is deleted'))
def account_deleted(ctx, name):
    assert db.delete_user(UUID(ctx[name]["id"]))


@then(parsers.parse("the response status should be {status:d}"))
def status_is(ctx, status):
    assert ctx["resp"].status_code == status, ctx["resp"].text


def _sittings(ctx, admin, player, game):
    resp = _usage(_unlocked(ctx, admin))
    assert resp.status_code == 200, resp.text
    got = resp.json()
    names = [p["name"] for p in got["players"]]
    return [
        s
        for s in got["sessions"]
        if names[s[0]] == ctx[player]["username"] and s[1] == game
    ]


@then(
    parsers.re(
        r'"(?P<admin>\w+)" sees "(?P<player>\w+)" played "(?P<game>[\w-]+)" in '
        r"(?P<count>\d+) sittings? for (?P<about>about )?(?P<seconds>\d+) seconds"
    )
)
def sees(ctx, admin, player, game, count, about, seconds):
    sittings = _sittings(ctx, admin, player, game)
    assert len(sittings) == int(count)
    total = sum(s[4] for s in sittings)
    # The second tab's report arrives a moment after the first.
    slack = 5 if about else 0
    assert int(seconds) <= total <= int(seconds) + slack


@then(parsers.parse('nothing "{name}" played is kept'))
def nothing_kept(ctx, name):
    rows = (
        db.supabase.table("play_sessions")
        .select("id")
        .eq("user_id", ctx[name]["id"])
        .execute()
    )
    assert rows.data == []
