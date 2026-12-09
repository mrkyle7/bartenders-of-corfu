"""Who a call to /mcp acts as (app/mcp_auth.py, app/oauth_tokens.py,
app/poppy_session.py, app/safe_fetch.py), without Supabase or the network.

Personal access tokens come first: they must work exactly as before, with
agent sign-in off and on.
"""

import base64
import copy
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app import ai_bots, safe_fetch
from app.ai_bots import AI_STRATEGY, Principal
from app.mcp_auth import Denied, McpAuth
from app.oauth_tokens import AccessTokenVerifier, TokenError
from app.poppy_session import SessionError, SessionVerifier, jwk_thumbprint
from app.user import User

ISSUER = "https://auth.cheetahmoongames.com"
MCP = "https://bartenders.cheetahmoongames.com/mcp"
AGENT = "https://agent.example.com/oauth/client.json"
AGENT_JWKS = "https://agent.example.com/oauth/jwks.json"
PUBLIC_CLIENT = "https://claude.example.com/client.json"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def new_key(kid=None):
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    if kid:
        jwk["kid"] = kid
    return key, jwk


ISSUER_KEY, _ = new_key()
AGENT_KEY, AGENT_JWK = new_key("agent-1")


class Keys:
    """Stands in for PyJWKClient: the issuer's one key."""

    def __init__(self, key=ISSUER_KEY):
        self.key = key.public_key()

    def get_signing_key_from_jwt(self, raw):
        return SimpleNamespace(key=self.key)


def fetch(url):
    if url == AGENT:
        return {"client_id": AGENT, "jwks_uri": AGENT_JWKS}
    if url == AGENT_JWKS:
        return {"keys": [AGENT_JWK]}
    raise safe_fetch.FetchError("unknown")


OWNER = uuid.uuid4()
BOT = uuid.uuid4()
GRANT = "grant-abc"


_TEMPLATE = User("player", "x@example.com", "a-long-password-1")  # hashing is slow


def user(i, **kw):
    u = copy.copy(_TEMPLATE)
    u.id = i
    for k, v in kw.items():
        setattr(u, k, v)
    return u


class Store:
    def __init__(self):
        self.users = {
            OWNER: user(OWNER),
            BOT: user(
                BOT,
                is_bot=True,
                bot_strategy=AI_STRATEGY,
                owner_id=OWNER,
            ),
        }
        self.grants = {
            GRANT: {"account_id": str(OWNER), "client_id": AGENT},
            "grant-public": {"account_id": str(OWNER), "client_id": PUBLIC_CLIENT},
        }
        self.grant_lookups = 0
        self.poppy_sessions = {}
        self.session_reads = 0
        self.session_writes = []
        self.sessions_down = False

    # Poppy Sessions (app/poppy_sessions.py)
    def get_poppy_session(self, key):
        if self.sessions_down:
            raise RuntimeError("down")
        self.session_reads += 1
        row = self.poppy_sessions.get(key)
        return dict(row) if row else None

    def start_poppy_session(self, row):
        if self.sessions_down:
            raise RuntimeError("down")
        self.session_writes.append(("start", row))
        self.poppy_sessions.setdefault(row["key"], dict(row))

    def update_poppy_session(self, key, fields):
        if self.sessions_down:
            raise RuntimeError("down")
        self.session_writes.append(("update", fields))
        self.poppy_sessions[key].update(fields)

    def get_oauth_grant(self, grant_id):
        self.grant_lookups += 1
        return self.grants.get(grant_id)

    def get_users_by_ids(self, ids):
        return [self.users[i] for i in ids if i in self.users]

    def get_user_by_id(self, i):
        return self.users.get(i)


def access_token(**over):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": MCP,
        "iat": now,
        "exp": now + 900,
        "sub": str(OWNER),
        "client_id": AGENT,
        "grant_id": GRANT,
        "scope": "games:read games:play",
        "bot_id": str(BOT),
        "client_auth": "private_key_jwt",
        "jti": uuid.uuid4().hex,
    }
    headers = {"typ": "at+jwt", "kid": "issuer-1"}
    headers.update(over.pop("_headers", {}))
    key = over.pop("_key", ISSUER_KEY)
    alg = over.pop("_alg", "ES256")
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers=headers)


