"""What a player can do right now, as ``/valid-actions`` and the MCP server
(app/mcp_server.py) answer it. Mirrors the legality logic the bots use
(playtesting/valid_actions.py)."""

from uuid import UUID

from app.game import Game, Status


def valid_actions_view(game: Game, player_id: UUID) -> dict:
    """``{actions, available_types, can_end_turn, main_action_taken,
    free_actions_left}``; no actions when it isn't the player's turn."""
    actions: list[dict] = []
    can_end_turn = False
    available_types: dict[str, dict] = {}
    main_action_taken = False
    free_actions_left: list[str] = []

    take_in_progress = False
    if game.status == Status.STARTED and game.game_state is not None:
        take_in_progress = bool(
            game.game_state.ingredients_taken_this_turn
            or game.game_state.bag_draw_pending
        )
        # Imported here so module load doesn't pull in playtesting eagerly.
        from playtesting.valid_actions import get_valid_actions as _vactions
        from app.actions import _available_free_actions, can_end_turn as _can_end

        gs = game.game_state
        for a in _vactions(gs, player_id):
            actions.append(
                {
                    "action_type": a.action_type,
                    "params": a.params,
                    "is_free": a.is_free,
                    "description": a.description,
                }
            )

        # Summarise — for each action_type present, whether it is available
        # as a free action this turn. Bots/UI can treat this as the source
        # of truth for enabling action-bar buttons.
        for a in actions:
            t = a["action_type"]
            # If we've seen this type already, prefer is_free=True only when
            # any instance is free (free trumps main for UX colouring).
            existing = available_types.get(t)
            if existing is None:
                available_types[t] = {"is_free": a["is_free"]}
            elif a["is_free"] and not existing["is_free"]:
                existing["is_free"] = True

        # End-turn legality mirrors actions.end_turn — main taken AND at
        # least one free action remaining that could still be used.
        ps = gs.player_states.get(player_id)
        if gs.player_turn == player_id and ps is not None and not ps.is_eliminated:
            main_action_taken = gs.main_action_taken_this_turn
            free_actions_left = sorted(
                _available_free_actions(
                    gs, ps, gs.free_actions_used_this_turn, usable_only=True
                )
            )
            can_end_turn = _can_end(gs, ps)
            if take_in_progress:
                # Free actions can't be done until the take is complete, and
                # get_valid_actions offers none: say the same here.
                free_actions_left = []
    return {
        "actions": actions,
        "available_types": available_types,
        "can_end_turn": can_end_turn,
        # Your turn: whether the main action is spent, and the free
        # actions you could still use (claim_card, refresh_ability_row,
        # and any granted by your free-action cards).
        "main_action_taken": main_action_taken,
        "free_actions_left": free_actions_left,
        # Mid-take only more take_ingredients is legal; claims and the other
        # free actions wait until the take is complete.
        "take_in_progress": take_in_progress,
    }
