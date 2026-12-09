"""Placing blind-drawn ("pending") ingredients with take_ingredients.

Each pending assignment lands on the drawn ingredient it names, whatever
order the assignments are listed in. Pure engine tests (no Supabase).
"""

import random
import uuid

import pytest

from app import actions
from app.actions import take_ingredients
from app.game import GameException
from app.GameState import GameState
from app.Ingredient import Ingredient

CRANBERRY, SUGAR, VODKA, GIN, COLA = (
    Ingredient.CRANBERRY,
    Ingredient.SUGAR,
    Ingredient.VODKA,
    Ingredient.GIN,
    Ingredient.COLA,
)


def _draw(monkeypatch, tokens: list[Ingredient]):
    """Start a sober game (take 3) and draw `tokens` from the bag, in order."""
    monkeypatch.setattr("app.GameState.random.choice", lambda seq: seq[0])
    gs = GameState.start_game([uuid.uuid4(), uuid.uuid4()])
    pid = gs.player_turn
    gs.player_states[pid].drunk_level = 0
    gs.bag_contents = list(tokens)
    gs, payload = actions.draw_from_bag(gs, pid, len(tokens))
    assert payload["drawn"] == [t.name for t in tokens]
    return gs, pid


def test_the_reported_reproduction_places_each_named_ingredient(monkeypatch):
    gs, pid = _draw(monkeypatch, [CRANBERRY, SUGAR])
    gs, payload = take_ingredients(
        gs,
        pid,
        [
            {
                "source": "pending",
                "ingredient": "SUGAR",
                "disposition": "cup",
                "cup_index": 1,
            },
            {"source": "pending", "ingredient": "CRANBERRY", "disposition": "drink"},
        ],
    )
    me = gs.player_states[pid]
    assert me.cups[1].ingredients == [SUGAR]
    assert CRANBERRY in me.bladder and SUGAR not in me.bladder
    assert payload["taken"] == [
        {
            "ingredient": "SUGAR",
            "source": "pending",
            "disposition": "cup",
            "cup_index": 1,
        },
        {"ingredient": "CRANBERRY", "source": "pending", "disposition": "drink"},
    ]
    assert gs.bag_draw_pending == [] and gs.bag_draw_pending_specials == []


@pytest.mark.parametrize("seed", range(10))
def test_three_pending_in_a_random_order(monkeypatch, seed):
    gs, pid = _draw(monkeypatch, [VODKA, COLA, SUGAR])
    wanted = {
        "VODKA": {"disposition": "cup", "cup_index": 0},
        "COLA": {"disposition": "drink"},
        "SUGAR": {"disposition": "cup", "cup_index": 1},
    }
    order = list(wanted)
    random.Random(seed).shuffle(order)
    gs, payload = take_ingredients(
        gs,
        pid,
        [{"source": "pending", "ingredient": n, **wanted[n]} for n in order],
    )
    me = gs.player_states[pid]
    assert me.cups[0].ingredients == [VODKA]
    assert me.cups[1].ingredients == [SUGAR]
    assert COLA in me.bladder and VODKA not in me.bladder and SUGAR not in me.bladder
    assert [t["ingredient"] for t in payload["taken"]] == order
    assert payload["turn_complete"] is True


def test_two_of_the_same_drawn_ingredient_can_each_be_named(monkeypatch):
    gs, pid = _draw(monkeypatch, [GIN, COLA, GIN])
    gs, _ = take_ingredients(
        gs,
        pid,
        [
            {
                "source": "pending",
                "ingredient": "COLA",
                "disposition": "cup",
                "cup_index": 1,
            },
            {
                "source": "pending",
                "ingredient": "GIN",
                "disposition": "cup",
                "cup_index": 0,
            },
            {
                "source": "pending",
                "ingredient": "GIN",
                "disposition": "cup",
                "cup_index": 1,
            },
        ],
    )
    me = gs.player_states[pid]
    assert me.cups[0].ingredients == [GIN]
    assert me.cups[1].ingredients == [COLA, GIN]


def test_unnamed_pending_assignments_still_go_in_draw_order(monkeypatch):
    """The bots don't name pending ingredients: they get them in draw order."""
    gs, pid = _draw(monkeypatch, [CRANBERRY, SUGAR])
    gs, _ = take_ingredients(
        gs,
        pid,
        [
            {"source": "pending", "disposition": "cup", "cup_index": 1},
            {"source": "pending", "disposition": "drink"},
        ],
    )
    me = gs.player_states[pid]
    assert me.cups[1].ingredients == [CRANBERRY]
    assert SUGAR in me.bladder


def test_unnamed_assignments_take_what_the_named_ones_leave(monkeypatch):
    gs, pid = _draw(monkeypatch, [CRANBERRY, SUGAR])
    gs, _ = take_ingredients(
        gs,
        pid,
        [
            {"source": "pending", "disposition": "drink"},
            {
                "source": "pending",
                "ingredient": "CRANBERRY",
                "disposition": "cup",
                "cup_index": 0,
            },
        ],
    )
    me = gs.player_states[pid]
    assert me.cups[0].ingredients == [CRANBERRY]
    assert SUGAR in me.bladder


@pytest.mark.parametrize(
    "names, message",
    [
        (["GIN", "SUGAR"], "GIN was not drawn"),
        (["SUGAR", "SUGAR"], "SUGAR is named by more pending assignments"),
        (["NOT_A_THING", "SUGAR"], "Unknown ingredient"),
    ],
)
def test_a_name_that_was_not_drawn_is_rejected_with_no_change(
    monkeypatch, names, message
):
    gs, pid = _draw(monkeypatch, [CRANBERRY, SUGAR])
    before = gs.to_dict()
    with pytest.raises(GameException) as exc:
        take_ingredients(
            gs,
            pid,
            [
                {
                    "source": "pending",
                    "ingredient": n,
                    "disposition": "cup",
                    "cup_index": i,
                }
                for i, n in enumerate(names)
            ],
        )
    assert exc.value.status_code == 400
    assert message in str(exc.value)
    me = gs.player_states[pid]
    assert gs.bag_draw_pending == [CRANBERRY, SUGAR]
    assert me.cups[0].ingredients == [] and me.cups[1].ingredients == []
    assert gs.ingredients_taken_this_turn == 0
    assert gs.to_dict() == before