class Agent:
    """A Poppy agent: a published key that delegates to a session key."""

    def __init__(self, sub="person-1"):
        self.session_key, self.session_jwk = new_key()
        self.sub = sub

    def delegation(self, **over):
        now = int(time.time())
        claims = {
            "iss": AGENT,
            "iat": now,
            "exp": now + 3600,
            "cnf": {"jwk": self.session_jwk},
        }
        claims.update(over)
        return jwt.encode(
            claims,
            AGENT_KEY,
            algorithm="ES256",
            headers={"typ": "poppy-delegation+jwt", "kid": "agent-1"},
        )

    def session(self, token, *, key=None, kid=None, dlg=None, **over):
        now = int(time.time())
        claims = {
            "iss": AGENT,
            "aud": ISSUER,
            "sid": "s-1",
            "sub": self.sub,
            "htm": "POST",
            "htu": MCP,
            "iat": now,
            "jti": uuid.uuid4().hex,
            "ath": b64(hashlib.sha256(token.encode()).digest()),
        }
        claims.update(over)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(
            claims,
            key or self.session_key,
            algorithm="ES256",
            headers={
                "typ": "poppy-session+jwt",
                "kid": kid or jwk_thumbprint(self.session_jwk),
                "poppy_dlg": dlg or self.delegation(),
            },
        )


def make_auth(enabled=True, store=None):
    store = store or Store()
    return McpAuth(
        store,
        enabled=lambda: enabled,
        tokens=AccessTokenVerifier(issuer=ISSUER, audience=MCP, keys=Keys()),
        sessions=SessionVerifier(
            audiences={ISSUER, "https://bartenders.cheetahmoongames.com"}, fetch=fetch
        ),
    )


def call(auth, token=None, session=None, version="1.0", message=None):
    headers = {}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    if session is not None:
        headers["poppy-session"] = session
    if version is not None:
        headers["poppy-version"] = version
    return auth.authenticate(headers, "POST", message or {"method": "tools/list"})


# ── Personal access tokens: unchanged ─────────────────────────


@pytest.fixture
def pat(monkeypatch):
    principal = Principal(
        bot_id=BOT, bot_name="b", owner_id=OWNER, scopes=frozenset({"games:read"})
    )
    seen = []

    def fake(raw, store):
        seen.append(raw)
        return principal if raw == "bocpat_good" else None

    monkeypatch.setattr(ai_bots, "authenticate", fake)
    return principal, seen


@pytest.mark.parametrize("enabled", [False, True])
def test_a_personal_access_token_works_as_before(pat, enabled):
    principal, seen = pat
    assert call(make_auth(enabled), "bocpat_good") is principal
    assert seen == ["bocpat_good"]


def test_with_sign_in_off_the_401s_are_exactly_as_before(pat):
    auth = make_auth(False)
    for denied in (call(auth), call(auth, "bocpat_bad"), call(auth, access_token())):
        assert isinstance(denied, Denied) and denied.status == 401
        assert denied.body == {
            "error": "A personal access token is required: Authorization: Bearer <token>"
        }
        assert denied.headers == {
            "WWW-Authenticate": 'Bearer realm="bartenders-mcp", error="invalid_token"'
        }


def test_with_sign_in_off_a_jwt_is_never_read_as_one(pat):
    store = Store()
    _, seen = pat
    call(make_auth(False, store), access_token())
    assert store.grant_lookups == 0 and len(seen) == 1


def test_a_personal_access_token_keeps_its_tool_error_for_a_missing_scope(pat):
    # Only OAuth principals get a 403: a PAT gets the tool error it always did.
    message = {"method": "tools/call", "params": {"name": "take_action"}}
    assert call(make_auth(True), "bocpat_good", message=message) is pat[0]


# ── Answers while sign-in is on ───────────────────────────────


def test_no_token_points_at_the_resource_metadata():
    denied = call(make_auth())
    assert denied.status == 401
    challenge = denied.headers["WWW-Authenticate"]
    assert (
        'resource_metadata="https://bartenders.cheetahmoongames.com/.well-known/oauth-protected-resource/mcp"'
        in challenge
    )
    # tools/list needs only the read scope (RFC 6750 3.1: name what's needed).
    assert 'scope="games:read"' in challenge
    assert "error=" not in challenge


