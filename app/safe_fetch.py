"""Fetching an AI agent's public documents without letting it point us inward.

Poppy agents are identified by URLs they choose (their client metadata and
keys, docs/oauth.md). Fetching those is a server-side request forgery risk,
so ``fetch_json``:

- only fetches ``https://`` URLs with a hostname (no IP literals, no
  ``user:pass@``), on port 443;
- resolves the name itself and refuses if *any* address it resolves to isn't
  a public one (private, loopback, link-local such as the metadata server,
  multicast, reserved...);
- connects to the address it checked (so a second DNS answer can't swap in
  another), with TLS checked against the hostname;
- never follows redirects, reads at most 64 KB, and gives up after 5 s.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
from urllib.parse import urlsplit

MAX_BYTES = 64 * 1024
TIMEOUT_S = 5.0


class FetchError(Exception):
    """The document couldn't be fetched safely. Never names the reason to callers' callers."""


def _public(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def check_url(url: str) -> tuple[str, str]:
    """(hostname, path?query) of a URL we may fetch, or FetchError."""
    try:
        u = urlsplit(url)
    except ValueError as e:
        raise FetchError("bad URL") from e
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password:
        raise FetchError("only https URLs with a hostname")
    if u.port not in (None, 443):
        raise FetchError("only port 443")
    if u.fragment:
        raise FetchError("no fragments")
    try:
        ipaddress.ip_address(host.strip("[]"))
        raise FetchError("no IP literals")
    except ValueError:
        pass
    if (
        "." not in host
        or host.endswith((".local", ".internal", ".localhost"))
        or host == "localhost"
    ):
        raise FetchError("public hostnames only")
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    return host, path


def _resolve(host: str) -> str:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as e:
        raise FetchError("doesn't resolve") from e
    addrs = [info[4][0] for info in infos]
    if not addrs or not all(_public(a) for a in addrs):
        raise FetchError("resolves to a non-public address")
    return addrs[0]


def fetch_json(url: str, *, resolve=_resolve, connect=None):
    """The JSON at ``url``, fetched as above. ``resolve`` and ``connect`` are
    for tests."""
    host, path = check_url(url)
    addr = resolve(host)
    if connect is not None:
        status, body = connect(addr, host, path)
    else:
        status, body = _get(addr, host, path)
    if status != 200:
        raise FetchError(f"answered {status}")
    if len(body) > MAX_BYTES:
        raise FetchError("too big")
    try:
        return json.loads(body)
    except ValueError as e:
        raise FetchError("not JSON") from e


def _get(addr: str, host: str, path: str) -> tuple[int, bytes]:
    context = ssl.create_default_context()
    try:
        raw = socket.create_connection((addr, 443), timeout=TIMEOUT_S)
        tls = context.wrap_socket(raw, server_hostname=host)
        conn = http.client.HTTPSConnection(
            host, 443, timeout=TIMEOUT_S, context=context
        )
        conn.sock = tls
        conn.request(
            "GET",
            path,
            headers={"Accept": "application/json", "User-Agent": "bartenders-mcp"},
        )
        resp = conn.getresponse()
        body = resp.read(MAX_BYTES + 1)
        conn.close()
        return resp.status, body
    except (OSError, ssl.SSLError, http.client.HTTPException) as e:
        raise FetchError("connection failed") from e
