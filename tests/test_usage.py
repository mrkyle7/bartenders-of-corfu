"""Recording play and reporting it to admins (app/usage.py), with a stand-in
for the database."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import usage

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


class FakeStore:
    def __init__(self, rows=()):
        self.played = []
        self.rows = list(rows)
        self.asked = None

    def record_play(self, *args):
        self.played.append(args)

    def get_play_sessions(self, since, limit):
        self.asked = (since, limit)
        return self.rows[:limit]

    def get_play_totals(self, since):
        return self.totals[(NOW - since).days]


def _row(user_id, name, game="boxer", managed_by=None, seconds=60):
    return {
        "user_id": user_id,
        "game": game,
        "started_at": "2026-12-24T10:00:00.5+00:00",
        "ended_at": "2026-12-24T10:05:00+00:00",
        "seconds": seconds,
        "users": {"username": name, "managed_by": managed_by},
    }


def test_a_stretch_of_play_is_dated_by_the_servers_clock():
    store, me = FakeStore(), SimpleNamespace(id=uuid4())
    usage.record(me, "kings-keep", 200, 300, 10, store, now=NOW)
    assert store.played == [
        (
            me.id,
            "kings-keep",
            NOW - timedelta(seconds=300),
            NOW - timedelta(seconds=10),
            200,
        )
    ]


def test_nobody_plays_for_longer_than_the_time_that_passed():
    store = FakeStore()
    usage.record(SimpleNamespace(id=uuid4()), "boxer", 900, 60, 0, store, now=NOW)
    assert store.played[0][4] == 60


@pytest.mark.parametrize(
    "game,seconds,since,until",
    [
        ("", 60, 60, 0),
        ("Boxer", 60, 60, 0),
        ("boxer\n", 60, 60, 0),
        ("../users", 60, 60, 0),
        ("boxer", 0, 60, 0),
        ("boxer", -5, 60, 0),
        ("boxer", 3601, 3601, 0),
        ("boxer", 60, 0, 0),
        ("boxer", 60, 60, 60),
        ("boxer", 60, 60, -60),
        ("boxer", 60, 90000, 0),
    ],
)
def test_nonsense_is_refused(game, seconds, since, until):
    store = FakeStore()
    with pytest.raises(usage.UsageError):
        usage.record(SimpleNamespace(id=uuid4()), game, seconds, since, until, store)
    assert store.played == []


def test_the_report_names_players_without_their_ids():
    ann, kit = str(uuid4()), str(uuid4())
    store = FakeStore(
        [_row(ann, "Ann"), _row(kit, "Kit", "cars", managed_by=ann), _row(ann, "Ann")]
    )
    got = usage.report(7, store, now=NOW)
    assert got["players"] == [
        {"name": "Ann", "child": False},
        {"name": "Kit", "child": True},
    ]
    start = int(datetime(2026, 12, 24, 10, tzinfo=timezone.utc).timestamp())
    assert got["sessions"][1] == [1, "cars", start, start + 300, 60]
    assert [s[0] for s in got["sessions"]] == [0, 1, 0]
    assert got["more"] is False
    assert ann not in str(got) and kit not in str(got)
    assert store.asked[0] == NOW - timedelta(days=7)


def test_the_report_says_when_it_leaves_some_out(monkeypatch):
    monkeypatch.setattr(usage, "MAX_SESSIONS", 2)
    got = usage.report(7, FakeStore([_row("a", "Ann")] * 3), now=NOW)
    assert got["more"] is True and len(got["sessions"]) == 2


@pytest.mark.parametrize("days,used", [(0, 1), (-4, 1), (9999, usage.MAX_DAYS)])
def test_the_report_covers_a_sensible_time(days, used):
    store = FakeStore()
    assert usage.report(days, store, now=NOW)["days"] == used
    assert store.asked[0] == NOW - timedelta(days=used)


def test_popular_games_are_only_an_order():
    store = FakeStore()
    store.totals = {
        7: {"cars": (60, 1), "boxer": (900, 1), "home": (5000, 90), "local": (1, 1)},
        30: {"boxer": (900, 2), "cars": (4000, 2), "bezique": (900, 2)},
    }
    assert usage.popular(store, now=NOW) == {
        "week": ["boxer", "cars"],
        "month": ["cars", "bezique", "boxer"],
    }


def test_many_quick_turns_rank_with_long_plays():
    store = FakeStore()
    week = {
        "spell-battle": (9000, 3),  # an hour at a time
        "bartenders": (1200, 20),  # a minute at a time, often
        "boxer": (2400, 4),  # longer than Bartenders in all, but seldom
    }
    store.totals = {7: week, 30: {}}
    assert usage.popular(store, now=NOW) == {
        "week": ["bartenders", "spell-battle", "boxer"],
        "month": [],
    }