@pytest.mark.parametrize(
    "message,scope",
    [
        ({"method": "tools/call", "params": {"name": "take_action"}}, "games:play"),
        ({"method": "tools/call", "params": {"name": "get_table"}}, "games:read"),
        ({"method": "initialize"}, "games:read"),
        (None, "games:read"),
    ],
)
def test_no_token_names_the_scope_the_call_needs(message, scope):
    denied = make_auth().authenticate({}, "POST", message)
    challenge = denied.headers["WWW-Authenticate"]
    assert denied.status == 401
    assert f'scope="{scope}"' in challenge
    assert "resource_metadata=" in challenge
    assert "error=" not in challenge


def test_a_bad_token_is_invalid_token(pat):
    for raw in ("bocpat_bad", "a.b.c", access_token(_key=new_key()[0])):
        denied = call(make_auth(), raw)
        assert denied.status == 401
        assert 'error="invalid_token"' in denied.headers["WWW-Authenticate"]
        assert "resource_metadata=" in denied.headers["WWW-Authenticate"]


# ── OAuth access tokens ───────────────────────────────────────


def test_a_signed_in_agent_plays_as_its_bot():
    agent = Agent()
    token = access_token()
    principal = call(make_auth(), token, agent.session(token))
    assert isinstance(principal, Principal)
    assert (principal.bot_id, principal.owner_id) == (BOT, OWNER)
    assert principal.grant_id == GRANT and principal.client_id == AGENT
    assert principal.token_id is None
    assert principal.scopes == {"games:read", "games:play"}


@pytest.mark.parametrize(
    "over",
    [
        {"aud": "https://bartenders.cheetahmoongames.com"},
        {"aud": [MCP, "https://other.example.com"]},
        {"iss": "https://evil.example.com"},
        {"exp": int(time.time()) - 60},
        {"cnf": {"jkt": "abc"}},
        {"_headers": {"typ": "JWT"}},
        {"_alg": "HS256", "_key": "x" * 32},
        {"bot_id": "not-a-uuid"},
        {"bot_id": None},
        {"grant_id": None},
        {"sub": "someone"},
    ],
)
def test_tokens_that_arent_exactly_right_are_refused(over):
    with pytest.raises(TokenError):
        AccessTokenVerifier(issuer=ISSUER, audience=MCP, keys=Keys()).verify(
            access_token(**over)
        )


def test_a_disconnected_grant_is_refused_at_once():
    store = Store()
    auth = make_auth(store=store)
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    assert isinstance(call(auth, token), Principal)
    del store.grants["grant-public"]
    assert call(auth, token).status == 401


def test_a_grant_for_someone_else_is_refused():
    store = Store()
    store.grants["grant-public"]["account_id"] = str(uuid.uuid4())
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    assert call(make_auth(store=store), token).status == 401


def test_a_bot_the_player_doesnt_own_is_refused():
    store = Store()
    store.users[BOT].owner_id = uuid.uuid4()
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    assert call(make_auth(store=store), token).status == 401


def test_a_missing_scope_is_403_naming_it():
    token = access_token(
        client_auth="none",
        client_id=PUBLIC_CLIENT,
        grant_id="grant-public",
        scope="games:read",
    )
    auth = make_auth()
    message = {
        "method": "tools/call",
        "params": {"name": "take_action", "arguments": {}},
    }
    denied = call(auth, token, message=message)
    assert denied.status == 403
    assert denied.body["error"] == "insufficient_scope"
    assert 'error="insufficient_scope"' in denied.headers["WWW-Authenticate"]
    assert 'scope="games:play"' in denied.headers["WWW-Authenticate"]
    reading = {"method": "tools/call", "params": {"name": "whoami"}}
    assert isinstance(call(auth, token, message=reading), Principal)


def test_a_public_client_needs_no_session_but_one_it_sends_is_checked():
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    auth = make_auth()
    assert isinstance(call(auth, token), Principal)
    assert call(auth, token, session="junk").status == 400


# ── Poppy sessions ────────────────────────────────────────────


def test_a_poppy_agent_must_send_a_session():
    denied = call(make_auth(), access_token())
    assert denied.status == 400 and denied.body == {"error": "invalid_session"}


def test_an_unknown_poppy_version_is_refused():
    agent = Agent()
    token = access_token()
    for version in ("2.0", None):
        denied = call(make_auth(), token, agent.session(token), version=version)
        assert denied.status == 400 and denied.body == {"error": "version_unsupported"}


