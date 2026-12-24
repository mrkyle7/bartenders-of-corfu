"""UI tests for the end screen's rematch button."""

from uuid import UUID

import pytest
from playwright.sync_api import expect

from tests.ui.conftest import _api_get, _api_post


@pytest.fixture
def finished(base_url, new_user, other_user_and_jwt):
    """A game new_user has won against the other user."""
    from app.db import db

    game = _api_post(base_url, "/v1/games", new_user["jwt"], {"seats": 2})["id"]
    _api_post(base_url, f"/v1/games/{game}/join", other_user_and_jwt["jwt"])
    saved = db.get_game(UUID(game))
    saved.game_state.winner = UUID(new_user["user"]["id"])
    db.update_game_state(saved.id, saved.game_state)
    return game


def test_rematch_takes_you_to_a_new_table(page, base_url, finished, other_user_and_jwt):
    page.goto(f"{base_url}/bar?id={finished}")
    button = page.locator('.ending-card [data-k="rematch"]')
    expect(button).to_have_text("Rematch")
    expect(button).to_be_focused()
    button.click()
    expect(page.locator(".seat.is-kept")).to_contain_text(
        f"{other_user_and_jwt['username']}, invited"
    )
    assert finished not in page.url


def test_end_screen_says_someone_wants_a_rematch(
    page, base_url, new_user, finished, other_user_and_jwt
):
    other = other_user_and_jwt["username"]
    page.goto(f"{base_url}/bar?id={finished}")
    expect(page.locator('[data-k="rematch"]')).to_have_text("Rematch")
    again = _api_post(
        base_url, f"/v1/games/{finished}/rematch", other_user_and_jwt["jwt"]
    )["id"]
    # It shows up without reloading
    expect(page.locator("#endingRematch")).to_have_text(f"{other} wants a rematch!")
    button = page.locator('[data-k="rematch"]')
    expect(button).to_have_text(f"Join {other}'s rematch")
    button.click()
    page.wait_for_url(f"**/bar?id={again}")
    page.locator(".display .tok").first.wait_for(state="visible", timeout=10000)
    game = _api_get(base_url, f"/v1/games/{again}", new_user["jwt"])
    assert game["status"] == "STARTED"


def test_rematch_from_the_table_once_the_scores_are_closed(page, base_url, finished):
    page.goto(f"{base_url}/bar?id={finished}")
    page.get_by_role("button", name="Look at the table").click()
    page.locator('.housekeeping [data-k="rematch-table"]').click()
    expect(page.locator("#lobby")).to_be_visible()


def test_a_rematch_that_cannot_be_set_up_says_why(page, base_url, finished):
    page.route(
        "**/rematch",
        lambda route: route.fulfill(status=429, json={"error": "Try tomorrow."}),
    )
    page.goto(f"{base_url}/bar?id={finished}")
    page.locator('.ending-card [data-k="rematch"]').click()
    expect(page.locator(".toast.error")).to_contain_text("Try tomorrow.")
    expect(page.locator('.ending-card [data-k="rematch"]')).to_be_visible()
