"""AI bots and their personal access tokens (app/ai_bots.py), with a stand-in
for the database."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app import ai_bots
from app.ai_bots import AiBotError
from app.user import User


class FakeStore:
    def __init__(self, users=()):
        self.users = {u.id: u for u in users}
        self.tokens: list[dict] = []
        self.touched: list[UUID] = []

    def get_user_by_id(self, i):
        return self.users.get(i)

    def get_users_by_ids(self, ids):
        return [self.users[i] for i in ids if i in self.users]

    def get_user_by_username(self, name):
        return next((u for u in self.users.values() if u.username == name), None)

    def add_user(self, user):
        self.users[user.id] = user

    def get_ai_bots_by_owner(self, owner_id):
        return [
            u
            for u in self.users.values()
            if u.is_bot and getattr(u, "owner_id", None) == owner_id
        ]

    def retire_ai_bot(self, bot_id, owner_id):
        bot = self.users[bot_id]
        assert bot.owner_id == owner_id
        bot.status = "deactivated"
        return True

    def add_access_token(self, row):
        self.tokens.append(dict(row))

    def get_access_token_by_hash(self, h):
        return next((t for t in self.tokens if t["token_hash"] == h), None)

    def get_access_tokens_by_bot(self, bot_id):
        return [t for t in self.tokens if t["bot_id"] == str(bot_id)]

    def revoke_access_token(self, token_id, bot_id):
        for t in self.tokens:
            if (
                t["id"] == str(token_id)
                and t["bot_id"] == str(bot_id)
                and not t["revoked_at"]
            ):
                t["revoked_at"] = datetime.now(timezone.utc).isoformat()
                return True
        return False

    def revoke_access_tokens_for_bot(self, bot_id):
        for t in self.tokens:
            if t["bot_id"] == str(bot_id) and not t["revoked_at"]:
                t["revoked_at"] = datetime.now(timezone.utc).isoformat()

    def touch_access_token(self, token_id):
        self.touched.append(token_id)
        for t in self.tokens:
            if t["id"] == str(token_id):
                t["last_used_at"] = datetime.now(timezone.utc).isoformat()


def _player(name="Kyle"):
    u = User.new_bot(name, "")
    u.is_bot = False
    u.bot_strategy = None
    u.blocked_at = None
    return u


@pytest.fixture
def owner():
    return _player("Kyle")


@pytest.fixture
def store(owner):
    return FakeStore([owner])


def _bot_and_token(owner, store, **kw):
    bot = ai_bots.make_bot(owner, "Claude Bot", store)
    view, raw = ai_bots.make_token(
        owner,
        bot["id"],
        kw.get("name", "laptop"),
        kw.get("scopes"),
        kw.get("expires", 30),
        store,
    )
    return bot, view, raw


# ── Making bots ────────────────────────────────────────────────


def test_a_player_makes_an_ai_bot_they_own(owner, store):
    bot = ai_bots.make_bot(owner, "Claude Bot", store)
    made = store.users[UUID(bot["id"])]
    assert made.is_bot and made.bot_strategy == "ai"
    assert made.owner_id == owner.id
    assert made.email is None and made._password_hash is None
    assert ai_bots.list_bots(owner, store) == [bot]


def test_bot_names_follow_the_username_rules(owner, store):
    with pytest.raises(AiBotError):
        ai_bots.make_bot(owner, "x", store)
    with pytest.raises(AiBotError):
        ai_bots.make_bot(owner, "<script>", store)


def test_a_taken_name_is_refused(owner, store):
    with pytest.raises(AiBotError) as e:
        ai_bots.make_bot(owner, "Kyle", store)
    assert e.value.status_code == 409


def test_there_is_a_limit_on_bots(owner, store):
    for i in range(ai_bots.MAX_AI_BOTS):
        ai_bots.make_bot(owner, f"Bot {i}", store)
    with pytest.raises(AiBotError):
        ai_bots.make_bot(owner, "One too many", store)


def test_child_accounts_and_bots_cannot_make_ai_bots(store):
    child = _player("Kiddo")
    child.managed_by = uuid4()
    with pytest.raises(AiBotError):
        ai_bots.make_bot(child, "Kid Bot", store)
    bot = User.new_bot("Randy", "random")
    with pytest.raises(AiBotError):
        ai_bots.make_bot(bot, "Bot Bot", store)


def test_nobody_else_sees_or_manages_your_bots(owner, store):
    other = _player("Mallory")
    store.add_user(other)
    bot = ai_bots.make_bot(owner, "Claude Bot", store)
    assert ai_bots.list_bots(other, store) == []
    with pytest.raises(AiBotError):
        ai_bots.make_token(other, bot["id"], "steal", None, 30, store)
    with pytest.raises(AiBotError):
        ai_bots.retire_bot(other, bot["id"], store)


# ── Tokens ─────────────────────────────────────────────────────


def test_a_token_is_shown_once_and_only_its_hash_is_kept(owner, store):
    _, view, raw = _bot_and_token(owner, store)
    assert raw.startswith(ai_bots.TOKEN_PREFIX)
    assert "token" not in view and "token_hash" not in view
    row = store.tokens[0]
    assert raw not in row.values()
    assert row["token_hash"] == ai_bots.hash_token(raw)
    assert raw.startswith(view["prefix"])
    listed = ai_bots.list_bots(owner, store)[0]["tokens"][0]
    assert "token_hash" not in listed and listed["state"] == "active"


def test_a_token_acts_as_its_bot_with_its_scopes(owner, store):
    bot, _, raw = _bot_and_token(owner, store, scopes=["games:read"])
    who = ai_bots.authenticate(raw, store)
    assert who.bot_id == UUID(bot["id"])
    assert who.owner_id == owner.id
    assert who.can("games:read") and not who.can("games:play")


def test_default_scopes_are_read_and_play(owner, store):
    _, view, raw = _bot_and_token(owner, store)
    assert view["scopes"] == ["games:play", "games:read"]


def test_unknown_scopes_and_expiries_are_refused(owner, store):
    bot = ai_bots.make_bot(owner, "Claude Bot", store)
    with pytest.raises(AiBotError):
        ai_bots.make_token(owner, bot["id"], "t", ["admin"], 30, store)
    with pytest.raises(AiBotError):
        ai_bots.make_token(owner, bot["id"], "t", [], 30, store)
    with pytest.raises(AiBotError):
        ai_bots.make_token(owner, bot["id"], "t", None, 3650, store)
    with pytest.raises(AiBotError):
        ai_bots.make_token(owner, bot["id"], "   ", None, 30, store)


def test_wrong_and_malformed_tokens_are_refused(owner, store):
    _, _, raw = _bot_and_token(owner, store)
    assert ai_bots.authenticate(None, store) is None
    assert ai_bots.authenticate("", store) is None
    assert ai_bots.authenticate(raw + "x", store) is None
    assert ai_bots.authenticate(raw[len(ai_bots.TOKEN_PREFIX) :], store) is None
    assert ai_bots.authenticate(ai_bots.TOKEN_PREFIX + "a" * 500, store) is None


def test_a_revoked_token_stops_working(owner, store):
    bot, view, raw = _bot_and_token(owner, store)
    ai_bots.revoke_token(owner, bot["id"], view["id"], store)
    assert ai_bots.authenticate(raw, store) is None
    assert ai_bots.list_bots(owner, store)[0]["tokens"][0]["state"] == "revoked"


def test_an_expired_token_stops_working(owner, store):
    _, _, raw = _bot_and_token(owner, store, expires=7)
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert ai_bots.authenticate(raw, store, now=later) is None


def test_a_token_that_never_expires(owner, store):
    _, view, raw = _bot_and_token(owner, store, expires=None)
    assert view["expires_at"] is None
    later = datetime.now(timezone.utc) + timedelta(days=4000)
    assert ai_bots.authenticate(raw, store, now=later) is not None


def test_retiring_a_bot_revokes_its_tokens(owner, store):
    bot, _, raw = _bot_and_token(owner, store)
    ai_bots.retire_bot(owner, bot["id"], store)
    assert ai_bots.authenticate(raw, store) is None
    assert all(t["revoked_at"] for t in store.tokens)
    assert ai_bots.list_bots(owner, store) == []


@pytest.mark.parametrize("what", ["blocked", "deactivated", "deleted"])
def test_tokens_stop_when_the_owner_can_no_longer_play(owner, store, what):
    _, _, raw = _bot_and_token(owner, store)
    if what == "blocked":
        owner.blocked_at = "2026-12-09T00:00:00+00:00"
    elif what == "deactivated":
        owner.status = "deactivated"
    else:
        owner.status = "deleted"
        owner.deleted_at = "2026-12-09T00:00:00+00:00"
    assert ai_bots.authenticate(raw, store) is None


def test_a_token_for_a_bot_someone_else_owns_is_refused(owner, store):
    bot, _, raw = _bot_and_token(owner, store)
    # Tampered row: says another owner made it.
    store.tokens[0]["owner_id"] = str(uuid4())
    assert ai_bots.authenticate(raw, store) is None


def test_using_a_token_marks_when_it_was_used_now_and_then(owner, store):
    _, _, raw = _bot_and_token(owner, store)
    ai_bots.authenticate(raw, store)
    ai_bots.authenticate(raw, store)
    assert len(store.touched) == 1


def test_there_is_a_limit_on_live_tokens(owner, store):
    bot = ai_bots.make_bot(owner, "Claude Bot", store)
    for i in range(ai_bots.MAX_TOKENS_PER_BOT):
        ai_bots.make_token(owner, bot["id"], f"t{i}", None, 30, store)
    with pytest.raises(AiBotError):
        ai_bots.make_token(owner, bot["id"], "more", None, 30, store)
    first = store.tokens[0]["id"]
    ai_bots.revoke_token(owner, bot["id"], first, store)
    ai_bots.make_token(owner, bot["id"], "more", None, 30, store)
