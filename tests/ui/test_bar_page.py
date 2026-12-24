"""UI tests for the Bar Top view (/bar): the game laid out like the real box.

Runs against the live server fixture from conftest.py, alongside the classic
and table views.
"""

import re

import pytest
from playwright.sync_api import expect

from tests.ui.conftest import _api_get, _api_post


def _hand_over_turn(base_url, game_id, jwt, gs):
    """The player whose turn it is pours blind bag draws into their glasses,
    then ends the turn: an order they could reserve keeps it open."""
    take = gs["player_states"][gs["player_turn"]]["take_count"]
    _api_post(
        base_url,
        f"/v1/games/{game_id}/actions/take-ingredients",
        jwt,
        {
            "assignments": [
                {"source": "bag", "disposition": "cup", "cup_index": i % 2}
                for i in range(take)
            ]
        },
    )
    after = _api_get(base_url, f"/v1/games/{game_id}", jwt)["game_state"]
    if after["player_turn"] == gs["player_turn"]:
        _api_post(base_url, f"/v1/games/{game_id}/actions/end-turn", jwt)


def _started_game(base_url, new_user, new_game, other_user_and_jwt):
    _api_post(base_url, f"/v1/games/{new_game}/join", other_user_and_jwt["jwt"])
    _api_post(base_url, f"/v1/games/{new_game}/start", new_user["jwt"])
    return _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])


def test_bar_unauthenticated_redirected_to_login(
    page, base_url, other_user_and_jwt, sign_in_page
):
    """Opening /bar without a session sends the player to sign in, and back."""
    game = _api_post(base_url, "/v1/games", other_user_and_jwt["jwt"])
    page.goto(f"{base_url}/bar?id={game['id']}")
    page.wait_for_url(f"{sign_in_page}?**", timeout=10000)
    assert "bar%3Fid%3D" in page.url


def test_bar_lobby_start_disabled_for_lone_host(page, base_url, new_user, new_game):
    """A lone host sees their stool taken and can't open the bar yet."""
    page.goto(f"{base_url}/bar?id={new_game}")
    lobby = page.locator("#lobby")
    lobby.wait_for(state="visible", timeout=10000)
    assert new_user["username"] in lobby.inner_text()
    assert page.locator("#lobby .seat.is-open").count() == 3
    assert page.locator("#lobby button", has_text="Needs a second player").is_disabled()


def test_lobby_invite_link_copies(page, base_url, new_user, new_game):
    """The lobby offers the game's link to copy and share."""
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(f"{base_url}/bar?id={new_game}")
    link = page.locator("#inviteLink")
    link.wait_for(state="visible", timeout=10000)
    assert link.input_value().endswith(f"/bar?id={new_game}")
    page.locator(".invite-copy").click()
    page.locator(".invite-copy", has_text="Copied!").wait_for(timeout=5000)
    assert page.evaluate("navigator.clipboard.readText()") == link.input_value()


