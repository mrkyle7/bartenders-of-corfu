"""Discovery documents for agents (docs/oauth.md), each dark until its flag:

- ``/.well-known/oauth-protected-resource`` (this domain) and
  ``/.well-known/oauth-protected-resource/mcp`` (the MCP server), RFC 9728,
  naming the shared issuer: served while ``OAUTH_ENABLED`` is on, since an
  agent can't sign in without them (the 401 from /mcp points at the second).
- ``/.well-known/poppy.json`` (Personal Agent Protocol 1.0, section 3): only
  while ``POPPY_ENABLED`` is on too, so Poppy agents find the site last.

Off, each answers 404, as if it weren't there. On, ``Access-Control-Allow-
Origin: *`` (they're public, and agents in browsers read them).

The scopes and their hints copy the issuer's (cheetahmoongames
``auth/src/scopes.js``): change both together.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from app.mcp_auth import oauth_enabled
from app.oauth_tokens import ISSUER, MCP_URL

ORGANIZATION = "Cheetah Moon Games"

# The issuer's scopes (auth/src/scopes.js), as Poppy publishes them.
SCOPES = {
    "games:read": "See the games you play here, the tables you sit at and whose turn it is.",
    "games:play": "Make moves in your games for you. Moves can be undone in the game, as yours can.",
}
SCOPE_HINTS = {
    "games:read": {"changes": "none", "personal_data": True},
    "games:play": {"changes": "reversible", "personal_data": False},
}

HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Cache-Control": "public, max-age=300",
}


def poppy_enabled() -> bool:
    return oauth_enabled() and os.environ.get("POPPY_ENABLED", "").lower() == "true"


def origin(url: str = MCP_URL) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


def _resource(resource: str, mcp_url: str, issuer: str) -> dict:
    return {
        "resource": resource,
        "resource_name": "Bartenders of Corfu",
        "authorization_servers": [issuer],
        "scopes_supported": list(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_documentation": f"{origin(mcp_url)}/ai-bots",
    }


def domain_metadata(mcp_url: str = MCP_URL, issuer: str = ISSUER) -> dict:
    """This domain's protected resource metadata: ``resource`` exactly
    ``https://{domain}`` (Poppy 3.3)."""
    return _resource(origin(mcp_url), mcp_url, issuer)


def mcp_metadata(mcp_url: str = MCP_URL, issuer: str = ISSUER) -> dict:
    """The MCP server's: ``resource`` exactly its URL (Poppy 7)."""
    return _resource(mcp_url, mcp_url, issuer)


def mcp_metadata_path(mcp_url: str = MCP_URL) -> str:
    return "/.well-known/oauth-protected-resource" + urlsplit(mcp_url).path


def poppy_json(mcp_url: str = MCP_URL, issuer: str = ISSUER) -> dict:
    return {
        "protocol_version": "1.0",
        "organization": {
            "name": ORGANIZATION,
            "domain": urlsplit(mcp_url).netloc,
            "logo_uri": f"{origin(mcp_url)}/static/bartenders.png",
        },
        "auth": {
            "issuer": issuer,
            "scopes": dict(SCOPES),
            "scope_hints": {k: dict(v) for k, v in SCOPE_HINTS.items()},
        },
        "apis": [
            {
                "type": "mcp",
                "url": mcp_url,
                "description": (
                    "Play Bartenders of Corfu as one of your AI bots: see its "
                    "tables, whose turn it is, the moves it can make, and make them."
                ),
            }
        ],
    }
