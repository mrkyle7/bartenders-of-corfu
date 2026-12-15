"""Points are tracked by source for the end-of-game breakdown (no Supabase needed)."""

from app import actions
from app.GameState import GameState
from app.Ingredient import Ingredient
from app.PlayerState import PlayerState
from uuid import uuid4


def _game():
    pids = [uuid4(), uuid4()]
    gs = GameState(
        winner=None,
        bag_contents=[Ingredient.COLA] * 20,
        player_states={p: PlayerState.new_player(p) for p in pids},
        player_turn=pids[0],
        open_display=[Ingredient.COLA] * 5,
        turn_order=list(pids),
        turn_number=0,
    )
    return gs, pids


def _sell(gs, pid, ingredients, specials=()):
    ps = gs.player_states[pid]
    ps.cups[0].ingredients = list(ingredients)
    ps.special_ingredients = list(specials)
    gs, _ = actions.sell_cup(gs, pid, 0, list(specials))
    return gs.player_states[pid]


def test_single_and_double_are_split():
    gs, (a, _) = _game()
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.COLA])
    assert ps.score_breakdown["singles"] == 1
    assert ps.points == 1
    gs, (a, _) = _game()
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.VODKA, Ingredient.COLA])
    assert ps.score_breakdown["doubles"] == 3


def test_specialist_bonus_and_cup_doubler_are_separate():
    gs, (a, _) = _game()
    ps = gs.player_states[a]
    ps.cards = [{"card_type": "specialist", "spirit_type": "VODKA"}]
    ps.cups[0].has_cup_doubler = True
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.COLA])
    assert ps.score_breakdown["singles"] == 1
    assert ps.score_breakdown["cup_doubler"] == 1
    assert ps.score_breakdown["specialist"] == 2
    assert ps.points == 4


def test_doubler_bonus_is_split_from_the_double():
    gs, (a, _) = _game()
    gs.player_states[a].cups[0].has_cup_doubler = True
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.VODKA, Ingredient.COLA])
    assert ps.points == 6
    assert ps.score_breakdown["doubles"] == 3
    assert ps.score_breakdown["cup_doubler"] == 3


def test_doubler_breakdown_works_for_games_saved_before_the_split():
    gs, (a, _) = _game()
    del gs.player_states[a].score_breakdown["cup_doubler"]
    gs.player_states[a].cups[0].has_cup_doubler = True
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.VODKA, Ingredient.COLA])
    assert ps.score_breakdown["cup_doubler"] == 3
    assert sum(ps.score_breakdown.values()) == ps.points


def test_cocktail_counts_as_cocktail():
    gs, (a, _) = _game()
    ps = _sell(
        gs,
        a,
        [
            Ingredient.GIN,
            Ingredient.VODKA,
            Ingredient.TEQUILA,
            Ingredient.RUM,
            Ingredient.COLA,
        ],
        ["sugar", "lemon"],
    )
    assert ps.score_breakdown["cocktails"] == 15
    assert ps.points == 15


def test_breakdown_survives_serialisation_and_sums_to_points():
    gs, (a, _) = _game()
    _sell(gs, a, [Ingredient.VODKA, Ingredient.COLA])
    gs2 = GameState.from_dict(gs.to_dict())
    ps = gs2.player_states[a]
    assert sum(ps.score_breakdown.values()) == ps.points


def test_old_games_without_breakdown_still_work():
    gs, (a, _) = _game()
    gs.player_states[a].score_breakdown = None
    ps = _sell(gs, a, [Ingredient.VODKA, Ingredient.COLA])
    assert ps.points == 1 and ps.score_breakdown is None
