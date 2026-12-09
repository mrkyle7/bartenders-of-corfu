"""Account changes disconnect a player's OAuth agents.

The auth service (cheetahmoongames.com's auth/) keeps grants and tokens in
``oauth.artifacts``; this server only reads grants and forgets them. Deleting,
deactivating or blocking an account calls ``oauth_forget_account`` for it.
See docs/oauth.md.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.db import Db


class FakeQuery:
    def __init__(self, client, kind, name, args=None):
        self.client, self.kind, self.name, self.args = client, kind, name, args

    def update(self, values):
        self.values = values
        return self

    def delete(self):
        self.kind = "delete"
        return self

    def eq(self, column, value):
        self.args = (column, value)
        return self

    def execute(self):
        self.client.calls.append((self.kind, self.name, self.args))
        if self.kind in ("rpc", "delete") and self.client.rpc_fails:
            raise RuntimeError("database asleep")
        if self.kind == "table":
            return SimpleNamespace(data=[{"id": "x"}] if self.client.row_found else [])
        return SimpleNamespace(data=1)


class FakeClient:
    def __init__(self, row_found=True, rpc_fails=False):
        self.calls, self.row_found, self.rpc_fails = [], row_found, rpc_fails

    def table(self, name):
        return FakeQuery(self, "table", name)

    def rpc(self, name, args):
        return FakeQuery(self, "rpc", name, args)


def _db(client):
    db = Db.__new__(Db)
    db.supabase = client
    return db


CHANGES = [
    ("delete_user", lambda db, uid: db.delete_user(uid)),
    ("deactivate_user", lambda db, uid: db.deactivate_user(uid, uuid4())),
    ("block_user", lambda db, uid: db.block_user(uid, uuid4())),
]


@pytest.mark.parametrize("name,change", CHANGES)
def test_the_account_change_forgets_its_agents(name, change):
    client = FakeClient()
    uid = uuid4()
    assert change(_db(client), uid) is True
    assert (
        "rpc",
        "oauth_forget_account",
        {"p_account_id": str(uid)},
    ) in client.calls
    # Its Poppy sessions too (app/poppy_sessions.py).
    assert client.calls[-1] == ("delete", "poppy_sessions", ("player_id", str(uid)))


@pytest.mark.parametrize("name,change", CHANGES)
def test_nothing_is_forgotten_when_no_account_changed(name, change):
    client = FakeClient(row_found=False)
    assert change(_db(client), uuid4()) is False
    assert [c for c in client.calls if c[0] == "rpc"] == []


@pytest.mark.parametrize("name,change", CHANGES)
def test_a_failed_forget_does_not_undo_the_account_change(name, change, caplog):
    client = FakeClient(rpc_fails=True)
    uid = uuid4()
    assert change(_db(client), uid) is True
    # The log says what failed, never which account.
    assert str(uid) not in caplog.text