def test_bar_lobby_start_lays_out_the_table(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Opening the bar from the lobby lays out cards, bag, display and mats."""
    _api_post(base_url, f"/v1/games/{new_game}/join", other_user_and_jwt["jwt"])
    page.goto(f"{base_url}/bar?id={new_game}")
    start = page.locator("#lobby button", has_text="Open the bar")
    start.wait_for(state="visible", timeout=10000)
    start.click()
    page.locator(".display .tok").first.wait_for(state="visible", timeout=10000)
    assert page.locator(".display .tok").count() == 5
    assert page.locator(".bag").is_visible()
    # Three orders and five ability cards (karaoke songs among them); no
    # karaoke row
    assert page.locator(".market .card-row").count() == 2
    assert page.locator(".market .row-cards .card").count() == 8
    assert page.locator(".market .card-row.is-abilities .row-cards .card").count() == 5
    assert page.locator(".market .card-row.is-karaoke").count() == 0
    assert page.locator(".market .row-cards .kind-order").count() == 3
    # Both mats are on show, each with two glasses of five spaces
    assert page.locator(".mat").count() == 2
    assert page.locator(".mat.is-mine .glass").count() == 2
    glass = page.locator(".mat.is-mine .glass").first
    assert glass.locator(".glass-body > .slot").count() == 5
    # Two spaces at the top, always on show, marked for specials only
    specials = glass.locator(".glass-specials")
    assert specials.is_visible()
    assert specials.locator(".slot.is-empty").count() == 2
    assert "specials only" in specials.inner_text().lower()
    # A fresh bladder: eight open spaces, four toilet tokens in reserve
    assert page.locator(".mat.is-mine .bladder-slots .slot.is-empty").count() == 8
    assert page.locator(".mat.is-mine .loo-reserve .loo").count() == 4
    # The score track is on the table; the drinks menu opens from the turn bar
    assert page.locator(".score-track .score-cell").count() == 41
    page.locator('[data-k="open-menu"]').click()
    page.locator("#sheet .menu .menu-item").first.wait_for(
        state="visible", timeout=5000
    )
    assert page.locator("#sheet .menu .menu-item").count() == 9


def test_bar_take_from_display_into_a_glass(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """On your turn, tokens go from the display to your hand, then into a glass."""
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    gs = game["game_state"]
    me = new_user["user"]["id"]
    if gs["player_turn"] != me:
        # The other player goes first: they pour blind bag draws into
        # their glasses, which passes the turn over.
        other = other_user_and_jwt
        _hand_over_turn(base_url, new_game, other["jwt"], gs)
        gs = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["game_state"]
    assert gs["player_turn"] == me

    gs = _leave_one_to_take(base_url, new_user, new_game, gs)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    display = gs["open_display"]
    # Pick up the first spirit or mixer (specials roll instead of pouring)
    slot = next(i for i, name in enumerate(display) if name != "SPECIAL")
    page.locator(f'[data-k="disp-{slot}"]').click()
    hand = page.locator(".hand .tok")
    assert hand.count() == 1
    page.locator(".mat.is-mine button.glass").first.click()
    assert page.locator(".mat.is-mine .glass .tok.is-placed").count() == 1
    page.locator('[data-k="done-placing"]').click()
    # The token lands in glass 1 on the server
    page.wait_for_function(
        "() => !document.querySelector('.mat.is-mine .glass .tok.is-placed')"
        " && document.querySelector('.mat.is-mine .glass').querySelectorAll('.tok').length === 1",
        timeout=10000,
    )
    after = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["game_state"]
    assert after["player_states"][me]["cups"][0]["ingredients"] == [display[slot]]
    # That finished the take: the main action is spent, and the turn waits
    # because an order could still be reserved
    assert after["main_action_taken_this_turn"]
    assert after["player_turn"] == me


def test_bar_everyone_mat_on_show(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Other players' mats are laid out in full, not tucked away."""
    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    theirs = page.locator(".mat.is-theirs")
    theirs.wait_for(state="visible", timeout=10000)
    assert theirs.locator(".glass").count() == 2
    assert theirs.locator(".bladder-slots .slot").count() == 8
    assert theirs.locator(".drunk-step").count() == 7
    # They sit under your mat, and one mat shows who went first
    assert page.evaluate(
        "document.querySelector('.mat.is-mine')"
        ".compareDocumentPosition(document.querySelector('.mat.is-theirs'))"
        " & Node.DOCUMENT_POSITION_FOLLOWING"
    )
    assert page.locator(".mat .mat-first").count() == 1
    assert page.locator(".mat .mat-first").inner_text() == "Starting player"
    assert page.locator(".overview-player .ov-first").count() == 1


def test_old_game_links_open_the_bar(page, base_url, new_user, new_game):
    """Old /game links (and invites) open the same game on the bar top."""
    page.goto(f"{base_url}/game?id={new_game}")
    page.wait_for_url(re.compile(r".*/bar\?id=.*"), timeout=10000)
    page.locator("#lobby").wait_for(state="visible", timeout=10000)


def test_bar_rules_and_actions_are_on_show(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """The rule book opens from the turn bar, and on your turn the bar says
    what your main action can be and lists only free actions you can use."""
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator('[data-k="open-rules"]').click(timeout=10000)
    page.locator("#sheet .rulebook").wait_for(state="visible", timeout=10000)
    assert page.locator("#sheet .rulebook .rule-part").count() >= 6
    assert "40" in page.locator("#sheet .rulebook").inner_text()
    page.keyboard.press("Escape")
    page.locator("#sheet").wait_for(state="hidden", timeout=5000)
    if game["game_state"]["player_turn"] == new_user["user"]["id"]:
        bar = page.locator("#turnbar")
        assert "sell, drink a glass or wee" in bar.inner_text()
        # A fresh player (sober, empty bladder) can only reserve an order
        strip = page.locator(".action-strip .act")
        assert strip.all_inner_texts() == ["Reserve an order"]
        assert "Needs drunk" not in bar.inner_text()


def test_bar_drinks_menu_shows_everyones_glasses(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """The drinks menu opens from the turn bar with every player's glasses
    kept in view at its top, yours first, and the specials tray is on the
    table. The header gives an overview of every player."""
    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".specials-tray").wait_for(state="visible", timeout=10000)
    overview = page.locator(".topline .overview-player")
    assert overview.count() == 2
    assert other_user_and_jwt["username"] in page.locator(".topline").inner_text()
    assert page.locator(".menu").count() == 0  # not on the table all the time
    page.locator('[data-k="open-menu"]').click()
    sheet = page.locator("#sheet")
    sheet.locator(".menu").wait_for(state="visible", timeout=5000)
    rows = sheet.locator(".sheet-glass")
    assert rows.count() == 2
    assert rows.first.locator(".sheet-glass-name").inner_text() == "You"
    assert other_user_and_jwt["username"] in rows.nth(1).inner_text()
    assert sheet.locator(".sheet-glass-toks").count() == 4
    assert "Mojito" in sheet.inner_text()
    page.locator('[data-k="sheet-close"]').click()
    sheet.wait_for(state="hidden", timeout=5000)


def test_bar_host_can_call_off_a_game_in_its_lobby(page, base_url, new_user, new_game):
    """The host can call off a game before it starts, after confirming."""
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator('#lobby [data-k="call-off"]').click(timeout=10000)
    page.locator(".leave-confirm").wait_for(state="visible", timeout=5000)
    page.locator('[data-k="leave-yes"]').click()
    page.locator("#lobby", has_text="This game was called off").wait_for(timeout=10000)
    assert _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["status"] == (
        "ENDED"
    )


def test_bar_players_can_leave_a_game_with_people(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """In a game with people, everyone playing (host included) can leave, and
    the host can also call it off; asking first works on anyone's turn."""
    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator('[data-k="leave"]').wait_for(state="visible", timeout=10000)
    assert page.locator('[data-k="call-off"]').is_visible()
    page.locator('[data-k="leave"]').click()
    page.wait_for_timeout(2500)  # a poll must not close the question
    assert page.locator(".leave-confirm").is_visible()
    page.locator('[data-k="leave-yes"]').click()
    page.locator('[data-k="leave"]').wait_for(state="detached", timeout=10000)
    state = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])
    me = new_user["user"]["id"]
    assert state["game_state"]["player_states"][me]["status"] == "quit"


def _take_blind(base_url, game_id, player, disposition):
    """Take a full turn's ingredients blind from the bag and end the turn."""
    gs = _api_get(base_url, f"/v1/games/{game_id}", player["jwt"])["game_state"]
    take = gs["player_states"][player["user"]["id"]]["take_count"]
    assignments = [
        {"source": "bag", "disposition": disposition, "cup_index": i % 2}
        if disposition == "cup"
        else {"source": "bag", "disposition": disposition}
        for i in range(take)
    ]
    _api_post(
        base_url,
        f"/v1/games/{game_id}/actions/take-ingredients",
        player["jwt"],
        {"assignments": assignments},
    )
    # A free action it opened up (drunk enough to clear a row) holds the turn
    gs = _api_get(base_url, f"/v1/games/{game_id}", player["jwt"])["game_state"]
    if gs["player_turn"] == player["user"]["id"]:
        _api_post(base_url, f"/v1/games/{game_id}/actions/end-turn", player["jwt"])


def test_bar_recap_says_what_happened_since_your_turn(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """As your turn starts, a panel says what the others did since your last
    one and what it changed; their mats say so too until you move. It opens
    once a turn, and the turn bar opens it again. Your first turn, with
    nobody gone before you, has nothing to tell."""
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    me = new_user["user"]["id"]
    other = other_user_and_jwt
    sheet = page.locator("#sheet")
    if game["game_state"]["player_turn"] == me:
        page.goto(f"{base_url}/bar?id={new_game}")
        page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
        page.wait_for_timeout(500)
        assert sheet.is_hidden()
        assert page.locator('[data-k="open-recap"]').count() == 0
        _take_blind(base_url, new_game, new_user, "cup")
    _take_blind(base_url, new_game, other, "drink")
    state = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])
    assert state["game_state"]["player_turn"] == me

    page.goto(f"{base_url}/bar?id={new_game}")
    sheet.locator(".recap").wait_for(state="visible", timeout=10000)
    text = sheet.inner_text()
    assert f"{other['username']}’s turn" in text
    assert "drank" in text
    assert "What changed" in text
    page.locator('[data-k="recap-close"]').click()
    sheet.wait_for(state="hidden", timeout=5000)
    note = page.locator(".mat.is-theirs .mat-recap")
    assert note.is_visible()
    assert "drunk" in note.inner_text() or "bladder" in note.inner_text()

    page.locator('[data-k="open-recap"]').click()
    sheet.locator(".recap").wait_for(state="visible", timeout=5000)
    page.keyboard.press("Escape")
    sheet.wait_for(state="hidden", timeout=5000)
    # Seen this turn: it doesn't open again by itself
    page.reload()
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    page.wait_for_timeout(1000)
    assert sheet.is_hidden()
    assert page.locator('[data-k="open-recap"]').is_visible()