def bad_sessions():
    """(name, build(agent, token)) for sessions that must be refused."""
    other_key, other_jwk = new_key()
    return [
        ("wrong ath", lambda a, t: a.session(t, ath=b64(b"x" * 32))),
        ("no ath", lambda a, t: a.session(t, ath=None)),
        ("wrong htm", lambda a, t: a.session(t, htm="GET")),
        (
            "wrong htu",
            lambda a, t: a.session(
                t, htu="https://bartenders.cheetahmoongames.com/other"
            ),
        ),
        ("stale iat", lambda a, t: a.session(t, iat=int(time.time()) - 120)),
        ("future iat", lambda a, t: a.session(t, iat=int(time.time()) + 120)),
        ("wrong aud", lambda a, t: a.session(t, aud="https://other.example.com")),
        ("bad kid", lambda a, t: a.session(t, kid="nope")),
        (
            "other agent",
            lambda a, t: a.session(t, iss="https://evil.example.com/c.json"),
        ),
        (
            "signed directly by the published key",
            lambda a, t: a.session(
                t,
                key=AGENT_KEY,
                kid=jwk_thumbprint(AGENT_JWK),
                dlg=a.delegation(
                    cnf={"jwk": {k: v for k, v in AGENT_JWK.items() if k != "kid"}}
                ),
            ),
        ),
        ("signed by an undelegated key", lambda a, t: a.session(t, key=other_key)),
        (
            "delegation signed by an unpublished key",
            lambda a, t: a.session(
                t,
                dlg=jwt.encode(
                    {
                        "iss": AGENT,
                        "iat": int(time.time()),
                        "exp": int(time.time()) + 60,
                        "cnf": {"jwk": a.session_jwk},
                    },
                    other_key,
                    algorithm="ES256",
                    headers={"typ": "poppy-delegation+jwt", "kid": "agent-1"},
                ),
            ),
        ),
        (
            "delegation over 24 hours",
            lambda a, t: a.session(
                t, dlg=a.delegation(exp=int(time.time()) + 25 * 3600)
            ),
        ),
        (
            "expired delegation",
            lambda a, t: a.session(
                t,
                dlg=a.delegation(
                    iat=int(time.time()) - 7200, exp=int(time.time()) - 3600
                ),
            ),
        ),
        (
            "delegation naming a user",
            lambda a, t: a.session(t, dlg=a.delegation(sub="person-1")),
        ),
        (
            "delegation without cnf",
            lambda a, t: a.session(t, dlg=a.delegation(cnf=None)),
        ),
    ]


@pytest.mark.parametrize(
    "name,build", bad_sessions(), ids=[n for n, _ in bad_sessions()]
)
def test_bad_sessions_are_400(name, build):
    agent = Agent()
    token = access_token()
    denied = call(make_auth(), token, build(agent, token))
    assert isinstance(denied, Denied), name
    assert denied.status == 400 and denied.body == {"error": "invalid_session"}


def test_a_session_is_accepted_once():
    agent = Agent()
    token = access_token()
    auth = make_auth()
    session = agent.session(token)
    assert isinstance(call(auth, token, session), Principal)
    assert call(auth, token, session).status == 400


def test_one_delegated_key_speaks_for_one_person():
    agent = Agent("person-1")
    token = access_token()
    auth = make_auth()
    assert isinstance(call(auth, token, agent.session(token)), Principal)
    assert call(auth, token, agent.session(token, sub="person-2")).status == 400


def test_the_session_must_be_from_the_tokens_agent():
    agent = Agent()
    token = access_token(client_id="https://other.example.com/c.json")
    assert call(make_auth(), token, agent.session(token)).status == 400


def test_the_agent_keys_are_fetched_from_its_own_host_only():
    def elsewhere(url):
        if url == AGENT:
            return {
                "client_id": AGENT,
                "jwks_uri": "https://keys.example.net/jwks.json",
            }
        return {"keys": [AGENT_JWK]}

    agent = Agent()
    token = access_token()
    sessions = SessionVerifier(audiences={ISSUER}, fetch=elsewhere)
    with pytest.raises(SessionError):
        sessions.verify(
            header=agent.session(token),
            version="1.0",
            method="POST",
            url=MCP,
            access_token=token,
            token_client_id=AGENT,
        )


