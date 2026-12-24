"""UI tests for inviting friends and choosing how many play: the home page's
number of players and invitations, and the lobby (/bar before the start)."""

from playwright.sync_api import expect

from tests.ui.conftest import _api_get, _api_post


def test_new_game_is_for_the_chosen_number(page, base_url, new_user):
    page.goto(base_url)
    page.locator("#helloUser").wait_for(state="visible")
    page.locator(".seat-picker input[value='2']").check()
    page.click("button[aria-label='Start new game']")
    item = page.locator("#myGameList li[data-game-id]").first
    expect(item).to_contain_text("1/2 players", timeout=10000)


def test_host_invites_a_friend_and_the_game_starts_when_they_join(
    page, base_url, new_user, other_user_and_jwt
):
    game = _api_post(base_url, "/v1/games", new_user["jwt"], {"seats": 2})["id"]
    friend = other_user_and_jwt["username"]
    page.goto(f"{base_url}/bar?id={game}")
    page.locator("#friendName").fill(friend)
    page.locator('[data-k="friend-invite"]').click()
    expect(page.locator(".seat.is-kept")).to_contain_text(f"{friend}, invited")
    # No notifications on: the host is told to send the link
    expect(page.locator(".toast")).to_contain_text("Send them the link")
    # The only free seat is taken, so there's nobody else to invite
    expect(page.locator("#friendName")).to_have_count(0)
    _api_post(base_url, f"/v1/games/{game}/join", other_user_and_jwt["jwt"])
    page.locator(".display .tok").first.wait_for(state="visible", timeout=10000)


def test_inviting_an_unknown_name_says_so(page, base_url, new_user):
    game = _api_post(base_url, "/v1/games", new_user["jwt"], {"seats": 2})["id"]
    page.goto(f"{base_url}/bar?id={game}")
    page.locator("#friendName").fill("no-such-player-here")
    page.locator('[data-k="friend-invite"]').click()
    expect(page.locator(".toast.error")).to_contain_text("no player with that name")
    # What was typed is still there to put right
    expect(page.locator("#friendName")).to_have_value("no-such-player-here")


def test_host_changes_the_number_of_players(page, base_url, new_user):
    game = _api_post(base_url, "/v1/games", new_user["jwt"], {"seats": 4})["id"]
    page.goto(f"{base_url}/bar?id={game}")
    expect(page.locator("#lobby .seat")).to_have_count(4)
    page.locator("#seats-3").check()
    expect(page.locator("#lobby .seat")).to_have_count(3)
    assert _api_get(base_url, f"/v1/games/{game}", new_user["jwt"])["seats"] == 3


def test_invitation_on_the_home_page_takes_you_to_your_seat(
    page, base_url, new_user, other_user_and_jwt
):
    host = other_user_and_jwt
    game = _api_post(base_url, "/v1/games", host["jwt"], {"seats": 3})["id"]
    _api_post(
        base_url,
        f"/v1/games/{game}/invites",
        host["jwt"],
        {"username": new_user["username"]},
    )
    page.goto(base_url)
    item = page.locator(f"[data-invite-id='{game}']")
    expect(item).to_contain_text(f"{host['username']} has kept you a seat")
    expect(page.locator("#notificationBell .notif-badge")).to_have_text("1")
    # Listed once, not again under Join a Game
    expect(page.locator(f"#joinGameList [data-game-id='{game}']")).to_have_count(0)
    item.locator("button", has_text="Take your seat").click()
    page.wait_for_url(f"**/bar?id={game}")
    expect(page.locator("#lobby")).to_contain_text(f"{new_user['username']} (you)")


def test_saying_no_from_the_lobby(page, base_url, new_user, other_user_and_jwt):
    host = other_user_and_jwt
    game = _api_post(base_url, "/v1/games", host["jwt"], {"seats": 2})["id"]
    _api_post(
        base_url,
        f"/v1/games/{game}/invites",
        host["jwt"],
        {"username": new_user["username"]},
    )
    page.goto(f"{base_url}/bar?id={game}")
    expect(page.locator(".lobby-invited")).to_contain_text("has kept you a seat")
    page.locator('[data-k="decline"]').click()
    expect(page.locator(".lobby-invited")).to_have_count(0)
    after = _api_get(base_url, f"/v1/games/{game}", host["jwt"])
    assert after["invites"] == []
