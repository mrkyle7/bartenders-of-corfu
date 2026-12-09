"""OAuth access tokens from the shared agent sign-in (auth.cheetahmoongames.com;
docs/oauth.md), checked for the MCP server.

A token is a JWT the issuer signed: header ``alg`` ES256 and ``typ`` at+jwt,
``iss`` the issuer, ``aud`` exactly this server's MCP URL, not expired, no
``cnf`` (no proof-of-possession tokens here), with ``sub`` (the player's
account id), ``client_id`` (the agent), ``scope``, ``grant_id`` and
``bot_id`` (the player's AI bot it plays as, chosen on the consent page).

Then, on every call, the grant is looked up (``oauth_grant``): it must still
exist, for the same player and agent, so Disconnect works at once. And the
bot and its owner are checked as for a personal access token.

Every failure is ``TokenError``; callers answer 401 ``invalid_token``
without saying why.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID

import jwt

from app.ai_bots import SCOPES, AiBotError, Principal, _require_owner, is_ai_bot

ISSUER = os.environ.get("OAUTH_ISSUER", "https://auth.cheetahmoongames.com").rstrip("/")
MCP_URL = os.environ.get("MCP_URL", "https://bartenders.cheetahmoongames.com/mcp")


class TokenError(Exception):
    pass


@dataclass(frozen=True)
class AccessToken:
    raw: str
    sub: str
    client_id: str
    grant_id: str
    scopes: frozenset[str]
    bot_id: UUID
    client_auth: (
        str  # "none" (a public PKCE client) or "private_key_jwt" (a Poppy agent)
    )


def looks_like_jwt(raw: str) -> bool:
    return raw.count(".") == 2 and not raw.startswith("bocpat_")


class AccessTokenVerifier:
    def __init__(self, *, issuer: str = ISSUER, audience: str = MCP_URL, keys=None):
        self.issuer = issuer
        self.audience = audience
        # The issuer's public keys, cached; fetched again for a kid it hasn't seen.
        self.keys = keys or jwt.PyJWKClient(
            f"{issuer}/oauth/jwks", cache_keys=True, lifespan=600, timeout=5
        )

    def verify(self, raw: str) -> AccessToken:
        if not raw or len(raw) > 8192:
            raise TokenError()
        try:
            header = jwt.get_unverified_header(raw)
            if header.get("alg") != "ES256" or header.get("typ") != "at+jwt":
                raise TokenError()
            key = self.keys.get_signing_key_from_jwt(raw).key
            claims = jwt.decode(
                raw,
                key,
                algorithms=["ES256"],
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": [
                        "iss",
                        "aud",
                        "exp",
                        "iat",
                        "sub",
                        "client_id",
                        "grant_id",
                        "scope",
                    ]
                },
                leeway=5,
            )
        except TokenError:
            raise
        except Exception as e:  # PyJWTError, a key fetch failing, junk
            raise TokenError() from e
        # Exactly this server, as one audience.
        if claims["aud"] != self.audience:
            raise TokenError()
        if "cnf" in claims:
            raise TokenError()
        for name in ("sub", "client_id", "grant_id", "scope"):
            if not isinstance(claims[name], str) or not claims[name]:
                raise TokenError()
        try:
            bot_id = UUID(str(claims.get("bot_id")))
            UUID(claims["sub"])
        except ValueError as e:
            raise TokenError() from e
        scopes = frozenset(s for s in claims["scope"].split(" ") if s in SCOPES)
        client_auth = claims.get("client_auth")
        return AccessToken(
            raw=raw,
            sub=claims["sub"].lower(),
            client_id=claims["client_id"],
            grant_id=claims["grant_id"],
            scopes=scopes,
            bot_id=bot_id,
            # Unknown: treat as a Poppy agent, which must also send a session.
            client_auth=client_auth
            if client_auth in ("none", "private_key_jwt")
            else "private_key_jwt",
        )


def principal_for(token: AccessToken, store) -> Principal:
    """Who the token acts as, if its grant still stands; else TokenError."""
    grant = store.get_oauth_grant(token.grant_id)
    if not grant:
        raise TokenError()
    if (
        str(grant.get("account_id", "")).lower() != token.sub
        or grant.get("client_id") != token.client_id
    ):
        raise TokenError()
    owner_id = UUID(token.sub)
    users = {u.id: u for u in store.get_users_by_ids({token.bot_id, owner_id})}
    bot, owner = users.get(token.bot_id), users.get(owner_id)
    if (
        not is_ai_bot(bot)
        or bot.owner_id != owner_id
        or bot.status != "active"
        or getattr(bot, "deleted_at", None)
    ):
        raise TokenError()
    try:
        _require_owner(owner)
    except AiBotError as e:
        raise TokenError() from e
    return Principal(
        bot_id=token.bot_id,
        bot_name=bot.username,
        owner_id=owner_id,
        scopes=token.scopes,
        grant_id=token.grant_id,
        client_id=token.client_id,
    )