def test_the_company_identifier_may_be_the_domain():
    agent = Agent()
    token = access_token()
    session = agent.session(token, aud="https://bartenders.cheetahmoongames.com")
    assert isinstance(call(make_auth(), token, session), Principal)


# ── Rate limits ───────────────────────────────────────────────


def test_too_many_calls_on_one_grant_are_429():
    clock = [1000.0]
    store = Store()
    auth = McpAuth(
        store,
        enabled=lambda: True,
        tokens=AccessTokenVerifier(issuer=ISSUER, audience=MCP, keys=Keys()),
        sessions=SessionVerifier(audiences={ISSUER}, fetch=fetch),
        clock=lambda: clock[0],
    )
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    for _ in range(120):
        assert isinstance(call(auth, token), Principal)
    denied = call(auth, token)
    assert denied.status == 429 and int(denied.headers["Retry-After"]) >= 1
    clock[0] += 61
    assert isinstance(call(auth, token), Principal)


# ── Nothing secret leaves in an answer ───────────────────────


def test_answers_never_echo_the_token_or_session():
    agent = Agent()
    token = access_token()
    session = agent.session(token, htm="GET")
    auth = make_auth()
    for denied in (
        call(auth, token),
        call(auth, token, session),
        call(auth, token + "x"),
    ):
        text = json.dumps([denied.body, denied.headers])
        assert token not in text and session not in text and GRANT not in text


# ── Fetching agents' documents ────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://agent.example.com/c.json",
        "https://127.0.0.1/c.json",
        "https://[::1]/c.json",
        "https://localhost/c.json",
        "https://metadata.google.internal/c.json",
        "https://user:pw@agent.example.com/c.json",
        "https://agent.example.com:8443/c.json",
        "https://intranet/c.json",
    ],
)
def test_only_public_https_urls_are_fetched(url):
    with pytest.raises(safe_fetch.FetchError):
        safe_fetch.check_url(url)


@pytest.mark.parametrize(
    "addr", ["10.0.0.1", "169.254.169.254", "127.0.0.1", "::1", "fd00::1"]
)
def test_hosts_resolving_to_private_addresses_are_refused(monkeypatch, addr):
    monkeypatch.setattr(
        safe_fetch.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (addr, 443))]
    )
    with pytest.raises(safe_fetch.FetchError):
        safe_fetch.fetch_json("https://agent.example.com/c.json")


def test_big_redirected_or_junk_answers_are_refused():
    ok = lambda host: "93.184.216.34"  # noqa: E731
    cases = [
        (200, b"x" * (safe_fetch.MAX_BYTES + 1)),
        (302, b""),
        (200, b"not json"),
    ]
    for status, body in cases:
        with pytest.raises(safe_fetch.FetchError):
            safe_fetch.fetch_json(
                "https://agent.example.com/c.json",
                resolve=ok,
                connect=lambda a, h, p, s=status, b=body: (s, b),
            )
    assert safe_fetch.fetch_json(
        "https://agent.example.com/c.json",
        resolve=ok,
        connect=lambda a, h, p: (200, b'{"a": 1}'),
    ) == {"a": 1}


# ── Poppy-Version (3.4) ──────────────────────────────────────


@pytest.mark.parametrize("version", ["1.0", "1.1", "1.12"])
def test_any_1x_poppy_version_is_accepted(version):
    agent = Agent()
    token = access_token()
    assert isinstance(
        call(make_auth(), token, agent.session(token), version=version), Principal
    )


@pytest.mark.parametrize("version", [None, "", "1", "2.0", "1.0.0", "v1.0", "10.0"])
def test_a_missing_or_other_poppy_version_is_refused(version):
    agent = Agent()
    token = access_token()
    denied = call(make_auth(), token, agent.session(token), version=version)
    assert denied.status == 400 and denied.body == {"error": "version_unsupported"}


# ── Poppy Sessions end (5.3-5.5) ─────────────────────────────


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def tracked_auth(store, clock):
    from app.poppy_sessions import SessionTracker

    return McpAuth(
        store,
        enabled=lambda: True,
        tokens=AccessTokenVerifier(issuer=ISSUER, audience=MCP, keys=Keys()),
        sessions=SessionVerifier(audiences={ISSUER}, fetch=fetch),
        tracker=SessionTracker(store, clock=clock),
    )


