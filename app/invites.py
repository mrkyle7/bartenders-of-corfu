"""Inviting friends to a game that hasn't started.

The host invites players by name, or picks from the people they've played
with. An invitation keeps a seat until the friend joins, says no, or the host
takes it back, so a passer-by can't take it (``add_player_to_game`` in the
database). When everyone the host wanted is seated the game starts by itself
(``GameManager.add_player``).

The friend is told once for each game, however often they're invited to it: a
notification on the devices they've turned them on for or, if there are none,
an email (at most one a day). The home page lists their invitations too.
"""

import html
import logging
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app import email_sender
from app.db import db
from app.game import Game, GameException, Status
from app.user import User

logger = logging.getLogger(__name__)

MAX_A_DAY = 30  # new invitations one player can send
EMAIL_EVERY = timedelta(days=1)
MAX_FRIENDS = 20
DEFAULT_SITE = "https://bartenders.cheetahmoongames.com"

_REFUSED = {
    "not_found": ("Game not found", 404),
    "not_host": ("Only the host can invite friends", 403),
    "not_new": ("The game has already started", 409),
    "in_game": ("They're already at the table", 409),
    "pending": ("They've already been invited", 409),
    "declined": ("They can't make this game", 409),
    "full": ("There's no free seat to invite them to", 409),
}


def can_play(user: User | None) -> bool:
    return bool(
        user and user.status == "active" and not user.blocked_at and not user.is_bot
    )


def check_allowance(host_id: UUID, count: int = 1) -> None:
    """Refuses if ``count`` more invitations would be too many for one day."""
    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    if count and db.count_invites_sent_since(host_id, day_ago) + count > MAX_A_DAY:
        raise GameException(
            "You've sent a lot of invitations today. Please try again tomorrow.",
            status_code=429,
        )


def friends(player_id: UUID) -> list[User]:
    """The people the player has played with, the most recent first."""
    ids = db.get_played_with(player_id)
    if not ids:
        return []
    users = {u.id: u for u in db.get_users_by_ids(set(ids))}
    return [users[i] for i in ids if can_play(users.get(i))][:MAX_FRIENDS]


def invite(host_id: UUID, game_id: UUID, name: str) -> tuple[User, bool]:
    """Invites the player called ``name``. Returns them, and whether they
    need telling (not if they were told about this game before)."""
    name = name.strip()
    friend = db.find_player(name) if name else None
    if friend and friend.is_bot:
        raise GameException("That's a bot: seat it at the table instead")
    if not can_play(friend):
        raise GameException("There's no player with that name", status_code=404)
    check_allowance(host_id)
    result = db.invite_to_game(game_id, host_id, friend.id)
    if result not in ("ok", "again"):
        raise GameException(*_REFUSED.get(result, ("Failed to invite them", 500)))
    return friend, result == "ok"


def close(requester_id: UUID, game_id: UUID, player_id: UUID) -> Game:
    """Says no to your own invitation or, for the host, takes one back."""
    game = db.get_game(game_id)
    if game is None:
        raise GameException("Game not found", status_code=404)
    if requester_id not in (player_id, game.host):
        raise GameException("Only the host can take back invitations", status_code=403)
    if game.status != Status.NEW:
        raise GameException("The game has already started", status_code=409)
    status = "declined" if requester_id == player_id else "withdrawn"
    if not db.close_invite(game_id, player_id, status):
        raise GameException("There's no invitation to answer", status_code=404)
    return game


def _site() -> str:
    # Never the request's own Host header: this goes in an email.
    return os.getenv("SITE_URL", "").strip().rstrip("/") or DEFAULT_SITE


def send_email(friend: User, host_name: str, game_id: UUID) -> bool:
    """Emails an invitation, if the friend's address is known to be theirs and
    they haven't had one in the last day. True if it went."""
    if not friend.email or not friend.email_verified_at:
        return False
    if db.was_emailed_invite_since(friend.id, datetime.now(timezone.utc) - EMAIL_EVERY):
        return False
    origin = _site()
    link = f"{origin}/bar?id={game_id}"
    subject = f"{host_name} has invited you to play Bartenders of Corfu"
    text = (
        f"Hello {friend.username},\n\n"
        f"{host_name} has kept you a seat in a game of Bartenders of Corfu. "
        f"Take it, or say you can't make it, here:\n\n{link}\n\n"
        "To hear about games on your phone or computer instead, turn on "
        f"notifications at {origin}/\n"
    )
    body = (
        f"<p>Hello {html.escape(friend.username or '')},</p>"
        f"<p>{html.escape(host_name)} has kept you a seat in a game of "
        "Bartenders of Corfu.</p>"
        f'<p><a href="{html.escape(link)}">Take your seat, or say you can\'t '
        "make it</a></p>"
        "<p>To hear about games on your phone or computer instead, turn on "
        f'notifications on <a href="{html.escape(origin)}/">the Bartenders home '
        "page</a>.</p>"
    )
    if not email_sender.send_email(
        friend.email, friend.username or "", subject, body, text
    ):
        return False
    db.mark_invite_emailed(game_id, friend.id)
    return True
