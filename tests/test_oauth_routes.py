"""The routes agent sign-in adds (app/api.py): dark until their flags, and
/mcp answering personal access token callers exactly as before. Needs
Supabase (imports app.api), so CI runs it."""

from fastapi.testclient import TestClient

from app.api import app

_client = TestClient(app)

DISCOVERY = [
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/poppy.json",
]
OLD_401 = {
    "error": "A personal access token is required: Authorization: Bearer <token>"
}
OLD_CHALLENGE = 'Bearer realm="bartenders-mcp", error="invalid_token"'
RPC = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def test_discovery_is_404_while_off(monkeypatch):
    monkeypatch.delenv("OAUTH_ENABLED", raising=False)
    monkeypatch.delenv("POPPY_ENABLED", raising=False)
    for path in DISCOVERY:
        assert _client.get(path).status_code == 404, path


def test_poppy_json_is_last(monkeypatch):
    monkeypatch.setenv("OAUTH_ENABLED", "true")
    monkeypatch.delenv("POPPY_ENABLED", raising=False)
    for path in DISCOVERY[:2]:
        resp = _client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers["access-control-allow-origin"] == "*"
    assert _client.get("/.well-known/poppy.json").status_code == 404
    monkeypatch.setenv("POPPY_ENABLED", "true")
    resp = _client.get("/.well-known/poppy.json")
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "*"
    assert resp.json()["protocol_version"] == "1.0"


def test_mcp_401s_are_unchanged_while_off(monkeypatch):
    monkeypatch.delenv("OAUTH_ENABLED", raising=False)
    for headers in (
        {},
        {"Authorization": "Bearer bocpat_nope"},
        {"Authorization": "Bearer a.b.c"},
    ):
        resp = _client.post("/mcp", json=RPC, headers=headers)
        assert resp.status_code == 401
        assert resp.json() == OLD_401
        assert resp.headers["www-authenticate"] == OLD_CHALLENGE


def test_mcp_401_points_at_the_metadata_while_on(monkeypatch):
    monkeypatch.setenv("OAUTH_ENABLED", "true")
    resp = _client.post("/mcp", json=RPC)
    assert resp.status_code == 401
    assert (
        'resource_metadata="https://bartenders.cheetahmoongames.com/.well-known/oauth-protected-resource/mcp"'
        in resp.headers["www-authenticate"]
    )


def test_a_bad_body_with_a_bad_token_is_still_401(monkeypatch):
    monkeypatch.delenv("OAUTH_ENABLED", raising=False)
    resp = _client.post(
        "/mcp",
        content=b"{not json",
        headers={
            "Authorization": "Bearer bocpat_nope",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401
