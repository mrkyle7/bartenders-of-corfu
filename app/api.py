import asyncio
import os
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import UUID
from fastapi import BackgroundTasks, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from app.gameManager import GameManager
from app.game import GameException, Status
from app.UserManager import UserManager, UserManagerPermissionError
from app.JWTHandler import JWTHandler
from app.logging_config import setup_logging, CanonicalLogMiddleware
from app.db import db
from app import push
from app import presence
from app import admin_unlock
from app import password_reset
from app import email_verification
from app import google_sign_in
from app import activity
from app import breaks, family, invites, rematch, usage
from app import ai_bots
from app import discovery
from app.mcp_auth import Denied, McpAuth, oauth_enabled
from app.mcp_server import McpServer
from app.auth_cookie import clear_auth_cookie, set_auth_cookie
from app.valid_actions_view import valid_actions_view
from starlette.middleware.base import BaseHTTPMiddleware
from pydantic import BaseModel, Field
import traceback
from urllib.parse import urlencode

from app.user import TokenUser, UserValidationError
from typing import Optional, List

_VALID_STATUSES = {"NEW", "STARTED", "ENDED"}

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load (or make) the notification keys now rather than at the first
    # notification, so a pair this server still has from Secret Manager is
    # saved to the database straight away (app/push.py).
    await asyncio.to_thread(push.get_keys)
    yield


app = FastAPI(lifespan=lifespan)
gameManager = GameManager()
userManager = UserManager()
jwt_handler = JWTHandler()


