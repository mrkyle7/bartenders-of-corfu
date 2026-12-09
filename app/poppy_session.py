"""Checking a Poppy agent's ``Poppy-Session`` header (Personal Agent Protocol
1.0, section 5; docs/oauth.md).

A Poppy agent (one that signs in with ``private_key_jwt``) sends, with every
call, a short-lived session JWT signed by a *delegated* key. The delegation
(``poppy_dlg``, in the session JWT's header) is a JWT signed by one of the
agent's published keys (its ``jwks_uri``) and carries the delegated public
key as ``cnf.jwk``. So, before trusting the session:

1. fetch the agent's client metadata (its ``client_id`` URL) and keys,
   safely (app/safe_fetch.py), keys on the agent's own host;
2. check the delegation: ``typ`` poppy-delegation+jwt, ES256 or PS384, signed
   by a published key, ``iss`` the agent, not expired, at most 24 hours long,
   ``cnf.jwk`` a public P-256 key;
3. check the session: ``typ`` poppy-session+jwt, ES256, signed by that
   delegated key (``kid`` its thumbprint) and *not* directly by a published
   key, ``iss`` the agent (and the access token's ``client_id``), ``aud``
   this company, ``htm``/``htu`` this request, ``iat`` within a minute,
   ``ath`` the access token's hash, ``jti`` never seen before, ``sid`` and
   ``sub`` present; one delegated key, one ``sub``.

Any failure is ``SessionError`` (HTTP 400 ``invalid_session``); a missing or
unknown ``Poppy-Version`` is ``version_unsupported``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import jwt
from jwt.algorithms import ECAlgorithm, RSAPSSAlgorithm

from app import safe_fetch

# Poppy-Version: any 1.x (3.4); missing or anything else is version_unsupported.
SUPPORTED_VERSION = re.compile(r"^1\.\d{1,3}$")
IAT_WINDOW_S = 60
MAX_DELEGATION_S = 24 * 60 * 60
METADATA_TTL_S = 300


class SessionError(Exception):
    def __init__(self, code: str = "invalid_session"):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Session:
    client_id: str
    sid: str
    sub: str


def b64url_sha256(value: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest())
        .rstrip(b"=")
        .decode()
    )


def jwk_thumbprint(jwk: dict) -> str:
    """RFC 7638 thumbprint of a public EC or RSA key."""
    if jwk.get("kty") == "EC":
        members = {k: jwk[k] for k in ("crv", "kty", "x", "y")}
    elif jwk.get("kty") == "RSA":
        members = {k: jwk[k] for k in ("e", "kty", "n")}
    else:
        raise SessionError()
    canon = json.dumps(members, separators=(",", ":"), sort_keys=True)
    return (
        base64.urlsafe_b64encode(hashlib.sha256(canon.encode()).digest())
        .rstrip(b"=")
        .decode()
    )


def _header(token: str) -> dict:
    try:
        return jwt.get_unverified_header(token)
    except jwt.PyJWTError as e:
        raise SessionError() from e


def _public_key(jwk: dict, alg: str):
    if any(k in jwk for k in ("d", "p", "q", "dp", "dq", "qi")):
        raise SessionError()  # private members: never
    try:
        if alg == "ES256":
            if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
                raise SessionError()
            return ECAlgorithm.from_jwk(json.dumps(jwk))
        if alg == "PS384":
            if jwk.get("kty") != "RSA":
                raise SessionError()
            return RSAPSSAlgorithm.from_jwk(json.dumps(jwk))
    except (ValueError, KeyError, jwt.PyJWTError) as e:
        raise SessionError() from e
    raise SessionError()


class SessionVerifier:
    """Checks Poppy-Session headers. Keeps agents' metadata for 5 minutes,
    seen ``jti`` values for as long as they could be replayed, and which
    ``sub`` each delegated key has signed for."""

    def __init__(
        self, *, audiences: set[str], fetch=safe_fetch.fetch_json, clock=time.time
    ):
        self.audiences = audiences
        self.fetch = fetch
        self.clock = clock
        self._lock = threading.Lock()
        self._agents: dict[str, tuple[float, list[dict]]] = {}
        self._jtis: dict[str, float] = {}
        self._key_subs: dict[str, tuple[str, float]] = {}

    # ── The agent's published keys ─────────────────────────────

    def _agent_keys(self, client_id: str) -> list[dict]:
        now = self.clock()
        with self._lock:
            hit = self._agents.get(client_id)
            if hit and hit[0] > now:
                return hit[1]
        try:
            meta = self.fetch(client_id)
            if not isinstance(meta, dict) or meta.get("client_id") != client_id:
                raise SessionError()
            jwks_uri = meta.get("jwks_uri")
            if (
                not isinstance(jwks_uri, str)
                or urlsplit(jwks_uri).hostname != urlsplit(client_id).hostname
            ):
                raise SessionError()
            jwks = self.fetch(jwks_uri)
        except safe_fetch.FetchError as e:
            raise SessionError() from e
        keys = jwks.get("keys") if isinstance(jwks, dict) else None
        if not isinstance(keys, list) or not keys:
            raise SessionError()
        with self._lock:
            if len(self._agents) > 1000:
                self._agents.clear()
            self._agents[client_id] = (now + METADATA_TTL_S, keys)
        return keys

    # ── Checking ───────────────────────────────────────────────

    def verify(
        self,
        *,
        header: str | None,
        version: str | None,
        method: str,
        url: str,
        access_token: str | None,
        token_client_id: str | None,
    ) -> Session:
        if not isinstance(version, str) or not SUPPORTED_VERSION.match(version.strip()):
            raise SessionError("version_unsupported")
        if not header or len(header) > 16_384:
            raise SessionError()
        now = self.clock()

        sess_header = _header(header)
        if (
            sess_header.get("typ") != "poppy-session+jwt"
            or sess_header.get("alg") != "ES256"
        ):
            raise SessionError()
        dlg = sess_header.get("poppy_dlg")
        if not isinstance(dlg, str):
            raise SessionError()
        try:
            unverified = jwt.decode(header, options={"verify_signature": False})
        except jwt.PyJWTError as e:
            raise SessionError() from e
        client_id = unverified.get("iss")
        if not isinstance(client_id, str) or not client_id.startswith("https://"):
            raise SessionError()
        if token_client_id is not None and client_id != token_client_id:
            raise SessionError()

        # The delegation, signed by one of the agent's published keys.
        published = self._agent_keys(client_id)
        dlg_header = _header(dlg)
        dlg_alg = dlg_header.get("alg")
        if dlg_header.get("typ") != "poppy-delegation+jwt" or dlg_alg not in (
            "ES256",
            "PS384",
        ):
            raise SessionError()
        signer = next(
            (
                k
                for k in published
                if isinstance(k, dict) and k.get("kid") == dlg_header.get("kid")
            ),
            None,
        )
        if signer is None:
            raise SessionError()
        try:
            delegation = jwt.decode(
                dlg,
                _public_key(signer, dlg_alg),
                algorithms=[dlg_alg],
                issuer=client_id,
                options={"require": ["iss", "iat", "exp", "cnf"], "verify_aud": False},
                leeway=5,
            )
        except jwt.PyJWTError as e:
            raise SessionError() from e
        if delegation["exp"] - delegation["iat"] > MAX_DELEGATION_S:
            raise SessionError()
        if any(k in delegation for k in ("sub", "agent_id", "aud")):
            raise SessionError()  # a delegation carries nothing about the user
        cnf = delegation.get("cnf")
        delegated = cnf.get("jwk") if isinstance(cnf, dict) else None
        if not isinstance(delegated, dict):
            raise SessionError()
        delegated_kid = jwk_thumbprint(delegated)
        # A session must be signed by a delegated key, never directly by a
        # published one.
        published_thumbs = set()
        for k in published:
            try:
                published_thumbs.add(jwk_thumbprint(k))
            except (SessionError, KeyError):
                continue
        if delegated_kid in published_thumbs:
            raise SessionError()
        if sess_header.get("kid") != delegated_kid:
            raise SessionError()

        # The session, signed by the delegated key.
        try:
            claims = jwt.decode(
                header,
                _public_key(delegated, "ES256"),
                algorithms=["ES256"],
                issuer=client_id,
                options={
                    "require": ["iss", "aud", "sid", "sub", "htm", "htu", "iat", "jti"],
                    "verify_aud": False,
                },
            )
        except jwt.PyJWTError as e:
            raise SessionError() from e
        if not isinstance(claims["aud"], str) or claims["aud"] not in self.audiences:
            raise SessionError()
        if claims["htm"] != method.upper() or claims["htu"] != url:
            raise SessionError()
        if (
            not isinstance(claims["iat"], (int, float))
            or abs(now - claims["iat"]) > IAT_WINDOW_S
        ):
            raise SessionError()
        for name in ("sid", "sub", "jti"):
            if (
                not isinstance(claims[name], str)
                or not claims[name]
                or len(claims[name]) > 512
            ):
                raise SessionError()
        if access_token is not None:
            if claims.get("ath") != b64url_sha256(access_token):
                raise SessionError()
        elif "ath" in claims:
            raise SessionError()

        with self._lock:
            # Each jti once (kept past the window it could be accepted in).
            for k in [k for k, exp in self._jtis.items() if exp < now]:
                del self._jtis[k]
            jti_key = f"{client_id} {claims['jti']}"
            if jti_key in self._jtis:
                raise SessionError()
            self._jtis[jti_key] = now + 2 * IAT_WINDOW_S
            # One delegated key, one sub.
            for k in [k for k, (_, exp) in self._key_subs.items() if exp < now]:
                del self._key_subs[k]
            seen = self._key_subs.get(delegated_kid)
            if seen and seen[0] != claims["sub"]:
                raise SessionError()
            self._key_subs[delegated_kid] = (claims["sub"], delegation["exp"])

        return Session(client_id=client_id, sid=claims["sid"], sub=claims["sub"])
