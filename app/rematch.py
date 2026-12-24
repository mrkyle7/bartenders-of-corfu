"""A rematch: a new game with everyone from one that has finished.

The first player to ask hosts it. The other people are invited, which keeps
their seats (app/invites.py), and the bots sit straight down, so it starts by
itself once everyone's back. Anyone else who asks joins that same game: the
database allows one unfinished rematch for each game.

A player's AI bots are seated only when that player comes back, because only
they may seat them (``GameManager.add_ai_bot``).
"""

import logging
from dataclasses import dataclass, field
from uuid import UUID

from app import invites
from app.ai_bots import is_ai_bot
from app.db import db
from app.game import Game, GameException, Status
from app.game_modes import VALID_GAME_MODES
from app.gameManager import GameManager
from app.user import User

logger = logging.getLogger(__name__)


@dataclass
class Rematch:
    game_id: UUID
    joined: bool = False  # the player sat down at a rematch someone else began
    invited: list[User] = field(default_factory=list)  # who needs telling


def rematch(manager: GameManager, player_id: UUID, game_id: UUID) -> Rematch:
    """Sets up the rematch of a finished game, or joins the one there is."""
    old = db.get_game(game_id)
    if old is None:
        raise GameException("Game not found", status_code=404)
    if player_id not in old.players:
        raise GameException("Only its players can have a rematch", status_code=403)
    if old.status != Status.ENDED:
        raise GameException("This game hasn't finished yet", status_code=409)
    if not old.game_state.turn_order:
        raise GameException("This game was never played", status_code=409)

    before = db.get_users_by_ids(old.players)
    current = db.get_rematch(game_id)
    if current is None:
        people = [u for u in before if u.id != player_id and invites.can_play(u)]
        bots = _bots(before, {player_id} | {u.id for u in people})
        invites.check_allowance(player_id, len(people))
        new = Game.new_game(player_id, seats=max(2, 1 + len(people) + len(bots)))
        new.game_state.game_modes = [
            m for m in old.game_state.game_modes if m in VALID_GAME_MODES
        ]
        if db.create_game(new, rematch_of=game_id):
            # Invitations first: they keep the seats while the bots sit down
            invited = [u for u in people if _invite(new.id, player_id, u)]
            _seat_bots(manager, new.id, player_id, bots)
            return Rematch(new.id, invited=invited)
        # Someone else asked at the same moment
        current = db.get_rematch(game_id)
        if current is None:
            raise GameException("Please try that again", status_code=409)

    if player_id in current.players:
        return Rematch(current.id)
    if current.status != Status.NEW:
        raise GameException("The rematch has started without you", status_code=409)
    manager.add_player(player_id, current.id)
    mine = [b for b in _bots(before, {player_id}) if is_ai_bot(b)]
    _seat_bots(manager, current.id, player_id, mine)
    return Rematch(current.id, joined=True)


def _bots(players: list[User], people: set[UUID]) -> list[User]:
    """The bots that can play again: a player's AI bot only if they can."""
    return [
        u
        for u in players
        if u.is_bot
        and u.status == "active"
        and (not is_ai_bot(u) or u.owner_id in people)
    ]


# The rematch exists by now, so one player who can't be asked or seated
# doesn't stop it: the host can fill the seat in the lobby.


def _invite(game_id: UUID, host_id: UUID, player: User) -> bool:
    try:
        return db.invite_to_game(game_id, host_id, player.id) == "ok"
    except Exception:
        logger.exception("Couldn't invite a player to rematch %s", game_id)
        return False


def _seat_bots(
    manager: GameManager, game_id: UUID, player_id: UUID, bots: list[User]
) -> None:
    for bot in bots:
        if is_ai_bot(bot) and bot.owner_id != player_id:
            continue
        try:
            manager.add_player(bot.id, game_id, by=player_id)
        except Exception:
            logger.exception("Couldn't seat a bot at rematch %s", game_id)
