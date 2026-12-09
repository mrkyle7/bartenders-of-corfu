"""Discovery documents for agents (app/discovery.py): their shape, per RFC
9728 and the Personal Agent Protocol 1.0, and that they agree with the issuer
and with /mcp."""

from urllib.parse import urlsplit

import pytest

from app import ai_bots, discovery
from app.mcp_auth import McpAuth
from app.oauth_tokens import AccessTokenVerifier

MCP = "https://bartenders.cheetahmoongames.com/mcp"
ISSUER = "https://auth.cheetahmoongames.com"


def test_the_domain_metadata_names_the_domain_and_the_issuer():
    doc = discovery.domain_metadata(MCP, ISSUER)
    assert doc["resource"] == "https://bartenders.cheetahmoongames.com"
    assert doc["authorization_servers"] == [ISSUER]
    assert doc["bearer_methods_supported"] == ["header"]


def test_the_mcp_metadata_names_exactly_the_mcp_url():
    doc = discovery.mcp_metadata(MCP, ISSUER)
    assert doc["resource"] == MCP
    assert doc["authorization_servers"] == [ISSUER]


def test_the_401_points_at_the_mcp_metadata():
    auth = McpAuth(
        None,
        enabled=lambda: True,
        tokens=AccessTokenVerifier(issuer=ISSUER, audience=MCP, keys=object()),
    )
    path = discovery.mcp_metadata_path(MCP)
    assert path == "/.well-known/oauth-protected-resource/mcp"
    assert (
        auth.resource_metadata_url() == "https://bartenders.cheetahmoongames.com" + path
    )


def test_poppy_json_follows_the_spec():
    doc = discovery.poppy_json(MCP, ISSUER)
    assert doc["protocol_version"] == "1.0"
    # organization.domain must equal the host serving it.
    assert doc["organization"]["domain"] == urlsplit(MCP).netloc
    assert doc["organization"]["name"]
    assert doc["organization"]["logo_uri"].startswith("https://")
    assert doc["auth"]["issuer"] == ISSUER
    assert "disabled" not in doc["auth"]
    assert doc["apis"] == [
        {"type": "mcp", "url": MCP, "description": doc["apis"][0]["description"]}
    ]
    for hint in doc["auth"]["scope_hints"].values():
        assert hint["changes"] in ("none", "reversible", "irreversible")
        assert isinstance(hint["personal_data"], bool)


def test_scopes_agree_everywhere():
    # The issuer's scopes (auth/src/scopes.js), the ones /mcp enforces, and
    # what each document publishes.
    names = set(ai_bots.SCOPES)
    assert set(discovery.SCOPES) == names
    assert set(discovery.SCOPE_HINTS) == names
    assert set(discovery.domain_metadata(MCP, ISSUER)["scopes_supported"]) == names
    poppy = discovery.poppy_json(MCP, ISSUER)["auth"]
    assert set(poppy["scopes"]) == names and set(poppy["scope_hints"]) == names


def test_games_play_is_reversible_and_read_changes_nothing():
    assert discovery.SCOPE_HINTS["games:read"]["changes"] == "none"
    assert discovery.SCOPE_HINTS["games:play"]["changes"] == "reversible"


@pytest.mark.parametrize(
    "oauth,poppy,expected",
    [("", "true", False), ("true", "", False), ("true", "true", True)],
)
def test_poppy_json_needs_both_flags(monkeypatch, oauth, poppy, expected):
    monkeypatch.setenv("OAUTH_ENABLED", oauth)
    monkeypatch.setenv("POPPY_ENABLED", poppy)
    assert discovery.poppy_enabled() is expected


def test_discovery_is_public_to_browsers():
    assert discovery.HEADERS["Access-Control-Allow-Origin"] == "*"
