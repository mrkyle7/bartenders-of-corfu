"""What an AI agent can learn from the MCP surface: rules text, card costs,
sell and wee results, error messages and mid-take valid actions."""

from datetime import datetime
import uuid

import pytest

from app.actions import claim_card, go_for_a_wee, sell_cup, take_ingredients
from app.card import Card
from app.card_text import cost_text
from app.game import Game, GameException, Status
from app.GameState import GameState
from app.Ingredient import Ingredient
from app.mcp_rules import AGENT_RULES
from app.mcp_server import table_view
from app.PlayerState import Cup
from app.valid_actions_view import valid_actions_view


def _game() -> GameState:
    return GameState.start_game([uuid.uuid4() for _ in range(2)])


def _me(gs):
    return gs.player_turn, gs.player_states[gs.player_turn]


def _ability(gs, card):
    row = next(r for r in gs.card_rows if r.position == 3)
    row.cards[0] = card


def test_card_costs_say_exactly_what_the_bladder_needs():
    soda = {"card_type": "refresher", "mixer_type": "SODA"}
    assert "2 of the same mixer" in cost_text(soda) and "SODA" in cost_text(soda)
    karaoke = {"card_type": "karaoke", "spirit_type": "WHISKEY"}
    assert cost_text(karaoke) == "2 WHISKEY in your bladder and drunk level 3+"


def test_table_view_adds_cost_and_effect_text_to_cards_but_not_orders():
    view = table_view(
        {
            "card_rows": [
                {
                    "cards": [
                        {"card_type": "store", "spirit_type": "GIN"},
                        {"card_type": "order", "name": "x"},
                    ]
                }
            ],
            "player_states": {"p": {"cards": [{"card_type": "ice"}]}},
        }
    )
    store, order = view["card_rows"][0]["cards"]
    assert store["cost_text"] == "1 GIN in your bladder"
    assert "ALL GIN" in store["effect_text"]
    assert "cost_text" not in order
    assert (
        "stays in your bladder" in view["player_states"]["p"]["cards"][0]["effect_text"]
    )


def test_get_rules_text_covers_the_hidden_rules():
    for needle in (
        "SAME mixer",
        "+2 points",
        "minimum is 4",
        "Only a Store card moves",
        "mixers/lemon/sugar do **not** sober",
        "never in the middle of a",
        "3 + your drunk level",
        "not refilled during your",
        "Order bonuses do **not** need a reservation",
        "**No triples:**",
        "only for being\n  full",
    ):
        assert needle in AGENT_RULES


def test_sell_result_itemises_base_specialist_and_order_points():
    gs = _game()
    pid, ps = _me(gs)
    orders = next(r for r in gs.card_rows if r.position == 2)
    orders.cards = []
    ps.cards.append({"id": "s", "card_type": "specialist", "spirit_type": "VODKA"})
    ps.cups[0] = Cup(ingredients=[Ingredient.VODKA] * 2 + [Ingredient.COLA])
    ps.cups[1] = Cup(ingredients=[Ingredient.RUM, Ingredient.COLA])
    _, p = sell_cup(gs, pid, 0, [])
    assert (p["base_points"], p["specialist_bonus"], p["order_bonus"]) == (3, 2, 0)
    assert p["points_earned"] == 5
    _, both = sell_cup(gs, pid, 0, [], additional_cups=[{"cup_index": 1}])
    assert both["base_points"] == 3 + 1 and both["specialist_bonus"] == 2
    assert both["sold_cups"][1]["specialist_bonus"] == 0
    assert both["points_earned"] == 6


def test_specialist_bonus_applies_to_singles_but_not_cocktails():
    gs = _game()
    pid, ps = _me(gs)
    ps.cards.append({"id": "s", "card_type": "specialist", "spirit_type": "RUM"})
    ps.cups[0] = Cup(ingredients=[Ingredient.RUM, Ingredient.COLA])
    _, p = sell_cup(gs, pid, 0, [])
    assert p["specialist_bonus"] == 2


def test_wee_reports_the_new_capacity():
    gs = _game()
    pid, ps = _me(gs)
    ps.bladder = [Ingredient.GIN]
    _, p = go_for_a_wee(gs, pid)
    assert p["bladder_capacity"] == 7 and p["toilet_tokens_left"] == 3


def test_claim_says_whether_the_cost_stays():
    gs = _game()
    pid, ps = _me(gs)
    _ability(gs, Card(id="sp", card_type="specialist", name="V", spirit_type="VODKA"))
    ps.bladder = [Ingredient.VODKA] * 2
    _, p = claim_card(gs, pid, "sp")
    assert p["cost_kept_in_bladder"] is True
    gs = _game()
    pid, ps = _me(gs)
    _ability(gs, Card(id="st", card_type="store", name="S", spirit_type="VODKA"))
    ps.bladder = [Ingredient.VODKA] * 2
    _, p = claim_card(gs, pid, "st")
    assert p["cost_kept_in_bladder"] is False and p["moved_onto_card"] == ["VODKA"] * 2


def test_full_cup_errors_are_precise():
    gs = _game()
    pid, ps = _me(gs)
    ps.cups[0] = Cup(ingredients=[Ingredient.GIN] * 5 + [Ingredient.LEMON] * 2)
    gs.open_display[0] = Ingredient.RUM
    with pytest.raises(
        GameException, match="already holds 5 spirits/mixers.*2 specials"
    ):
        take_ingredients(
            gs,
            pid,
            [
                {
                    "source": "display",
                    "ingredient": "RUM",
                    "disposition": "cup",
                    "cup_index": 0,
                }
            ],
        )
    gs.specials_display = [Ingredient.SUGAR]
    with pytest.raises(GameException, match="already holds 2 specials"):
        take_ingredients(
            gs,
            pid,
            [
                {
                    "source": "specials",
                    "ingredient": "SUGAR",
                    "disposition": "cup",
                    "cup_index": 0,
                }
            ],
        )


def test_mid_take_free_actions_agree_with_the_action_list():
    gs = _game()
    pid, ps = _me(gs)
    ps.bladder = [Ingredient.GIN] * 3
    ps.drunk_level = 0
    first = gs.open_display[0]
    gs, _ = take_ingredients(
        gs,
        pid,
        [{"source": "display", "ingredient": first.name, "disposition": "drink"}],
    )
    game = Game(
        id=uuid.uuid4(),
        host=pid,
        players=set(gs.player_states),
        status=Status.STARTED,
        game_state=gs,
        created=datetime.now(),
    )
    view = valid_actions_view(game, pid)
    assert view["take_in_progress"] is True
    assert {a["action_type"] for a in view["actions"]} == {"take_ingredients"}
    assert view["free_actions_left"] == []
