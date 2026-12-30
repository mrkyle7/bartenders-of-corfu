"""Break reminder settings (app/breaks.py), with a stand-in for the database."""

from uuid import uuid4

import pytest

from app import breaks
from app.user import User


class FakeStore:
    def __init__(self):
        self.links = []  # (parent_id, child_id)
        self.rows = {}  # user_id -> row
        self.saved_by = {}

    def get_family_children(self, parent_id):
        return [c for p, c in self.links if p == parent_id]

    def get_family_parents(self, child_id):
        return [p for p, c in self.links if c == child_id]

    def get_break_settings(self, user_id):
        return self.rows.get(user_id)

    def get_break_settings_many(self, ids):
        return {i: self.rows[i] for i in ids if i in self.rows}

    def save_break_settings(self, user_id, row, by):
        self.rows[user_id] = {**self.rows.get(user_id, {}), **row}
        self.saved_by[user_id] = by


def _user(name, managed_by=None):
    u = User.__new__(User)
    u.id = uuid4()
    u.username = name
    u.managed_by = managed_by
    return u


@pytest.fixture
def family():
    store = FakeStore()
    mum = _user("Mum")
    zed = _user("Zed")  # an account of his own, linked to Mum
    tot = _user("Tot", managed_by=mum.id)  # a child account Mum made
    store.links += [(mum.id, zed.id), (mum.id, tot.id)]
    return store, mum, zed, tot


def test_everyone_starts_with_30_minutes_play_5_minute_breaks_and_snooze():
    store = FakeStore()
    me = _user("Me")
    assert breaks.settings_for(me, store) == {
        "enabled": True,
        "play": 30,
        "break": 5,
        "snooze": 5,
        "canDismiss": True,
        "clock": False,
        "managed": False,
    }


def test_an_adult_changes_their_own_and_can_always_dismiss():
    store = FakeStore()
    me = _user("Me")
    got = breaks.save_own(
        me, {"play": 45, "break": 10, "snooze": 3, "canDismiss": False}, store
    )
    assert got["play"] == 45 and got["break"] == 10 and got["snooze"] == 3
    assert got["canDismiss"] is True
    assert "can_dismiss" not in store.rows[me.id]
    breaks.save_own(me, {"enabled": False}, store)
    got = breaks.settings_for(me, store)
    assert got["enabled"] is False and got["play"] == 45


@pytest.mark.parametrize(
    "values",
    [
        {"play": 4},
        {"play": 241},
        {"break": 0},
        {"snooze": 31},
        {"play": "30"},
        {"play": 30.5},
        {"play": True},
        {"enabled": "no"},
        {"clock": "yes"},
        {"clock": 1},
    ],
)
def test_settings_must_be_sensible(values):
    store = FakeStore()
    with pytest.raises(breaks.BreaksError):
        breaks.save_own(_user("Me"), values, store)
    assert store.rows == {}


def test_unknown_settings_are_ignored():
    store = FakeStore()
    me = _user("Me")
    breaks.save_own(me, {"play": 20, "user_id": "someone else", "admin": True}, store)
    assert store.rows[me.id] == {"play_minutes": 20}


def test_a_child_cannot_change_their_own(family):
    store, _, zed, tot = family
    for child in (zed, tot):
        assert breaks.settings_for(child, store)["managed"] is True
        with pytest.raises(breaks.BreaksError):
            breaks.save_own(child, {"enabled": False}, store)
    assert store.rows == {}


def test_a_parent_sets_a_childs_times_and_whether_they_can_dismiss(family):
    store, mum, zed, _ = family
    breaks.save_for_child(
        mum,
        str(zed.id),
        {"play": 20, "break": 10, "snooze": 2, "canDismiss": False},
        store,
    )
    got = breaks.settings_for(zed, store)
    assert got == {
        "enabled": True,
        "play": 20,
        "break": 10,
        "snooze": 2,
        "canDismiss": False,
        "clock": False,
        "managed": True,
    }
    assert store.saved_by[zed.id] == mum.id
    assert breaks.settings_for_children([zed.id], store)[str(zed.id)]["play"] == 20


def test_a_parent_cannot_set_someone_elses_child(family):
    store, mum, _, _ = family
    stranger = _user("Stranger")
    other = _user("Other")
    store.links.append((other.id, stranger.id))
    for target in (str(stranger.id), str(mum.id), "not-an-id"):
        with pytest.raises(breaks.BreaksError):
            breaks.save_for_child(mum, target, {"canDismiss": True}, store)
    assert store.rows == {}


def test_a_child_account_cannot_set_anyones(family):
    store, mum, _, tot = family
    store.links.append((tot.id, mum.id))  # even if it were somehow linked
    with pytest.raises(breaks.BreaksError):
        breaks.save_for_child(tot, str(mum.id), {"enabled": False}, store)


def test_once_the_link_is_undone_the_child_looks_after_their_own(family):
    store, mum, zed, _ = family
    breaks.save_for_child(mum, str(zed.id), {"canDismiss": False}, store)
    store.links.remove((mum.id, zed.id))
    got = breaks.settings_for(zed, store)
    assert got["managed"] is False and got["canDismiss"] is True
    breaks.save_own(zed, {"play": 60}, store)


def test_the_clock_is_off_until_a_player_turns_it_on():
    store = FakeStore()
    me = _user("Me")
    assert breaks.settings_for(me, store)["clock"] is False
    breaks.save_own(me, {"clock": True}, store)
    assert store.rows[me.id] == {"show_clock": True}
    assert breaks.settings_for(me, store)["clock"] is True


def test_a_child_may_turn_their_own_clock_on_and_off_but_nothing_else(family):
    store, _, zed, tot = family
    for child in (zed, tot):
        assert breaks.save_own(child, {"clock": True}, store)["clock"] is True
        assert breaks.save_own(child, {"clock": False}, store)["clock"] is False
        with pytest.raises(breaks.BreaksError):
            breaks.save_own(child, {"clock": True, "play": 240}, store)
    assert all(row == {"show_clock": False} for row in store.rows.values())


def test_a_parent_can_turn_a_childs_clock_on(family):
    store, mum, zed, _ = family
    breaks.save_for_child(mum, str(zed.id), {"clock": True}, store)
    assert breaks.settings_for(zed, store)["clock"] is True
    assert breaks.settings_for_children([zed.id], store)[str(zed.id)]["clock"] is True
