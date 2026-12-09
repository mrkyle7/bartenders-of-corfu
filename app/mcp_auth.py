"""Who a ``POST /mcp`` call acts as (docs/mcp.md, docs/oauth.md).

Two kinds of bearer token:

- **Personal access tokens** (``bocpat_...``, app/ai_bots.py): exactly as
  before.
- **OAuth access tokens** from the shared agent sign-in, only while
  ``OAUTH_ENABLED`` is on: checked by app/oauth_tokens.py, grant looked up on
  every call. A Poppy agent (one that signed in with ``private_key_jwt``)
  must also send a valid ``Poppy-Session`` (app/poppy_session.py); a public
  PKCE client need not, but one it sends is checked too.

Answers, per the Personal Agent Protocol (section 7) and RFC 6750/9728:

- no token, or a bad one: 401 with ``WWW-Authenticate: Bearer`` (and, while
  OAuth is on, ``resource_metadata`` and the scopes to ask for);
- an OAuth token without the scope a tool needs: 403 ``insufficient_scope``
  naming it (a personal access token gets the tool error it always did);
- a bad session: 400 ``invalid_session``; a bad ``Poppy-Version``: 400
  ``version_unsupported``;
- too many calls (per grant, agent, Poppy session and player): 429 with
  ``Retry-After``.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app import ai_bots
from app.oauth_tokens import (
    AccessTokenVerifier,
    TokenError,
    looks_like_jwt,
    principal_for,
)
from app.poppy_session import SessionError, SessionVerifier
from app.poppy_sessions import SessionEnded, SessionTracker

REALM = "bartenders-mcp"
READ_SCOPE = "games:read"


def oauth_enabled() -> bool:
    return os.environ.get("OAUTH_ENABLED", "").lower() == "true"


@dataclass
class Denied:
    status: int
    body: dict
    headers: dict = field(default_factory=dict)


class _Window:
    """Fixed one-minute windows per key, in memory (one server instance)."""

    def __init__(self, limit: int, clock):
        self.limit, self.clock = limit, clock
        self.windows: dict[str, tuple[float, int]] = {}
        self.lock = threading.Lock()

    def take(self, key: str) -> float:
        """0 if ``key`` may go ahead (and counts it), else seconds to wait."""
        now = self.clock()
        with self.lock:
            if len(self.windows) > 10_000:
                self.windows = {
                    k: v for k, v in self.windows.items() if now - v[0] < 60
                }
            start, count = self.windows.get(key, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count >= self.limit:
                return max(1.0, 60 - (now - start))
            self.windows[key] = (start, count + 1)
            return 0


class McpAuth:
    def __init__(
        self,
        store,
        *,
        enabled=oauth_enabled,
        tokens: AccessTokenVerifier | None = None,
        sessions: SessionVerifier | None = None,
        tracker: SessionTracker | None = None,
        clock=time.time,
    ):
        self.store = store
        self.enabled = enabled
        self._tokens = tokens
        self._sessions = sessions
        self.clock = clock
        self.tracker = tracker or SessionTracker(store, clock=clock)
        self.limits = {
            "grant": _Window(120, clock),
            "agent": _Window(1200, clock),
            "session": _Window(120, clock),
            "player": _Window(300, clock),
        }

    @property
    def tokens(self) -> AccessTokenVerifier:
        if self._tokens is None:
            self._tokens = AccessTokenVerifier()
        return self._tokens

    @property
    def sessions(self) -> SessionVerifier:
        if self._sessions is None:
            origin = "{0.scheme}://{0.netloc}".format(urlsplit(self.tokens.audience))
            # The company's identifier: the issuer, or this domain (Poppy 5.2).
            self._sessions = SessionVerifier(audiences={self.tokens.issuer, origin})
        return self._sessions

    @property
    def mcp_url(self) -> str:
        return self.tokens.audience

    def resource_metadata_url(self) -> str:
        u = urlsplit(self.mcp_url)
        return f"{u.scheme}://{u.netloc}/.well-known/oauth-protected-resource{u.path}"

    # ── Answers ────────────────────────────────────────────────

    def _challenge(self, error: str | None = None, scope: str | None = None) -> str:
        parts = [f'realm="{REALM}"']
        if error:
            parts.append(f'error="{error}"')
        if self.enabled():
            if scope:
                parts.append(f'scope="{scope}"')
            parts.append(f'resource_metadata="{self.resource_metadata_url()}"')
        return "Bearer " + ", ".join(parts)

    def unauthorised(self, *, had_token: bool, message=None) -> Denied:
        if self.enabled():
            text = "Sign in through your AI agent, or send a personal access token: Authorization: Bearer <token>"
        else:
            text = "A personal access token is required: Authorization: Bearer <token>"
        if had_token or not self.enabled():
            # With OAuth off this is exactly the answer personal access
            # tokens always got.
            challenge = self._challenge("invalid_token")
        else:
            # RFC 6750 3.1 / Poppy 7: name what's needed, and no error: the
            # called tool's scope for a tools/call, else the read scope.
            needed = sorted(_scopes_needed(message)) or [READ_SCOPE]
            challenge = self._challenge(scope=" ".join(needed))
        return Denied(401, {"error": text}, {"WWW-Authenticate": challenge})

    def insufficient_scope(self, needed: list[str]) -> Denied:
        scope = " ".join(needed)
        return Denied(
            403,
            {
                "error": "insufficient_scope",
                "error_description": f"This needs the {scope} scope.",
            },
            {"WWW-Authenticate": self._challenge("insufficient_scope", scope)},
        )

    @staticmethod
    def session_error(code: str) -> Denied:
        return Denied(400, {"error": code})

    @staticmethod
    def slow_down(wait: float) -> Denied:
        return Denied(
            429,
            {"error": "Too many calls: wait and try again"},
            {"Retry-After": str(int(wait + 0.999))},
        )

    # ── Deciding ───────────────────────────────────────────────

    def authenticate(
        self, headers, method: str, message
    ) -> "ai_bots.Principal | Denied":
        """The Principal for this call, or what to answer instead.

        ``headers`` is case-insensitive (Starlette's), ``message`` the parsed
        JSON-RPC body (to find the tools a call needs scopes for).
        """
        header = headers.get("authorization") or ""
        scheme, _, raw = header.partition(" ")
        raw = raw.strip()
        if scheme.lower() != "bearer" or not raw:
            return self.unauthorised(had_token=False, message=message)

        if not (self.enabled() and looks_like_jwt(raw)):
            principal = ai_bots.authenticate(raw, self.store)
            return (
                principal
                if principal is not None
                else self.unauthorised(had_token=True)
            )

        try:
            token = self.tokens.verify(raw)
        except TokenError:
            return self.unauthorised(had_token=True)

        session_header = headers.get("poppy-session")
        session = None
        if session_header or token.client_auth != "none":
            try:
                session = self.sessions.verify(
                    header=session_header,
                    version=headers.get("poppy-version"),
                    method=method,
                    url=self.mcp_url,
                    access_token=raw,
                    token_client_id=token.client_id,
                )
            except SessionError as e:
                return self.session_error(e.code)

        try:
            principal = principal_for(token, self.store)
        except TokenError:
            return self.unauthorised(had_token=True)

        if session is not None:
            # Poppy 5.3-5.5: a session ends after a day idle, or when another
            # player's token comes with it.
            try:
                self.tracker.check(
                    client_id=session.client_id,
                    sid=session.sid,
                    sub=session.sub,
                    player_id=token.sub,
                )
            except SessionEnded:
                return self.session_error("session_ended")
            except Exception:  # the store: never let an unchecked session through
                return Denied(
                    503,
                    {"error": "Try again in a moment"},
                    {"Retry-After": "5"},
                )

        for name, key in (
            ("grant", token.grant_id),
            ("agent", token.client_id),
            ("session", f"{session.client_id} {session.sid}" if session else None),
            ("player", token.sub),
        ):
            if key is None:
                continue
            wait = self.limits[name].take(key)
            if wait:
                return self.slow_down(wait)

        needed = sorted({s for s in _scopes_needed(message) if not principal.can(s)})
        if needed:
            return self.insufficient_scope(needed)
        return principal


def _scopes_needed(message) -> set[str]:
    """The scopes the tools a JSON-RPC message (or batch) calls need."""
    from app.mcp_server import _TOOLS_BY_NAME

    messages = message if isinstance(message, list) else [message]
    needed = set()
    for m in messages:
        if isinstance(m, dict) and m.get("method") == "tools/call":
            params = m.get("params") if isinstance(m.get("params"), dict) else {}
            tool = _TOOLS_BY_NAME.get(params.get("name"))
            if tool and tool.get("scope"):
                needed.add(tool["scope"])
    return needed
