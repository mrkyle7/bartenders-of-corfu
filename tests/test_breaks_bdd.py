"""BDD tests for break reminder settings (app/breaks.py), through the API."""

from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from app.api import app
from tests.test_family_bdd import _get, _player, _post

scenarios("features/breaks.feature")

_client = TestClient(app)


@given(parsers.parse('a parent "{parent}" and a child "{child}"'), target_fixture="ctx")
def parent_and_child(parent, child):
    return {parent: _player(parent), child: _player(child), "resp": None}


@given(parsers.parse('another player "{name}"'))
def another_player(ctx, name):
    ctx[name] = _player(name)


@given(parsers.parse('"{child}" is "{parent}"\'s child'))
def linked(ctx, child, parent):
    assert (
        _post(ctx, parent, "/v1/family/ask", {"email": ctx[child]["email"]}).status_code
        == 200
    )
    assert (
        _post(
            ctx,
            child,
            "/v1/family/answer",
            {"parent": ctx[parent]["id"], "allow": True},
        ).status_code
        == 200
    )


@when(
    parsers.parse(
        '"{name}" sets {pronoun} own reminders to {minutes:d} minutes of play'
    )
)
def set_own(ctx, name, pronoun, minutes):
    _post(ctx, name, "/v1/breaks", {"play": minutes})


@when(
    parsers.parse(
        '"{parent}" sets "{child}"\'s reminders to {minutes:d} minutes of play'
        " that he can't dismiss"
    )
)
def set_child(ctx, parent, child, minutes):
    _post(
        ctx,
        parent,
        "/v1/family/breaks",
        {"id": ctx[child]["id"], "play": minutes, "canDismiss": False},
    )


@when(parsers.parse('"{name}" turns his countdown clock on'))
def clock_on(ctx, name):
    _post(ctx, name, "/v1/breaks", {"clock": True})


@when("someone signed out asks for their reminders")
def signed_out(ctx):
    ctx["resp"] = TestClient(app).get("/v1/breaks")


@then(parsers.parse("the response status should be {status:d}"))
def status_is(ctx, status):
    assert ctx["resp"].status_code == status, ctx["resp"].text


@then(
    parsers.parse(
        '"{name}"\'s reminders are on, after 30 minutes, with 5 minute breaks and snoozes'
    )
)
def defaults(ctx, name):
    got = _get(ctx, name, "/v1/breaks").json()
    assert got["enabled"] is True
    assert (got["play"], got["break"], got["snooze"]) == (30, 5, 5)
    assert got["canDismiss"] is True and got["managed"] is False


@then(parsers.parse('"{name}"\'s reminders come after {minutes:d} minutes'))
def comes_after(ctx, name, minutes):
    assert _get(ctx, name, "/v1/breaks").json()["play"] == minutes


@then(parsers.parse('"{name}" can\'t dismiss his reminders'))
def cannot_dismiss(ctx, name):
    got = _get(ctx, name, "/v1/breaks").json()
    assert got["canDismiss"] is False and got["managed"] is True


@then(
    parsers.parse(
        '"{parent}" sees "{child}"\'s reminders come after {minutes:d} minutes'
    )
)
def parent_sees(ctx, parent, child, minutes):
    kids = _get(ctx, parent, "/v1/family").json()["children"]
    assert [k["breaks"]["play"] for k in kids if k["id"] == ctx[child]["id"]] == [
        minutes
    ]


@then(parsers.parse('"{name}"\'s countdown clock is {state}'))
def clock_is(ctx, name, state):
    assert _get(ctx, name, "/v1/breaks").json()["clock"] is (state == "on")
