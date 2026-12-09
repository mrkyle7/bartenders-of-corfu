"""AI bots: bots a player makes, played by an AI through the MCP server.

A player makes an AI bot (``make_bot``) and seats it at their tables like
any other player (``GameManager.add_ai_bot``). Unlike the built-in bots, the
server never plays its turns (``bot_strategy`` is ``"ai"``, which
``app/bot_player.py`` leaves alone): an AI does, through the MCP server at
``/mcp`` (``app/mcp_server.py``).

The AI proves which bot it plays with a personal access token
(``make_token``), which the bot's owner makes on the AI bots page and pastes
into their AI's settings. A token:

- acts only as that one bot, never as its owner, so it can't reach the
  owner's account, games or seats;
- carries scopes (``SCOPES``) saying what it may do;
- is shown once; only its SHA-256 hash is kept, with a short prefix so the
  owner can tell tokens apart;
- stops working when revoked, when it expires, when the bot is retired, or
  when its owner's account is blocked, deactivated or deleted.

Every function takes the signed-in owner (a ``User``) and a ``store``
(``app.db.db``, or a stand-in in tests).
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from app.user import User, UserValidationError

AI_STRATEGY = "ai"
TOKEN_PREFIX = "bocpat_"
MAX_AI_BOTS = 5  # active AI bots one player can have
MAX_TOKENS_PER_BOT = 5  # live tokens one bot can have
EXPIRY_CHOICES = (7, 30, 90, 365)  # days; None = never
DEFAULT_EXPIRY_DAYS = 90

SCOPES: dict[str, str] = {
    "games:read": "See the bot's games: the table, whose turn it is, the moves it can make and the rules",
    "games:play": "Make moves for the bot in its games (and vote on undo requests)",
}
DEFAULT_SCOPES = ("games:read", "games:play")


class AiBotError(Exception):
    """Something the player asked for that can't be done, said for players."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Principal:
    """Who an MCP request acts as: the bot, and what its token allows.

    From a personal access token, ``token_id`` is that token's id. From an
    OAuth access token (docs/oauth.md), ``grant_id`` and ``client_id`` name the
    player's grant and the agent instead.
    """

    bot_id: UUID
    bot_name: str
    owner_id: UUID
    scopes: frozenset[str]
    token_id: UUID | None = None
    grant_id: str | None = None
    client_id: str | None = None

    def can(self, scope: str) -> bool:
        return scope in self.scopes


def is_ai_bot(user: User | None) -> bool:
    return bool(
        user
        and user.is_bot
        and user.bot_strategy == AI_STRATEGY
        and getattr(user, "owner_id", None)
    )


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _require_owner(owner: User) -> None:
    if (
        owner is None
        or owner.status != "active"
        or owner.is_bot
        or getattr(owner, "deleted_at", None)
        or getattr(owner, "blocked_at", None)
    ):
        raise AiBotError("Your account can't make AI bots", 403)
    if getattr(owner, "managed_by", None):
        raise AiBotError("Child accounts can't make AI bots", 403)


def owned_bot(owner: User, bot_id, store) -> User:
    """The owner's active AI bot ``bot_id``, or AiBotError (404)."""
    try:
        bot_uuid = bot_id if isinstance(bot_id, UUID) else UUID(str(bot_id))
    except ValueError:
        raise AiBotError("AI bot not found", 404)
    bot = store.get_user_by_id(bot_uuid)
    if (
        not is_ai_bot(bot)
        or bot.owner_id != owner.id
        or bot.status != "active"
        or getattr(bot, "deleted_at", None)
    ):
        raise AiBotError("AI bot not found", 404)
    return bot


def _token_view(row: dict, now: datetime | None = None) -> dict:
    """What the owner sees of a token: never its hash."""
    now = now or _now()
    expires = _parse_time(row.get("expires_at"))
    if row.get("revoked_at"):
        state = "revoked"
    elif expires and expires <= now:
        state = "expired"
    else:
        state = "active"
    return {
        "id": str(row["id"]),
        "name": row.get("name"),
        "prefix": row.get("token_prefix"),
        "scopes": sorted(row.get("scopes") or []),
        "created_at": row.get("created_at"),
        "expires_at": row.get("expires_at"),
        "last_used_at": row.get("last_used_at"),
        "state": state,
    }


def _bot_view(bot: User, store) -> dict:
    return {
        "id": str(bot.id),
        "name": bot.username,
        "created_at": getattr(bot, "created_at", None),
        "tokens": [_token_view(t) for t in store.get_access_tokens_by_bot(bot.id)],
    }


def list_bots(owner: User, store) -> list[dict]:
    """The owner's active AI bots, each with its tokens."""
    return [
        _bot_view(bot, store)
        for bot in store.get_ai_bots_by_owner(owner.id)
        if bot.status == "active" and not getattr(bot, "deleted_at", None)
    ]