def tracked_call(auth, agent, token, clock):
    # Session JWTs carry real time; the tracker's own clock moves on.
    return call(auth, token, agent.session(token))


def test_a_session_starts_with_its_first_request_and_stores_only_a_hash():
    store, clock = Store(), Clock()
    auth = tracked_auth(store, clock)
    agent = Agent("person-1")
    token = access_token()
    assert isinstance(tracked_call(auth, agent, token, clock), Principal)
    [(key, row)] = store.poppy_sessions.items()
    assert len(key) == 64 and row["player_id"] == str(OWNER)
    text = json.dumps(row)
    for raw in (AGENT, "s-1", "person-1"):
        assert raw not in key and raw not in text


def test_a_day_idle_ends_the_session_and_it_stays_ended():
    store, clock = Store(), Clock()
    auth = tracked_auth(store, clock)
    agent = Agent()
    token = access_token()
    assert isinstance(tracked_call(auth, agent, token, clock), Principal)
    clock.now += 23 * 3600
    assert isinstance(tracked_call(auth, agent, token, clock), Principal)
    clock.now += 24 * 3600 + 1
    denied = tracked_call(auth, agent, token, clock)
    assert denied.status == 400 and denied.body == {"error": "session_ended"}
    [row] = store.poppy_sessions.values()
    assert row["ended_at"]
    # Remembered for 7 days, so the cleanup deletes it then.
    ended = datetime.fromisoformat(row["ended_at"])
    assert datetime.fromisoformat(row["expires_at"]) - ended == timedelta(days=7)
    # A fresh instance (no cache) still refuses it.
    other = tracked_auth(store, clock)
    assert tracked_call(other, agent, token, clock).body == {"error": "session_ended"}


def test_another_players_token_ends_the_session_for_both():
    store, clock = Store(), Clock()
    bob, bobs_bot = uuid.uuid4(), uuid.uuid4()
    store.users[bob] = user(bob)
    store.users[bobs_bot] = user(
        bobs_bot, is_bot=True, bot_strategy=AI_STRATEGY, owner_id=bob
    )
    store.grants["grant-bob"] = {"account_id": str(bob), "client_id": AGENT}
    auth = tracked_auth(store, clock)
    agent = Agent()
    mine = access_token()
    assert isinstance(tracked_call(auth, agent, mine, clock), Principal)
    bobs = access_token(sub=str(bob), bot_id=str(bobs_bot), grant_id="grant-bob")
    assert tracked_call(auth, agent, bobs, clock).body == {"error": "session_ended"}
    assert tracked_call(auth, agent, mine, clock).body == {"error": "session_ended"}
    # A new session (another sid) for Bob is fine.
    fresh = call(auth, bobs, agent.session(bobs, sid="s-2"))
    assert isinstance(fresh, Principal)


def test_last_used_is_written_at_most_every_ten_minutes_and_reads_are_cached():
    store, clock = Store(), Clock()
    auth = tracked_auth(store, clock)
    agent = Agent()
    token = access_token()
    tracked_call(auth, agent, token, clock)
    reads, writes = store.session_reads, len(store.session_writes)
    for _ in range(5):
        clock.now += 5
        assert isinstance(tracked_call(auth, agent, token, clock), Principal)
    assert store.session_reads == reads  # cached for a minute
    assert len(store.session_writes) == writes
    clock.now += 9 * 60
    tracked_call(auth, agent, token, clock)
    assert len(store.session_writes) == writes  # under 10 minutes: no write
    clock.now += 61
    tracked_call(auth, agent, token, clock)
    assert store.session_writes[-1][0] == "update"
    assert "last_used_at" in store.session_writes[-1][1]


def test_if_sessions_cant_be_checked_the_call_is_refused():
    store, clock = Store(), Clock()
    store.sessions_down = True
    agent = Agent()
    token = access_token()
    denied = tracked_call(tracked_auth(store, clock), agent, token, clock)
    assert denied.status == 503 and denied.headers["Retry-After"]


def test_a_public_client_without_a_session_isnt_tracked():
    store, clock = Store(), Clock()
    token = access_token(
        client_auth="none", client_id=PUBLIC_CLIENT, grant_id="grant-public"
    )
    assert isinstance(call(tracked_auth(store, clock), token), Principal)
    assert store.poppy_sessions == {}
