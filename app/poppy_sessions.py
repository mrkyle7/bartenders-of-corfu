"""Poppy Sessions the MCP server has seen (Personal Agent Protocol 1.0,
5.3-5.5), table ``poppy_sessions``.

There is no end-session request. A session (agent ``client_id``, ``sid``,
and the agent's user id ``sub``) starts with its first request, for the
player whose access token came with it. It ends:

- after ``IDLE`` (24 hours) without a request, or
- when it arrives with another player's access token.

An ended session answers 400 ``session_ended`` and is remembered for
``REMEMBER_ENDED`` (7 days, then the hourly cleanup deletes it). Only a hash
of the three values is stored. Each instance caches what it read for a
minute, and writes ``last_used_at`` at most every 10 minutes.
"""

from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone

IDLE = timedelta(hours=24)
REMEMBER_ENDED = timedelta(days=7)
TOUCH_EVERY = timedelta(minutes=10)
CACHE_S = 60


class SessionEnded(Exception):
    pass


def session_key(client_id: str, sid: str, sub: str) -> str:
    raw = "\n".join((client_id, sid, sub)).encode()
    return hashlib.sha256(raw).hexdigest()


def _parse(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


class SessionTracker:
    def __init__(self, store, *, clock=time.time):
        self.store = store
        self.clock = clock
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def _cached(self, key: str) -> dict | None:
        with self._lock:
            hit = self._cache.get(key)
            if hit and self.clock() - hit[0] < CACHE_S:
                return dict(hit[1])
        return None

    def _remember(self, key: str, row: dict) -> None:
        with self._lock:
            if len(self._cache) > 10_000:
                self._cache.clear()
            self._cache[key] = (self.clock(), dict(row))

    def _end(self, key: str, row: dict, now: datetime) -> None:
        row = {**row, "ended_at": now.isoformat()}
        self.store.update_poppy_session(
            key,
            {
                "ended_at": now.isoformat(),
                "expires_at": (now + REMEMBER_ENDED).isoformat(),
            },
        )
        self._remember(key, row)

    def check(self, *, client_id: str, sid: str, sub: str, player_id: str) -> None:
        """Count a request in this session for ``player_id``, or raise
        SessionEnded. Store errors propagate (the caller answers 503)."""
        key = session_key(client_id, sid, sub)
        now = self._now()
        player_id = str(player_id).lower()
        row = self._cached(key)
        if row is None:
            row = self.store.get_poppy_session(key)
            if row is not None:
                self._remember(key, row)

        if row is None:
            row = {
                "player_id": player_id,
                "last_used_at": now.isoformat(),
                "ended_at": None,
            }
            self.store.start_poppy_session(
                {
                    "key": key,
                    **row,
                    "expires_at": (now + IDLE + REMEMBER_ENDED).isoformat(),
                }
            )
            # Another instance may have started it first, for someone else:
            # read back what's stored.
            stored = self.store.get_poppy_session(key) or row
            self._remember(key, stored)
            row = stored

        if row.get("ended_at"):
            raise SessionEnded()
        if str(row.get("player_id", "")).lower() != player_id:
            self._end(key, row, now)
            raise SessionEnded()
        last = _parse(row.get("last_used_at")) or now
        if now - last > IDLE:
            self._end(key, row, now)
            raise SessionEnded()
        if now - last >= TOUCH_EVERY:
            self.store.update_poppy_session(
                key,
                {
                    "last_used_at": now.isoformat(),
                    "expires_at": (now + IDLE + REMEMBER_ENDED).isoformat(),
                },
            )
            self._remember(key, {**row, "last_used_at": now.isoformat()})
