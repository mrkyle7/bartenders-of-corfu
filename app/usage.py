"""Who plays what, and when, for the site's admins.

Every Cheetah Moon game page loads cheetahmoongames.com/break.js, which knows
when the player is actually playing (the page shown, in focus and touched
lately). Every few minutes, and as the page is left, it reports the play since
its last report to the home page, which works out the game from the page's
address and passes it on here with the player's login cookie. ``record()``
adds it to the player's sitting on that game (``play_sessions``).

Only signed-in players are recorded: there's nobody to put a guest's play
against. ``report()`` is what the usage page on cheetahmoongames.com shows,
to admins who've unlocked their browser (``app/admin_unlock.py``).
``popular()`` is the one part anyone can see: the games in order of how long and
how often they're played, for the home page's Hot filter.

Every function takes a ``store`` (``app.db.db``, or a stand-in in tests).
"""

import re
from datetime import datetime, timedelta, timezone

from app.user import User

# "home" for cheetahmoongames.com itself, or a game's subdomain.
_GAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
LONGEST = 3600  # seconds one report can cover, or be late by
MAX_DAYS = 366
MAX_SESSIONS = 20_000
NOT_GAMES = {"home", "local"}


class UsageError(Exception):
    """A report that makes no sense."""


def record(
    user: User, game: str, seconds: int, since: int, until: int, store, now=None
) -> None:
    """``user`` played ``game`` for ``seconds``, between ``since`` and
    ``until`` seconds ago. Ages rather than times, as a device's clock can be
    wrong."""
    if not _GAME.fullmatch(game):
        raise UsageError("Unknown game")
    if not 0 <= until < since <= 2 * LONGEST or not 0 < seconds <= LONGEST:
        raise UsageError("Not a stretch of play")
    now = now or datetime.now(timezone.utc)
    store.record_play(
        user.id,
        game,
        now - timedelta(seconds=since),
        now - timedelta(seconds=until),
        min(seconds, since - until),
    )


def report(days: int, store, now=None) -> dict:
    """Sittings that ended in the last ``days``, newest first. Players are
    listed once and named by their place in the list, so no account ids leave
    the server: ``sessions`` is [player, game, started, ended, seconds], with
    times in seconds since 1970."""
    now = now or datetime.now(timezone.utc)
    days = max(1, min(int(days), MAX_DAYS))
    rows = store.get_play_sessions(now - timedelta(days=days), MAX_SESSIONS + 1)
    more = len(rows) > MAX_SESSIONS
    players, places, sessions = [], {}, []
    for row in rows[:MAX_SESSIONS]:
        user_id = row["user_id"]
        if user_id not in places:
            who = row.get("users") or {}
            places[user_id] = len(players)
            players.append(
                {
                    "name": who.get("username") or "Deleted player",
                    "child": bool(who.get("managed_by")),
                }
            )
        sessions.append(
            [
                places[user_id],
                row["game"],
                _seconds(row["started_at"]),
                _seconds(row["ended_at"]),
                row["seconds"],
            ]
        )
    return {"days": days, "players": players, "sessions": sessions, "more": more}


def popular(store, now=None) -> dict:
    """The games played in the last 7 and 30 days, hottest first. Public, so
    only the order: no times or counts, and nothing of who played."""
    now = now or datetime.now(timezone.utc)
    return {
        name: _hottest(store.get_play_totals(now - timedelta(days=days)))
        for name, days in (("week", 7), ("month", 30))
    }


def _hottest(totals: dict[str, tuple[int, int]]) -> list[str]:
    """Games by their share of all the playing time plus their share of all
    the plays (sittings), so a game of quick turns, like Bartenders, can rank
    with one that's played for an hour at a time."""
    games = {game: t for game, t in totals.items() if game not in NOT_GAMES}
    all_seconds = sum(seconds for seconds, _ in games.values()) or 1
    all_plays = sum(plays for _, plays in games.values()) or 1

    def heat(game):
        seconds, plays = games[game]
        return seconds / all_seconds + plays / all_plays

    return sorted(games, key=lambda game: (-heat(game), game))


def _seconds(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp).timestamp())