def make_bot(owner: User, name: str, store) -> dict:
    """Make an AI bot called ``name`` for ``owner``."""
    _require_owner(owner)
    active = [b for b in store.get_ai_bots_by_owner(owner.id) if b.status == "active"]
    if len(active) >= MAX_AI_BOTS:
        raise AiBotError(f"You can have up to {MAX_AI_BOTS} AI bots", 409)
    try:
        bot = User.new_bot(name, AI_STRATEGY)
    except UserValidationError as e:
        raise AiBotError(str(e), 400)
    bot.owner_id = owner.id
    if store.get_user_by_username(bot.username):
        raise AiBotError("That name is taken", 409)
    try:
        store.add_user(bot)
    except Exception as e:
        if "duplicate key" in str(e):
            raise AiBotError("That name is taken", 409)
        raise
    return _bot_view(bot, store)


def retire_bot(owner: User, bot_id, store) -> None:
    """Retire an AI bot and revoke its tokens. Its old games keep its name."""
    bot = owned_bot(owner, bot_id, store)
    store.revoke_access_tokens_for_bot(bot.id)
    store.retire_ai_bot(bot.id, owner.id)


def make_token(
    owner: User,
    bot_id,
    name: str,
    scopes: list[str] | None,
    expires_in_days: int | None,
    store,
) -> tuple[dict, str]:
    """Make a personal access token for one of the owner's AI bots.

    Returns ``(token view, the token itself)``. The token itself is shown
    once and never kept.
    """
    _require_owner(owner)
    bot = owned_bot(owner, bot_id, store)
    name = (name or "").strip()
    if not name:
        raise AiBotError("Give the token a name, so you can tell it apart")
    if len(name) > 60:
        raise AiBotError("Token names can be up to 60 characters")
    chosen = list(DEFAULT_SCOPES) if scopes is None else list(dict.fromkeys(scopes))
    if not chosen:
        raise AiBotError("Choose at least one scope")
    unknown = [s for s in chosen if s not in SCOPES]
    if unknown:
        raise AiBotError(
            f"Unknown scope. Choose from: {', '.join(sorted(SCOPES))}",
        )
    if expires_in_days is not None and expires_in_days not in EXPIRY_CHOICES:
        raise AiBotError(
            "Tokens last "
            + ", ".join(str(d) for d in EXPIRY_CHOICES)
            + " days, or never expire"
        )
    now = _now()
    live = [
        t
        for t in store.get_access_tokens_by_bot(bot.id)
        if _token_view(t, now)["state"] == "active"
    ]
    if len(live) >= MAX_TOKENS_PER_BOT:
        raise AiBotError(
            f"A bot can have up to {MAX_TOKENS_PER_BOT} tokens: revoke one first",
            409,
        )
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = {
        "id": str(uuid4()),
        "bot_id": str(bot.id),
        "owner_id": str(owner.id),
        "name": name,
        "token_hash": hash_token(raw),
        "token_prefix": raw[: len(TOKEN_PREFIX) + 4],
        "scopes": sorted(chosen),
        "created_at": now.isoformat(),
        "expires_at": (
            (now + timedelta(days=expires_in_days)).isoformat()
            if expires_in_days
            else None
        ),
        "last_used_at": None,
        "revoked_at": None,
    }
    store.add_access_token(row)
    return _token_view(row, now), raw


def revoke_token(owner: User, bot_id, token_id, store) -> None:
    bot = owned_bot(owner, bot_id, store)
    try:
        token_uuid = UUID(str(token_id))
    except ValueError:
        raise AiBotError("Token not found", 404)
    if not store.revoke_access_token(token_uuid, bot.id):
        raise AiBotError("Token not found", 404)


_TOUCH_EVERY = timedelta(minutes=5)


def authenticate(raw: str | None, store, now: datetime | None = None):
    """The ``Principal`` a personal access token acts as, or None.

    None for anything wrong (unknown, revoked or expired token, retired bot,
    owner who can no longer play), so callers can't tell which.
    """
    if not raw or not isinstance(raw, str) or not raw.startswith(TOKEN_PREFIX):
        return None
    if len(raw) > 200:
        return None
    row = store.get_access_token_by_hash(hash_token(raw))
    if not row or row.get("revoked_at"):
        return None
    now = now or _now()
    expires = _parse_time(row.get("expires_at"))
    if expires and expires <= now:
        return None
    try:
        bot_id = UUID(str(row["bot_id"]))
        owner_id = UUID(str(row["owner_id"]))
    except (KeyError, ValueError):
        return None
    users = {u.id: u for u in store.get_users_by_ids({bot_id, owner_id})}
    bot, owner = users.get(bot_id), users.get(owner_id)
    if (
        not is_ai_bot(bot)
        or bot.owner_id != owner_id
        or bot.status != "active"
        or getattr(bot, "deleted_at", None)
    ):
        return None
    try:
        _require_owner(owner)
    except AiBotError:
        return None
    last = _parse_time(row.get("last_used_at"))
    if last is None or now - last > _TOUCH_EVERY:
        try:
            store.touch_access_token(UUID(str(row["id"])))
        except Exception:
            pass  # only a convenience for the owner
    return Principal(
        bot_id=bot_id,
        bot_name=bot.username,
        owner_id=owner_id,
        scopes=frozenset(s for s in (row.get("scopes") or []) if s in SCOPES),
        token_id=UUID(str(row["id"])),
    )