@app.get("/sw.js")
async def service_worker():
    return FileResponse(
        os.path.join("static", "sw.js"),
        media_type="application/javascript",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.get("/manifest.json")
async def manifest():
    return FileResponse(
        os.path.join("static", "manifest.json"),
        media_type="application/json",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.post("/refresh-token")
async def refresh_token(request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    user = userManager.get_user(token_user.id)
    if not user:
        return JSONResponse(status_code=401, content={"error": "User not found"})
    # Still a parent playing as their child, and still from when they signed in.
    parent = (
        userManager.get_user(token_user.parent_id) if token_user.parent_id else None
    )
    token = jwt_handler.sign(user, parent, token_user.signed_in_at)
    response = JSONResponse(content={"ok": True})
    set_auth_cookie(response, token)
    return response


# Mount static files directory
app.mount("/static", StaticFiles(directory="static"), name="static")


# HSTS Middleware
class HSTSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["Strict-Transport-Security"] = (
            "max-age=63072000; includeSubDomains; preload"
        )
        return response


# No Cache Middleware for static files
class NoCacheStaticMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


# Another game's page could show the admin page inside its own, invisibly, and
# trick an unlocked admin into pressing its buttons: those requests come from
# this site, so _admin_locked's origin check can't tell. The page is a static
# file too, so this covers /static/ as well as /admin.
class NoFramingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.rstrip("/") == "/admin" or path.startswith("/static/"):
            response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
            response.headers["X-Frame-Options"] = "DENY"
        return response


app.add_middleware(NoFramingMiddleware)
app.add_middleware(HSTSMiddleware)
app.add_middleware(NoCacheStaticMiddleware)
app.add_middleware(CanonicalLogMiddleware)


def _signed_in_body(user, **extra) -> dict:
    """What signing in answers with: the player, and ``blocked`` if an admin
    has blocked the account (the home page then shows a page saying so)."""
    body = {**user.to_dict(), **extra}
    if getattr(user, "blocked_at", None):
        body["blocked"] = True
    return body


def _verify_token(request: Request) -> TokenUser | None:
    """Extract and verify the JWT cookie. Returns TokenUser or None."""
    token = request.cookies.get("userjwt")
    if not token:
        return None
    return jwt_handler.verify(token)


def _signed_out_since(user, token_user: TokenUser) -> bool:
    """Whether ``user`` signed out at or after the login was made."""
    if token_user.iat is None or not user.logged_out_at:
        return False
    try:
        at = datetime.fromisoformat(user.logged_out_at)
    except (ValueError, TypeError):
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return token_user.iat <= at


def _admin_locked(token_user: TokenUser, request: Request) -> JSONResponse | None:
    """None if the player may use admin powers here (or isn't an admin, which
    the caller refuses). The login cookie isn't enough: see admin_unlock."""
    user = userManager.get_user(token_user.id)
    if not user or not user.is_admin:
        return None
    # Another game's page can make an unlocked admin's browser send requests.
    origin = request.headers.get("origin")
    if (origin and origin != _public_origin(request)) or not admin_unlock.is_unlocked(
        user, request.cookies.get(admin_unlock.COOKIE_NAME)
    ):
        return JSONResponse(
            status_code=403,
            content={"error": admin_unlock.LOCKED, "admin_locked": True},
        )
    return None


def _require_auth(request: Request) -> tuple[TokenUser | None, JSONResponse | None]:
    """Return (token_user, None) on success or (None, error_response) on failure.

    Performs both cryptographic JWT verification and server-side invalidation check:
    a token issued at or before the user's logged_out_at timestamp is rejected.
    """
    token_user = _verify_token(request)
    if token_user is None:
        return None, JSONResponse(
            status_code=401, content={"error": "Authentication required"}
        )

    # A blocked account's earlier logins stop working here too (new ones are
    # signed with a key nothing accepts: JWTHandler._sign_dead).
    blocked_user = userManager.get_user(token_user.id)
    if blocked_user and blocked_user.blocked_at:
        response = JSONResponse(
            status_code=401, content={"error": "Authentication required"}
        )
        clear_auth_cookie(response)
        return None, response

    # Server-side invalidation: reject tokens whose issue time is at or before the
    # last logout. iat_us in the JWT is a float with microsecond precision so that
    # tokens issued after a logout are distinguishable even within the same second.
    if blocked_user and _signed_out_since(blocked_user, token_user):
        response = JSONResponse(
            status_code=401,
            content={"error": "Token has been invalidated. Please log in again."},
        )
        clear_auth_cookie(response)
        return None, response

    # A parent playing as their child: signing the parent out (or blocking or
    # closing their account) ends it too.
    if token_user.parent_id is not None:
        parent = userManager.get_user(token_user.parent_id)
        if (
            not parent
            or parent.status != "active"
            or parent.blocked_at
            or _signed_out_since(parent, token_user)
        ):
            response = JSONResponse(
                status_code=401, content={"error": "Authentication required"}
            )
            clear_auth_cookie(response)
            return None, response

    # Someone using Bartenders' game API is playing (app/activity.py).
    if request.url.path.startswith("/v1/games"):
        activity.report(token_user.id, token_user.username, "bartenders")
    return token_user, None


@app.get("/")
async def root():
    index_path = os.path.join("static", "index.html")
    return FileResponse(
        index_path,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


DEFAULT_LOGIN_URL = "https://cheetahmoongames.com/login"
DEFAULT_PROFILE_URL = "https://cheetahmoongames.com/profile"


def _login_url() -> str:
    """Where players sign in: the shared cheetahmoongames.com page."""
    return os.getenv("LOGIN_URL", "").strip() or DEFAULT_LOGIN_URL


def _profile_url() -> str:
    """Where players change their email and password: on cheetahmoongames.com."""
    return os.getenv("PROFILE_URL", "").strip() or DEFAULT_PROFILE_URL


def _public_origin(request: Request) -> str:
    """This site's origin as the browser sees it (Cloud Run terminates TLS)."""
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto.split(',')[0].strip()}://{request.url.netloc}"


def _return_to(request: Request) -> str:
    """The page on this site to come back to after signing in.

    A ``next`` path wins, then the page that sent the player here (pages send
    players to ``/login`` when they aren't signed in), then the home page.
    """
    origin = _public_origin(request)
    next_path = request.query_params.get("next", "")
    if next_path.startswith("/") and not next_path.startswith("//"):
        return origin + next_path
    referer = request.headers.get("referer", "")
    if referer.startswith(origin + "/") and not referer.startswith(origin + "/login"):
        return referer
    return origin + "/"


@app.get("/login")
async def login_page(request: Request):
    """Signing in happens on cheetahmoongames.com, which sends the player back here."""
    return RedirectResponse(
        f"{_login_url()}?{urlencode({'next': _return_to(request)})}",
        status_code=302,
    )


@app.get("/game")
@app.get("/play")
async def old_game_pages(request: Request):
    """The old classic and table views are gone: send links to the bar top."""
    query = request.url.query
    return RedirectResponse(url=f"/bar?{query}" if query else "/bar", status_code=302)


@app.get("/bar")
async def bar_page():
    """Bar top view: the game laid out like the physical box on a table."""
    bar_path = os.path.join("static", "bar.html")
    return FileResponse(
        bar_path,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/admin")
async def admin_page():
    admin_path = os.path.join("static", "admin.html")
    return FileResponse(
        admin_path,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/profile")
async def profile_page():
    """The account page (email and password) is on cheetahmoongames.com."""
    return RedirectResponse(_profile_url(), status_code=302)


@app.get("/health")
async def health():
    return JSONResponse(content={"isAvailable": True})


@app.get("/version")
async def version():
    """The running version (build date and commit), for the page footers."""
    return JSONResponse(content={"version": os.getenv("APP_VERSION") or "dev"})


@app.get("/vapid-public-key")
async def vapid_public_key():
    key = push.get_public_key()
    if not key:
        return JSONResponse(status_code=503, content={"error": "Push not configured"})
    return JSONResponse(content={"public_key": key})


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeys


@app.post("/v1/push-subscriptions")
async def save_push_subscription(body: PushSubscriptionRequest, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    if not push.valid_endpoint(body.endpoint):
        return JSONResponse(
            status_code=400,
            content={"error": "That push endpoint isn't a push service"},
        )
    db.save_push_subscription(
        user_id=token_user.id,
        endpoint=body.endpoint,
        p256dh=body.keys.p256dh,
        auth=body.keys.auth,
    )
    logger.info("Push subscription saved for user %s", token_user.username)
    return JSONResponse(content={"ok": True}, status_code=201)


@app.delete("/v1/push-subscriptions")
async def delete_push_subscription(request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    data = await request.json()
    endpoint = data.get("endpoint")
    if not endpoint:
        return JSONResponse(status_code=400, content={"error": "endpoint required"})
    # Only the user the device belongs to can turn it off
    if any(
        sub["endpoint"] == endpoint for sub in db.get_push_subscriptions(token_user.id)
    ):
        db.delete_push_subscription(endpoint)
    logger.info("Push subscription deleted for user %s", token_user.username)
    return JSONResponse(content={"ok": True})


@app.get("/v1/games")
async def list_games(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: Optional[str] = Query(default=None),
    player_id: Optional[str] = Query(default=None),
):
    status_list: Optional[List[str]] = None
    if status:
        status_list = [s.strip().upper() for s in status.split(",") if s.strip()]
        invalid = [s for s in status_list if s not in _VALID_STATUSES]
        if invalid:
            return JSONResponse(
                status_code=400,
                content={
                    "error": f"Invalid status. Must be one of: {', '.join(sorted(_VALID_STATUSES))}"
                },
            )
    player_uuid: Optional[UUID] = None
    if player_id:
        try:
            player_uuid = UUID(player_id)
        except ValueError:
            return JSONResponse(status_code=400, content={"error": "Invalid player_id"})

    games, total = gameManager.list_games(
        page=page, page_size=page_size, status=status_list, player_id=player_uuid
    )

    # Resolve usernames in a single batch query
    all_ids: set[UUID] = set()
    for game in games:
        all_ids.add(game.host)
        all_ids.update(game.players)
    user_lookup: dict[UUID, str] = {
        u.id: (u.username or "Unknown") for u in userManager.get_users_by_ids(all_ids)
    }

    invited = db.get_pending_invites([g.id for g in games if g.status == Status.NEW])

    def enrich(game) -> dict:
        d = game.to_dict()
        d["host_username"] = user_lookup.get(game.host, "Unknown")
        d["player_usernames"] = [
            user_lookup.get(pid, "Unknown") for pid in game.players
        ]
        # How many seats are kept for invited friends. This list is public,
        # so not who they are.
        d["invited_count"] = len(invited.get(game.id, []))
        return d

    logger.info("Listing %d games (page %d, total %d)", len(games), page, total)
    return JSONResponse(
        content={
            "games": [enrich(game) for game in games],
            "page": page,
            "page_size": page_size,
            "total": total,
        }
    )


@app.get("/v1/games/{game_id}")
async def get_game(game_id: str, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        game = gameManager.get_game_by_id(UUID(game_id))
        if game is None:
            return JSONResponse(status_code=404, content={"error": "Game not found"})
        # Non-members may view a game that has not yet started so they can join
        # from the lobby. Once started or ended, only members may view it.
        if token_user.id not in game.players and game.status != Status.NEW:
            return JSONResponse(
                status_code=403,
                content={"error": "User is not a member of this game"},
            )
        logger.info(f"{token_user.username} get game info for ID {game_id}")
        result = game.to_dict()
        result["pending_undo"] = gameManager.get_pending_undo(game.id)
        if game.status == Status.NEW:
            waiting = db.get_pending_invites([game.id]).get(game.id, [])
            result["invited_count"] = len(waiting)
            result["invited"] = token_user.id in waiting
            if token_user.id in game.players:
                names = {
                    u.id: u.username for u in userManager.get_users_by_ids(waiting)
                }
                result["invites"] = [
                    {"id": str(i), "username": names.get(i) or "A player"}
                    for i in waiting
                ]
        elif game.status == Status.ENDED:
            again = db.get_rematch(game.id)
            result["rematch"] = again and {
                "id": str(again.id),
                "host": str(again.host),
                "status": again.status.name,
                "joined": token_user.id in again.players,
            }
        return JSONResponse(content=result)
    except Exception:
        logger.exception("Failed to validate user on get game")
        return JSONResponse(status_code=500, content={"error": "Failed to get game"})


@app.post("/v1/games/{game_id}/looking")
async def game_page_looking(game_id: str, request: Request):
    """A game page says whether its player is looking at it: shown and in focus.

    Body: ``{"tab": "<the page's id>", "looking": true | false}``. Pages say so
    every 15 seconds while they are, so they aren't notified meanwhile
    (app/presence.py).
    """
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:
        body = None
    tab = body.get("tab") if isinstance(body, dict) else None
    if not isinstance(tab, str) or not tab or len(tab) > 64:
        return JSONResponse(status_code=400, content={"error": "Which page?"})
    presence.look(game_id, token_user.id, tab, bool(body.get("looking")))
    return JSONResponse(content={"ok": True})


@app.post("/v1/games/{game_id}/away")
async def game_page_hidden(game_id: str, request: Request):
    """A game page was hidden: notify this player again from now on."""
    token_user, err = _require_auth(request)
    if err:
        return err
    presence.mark_away(game_id, token_user.id)
    return JSONResponse(content={"ok": True})


class NewGameRequest(BaseModel):
    # How many players: the game starts by itself once they're all seated.
    # Left out, up to four can join and the host starts it.
    seats: Optional[int] = None


@app.post("/v1/games")
async def new_game(request: Request, body: Optional[NewGameRequest] = None):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        game_id = gameManager.new_game(token_user.id, body.seats if body else None)
        logger.info(f"{token_user.username} created new game with ID {game_id}")
        return JSONResponse(content={"id": str(game_id)})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error creating game")
        return JSONResponse(status_code=500, content={"error": "Failed to create game"})


@app.post("/v1/games/{game_id}/join")
async def join_game(game_id: str, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        gameManager.add_player(token_user.id, UUID(game_id))
        logger.info(f"{token_user.username} joined game with ID {game_id}")
        _notify_joined(UUID(game_id), token_user.id)
        return JSONResponse(content={"message": "Joined game successfully"})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Game not found"})
    except Exception:
        logger.exception("Error joining game")
        return JSONResponse(status_code=500, content={"error": "Failed to join game"})


@app.post("/v1/games/{game_id}/rematch")
async def rematch_game(game_id: str, request: Request):
    """Play a finished game again with the same players (app/rematch.py).

    Answers with the new game's ID, or that of the rematch another player has
    already asked for, which this player joins.
    """
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        old_id = UUID(game_id)
        again = rematch.rematch(gameManager, token_user.id, old_id)
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Game not found"})
    except Exception:
        logger.exception("Error setting up a rematch of %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to set up the rematch"}
        )
    logger.info(
        "%s has a rematch of %s: %s", token_user.username, game_id, again.game_id
    )
    for player in again.invited:
        # Anyone still looking at the old game sees it on the end screen
        if not presence.is_watching(old_id, player.id):
            _notify_invited(player, again.game_id, token_user.id, "wants a rematch!")
    if again.joined:
        _notify_joined(again.game_id, token_user.id)
    return JSONResponse(content={"id": str(again.game_id)})


# ─── Inviting friends, and how many play (app/invites.py) ────────────────────


class SeatsRequest(BaseModel):
    seats: int


@app.patch("/v1/games/{game_id}/seats")
async def set_seats(game_id: str, body: SeatsRequest, request: Request):
    """The host chooses how many players the game is for, before it starts."""
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        gameManager.set_seats(token_user.id, UUID(game_id), body.seats)
        return JSONResponse(content={"seats": body.seats})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Game not found"})
    except Exception:
        logger.exception("Error setting the players for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to set the number of players"}
        )


@app.get("/v1/friends")
async def list_friends(request: Request):
    """The people you've played with, the most recent first, to invite."""
    token_user, err = _require_auth(request)
    if err:
        return err
    return JSONResponse(
        content={
            "friends": [
                {"id": str(u.id), "username": u.username}
                for u in invites.friends(token_user.id)
            ]
        }
    )


@app.get("/v1/invites")
async def list_invites(request: Request):
    """Your invitations to games that haven't started."""
    token_user, err = _require_auth(request)
    if err:
        return err
    games = db.get_games_invited_to(token_user.id)
    people = {pid for g in games for pid in g.players} | {g.host for g in games}
    names = (
        {u.id: u.username or "Unknown" for u in userManager.get_users_by_ids(people)}
        if people
        else {}
    )
    return JSONResponse(
        content={
            "invites": [
                {
                    "game_id": str(g.id),
                    "host_username": names.get(g.host, "Unknown"),
                    "player_usernames": [names.get(p, "Unknown") for p in g.players],
                    "seats": g.seats,
                }
                for g in games
            ]
        }
    )


class InviteRequest(BaseModel):
    username: str


@app.post("/v1/games/{game_id}/invites")
async def invite_friend(game_id: str, body: InviteRequest, request: Request):
    """The host invites a player, by name, keeping a seat for them.

    ``notified`` says how they were told: ``push``, ``email``, ``already``
    (told about this game before) or ``none``, when they only have the home
    page's list to go by and the host should tell them.
    """
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        gid = UUID(game_id)
        friend, tell = invites.invite(token_user.id, gid, body.username)
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Game not found"})
    except Exception:
        logger.exception("Error inviting to game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Failed to invite them"})
    logger.info("%s invited %s to game %s", token_user.username, friend.id, game_id)
    return JSONResponse(
        status_code=201,
        content={
            "player": {"id": str(friend.id), "username": friend.username},
            "notified": _notify_invited(friend, gid, token_user.id)
            if tell
            else "already",
        },
    )


@app.delete("/v1/games/{game_id}/invites/{player_id}")
async def close_invite(game_id: str, player_id: str, request: Request):
    """Say no to your own invitation or, as the host, take one back."""
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        pid = UUID(player_id)
        game = invites.close(token_user.id, UUID(game_id), pid)
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Game not found"})
    except Exception:
        logger.exception("Error closing an invitation to game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to change the invitation"}
        )
    if pid == token_user.id:
        _notify_declined(game, pid)
    return JSONResponse(content={"ok": True})


class AddBotRequest(BaseModel):
    strategy: str


@app.post("/v1/games/{game_id}/add-bot")
async def add_bot(game_id: str, body: AddBotRequest, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        bot_id = gameManager.add_bot(token_user.id, UUID(game_id), body.strategy)
        logger.info(
            "%s added bot (%s) to game %s", token_user.username, body.strategy, game_id
        )
        return JSONResponse(content={"message": "Bot added", "bot_id": str(bot_id)})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception as e:
        logger.exception("Error adding bot to game")
        return JSONResponse(status_code=400, content={"error": str(e)})


@app.get("/v1/bot-strategies")
async def list_bot_strategies():
    """Return available bot strategies for the UI."""
    from app.UserManager import UserManager

    strategies = sorted(UserManager.available_bot_strategies())
    return JSONResponse(content={"strategies": strategies})


@app.get("/v1/game-modes")
async def list_game_modes():
    """Return the set of optional rule variations the lobby can toggle."""
    from app.game_modes import VALID_GAME_MODES

    return JSONResponse(content={"modes": sorted(VALID_GAME_MODES)})


class SetGameModesRequest(BaseModel):
    game_modes: List[str]


@app.patch("/v1/games/{game_id}/modes")
async def set_game_modes(game_id: str, body: SetGameModesRequest, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        modes = gameManager.set_game_modes(
            token_user.id, UUID(game_id), body.game_modes
        )
        logger.info(
            "%s set game modes %s on game %s",
            token_user.username,
            modes,
            game_id,
        )
        return JSONResponse(content={"game_modes": modes})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "Invalid game ID"})
    except Exception:
        logger.exception("Error updating game modes for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to update game modes"}
        )


@app.post("/v1/games/{game_id}/start")
async def start_game(game_id: str, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        gameManager.start_game(token_user.id, UUID(game_id))
        logger.info(f"{token_user.username} started game {game_id}")
        return JSONResponse(content={"message": "Game started"})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error starting game")
        return JSONResponse(status_code=500, content={"error": "Failed to start game"})


@app.delete("/v1/games/{game_id}/players/{player_id}")
async def remove_player(game_id: str, player_id: str, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        gameManager.remove_player(token_user.id, UUID(game_id), UUID(player_id))
        logger.info(
            f"{token_user.username} removed player {player_id} from game {game_id}"
        )
        return JSONResponse(content={"message": "Player removed successfully"})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error removing player from game")
        return JSONResponse(
            status_code=500, content={"error": "Failed to remove player"}
        )


# ─── AI bots and the MCP server (app/ai_bots.py, app/mcp_server.py) ─────────


def _ai_owner(request: Request):
    """(user, None) for the signed-in, active account, or (None, error)."""
    token_user, err = _require_auth(request)
    if err:
        return None, err
    user = userManager.get_user(token_user.id)
    if not user or user.status != "active":
        return None, JSONResponse(status_code=401, content={"error": "Sign in first."})
    return user, None


def _ai_bot_error(e: ai_bots.AiBotError) -> JSONResponse:
    return JSONResponse(status_code=e.status_code, content={"error": str(e)})


@app.get("/ai-bots")
async def ai_bots_page():
    """The page where players make AI bots and their tokens."""
    return FileResponse("static/ai-bots.html")


@app.get("/v1/ai-bots")
async def list_ai_bots(request: Request):
    """Your AI bots, each with its tokens (never the tokens themselves), and
    the scopes and expiry choices a token can have."""
    user, err = _ai_owner(request)
    if err:
        return err
    return JSONResponse(
        content={
            "bots": ai_bots.list_bots(user, db),
            "scopes": ai_bots.SCOPES,
            "default_scopes": list(ai_bots.DEFAULT_SCOPES),
            "expiry_days": list(ai_bots.EXPIRY_CHOICES),
            "default_expiry_days": ai_bots.DEFAULT_EXPIRY_DAYS,
            "max_bots": ai_bots.MAX_AI_BOTS,
        }
    )


class NewAiBot(BaseModel):
    name: str


@app.post("/v1/ai-bots")
async def new_ai_bot(body: NewAiBot, request: Request):
    user, err = _ai_owner(request)
    if err:
        return err
    try:
        bot = ai_bots.make_bot(user, body.name, db)
    except ai_bots.AiBotError as e:
        return _ai_bot_error(e)
    logger.info("%s made AI bot %s", user.username, bot["id"])
    return JSONResponse(status_code=201, content=bot)


@app.delete("/v1/ai-bots/{bot_id}")
async def retire_ai_bot(bot_id: str, request: Request):
    """Retire an AI bot: its tokens stop working; old games keep its name."""
    user, err = _ai_owner(request)
    if err:
        return err
    try:
        ai_bots.retire_bot(user, bot_id, db)
    except ai_bots.AiBotError as e:
        return _ai_bot_error(e)
    logger.info("%s retired AI bot %s", user.username, bot_id)
    return JSONResponse(content={"ok": True})


class NewAccessToken(BaseModel):
    name: str
    scopes: Optional[List[str]] = None
    # Days the token lasts (one of ai_bots.EXPIRY_CHOICES); null = never.
    expires_in_days: Optional[int] = ai_bots.DEFAULT_EXPIRY_DAYS


@app.post("/v1/ai-bots/{bot_id}/tokens")
async def new_access_token(bot_id: str, body: NewAccessToken, request: Request):
    """Make a personal access token for one of your AI bots. The token itself
    is in this answer only (``token``): it's never shown again."""
    user, err = _ai_owner(request)
    if err:
        return err
    try:
        view, raw = ai_bots.make_token(
            user, bot_id, body.name, body.scopes, body.expires_in_days, db
        )
    except ai_bots.AiBotError as e:
        return _ai_bot_error(e)
    logger.info("%s made a token for AI bot %s", user.username, bot_id)
    response = JSONResponse(status_code=201, content={**view, "token": raw})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.delete("/v1/ai-bots/{bot_id}/tokens/{token_id}")
async def revoke_access_token(bot_id: str, token_id: str, request: Request):
    user, err = _ai_owner(request)
    if err:
        return err
    try:
        ai_bots.revoke_token(user, bot_id, token_id, db)
    except ai_bots.AiBotError as e:
        return _ai_bot_error(e)
    logger.info("%s revoked a token of AI bot %s", user.username, bot_id)
    return JSONResponse(content={"ok": True})


class AddAiBotRequest(BaseModel):
    bot_id: str


@app.post("/v1/games/{game_id}/add-ai-bot")
async def add_ai_bot(game_id: str, body: AddAiBotRequest, request: Request):
    """Seat one of your own AI bots at a table you're sitting at."""
    token_user, err = _require_auth(request)
    if err:
        return err
    try:
        bot_id = gameManager.add_ai_bot(token_user.id, UUID(game_id), UUID(body.bot_id))
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Not found"})
    except Exception:
        logger.exception("Error seating AI bot")
        return JSONResponse(status_code=500, content={"error": "Failed to add bot"})
    logger.info("%s seated AI bot %s in game %s", token_user.username, bot_id, game_id)
    return JSONResponse(content={"message": "Bot added", "bot_id": str(bot_id)})


_mcp = McpServer(
    gameManager, db, after_action=lambda gid, old: _notify_after_action(gid, old)
)


_mcp_auth = McpAuth(db)


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    """The MCP server (Streamable HTTP, stateless, JSON answers): an AI plays
    as one AI bot, named by its personal access token or, once agent sign-in
    is on, by its OAuth grant (app/mcp_auth.py, docs/oauth.md)."""
    # Read first: OAuth scopes are checked against the tools a call names
    # before it runs, and a 401 names the scope the called tool needs.
    message, parsed = None, False
    try:
        message, parsed = await request.json(), True
    except Exception:
        pass
    principal = _mcp_auth.authenticate(request.headers, "POST", message)
    if isinstance(principal, Denied):
        return JSONResponse(
            status_code=principal.status,
            content=principal.body,
            headers=principal.headers,
        )
    if not parsed:
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            },
        )
    answer = await _mcp.handle(message, principal)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(content=answer)


# ─── Discovery for agents (app/discovery.py), dark until their flags ─────


def _discovery(document, enabled) -> Response:
    if not enabled():
        return Response(status_code=404)
    return JSONResponse(content=document(), headers=discovery.HEADERS)


@app.get("/.well-known/oauth-protected-resource")
async def protected_resource_metadata():
    return _discovery(discovery.domain_metadata, oauth_enabled)


@app.get(discovery.mcp_metadata_path())
async def mcp_protected_resource_metadata():
    return _discovery(discovery.mcp_metadata, oauth_enabled)


@app.get("/.well-known/poppy.json")
async def poppy_json():
    return _discovery(discovery.poppy_json, discovery.poppy_enabled)


@app.get("/mcp")
@app.delete("/mcp")
async def mcp_no_stream():
    """No server-sent event stream or sessions here: POST only."""
    return Response(status_code=405, headers={"Allow": "POST"})


@app.get("/v1/users")
async def list_users(request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    users = userManager.list_users()
    logger.info("Listing %d users", len(users))
    return JSONResponse(content={"users": [user.to_dict() for user in users]})


@app.get("/v1/users/{user_id}")
async def get_user(user_id: str, request: Request):
    _, err = _require_auth(request)
    if err:
        return err
    user = userManager.get_user(UUID(user_id))
    if not user:
        return JSONResponse(status_code=404, content={"error": "User not found"})
    return JSONResponse(content=user.to_dict())


class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    # Where the emailed verification link takes the player afterwards.
    next: Optional[str] = None


@app.post("/v1/users")
async def new_user(user: UserCreate):
    try:
        created = userManager.new_user(user.username, user.email, user.password)
        logger.info("Created new user with ID %s", getattr(created, "id", "<unknown>"))
        return JSONResponse(content=created.to_dict(), status_code=201)
    except Exception as e:
        logger.error("Error creating user: %s", str(e))
        return JSONResponse(content={"error": str(e)}, status_code=400)


@app.post("/register")
async def register(user: UserCreate, background_tasks: BackgroundTasks):
    """Makes an account and emails a link to verify its email.

    It doesn't sign the player in: they can once they've clicked the link.
    """
    try:
        created = userManager.new_user(user.username, user.email, user.password)
        logger.info(
            "Registered new user with ID %s", getattr(created, "id", "<unknown>")
        )
        activity.report(
            created.id, created.username, activity.SIGN_IN, new_account=True
        )
        background_tasks.add_task(email_verification.send_link, created, user.next)
        return JSONResponse(
            content={**created.to_dict(), "email_verification_sent": True},
            status_code=201,
        )
    except Exception as e:
        logger.exception("Error registering user")
        if os.getenv("DEBUG", "false").lower() in ("1", "true", "yes"):
            tb = traceback.format_exc()
            return JSONResponse(
                content={"error": str(e), "traceback": tb}, status_code=400
            )
        return JSONResponse(content={"error": str(e)}, status_code=400)


class UserLogin(BaseModel):
    username: str
    password: str
    next: Optional[str] = None


@app.post("/logout")
async def logout(request: Request):
    token_user = _verify_token(request)
    if token_user:
        try:
            userManager.logout_user(token_user.id)
        except Exception:
            logger.exception("Error recording logout for user %s", token_user.username)
    response = JSONResponse(content={"message": "Logged out"}, status_code=200)
    clear_auth_cookie(response)
    logger.info("User logged out")
    return response


@app.post("/login")
async def login(userLogin: UserLogin, background_tasks: BackgroundTasks):
    try:
        user = userManager.authenticate_user(userLogin.username, userLogin.password)
        if user and not user.email_verified_at:
            # The right password, but they haven't shown the email is theirs:
            # send a link (again) rather than signing in.
            logger.info("User %s signed in before verifying their email", user)
            background_tasks.add_task(
                email_verification.send_link, user, userLogin.next
            )
            return JSONResponse(
                status_code=403,
                content={
                    "error": email_verification.NOT_VERIFIED,
                    "email_not_verified": True,
                },
            )
        if user:
            token = jwt_handler.sign(user)
            logger.info("User %s logged in successfully", user)
            activity.report(user.id, user.username, activity.SIGN_IN)
            response = JSONResponse(
                content=_signed_in_body(user),
                status_code=200,
                headers={"Location": "/"},
            )
            set_auth_cookie(response, token)
            return response
        else:
            logger.warning("Authentication failed for user %s", userLogin.username)
            return JSONResponse(
                content={"error": "Invalid credentials"}, status_code=401
            )
    except Exception as e:
        logger.error("Error during login for user %s: %s", userLogin.username, str(e))
        return JSONResponse(content={"error": str(e)}, status_code=400)


@app.get("/v1/auth/keys/{kid}")
async def auth_public_key(kid: str):
    """The public key that checks login cookies signed with ``kid``.

    Other cheetahmoongames.com games read the shared ``userjwt`` cookie and use
    this to verify it themselves. Public keys are not secret.
    """
    try:
        key_id = UUID(kid)
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Unknown key"})
    pem = db.get_public_key(key_id)
    if pem is None:
        return JSONResponse(status_code=404, content={"error": "Unknown key"})
    return JSONResponse(
        content={"kid": str(key_id), "alg": jwt_handler.algorithm, "pem": pem.decode()},
        headers={"Cache-Control": "public, max-age=3600"},
    )


class PasswordResetRequest(BaseModel):
    email: str
    next: Optional[str] = None


@app.post("/v1/auth/password-reset")
async def request_password_reset(
    body: PasswordResetRequest, background_tasks: BackgroundTasks
):
    """Emails a reset link if an account uses this email.

    The answer is the same either way, and the email is sent after replying,
    so neither the answer nor its timing says whether the account exists.
    """
    background_tasks.add_task(password_reset.request_reset, body.email, body.next)
    return JSONResponse(status_code=202, content={"ok": True})


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str


@app.post("/v1/auth/password-reset/confirm")
async def confirm_password_reset(body: PasswordResetConfirm):
    """Sets a new password from a reset link and signs the player in."""
    try:
        user = password_reset.complete_reset(body.token, body.new_password)
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    response = JSONResponse(content=_signed_in_body(user), status_code=200)
    set_auth_cookie(response, jwt_handler.sign(user))
    activity.report(user.id, user.username, activity.SIGN_IN)
    return response


class EmailVerificationConfirm(BaseModel):
    token: str


@app.post("/v1/auth/verify-email/confirm")
async def confirm_email_verification(body: EmailVerificationConfirm):
    """Verifies an email from an emailed link and signs the player in.

    A link that approves changing the email signs nobody in: it answers
    ``approved`` and the ``new_email``, which has been sent the next link.
    """
    try:
        user = await asyncio.to_thread(email_verification.complete, body.token)
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    if isinstance(user, email_verification.ChangeApproved):
        return JSONResponse(content={"approved": True, "new_email": user.new_email})
    response = JSONResponse(content=_signed_in_body(user), status_code=200)
    set_auth_cookie(response, jwt_handler.sign(user))
    activity.report(user.id, user.username, activity.SIGN_IN)
    return response


@app.post("/v1/auth/delete-account/confirm")
async def confirm_account_deletion(body: EmailVerificationConfirm, request: Request):
    """Deletes an account from the link emailed to it."""
    try:
        user = await asyncio.to_thread(email_verification.complete_deletion, body.token)
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    response = JSONResponse(content={"deleted": True})
    signed_in = _verify_token(request)
    if signed_in and str(signed_in.id) == str(user.id):
        clear_auth_cookie(response)
    return response


class GoogleSignIn(BaseModel):
    credential: str


@app.post("/v1/auth/google")
async def sign_in_with_google(body: GoogleSignIn):
    """Signs in with a Google ID token from "Sign in with Google".

    Signs in the account linked to that Google account; failing that, links
    the account with the same (Google-verified) email; failing that, makes a
    new account. Answers like /login, plus ``created`` for a new account.
    """
    try:
        identity = await asyncio.to_thread(google_sign_in.verify_token, body.credential)
        user, created = await asyncio.to_thread(google_sign_in.sign_in, identity)
    except google_sign_in.GoogleSignInUnavailable:
        return JSONResponse(
            status_code=503, content={"error": "Google sign-in is not set up"}
        )
    except google_sign_in.GoogleSignInError as e:
        status = 401 if str(e) == google_sign_in.INVALID_TOKEN else 403
        return JSONResponse(status_code=status, content={"error": str(e)})
    response = JSONResponse(
        content=_signed_in_body(user, created=created),
        status_code=201 if created else 200,
    )
    set_auth_cookie(response, jwt_handler.sign(user))
    logger.info("User %s signed in with Google", user)
    activity.report(user.id, user.username, activity.SIGN_IN, new_account=created)
    return response


class ActivitySeen(BaseModel):
    place: str


@app.post("/v1/activity/seen")
async def activity_seen(body: ActivitySeen, request: Request):
    """A signed-in player was seen in another game or on the home page.

    Games report this through cheetahmoongames.com's /api/account/seen, with
    the player's own login cookie. ``place`` is the game's Cloud Run service
    name (its subdomain), or "cheetahmoongames" for the home page.
    """
    token_user, err = _require_auth(request)
    if err:
        return err
    if not activity.valid_place(body.place):
        return JSONResponse(status_code=400, content={"error": "Unknown place"})
    activity.report(token_user.id, token_user.username, body.place)
    return JSONResponse(status_code=202, content={"ok": True})


class GuestSeen(BaseModel):
    name: str


def _game_token(request: Request) -> str:
    """The identity token a game's server sends (``Authorization: Bearer``)."""
    auth = request.headers.get("authorization", "")
    return auth[7:] if auth.lower().startswith("bearer ") else ""


@app.post("/v1/activity/guest-seen")
async def activity_guest_seen(body: GuestSeen, request: Request):
    """A game's server saw a guest (someone playing without an account).

    The game proves it's one of ours with a Google identity token for its
    Cloud Run service account (``Authorization: Bearer``), which also names
    the game. cheetahmoongames.com's /api/account/guest-seen passes it on.
    """
    place = await asyncio.to_thread(activity.verify_game, _game_token(request))
    if not place:
        return JSONResponse(status_code=401, content={"error": "Not a game"})
    activity.report_guest(place, body.name)
    return JSONResponse(status_code=202, content={"ok": True})


class TellOwner(BaseModel):
    title: str
    body: str = ""
    path: str = "/"


@app.post("/v1/activity/tell-owner")
async def activity_tell_owner(body: TellOwner, request: Request):
    """A game has something to tell the site's owner, such as a player
    reporting a word that's said badly. The owner gets a notification that
    opens ``path`` on the game's own site.

    The game proves it's one of ours as for a guest.
    cheetahmoongames.com's /api/account/tell-owner passes it on.
    """
    place = await asyncio.to_thread(activity.verify_game, _game_token(request))
    if not place:
        return JSONResponse(status_code=401, content={"error": "Not a game"})
    # Sent before replying: Cloud Run slows the server down once it has.
    await asyncio.to_thread(
        activity.tell_owner, place, body.title, body.body, body.path
    )
    return JSONResponse(status_code=202, content={"ok": True})


@app.get("/userDetails")
async def user_details(request: Request):
    try:
        token_user, err = _require_auth(request)
        if err:
            return err
        user = userManager.get_user(token_user.id)
        if not user:
            response = JSONResponse(
                content={"error": "User not found"}, status_code=404
            )
            clear_auth_cookie(response)
            return response
        logger.info("User details for %s", token_user.username)
        # Every page asks who's signed in as it opens: Bartenders' own pages,
        # and cheetahmoongames.com's (its server marks its requests).
        place = (
            activity.HOME if request.headers.get(activity.HOME_HEADER) else "bartenders"
        )
        activity.report(user.id, user.username, place)
        details = user.to_dict(include_sensitive=True, include_email=True)
        # A parent playing as their child account: who the parent is, to
        # switch back.
        if token_user.parent_id is not None:
            parent = userManager.get_user(token_user.parent_id)
            if parent:
                details["parent"] = {
                    "id": str(parent.id),
                    "name": parent.username,
                    "has_password": bool(parent._password_hash),
                    # Signs in with Google too (an older account may also
                    # have a password it no longer uses).
                    "google": bool(parent.google_id),
                }
        return JSONResponse(content=details, status_code=200)
    except Exception as e:
        logger.error("Error verifying token: %s", str(e))
        response = JSONResponse(content={"error": str(e)}, status_code=400)
        clear_auth_cookie(response)
        return response


def _child_account_says_no(token_user) -> JSONResponse | None:
    """A child account can't change its account: a grown-up does that."""
    if token_user.parent_id is not None:
        return JSONResponse(
            status_code=403,
            content={"error": "A grown-up needs to do that from their own account."},
        )
    user = userManager.get_user(token_user.id)
    if user and getattr(user, "managed_by", None):
        return JSONResponse(
            status_code=403,
            content={"error": "A grown-up needs to do that from their own account."},
        )
    return None


# --- Families ---------------------------------------------------------------
# Parents see how their children are doing in the Cheetah Moon games, once each
# child says yes (app/family.py). cheetahmoongames.com's /family page and its
# /api/family routes pass these on, with the player's login cookie.


def _family_user(request: Request):
    """(user, None) for the signed-in, active account, or (None, error)."""
    token_user, err = _require_auth(request)
    if err:
        return None, err
    user = userManager.get_user(token_user.id)
    if not user or user.status != "active":
        return None, JSONResponse(status_code=401, content={"error": "Sign in first."})
    return user, None


def _family_answer(user, work=None) -> JSONResponse:
    try:
        if work:
            work()
        answer = family.view(user, db)
    except (family.FamilyError, breaks.BreaksError) as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    # Each child's break reminder settings, which their parents look after.
    kids = answer.get("children") or []
    settings = breaks.settings_for_children([UUID(c["id"]) for c in kids], db)
    for child in kids:
        child["breaks"] = settings[child["id"]]
    return JSONResponse(content=answer)


@app.get("/v1/family")
async def family_view(request: Request):
    """Your children, the emails you're asking for, who's asking for you, and
    your parents."""
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(_family_answer, user)


@app.get("/v1/family/children")
async def family_children(request: Request):
    """Your children, for games: ``{children: [{id, name}]}``."""
    user, err = _family_user(request)
    if err:
        return err
    kids = await asyncio.to_thread(family.children, user, db)
    return JSONResponse(content={"children": kids})


class FamilyEmail(BaseModel):
    email: str


class FamilyAnswer(BaseModel):
    parent: str
    allow: bool


class FamilyRemove(BaseModel):
    id: str


@app.post("/v1/family/ask")
async def family_ask(body: FamilyEmail, request: Request):
    """Ask to be the parent of the account with ``email``."""
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(
        _family_answer, user, lambda: family.ask(user, body.email, db)
    )


@app.post("/v1/family/unask")
async def family_unask(body: FamilyEmail, request: Request):
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(
        _family_answer, user, lambda: family.unask(user, body.email, db)
    )


@app.post("/v1/family/answer")
async def family_answer(
    body: FamilyAnswer, request: Request, background_tasks: BackgroundTasks
):
    """A child's yes or no to a parent asking for them."""
    user, err = _family_user(request)
    if err:
        return err
    response = await asyncio.to_thread(
        _family_answer,
        user,
        lambda: family.answer(user, body.parent, body.allow, db),
    )
    if body.allow and response.status_code == 200:
        background_tasks.add_task(family.tell_child, user, body.parent, db)
        response.background = background_tasks
    return response


@app.post("/v1/family/remove")
async def family_remove(body: FamilyRemove, request: Request):
    """Undo a link with a child or a parent."""
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(
        _family_answer, user, lambda: family.remove(user, body.id, db)
    )


class FamilyChild(BaseModel):
    name: str


class FamilySwitchBack(BaseModel):
    password: str


@app.post("/v1/family/child")
async def family_make_child(body: FamilyChild, request: Request):
    """Make a child account: no email or password, linked to you as your
    child. You switch to it to let them play."""
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(
        _family_answer, user, lambda: family.make_child(user, body.name, db)
    )


@app.post("/v1/family/switch")
async def family_switch(body: FamilyRemove, request: Request):
    """Switch to one of your child accounts, to let them play: the login
    cookie is theirs now, and says it's you, so you can switch back."""
    token_user, err = _require_auth(request)
    if err:
        return err
    if token_user.parent_id is not None:
        return JSONResponse(
            status_code=400,
            content={"error": "Switch back to your own account first."},
        )
    user, err = _family_user(request)
    if err:
        return err
    try:
        child = await asyncio.to_thread(family.child_to_play, user, body.id, db)
    except family.FamilyError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    logger.info("User %s switched to their child account %s", user, child)
    activity.report(child.id, child.username, activity.SIGN_IN)
    response = JSONResponse(content=child.to_dict())
    set_auth_cookie(response, jwt_handler.sign(child, user, token_user.signed_in_at))
    return response


@app.post("/v1/family/switch-back")
async def family_switch_back(body: FamilySwitchBack, request: Request):
    """Back from a child account to the parent's own, with the parent's
    password (so the child can't do it alone)."""
    token_user, err = _require_auth(request)
    if err:
        return err
    if token_user.parent_id is None:
        return JSONResponse(
            status_code=400, content={"error": "You're on your own account."}
        )
    parent = userManager.get_user(token_user.parent_id)
    if not parent or parent.status != "active":
        return JSONResponse(status_code=401, content={"error": "Sign in first."})
    if not parent._password_hash:
        return JSONResponse(
            status_code=400,
            content={
                "error": "Your account signs in with Google: sign in with Google to switch back.",
                "google": True,
            },
        )
    signed_in = userManager.authenticate_user(parent.username, body.password)
    if not signed_in or signed_in.id != parent.id:
        return JSONResponse(
            status_code=400, content={"error": "That isn't your password."}
        )
    logger.info("User %s switched back from their child account", parent)
    activity.report(parent.id, parent.username, activity.SIGN_IN)
    response = JSONResponse(content=parent.to_dict())
    set_auth_cookie(response, jwt_handler.sign(parent))
    return response


class FamilyBreaks(BaseModel):
    id: str
    enabled: bool | None = None
    play: int | None = None
    snooze: int | None = None
    canDismiss: bool | None = None
    clock: bool | None = None
    break_: int | None = Field(default=None, alias="break")


def _break_values(body) -> dict:
    values = body.model_dump(by_alias=True, exclude={"id"})
    return {k: v for k, v in values.items() if v is not None}


@app.post("/v1/family/breaks")
async def family_breaks(body: FamilyBreaks, request: Request):
    """A parent changes one of their children's break reminders: how long
    they play before one, how long a break is, the snooze, whether they're on,
    whether the child can dismiss them and whether live games show a
    countdown to the next one."""
    user, err = _family_user(request)
    if err:
        return err
    return await asyncio.to_thread(
        _family_answer,
        user,
        lambda: breaks.save_for_child(user, body.id, _break_values(body), db),
    )


# --- Break reminders ----------------------------------------------------------
# cheetahmoongames.com/break.js asks for the signed-in player's settings
# (through the home page's /api/breaks), and players change their own on its
# /profile page, unless a parent looks after them (app/breaks.py).


class BreakSettings(BaseModel):
    enabled: bool | None = None
    play: int | None = None
    snooze: int | None = None
    clock: bool | None = None
    break_: int | None = Field(default=None, alias="break")


@app.get("/v1/breaks")
async def get_breaks(request: Request):
    """The signed-in player's break reminder settings."""
    user, err = _family_user(request)
    if err:
        return err
    return JSONResponse(content=await asyncio.to_thread(breaks.settings_for, user, db))


@app.post("/v1/breaks")
async def save_breaks(body: BreakSettings, request: Request):
    """Change the signed-in player's own break reminder settings."""
    user, err = _family_user(request)
    if err:
        return err
    values = {k: v for k, v in body.model_dump(by_alias=True).items() if v is not None}
    try:
        answer = await asyncio.to_thread(breaks.save_own, user, values, db)
    except breaks.BreaksError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    return JSONResponse(content=answer)


# --- Usage --------------------------------------------------------------------
# cheetahmoongames.com/break.js reports play in every game, through the home
# page's /api/usage; its /admin/usage page shows it to admins (app/usage.py).


class Play(BaseModel):
    game: str
    seconds: int
    since: int  # seconds ago that it started
    until: int = 0  # seconds ago that it ended


@app.post("/v1/usage")
async def record_usage(body: Play, request: Request):
    """The signed-in player played a game for a while."""
    user, err = _family_user(request)
    if err:
        return err
    try:
        await asyncio.to_thread(
            usage.record, user, body.game, body.seconds, body.since, body.until, db
        )
    except usage.UsageError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    return JSONResponse(status_code=202, content={"ok": True})


@app.get("/v1/usage/popular")
async def popular_games():
    """The most played games, in order, for the home page's Hot filter. Anyone
    may ask: it says nothing of who played, or how much."""
    return JSONResponse(content=await asyncio.to_thread(usage.popular, db))


@app.get("/v1/admin/usage")
async def admin_usage(request: Request, days: int = 30):
    """Who played what, and when. Admins only, from an unlocked browser."""
    user, err = _admin_user(request)
    err = err or _admin_locked(user, request)
    if err:
        return err
    logger.info("Admin %s looking at usage", user.id)
    return JSONResponse(content=await asyncio.to_thread(usage.report, days, db))


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


@app.patch("/v1/users/me/password")
async def change_password(body: ChangePasswordRequest, request: Request):
    token_user, err = _require_auth(request)
    if err:
        return err
    no = _child_account_says_no(token_user)
    if no:
        return no
    try:
        userManager.change_password(token_user.id, body.old_password, body.new_password)
        logger.info("Password changed for user %s", token_user.username)
        return JSONResponse(content={"message": "Password changed successfully"})
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error changing password for %s", token_user.username)
        return JSONResponse(
            status_code=500, content={"error": "Failed to change password"}
        )


class ChangeEmailRequest(BaseModel):
    new_email: str


@app.patch("/v1/users/me/email")
async def change_email(body: ChangeEmailRequest, request: Request):
    """Emails the current address a link to approve the change. Once that's
    clicked, the new address gets a link, and clicking that changes the email.
    ``approve_first`` says the current address was asked."""
    token_user, err = _require_auth(request)
    if err:
        return err
    no = _child_account_says_no(token_user)
    if no:
        return no
    try:
        user = userManager.get_user(token_user.id)
        if not user or user.status != "active":
            raise UserValidationError("User not found or account is not active")
        sent = await asyncio.to_thread(
            email_verification.request_email_change, user, body.new_email
        )
        if sent:
            logger.info("Email change asked for by user %s", token_user.username)
        return JSONResponse(
            content={
                "message": "Verification email sent",
                "pending": sent,
                "approve_first": bool(
                    sent
                    and user.email
                    and user.email.lower() != body.new_email.strip().lower()
                ),
            }
        )
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error changing email for %s", token_user.username)
        return JSONResponse(
            status_code=500, content={"error": "Failed to update email"}
        )


@app.delete("/v1/users/me")
async def delete_account(request: Request):
    """Emails the account a link that deletes it. Being signed in isn't
    enough: nothing is deleted until the link is clicked."""
    token_user, err = _require_auth(request)
    if err:
        return err
    no = _child_account_says_no(token_user)
    if no:
        return no
    try:
        user = userManager.get_user(token_user.id)
        if not user or user.status != "active":
            raise UserValidationError("User not found or account is not active")
        await asyncio.to_thread(email_verification.request_deletion, user)
        return JSONResponse(
            status_code=202,
            content={"message": "Confirmation email sent", "pending": True},
        )
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error deleting account for %s", token_user.username)
        return JSONResponse(
            status_code=500, content={"error": "Failed to delete account"}
        )


@app.post("/v1/users/{user_id}/deactivate")
async def deactivate_user(user_id: str, request: Request):
    token_user, err = _require_auth(request)
    err = err or _admin_locked(token_user, request)
    if err:
        return err
    try:
        userManager.deactivate_user(token_user.id, UUID(user_id))
        logger.info("User %s deactivated by admin %s", user_id, token_user.username)
        return JSONResponse(content={"message": "User deactivated"})
    except UserManagerPermissionError as e:
        return JSONResponse(status_code=403, content={"error": str(e)})
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error deactivating user %s", user_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to deactivate user"}
        )


@app.post("/v1/users/{user_id}/reactivate")
async def reactivate_user(user_id: str, request: Request):
    token_user, err = _require_auth(request)
    err = err or _admin_locked(token_user, request)
    if err:
        return err
    try:
        userManager.reactivate_user(token_user.id, UUID(user_id))
        logger.info("User %s reactivated by admin %s", user_id, token_user.username)
        return JSONResponse(content={"message": "User reactivated"})
    except UserManagerPermissionError as e:
        return JSONResponse(status_code=403, content={"error": str(e)})
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error reactivating user %s", user_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to reactivate user"}
        )


def _block_change(user_id: str, request: Request, action: str):
    token_user, err = _require_auth(request)
    err = err or _admin_locked(token_user, request)
    if err:
        return err
    try:
        change = (
            userManager.block_user if action == "block" else userManager.unblock_user
        )
        change(token_user.id, UUID(user_id))
        logger.info("User %s %sed by admin %s", user_id, action, token_user.username)
        return JSONResponse(content={"message": f"User {action}ed"})
    except UserManagerPermissionError as e:
        return JSONResponse(status_code=403, content={"error": str(e)})
    except (UserValidationError, ValueError) as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception:
        logger.exception("Error trying to %s user %s", action, user_id)
        return JSONResponse(
            status_code=500, content={"error": f"Failed to {action} user"}
        )


@app.post("/v1/users/{user_id}/block")
async def block_user(user_id: str, request: Request):
    return _block_change(user_id, request, "block")


@app.post("/v1/users/{user_id}/unblock")
async def unblock_user(user_id: str, request: Request):
    return _block_change(user_id, request, "unblock")


def _admin_user(request: Request):
    """(user, None) for a signed-in admin, unlocked or not, or (None, error)."""
    token_user, err = _require_auth(request)
    if err:
        return None, err
    user = userManager.get_user(token_user.id)
    if not user or not user.is_admin or user.status != "active":
        return None, JSONResponse(
            status_code=403, content={"error": "Admin access required"}
        )
    return user, None


class AdminUnlockRequest(BaseModel):
    page: str = "admin"  # which page the link opens: admin_unlock.PAGES
    trust: bool = False  # the link keeps its browser unlocked for longer


@app.post("/v1/admin/unlock")
async def admin_send_unlock(request: Request, body: AdminUnlockRequest | None = None):
    """Emails the admin a link that unlocks their admin page."""
    user, err = _admin_user(request)
    if err:
        return err
    try:
        await asyncio.to_thread(
            admin_unlock.send_link,
            user,
            body.page if body else "admin",
            body.trust if body else False,
        )
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    return JSONResponse(status_code=202, content={"message": "Email sent"})


class AdminUnlock(BaseModel):
    token: str
    trust: bool = False  # from the link: see admin_unlock


@app.post("/v1/admin/unlock/confirm")
async def admin_confirm_unlock(body: AdminUnlock, request: Request):
    """Unlocks admin powers in this browser, from the emailed link."""
    user, err = _admin_user(request)
    if err:
        return err
    try:
        value = await asyncio.to_thread(
            admin_unlock.unlock, user, body.token, body.trust
        )
    except UserValidationError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    response = JSONResponse(content={"ok": True})
    # No domain: this must never be sent to another game.
    response.set_cookie(
        key=admin_unlock.COOKIE_NAME,
        value=value,
        httponly=True,
        secure=True,
        samesite="Strict",
        path="/",
        max_age=int(admin_unlock.lifetime(body.trust).total_seconds()),
    )
    return response


@app.post("/v1/admin/lock")
async def admin_lock(request: Request):
    """Locks every browser the admin has unlocked, this one and trusted ones
    included, on both admin pages."""
    user, err = _admin_user(request)
    err = err or _admin_locked(user, request)
    if err:
        return err
    await asyncio.to_thread(admin_unlock.forget_all, user)
    response = JSONResponse(content={"ok": True})
    response.delete_cookie(
        key=admin_unlock.COOKIE_NAME,
        httponly=True,
        secure=True,
        samesite="Strict",
        path="/",
    )
    return response


@app.get("/v1/admin/users")
async def admin_list_users(request: Request):
    token_user, err = _require_auth(request)
    err = err or _admin_locked(token_user, request)
    if err:
        return err
    admin = userManager.get_user(token_user.id)
    if not admin or not admin.is_admin:
        return JSONResponse(status_code=403, content={"error": "Admin access required"})
    users = userManager.list_users()
    logger.info("Admin %s listing %d users", token_user.username, len(users))
    return JSONResponse(
        content={"users": [u.to_dict(include_sensitive=True) for u in users]}
    )


# ─── Game action endpoints ────────────────────────────────────────────────────


def _game_action_precheck(
    game_id: str, request: Request
) -> tuple[any, any, any] | tuple[None, None, any]:
    """Auth + membership check shared by all game action endpoints.
    Returns (token_user, game, None) on success or (None, None, error_response).
    """
    token_user, err = _require_auth(request)
    if err:
        return None, None, err
    try:
        game = gameManager.get_game_by_id(UUID(game_id))
    except ValueError:
        return (
            None,
            None,
            JSONResponse(status_code=400, content={"error": "Invalid game ID"}),
        )
    if game is None:
        return (
            None,
            None,
            JSONResponse(status_code=404, content={"error": "Game not found"}),
        )
    if token_user.id not in game.players:
        return (
            None,
            None,
            JSONResponse(
                status_code=403, content={"error": "Not a member of this game"}
            ),
        )
    return token_user, game, None


def _send_to_user(user_id, title: str, body: str, game_id) -> bool:
    """Send one notification to every device the user turned them on for.
    False if they have none left that get them."""
    sent = False
    for sub in db.get_push_subscriptions(user_id):
        ok = push.send_push(
            subscription_info={
                "endpoint": sub["endpoint"],
                "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
            },
            title=title,
            body=body,
            url=f"/bar?id={game_id}",
            tag=f"game-{game_id}",
        )
        if ok:
            sent = True
        else:
            db.delete_push_subscription(sub["endpoint"])
    return sent


# Like _notify_after_action, these run before the reply goes and never raise:
# what the player did has already happened.


def _name(user_id) -> str:
    user = userManager.get_user(user_id)
    return (user.username if user else None) or "Someone"


def _notify_invited(
    friend, game_id: UUID, host_id: UUID, says: str = "has invited you to a game!"
) -> str:
    """Tells a friend they're invited. Returns how: push, email or none."""
    try:
        host = _name(host_id)
        if _send_to_user(
            friend.id,
            "Bartenders of Corfu",
            f"{host} {says}",
            game_id,
        ):
            return "push"
        if invites.send_email(friend, host, game_id):
            return "email"
    except Exception:
        logger.exception("Failed to tell a player they're invited to %s", game_id)
    return "none"


def _notify_joined(game_id: UUID, player_id: UUID) -> None:
    """Tells the host someone sat down. If that started the game,
    _notify_started has told everyone instead."""
    try:
        game = db.get_game(game_id)
        if (
            game is None
            or game.status != Status.NEW
            or presence.is_watching(game.id, game.host)
        ):
            return
        _send_to_user(
            game.host,
            "Bartenders of Corfu",
            f"{_name(player_id)} joined your game: "
            f"{len(game.players)} of {game.seats or 4} seated.",
            game.id,
        )
    except Exception:
        logger.exception("Failed to tell the host of %s who joined", game_id)


def _notify_declined(game, player_id: UUID) -> None:
    try:
        if not presence.is_watching(game.id, game.host):
            _send_to_user(
                game.host,
                "Bartenders of Corfu",
                f"{_name(player_id)} can't make your game.",
                game.id,
            )
    except Exception:
        logger.exception("Failed to tell the host of %s who can't come", game.id)


def _notify_started(game_id: UUID, by: UUID) -> None:
    """Tells everyone but whoever started it, by pressing start or taking the
    last seat, that the game is on, and whether it's their turn. Bots going
    first have already moved."""
    try:
        game = db.get_game(game_id)
        if game is None:
            return
        host_name = _name(game.host)
        turn = game.game_state.player_turn if game.game_state else None
        for player in userManager.get_users_by_ids(game.players):
            if (
                player.is_bot
                or player.id == by
                or presence.is_watching(game.id, player.id)
            ):
                continue
            whose = "Your" if player.id == game.host else f"{host_name}'s"
            body = f"{whose} game has started!"
            if player.id == turn:
                body += " It's your turn."
            _send_to_user(player.id, "Bartenders of Corfu", body, game.id)
    except Exception:
        logger.exception("Failed to say that game %s started", game_id)


gameManager.on_started = _notify_started


def _notify_after_action(game_id, old_turn, cancelled_game=None) -> None:
    """Tell players what an action changed: whose turn it is, or that the game
    ended. Runs before the reply goes: Cloud Run slows the CPU once a reply
    has gone (cpu_idle), which could leave a notification unsent. Each push is
    capped by push.py's timeout.

    Reads the game afresh because bots move within the same request: the turn
    may have passed through several bots to the next human since the action.
    Players watching the game (app/presence.py) see it on screen instead.
    """
    try:
        game = cancelled_game or gameManager.get_game_by_id(game_id)
        if game is None:
            return
        state = game.game_state
        host = userManager.get_user(game.host)
        host_name = host.username if host else "someone"
        if cancelled_game is not None or (
            state is not None and state.winner is not None
        ):
            if cancelled_game is not None:
                body = f"{host_name}'s game was cancelled."
            else:
                winner = userManager.get_user(state.winner)
                winner_name = winner.username if winner else "Someone"
                body = f"{winner_name} won {host_name}'s game!"
            for player in userManager.get_users_by_ids(game.players):
                if player.is_bot or presence.is_watching(game.id, player.id):
                    continue
                _send_to_user(player.id, "Bartenders of Corfu", body, game.id)
            return
        if state is None or state.player_turn is None or state.player_turn == old_turn:
            return
        next_player = state.player_turn
        if presence.is_watching(game.id, next_player):
            return
        _send_to_user(
            next_player,
            "Bartenders of Corfu",
            f"It's your turn in {host_name}'s game!",
            game.id,
        )
    except Exception:
        logger.exception("Failed to send notifications for game %s", game_id)


def _after_action(background_tasks: BackgroundTasks, game, old_turn) -> None:
    """Send the notifications for an action, before the reply goes (see
    _notify_after_action). ``background_tasks`` is kept so callers needn't change."""
    _notify_after_action(game.id, old_turn)


class DrawFromBagRequest(BaseModel):
    count: int


@app.post("/v1/games/{game_id}/actions/draw-from-bag")
async def action_draw_from_bag(
    game_id: str,
    body: DrawFromBagRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.draw_from_bag(game, token_user.id, body.count)
        _after_action(background_tasks, game, old_turn)
        logger.info(
            "%s drew %d from bag in game %s", token_user.username, body.count, game_id
        )
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "drawn": payload["drawn"]}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in draw-from-bag for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class TakeIngredientsRequest(BaseModel):
    assignments: List[dict]


@app.post("/v1/games/{game_id}/actions/take-ingredients")
async def action_take_ingredients(
    game_id: str,
    body: TakeIngredientsRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.take_ingredients(
            game, token_user.id, body.assignments
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s took ingredients in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in take-ingredients for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class SellCupRequest(BaseModel):
    cup_index: int
    declared_specials: List[str] = []
    # Optional. Only valid when the sell_both_cups game mode is active.
    # Each entry: {"cup_index": int, "declared_specials": List[str]}.
    additional_cups: Optional[List[dict]] = None


@app.post("/v1/games/{game_id}/actions/sell-cup")
async def action_sell_cup(
    game_id: str,
    body: SellCupRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.sell_cup(
            game,
            token_user.id,
            body.cup_index,
            body.declared_specials,
            additional_cups=body.additional_cups,
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s sold cup in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in sell-cup for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class DrinkCupRequest(BaseModel):
    cup_index: int


@app.post("/v1/games/{game_id}/actions/drink-cup")
async def action_drink_cup(
    game_id: str,
    body: DrinkCupRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.drink_cup(game, token_user.id, body.cup_index)
        _after_action(background_tasks, game, old_turn)
        logger.info("%s drank cup in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in drink-cup for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


@app.post("/v1/games/{game_id}/actions/go-for-a-wee")
async def action_go_for_a_wee(
    game_id: str, request: Request, background_tasks: BackgroundTasks
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.go_for_a_wee(game, token_user.id)
        _after_action(background_tasks, game, old_turn)
        logger.info("%s went for a wee in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in go-for-a-wee for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class ClaimCardRequest(BaseModel):
    card_id: str
    cup_index: Optional[int] = None
    spirit_type: Optional[str] = None


@app.post("/v1/games/{game_id}/actions/claim-card")
async def action_claim_card(
    game_id: str,
    body: ClaimCardRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.claim_card(
            game,
            token_user.id,
            body.card_id,
            cup_index=body.cup_index,
            spirit_type=body.spirit_type,
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s claimed card in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in claim-card for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class DrinkStoredSpiritRequest(BaseModel):
    store_card_index: int
    count: int = 1


@app.post("/v1/games/{game_id}/actions/drink-stored-spirit")
async def action_drink_stored_spirit(
    game_id: str,
    body: DrinkStoredSpiritRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.drink_stored_spirit(
            game, token_user.id, body.store_card_index, body.count
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s drank stored spirit in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in drink-stored-spirit for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class UseStoredSpiritRequest(BaseModel):
    store_card_index: int
    cup_index: int


@app.post("/v1/games/{game_id}/actions/use-stored-spirit")
async def action_use_stored_spirit(
    game_id: str,
    body: UseStoredSpiritRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.use_stored_spirit(
            game, token_user.id, body.store_card_index, body.cup_index
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s used stored spirit in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in use-stored-spirit for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class RefreshRowRequest(BaseModel):
    row_position: int


class RerollSpecialsRequest(BaseModel):
    chosen_specials: List[str]


@app.post("/v1/games/{game_id}/actions/reroll-specials")
async def action_reroll_specials(
    game_id: str,
    body: RerollSpecialsRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.reroll_specials(
            game, token_user.id, body.chosen_specials
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s rerolled specials in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in reroll-specials for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


@app.post("/v1/games/{game_id}/actions/refresh-card-row")
async def action_refresh_card_row(
    game_id: str,
    body: RefreshRowRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.refresh_card_row(
            game, token_user.id, body.row_position
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s refreshed card row in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in refresh-card-row for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


class ReserveOrderRequest(BaseModel):
    card_id: str


@app.post("/v1/games/{game_id}/actions/reserve-order")
async def action_reserve_order(
    game_id: str,
    body: ReserveOrderRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.reserve_order(
            game, token_user.id, body.card_id
        )
        _after_action(background_tasks, game, old_turn)
        logger.info("%s reserved an order in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in reserve-order for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


@app.post("/v1/games/{game_id}/actions/end-turn")
async def action_end_turn(
    game_id: str, request: Request, background_tasks: BackgroundTasks
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.end_turn(game, token_user.id)
        _after_action(background_tasks, game, old_turn)
        logger.info("%s ended turn in game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in end-turn for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


@app.post("/v1/games/{game_id}/actions/quit")
async def action_quit_game(
    game_id: str, request: Request, background_tasks: BackgroundTasks
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        old_turn = game.game_state.player_turn if game.game_state else None
        new_state, payload = gameManager.quit_game(game, token_user.id)
        _after_action(background_tasks, game, old_turn)
        logger.info("%s quit game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in quit for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


@app.post("/v1/games/{game_id}/cancel")
async def action_cancel_game(
    game_id: str, request: Request, background_tasks: BackgroundTasks
):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        new_state, payload = gameManager.cancel_game(game, token_user.id)
        _notify_after_action(game.id, None, game)  # before the reply: see its docstring
        logger.info("%s cancelled game %s", token_user.username, game_id)
        return JSONResponse(
            content={"game_state": new_state.to_dict(), "move": payload}
        )
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error in cancel for game %s", game_id)
        return JSONResponse(status_code=500, content={"error": "Action failed"})


# ─── Move history & replay ────────────────────────────────────────────────────


@app.get("/v1/games/{game_id}/valid-actions")
async def get_valid_actions(game_id: str, request: Request):
    """Return the set of actions the requesting player can legally take right now.

    The UI uses this to mark only available action buttons as enabled, with
    everything else greyed out. Mirrors the legality logic the bots already use.
    Returns an empty `actions` list when it isn't the requester's turn.
    """
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        return JSONResponse(content=valid_actions_view(game, token_user.id))
    except Exception:
        logger.exception("Failed to compute valid actions for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to compute valid actions"}
        )


@app.get("/v1/games/{game_id}/history")
async def get_game_history(game_id: str):
    try:
        game_uuid = UUID(game_id)
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "Invalid game ID"})
    try:
        moves = gameManager.get_history(game_uuid)
        return JSONResponse(content={"moves": moves})
    except Exception:
        logger.exception("Error fetching history for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to fetch history"}
        )


@app.get("/v1/games/{game_id}/history/{turn_number}")
async def get_state_at_turn(game_id: str, turn_number: int):
    try:
        game_uuid = UUID(game_id)
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "Invalid game ID"})
    try:
        state = gameManager.get_state_at_turn(game_uuid, turn_number)
        if state is None:
            return JSONResponse(status_code=404, content={"error": "Turn not found"})
        return JSONResponse(content={"game_state": state})
    except Exception:
        logger.exception(
            "Error fetching state at turn %d for game %s", turn_number, game_id
        )
        return JSONResponse(status_code=500, content={"error": "Failed to fetch state"})


# ─── Undo endpoints ───────────────────────────────────────────────────────────


@app.post("/v1/games/{game_id}/undo")
async def propose_undo(game_id: str, request: Request):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    try:
        undo_req = gameManager.propose_undo(game, token_user.id)
        logger.info("%s proposed undo in game %s", token_user.username, game_id)
        return JSONResponse(content={"undo_request": undo_req})
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error proposing undo for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to propose undo"}
        )


class UndoVoteRequest(BaseModel):
    request_id: str
    vote: str  # "agree" | "disagree"


@app.post("/v1/games/{game_id}/undo/vote")
async def vote_undo(game_id: str, body: UndoVoteRequest, request: Request):
    token_user, game, err = _game_action_precheck(game_id, request)
    if err:
        return err
    if body.vote not in ("agree", "disagree"):
        return JSONResponse(
            status_code=400, content={"error": "vote must be 'agree' or 'disagree'"}
        )
    try:
        result = gameManager.vote_undo(game, token_user.id, body.request_id, body.vote)
        logger.info(
            "%s voted '%s' on undo in game %s", token_user.username, body.vote, game_id
        )
        return JSONResponse(content=result)
    except GameException as e:
        return JSONResponse(status_code=e.status_code, content={"error": str(e)})
    except Exception:
        logger.exception("Error voting on undo for game %s", game_id)
        return JSONResponse(
            status_code=500, content={"error": "Failed to vote on undo"}
        )