@pytest.mark.parametrize(("username", "reminded"), [("Dan", True), ("Daniel", False)])
def test_bar_recap_reminds_dan_there_is_more_than_cocktails(
    page, base_url, new_user, new_game, other_user_and_jwt, username, reminded
):
    """Dan's turn summary tells him he may make other things than cocktails.
    Nobody else's does, however close their name."""

    def signed_in_as(route):
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "username": username})

    page.route("**/userDetails", signed_in_as)
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    if game["game_state"]["player_turn"] == new_user["user"]["id"]:
        _take_blind(base_url, new_game, new_user, "cup")
    _take_blind(base_url, new_game, other_user_and_jwt, "drink")

    page.goto(f"{base_url}/bar?id={new_game}")
    recap = page.locator("#sheet .recap")
    recap.wait_for(state="visible", timeout=10000)
    reminder = "Note: you are allowed to make other things than cocktails!"
    assert (reminder in recap.inner_text()) is reminded


def test_bar_picking_up_keeps_the_page_still_and_your_hand_in_view(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """With the drinks menu open, picking a token off the display brings your
    hand into view, and putting it back doesn't throw the page around."""
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    if game["game_state"]["player_turn"] != new_user["user"]["id"]:
        _take_blind(base_url, new_game, other_user_and_jwt, "cup")
    page.set_viewport_size({"width": 1440, "height": 800})
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    if page.locator("#sheet").is_visible():
        page.locator('[data-k="sheet-close"]').click()
    page.locator('[data-k="open-menu"]').click()
    display = game["game_state"]["open_display"]
    slot = next(i for i, name in enumerate(display) if name != "SPECIAL")
    token = page.locator(f'[data-k="disp-{slot}"]')
    token.scroll_into_view_if_needed()
    box = token.bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.locator(".hand .tok").wait_for(state="visible", timeout=5000)
    page.wait_for_timeout(800)  # the scroll to your hand is smooth
    hand = page.locator(".mat.is-mine .hand").bounding_box()
    assert 0 <= hand["y"] < 800
    # Touch it in your hand: the page stays put
    before = page.evaluate("window.scrollY")
    held = page.locator(".hand .tok").first.bounding_box()
    page.mouse.click(held["x"] + held["width"] / 2, held["y"] + held["height"] / 2)
    page.wait_for_timeout(500)
    assert abs(page.evaluate("window.scrollY") - before) <= 2


# ---------------------------------------------------------------------------
# A fixed-size table, zoomed to fit, with animated moves
# ---------------------------------------------------------------------------


def _my_turn(base_url, new_user, new_game, other_user_and_jwt):
    """Start a two-player game and hand the turn to new_user."""
    game = _started_game(base_url, new_user, new_game, other_user_and_jwt)
    gs = game["game_state"]
    if gs["player_turn"] != new_user["user"]["id"]:
        _hand_over_turn(base_url, new_game, other_user_and_jwt["jwt"], gs)
        gs = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["game_state"]
    assert gs["player_turn"] == new_user["user"]["id"]
    return gs


def _leave_one_to_take(base_url, new_user, new_game, gs, first="cup"):
    """Take all but one of this turn's ingredients blind from the bag (the
    first one drunk if first="drink", the rest into glass 2), so one more
    from the display finishes the take."""
    take = gs["player_states"][new_user["user"]["id"]]["take_count"]
    assignments = [
        {"source": "bag", "disposition": "cup", "cup_index": 1} for _ in range(take - 1)
    ]
    if first == "drink":
        assignments[0] = {"source": "bag", "disposition": "drink"}
    _api_post(
        base_url,
        f"/v1/games/{new_game}/actions/take-ingredients",
        new_user["jwt"],
        {"assignments": assignments},
    )
    return _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["game_state"]


_WATCH_BAG = """() => {
    window.flownOff = 0;
    window.toBag = 0;
    new MutationObserver((records) => {
        for (const r of records) for (const n of r.addedNodes) {
            if (n.classList?.contains('tok') && r.target.classList.contains('motion-layer')) {
                window.flownOff += 1;
                if (n.dataset.dest === 'bag') window.toBag += 1;
            }
        }
    }).observe(document.body, { childList: true, subtree: true });
}"""


def _live_zoom(page):
    return float(
        page.evaluate(
            "getComputedStyle(document.body).getPropertyValue('--live-zoom') || '0'"
        )
    )


def test_bar_table_is_fixed_size_by_default(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """The table is always drawn at a fixed size and fitted to the screen,
    with no zoom buttons and no button to switch it off."""
    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".table").first.wait_for(state="visible", timeout=10000)
    assert _live_zoom(page) > 0
    assert "live-wide" in page.evaluate("document.body.className")
    assert page.locator('[data-k="live-view"]').count() == 0
    assert page.locator(".zoomer, [data-k^='zoom-']").count() == 0


def test_bar_undo_prompt_names_the_move(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Asking to take back a move: the others are asked about that move."""
    _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    _api_post(
        base_url,
        f"/v1/games/{new_game}/actions/draw-from-bag",
        new_user["jwt"],
        {"count": 1},
    )
    _api_post(base_url, f"/v1/games/{new_game}/undo", new_user["jwt"], {})
    page.goto(f"{base_url}/bar?id={new_game}")
    prompt = page.get_by_role("group", name="Undo request")
    prompt.wait_for(state="visible", timeout=10000)
    # It says "the last move" until the history has loaded, then names it.
    expect(prompt).to_contain_text("asked to take back:", timeout=10000)
    expect(prompt).to_contain_text("drew 1 from the bag")


def test_bar_live_view_animates_a_pick_up(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """A token picked off the display flies into your hand, and the move
    still goes through."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    gs = _leave_one_to_take(base_url, new_user, new_game, gs)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    slot = next(i for i, name in enumerate(gs["open_display"]) if name != "SPECIAL")

    page.locator(f'[data-k="disp-{slot}"]').click()
    page.wait_for_function(
        "document.querySelector('.hand .tok.is-flying') !== null", timeout=2000
    )
    page.locator(".mat.is-mine button.glass").first.click()
    page.locator('[data-k="done-placing"]').click()
    page.wait_for_function(
        "() => !document.querySelector('.mat.is-mine .glass .tok.is-placed')"
        " && document.querySelector('.mat.is-mine .glass').querySelectorAll('.tok').length === 1",
        timeout=10000,
    )
    # Nothing is left mid-flight once the moves have played out
    page.wait_for_function(
        "document.querySelectorAll('.is-flying, .motion-layer > *').length === 0",
        timeout=5000,
    )


def test_bar_placing_in_a_glass_sends_nothing_to_the_bag(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Putting a token into a glass, and sending the take, flies it from the
    hand to the glass: nothing flies back into the bag."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    gs = _leave_one_to_take(base_url, new_user, new_game, gs)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    display = gs["open_display"]
    plain = [i for i, name in enumerate(display) if name != "SPECIAL"]
    # Of two alike on the display, take the first: the other must stay put
    slot = next((i for i in plain if display.count(display[i]) > 1), plain[0])
    # Tokens leaving the table fly off on the motion layer
    page.evaluate(
        """() => {
            window.flownOff = 0;
            new MutationObserver((records) => {
                for (const r of records) for (const n of r.addedNodes) {
                    if (n.classList?.contains('tok') && r.target.classList.contains('motion-layer')) window.flownOff += 1;
                }
            }).observe(document.body, { childList: true, subtree: true });
        }"""
    )
    page.locator(f'[data-k="disp-{slot}"]').click()
    page.locator(".mat.is-mine button.glass").first.click()
    page.locator('[data-k="done-placing"]').click()
    page.wait_for_function(
        "() => !document.querySelector('.mat.is-mine .glass .tok.is-placed')"
        " && document.querySelector('.mat.is-mine .glass').querySelectorAll('.tok').length === 1",
        timeout=10000,
    )
    page.wait_for_timeout(300)
    assert page.evaluate("window.flownOff") == 0


def test_bar_live_view_stays_still_with_reduced_motion(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Players who ask for reduced motion get the live table without the
    flying pieces."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    assert _live_zoom(page) > 0
    slot = next(i for i, name in enumerate(gs["open_display"]) if name != "SPECIAL")

    page.locator(f'[data-k="disp-{slot}"]').click()
    assert page.locator(".hand .tok").count() == 1
    assert page.locator(".is-flying, .motion-layer > *").count() == 0


def test_bar_done_placing_waits_for_the_whole_take(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Done placing stays off until every ingredient this turn is taken and
    placed; one token from the display isn't the whole take."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    take = gs["player_states"][new_user["user"]["id"]]["take_count"]
    assert take > 1
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    plain = [i for i, n in enumerate(gs["open_display"]) if n != "SPECIAL"]

    page.locator(f'[data-k="disp-{plain[0]}"]').click()
    page.locator(".mat.is-mine button.glass").first.click()
    done = page.locator('[data-k="done-placing"]')
    assert done.is_disabled()
    assert "more ingredient" in page.locator(".hand .hand-note").inner_text()

    for slot in plain[1:take]:
        page.locator(f'[data-k="disp-{slot}"]').click()
        page.locator(".mat.is-mine button.glass").first.click()
    assert done.is_enabled()
    done.click()
    # The take is done; an order could still be reserved, so end the turn
    page.locator('[data-k="end-turn"]').click(timeout=10000)
    page.locator(".turnbar.tone-you").wait_for(state="detached", timeout=10000)


def test_bar_taken_this_turn_is_marked(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Part way through a take, what has already gone down is marked: the
    drink at your mouth and in your bladder, and the tokens in your glass."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    take = gs["player_states"][new_user["user"]["id"]]["take_count"]
    _leave_one_to_take(base_url, new_user, new_game, gs, first="drink")
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)

    mat = page.locator(".mat.is-mine")
    assert mat.locator(".mouth-tokens .tok.is-fresh").count() == 1
    assert mat.locator(".bladder-slots .tok.is-fresh").count() == 1
    assert mat.locator(".glass .tok.is-fresh").count() == take - 2
    assert mat.locator(".mouth-hint").is_visible()
    assert "taken this turn" in mat.locator(
        ".bladder-slots .tok.is-fresh"
    ).get_attribute("aria-label")


def test_bar_drinking_sends_nothing_to_the_bag(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """A token drunk goes to your bladder, not the bag: only selling and
    weeing put tokens back in the bag."""
    gs = _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    gs = _leave_one_to_take(base_url, new_user, new_game, gs)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)
    page.evaluate(_WATCH_BAG)
    # Drink a mixer if there is one: one mixer pays for no card, so the turn
    # ends with the take. (One spirit can pay for its Store card, which keeps
    # the turn open for the claim.)
    display = gs["open_display"]
    plain = [i for i, n in enumerate(display) if n != "SPECIAL"]
    mixers = [i for i in plain if display[i] in ("COLA", "SODA", "TONIC", "CRANBERRY")]
    slot = (mixers or plain)[0]

    page.locator(f'[data-k="disp-{slot}"]').click()
    page.locator('[data-k="mouth"]').click()
    page.locator('[data-k="done-placing"]').click()
    end_turn = page.locator('[data-k="end-turn"]')
    end_turn.or_(page.locator(".turnbar:not(.tone-you)")).first.wait_for(timeout=10000)
    if end_turn.count():
        end_turn.click()  # a claim is still open: give it up
    page.locator(".turnbar.tone-you").wait_for(state="detached", timeout=10000)
    page.wait_for_timeout(300)
    assert page.evaluate("window.toBag") == 0
    assert page.locator(".mat.is-mine .bladder-slots .tok").count() == 1


def test_bar_draw_again_puts_down_the_last_draw(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """With a blind draw placed and more to take, drawing again sends what
    you placed first, then draws; without placing it you can't draw."""
    _my_turn(base_url, new_user, new_game, other_user_and_jwt)
    page.goto(f"{base_url}/bar?id={new_game}")
    page.locator(".turnbar.tone-you").wait_for(state="visible", timeout=10000)

    page.locator('[data-k="draw-1"]').click()
    page.locator(".hand .tok").first.wait_for(state="visible", timeout=10000)
    assert page.locator('[data-k="draw-1"]').count() == 0
    page.locator(".mat.is-mine button.glass").first.click()
    page.locator('[data-k="draw-1"]').click()
    page.locator(".mat.is-mine .glass .tok.is-fresh").wait_for(timeout=10000)
    after = _api_get(base_url, f"/v1/games/{new_game}", new_user["jwt"])["game_state"]
    assert after["ingredients_taken_this_turn"] == 1
    assert len(after["bag_draw_pending"]) == 1


def _set_state(game_id, patch):
    """Change the stored game state directly (the test server shares the db)."""
    from uuid import UUID

    from app.db import db

    game = db.get_game(UUID(game_id))
    patch(game.game_state)
    db.update_game_state(UUID(game_id), game.game_state)


def test_bar_win_screen_says_karaoke_and_who_was_out(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """A karaoke win says so, and a player who went to hospital is marked out."""
    from uuid import UUID

    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    me = UUID(new_user["user"]["id"])
    other = UUID(other_user_and_jwt["user"]["id"])

    def patch(gs):
        gs.player_states[me].karaoke_cards_claimed = 3
        gs.player_states[other].status = "hospitalised"
        gs.player_states[other].points = 31
        gs.winner = me

    _set_state(new_game, patch)
    page.goto(f"{base_url}/bar?id={new_game}")
    card = page.locator(".ending-card")
    card.wait_for(state="visible", timeout=10000)
    text = card.inner_text()
    assert "You won!" in text
    assert "sang three karaoke songs" in text
    assert "Sang 3 songs" in text
    assert "Out: went to hospital" in text


def test_bar_win_screen_says_last_one_standing(
    page, base_url, new_user, new_game, other_user_and_jwt
):
    """Everyone else gone: the win screen says last one standing."""
    _started_game(base_url, new_user, new_game, other_user_and_jwt)
    _api_post(base_url, f"/v1/games/{new_game}/actions/quit", other_user_and_jwt["jwt"])
    page.goto(f"{base_url}/bar?id={new_game}")
    card = page.locator(".ending-card")
    card.wait_for(state="visible", timeout=10000)
    text = card.inner_text()
    assert "Last one standing" in text
    assert "Left the game" in text
    assert "karaoke" not in text
