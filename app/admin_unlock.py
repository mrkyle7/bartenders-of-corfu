"""Unlocking admin powers.

The login cookie is shared with every game on cheetahmoongames.com, so it
can't be enough to use admin powers: a game that kept a copy could use them.
An admin also needs their browser unlocked:

1. ``send_link(user)``: email the admin a link to the admin page.
2. ``unlock(user, token)``: the page sends the link's token back. If it's
   theirs, unused and unexpired, returns the value for ``COOKIE_NAME``.
3. ``is_unlocked(user, value)``: whether a request's cookie is a live one.
4. ``forget_all(user)``: lock every browser again, trusted ones included.

An unlock lasts 12 hours, or 90 days in a browser the admin chose to trust when
asking for the link. The choice travels in the link, so it only ever applies to
the browser that opens it. The login cookie is still needed as well, and
resetting the password ends every unlock (``db.cut_off_access``).

The cookie has no Domain, so browsers send it to Bartenders only (and the
``__Host-`` prefix makes them refuse one that another subdomain tries to set).
cheetahmoongames.com's usage page (``page="usage"``) is unlocked the same way:
its server passes the cookie from ``unlock()`` on, so that browser holds one for
cheetahmoongames.com only, which no game is sent either.
Only hashes of the token and the cookie are stored, in ``email_verifications``.
"""

import html
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from app import email_sender, email_verification
from app.db import db
from app.user import User, UserValidationError

logger = logging.getLogger(__name__)

COOKIE_NAME = "__Host-bocadmin"
LINK_LIFETIME = timedelta(hours=1)
SESSION_LIFETIME = timedelta(hours=12)
TRUSTED_LIFETIME = timedelta(days=90)
# Where a link can go: the page's name, its env setting and its address.
PAGES = {
    "admin": (
        "Bartenders admin",
        "ADMIN_URL",
        "https://bartenders.cheetahmoongames.com/admin",
    ),
    "usage": (
        "Cheetah Moon usage",
        "ADMIN_USAGE_URL",
        "https://cheetahmoongames.com/admin/usage",
    ),
}
LOCKED = "Confirm it's you before using admin powers."
INVALID_LINK = "This link has expired or has already been used. Ask for a new one."


def _email(user: User, url: str, page: str, trust: bool) -> tuple[str, str, str]:
    subject = f"Unlock your {page} page"
    name = html.escape(user.username or "")
    lasts = (
        f"for {TRUSTED_LIFETIME.days} days. Only open it on a device that's yours"
        if trust
        else "for 12 hours"
    )
    link = html.escape(url, quote=True)
    body_html = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#0d0f1c;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#f1f2f8">
<div style="max-width:480px;margin:0 auto;background:#1b2038;border:1px solid #2c3354;border-radius:12px;padding:28px">
<h1 style="margin:0 0 16px;font-size:22px">Unlock the {page} page</h1>
<p style="margin:0 0 16px;line-height:1.5">Hi {name}, someone signed in to your account asked to use its admin powers.</p>
<p style="margin:0 0 16px;line-height:1.5"><strong>If this wasn't you, don't click the button.</strong> Reset your password, as someone else may be using your account.</p>
<p style="margin:0 0 24px"><a href="{link}" style="display:inline-block;background:#f3d36b;color:#1a1405;font-weight:700;text-decoration:none;padding:12px 20px;border-radius:6px">Unlock the {page} page</a></p>
<p style="margin:0 0 8px;color:#a6acc8;font-size:14px;line-height:1.5">The link works once, for the next hour. It unlocks the browser you open it in {lasts}.</p>
<p style="margin:0;color:#a6acc8;font-size:13px;word-break:break-all">{link}</p>
</div></body></html>"""
    body_text = (
        f"Hi {user.username},\n\n"
        "Someone signed in to your account asked to use its admin powers.\n\n"
        "If this wasn't you, don't open the link. Reset your password, as "
        "someone else may be using your account.\n\n"
        f"If it was you, unlock the {page} page here:\n\n{url}\n\n"
        "The link works once, for the next hour. It unlocks the browser you "
        f"open it in {lasts}.\n"
    )
    return subject, body_html, body_text


def _store(user: User, purpose: str, lifetime: timedelta) -> str:
    token = secrets.token_urlsafe(32)
    db.add_email_verification(
        user.id,
        user.email,
        email_verification._hash(token),
        datetime.now(timezone.utc) + lifetime,
        purpose=purpose,
    )
    return token


def send_link(user: User, page: str = "admin", trust: bool = False) -> None:
    """Raises UserValidationError with a message for the player."""
    if page not in PAGES:
        raise UserValidationError("There's no such page.")
    if not user.email:
        raise UserValidationError(email_verification.NO_EMAIL)
    if email_verification._too_many(user):
        raise UserValidationError(email_verification.TOO_MANY)
    token = _store(user, "admin_unlock", LINK_LIFETIME)
    name, setting, address = PAGES[page]
    base = os.getenv(setting, address)
    # After the #, so it's never sent to a server or kept in its logs.
    url = f"{base}#unlock={token}" + ("&trust=1" if trust else "")
    subject, body_html, body_text = _email(user, url, name, trust)
    if email_sender.send_email(
        user.email, user.username, subject, body_html, body_text
    ):
        logger.info("Sent admin %s a link to unlock the %s page", user.id, page)


def _live(user: User, token, purpose: str) -> dict | None:
    """The live row for ``token``, if it's this admin's."""
    if not isinstance(token, str) or not token or len(token) > 200:
        return None
    row = db.get_email_verification(email_verification._hash(token))
    if (
        not row
        or row["purpose"] != purpose
        or str(row["user_id"]) != str(user.id)
        or row.get("used_at")
        or datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc)
    ):
        return None
    return row


def lifetime(trust: bool) -> timedelta:
    return TRUSTED_LIFETIME if trust else SESSION_LIFETIME


def unlock(user: User, token: str, trust: bool = False) -> str:
    """The unlock cookie's value, for the token from a link sent to ``user``."""
    row = _live(user, token, "admin_unlock")
    if not user.is_admin or not row or not db.use_email_verification(row["id"]):
        raise UserValidationError(INVALID_LINK)
    logger.info(
        "Admin %s unlocked the admin page%s", user.id, " (trusted)" if trust else ""
    )
    return _store(user, "admin_session", lifetime(trust))


def forget_all(user: User) -> None:
    db.use_all_email_verifications(user.id, purpose="admin_session")
    logger.info("Admin %s locked every browser", user.id)


def is_unlocked(user: User, cookie: str | None) -> bool:
    return bool(user.is_admin and _live(user, cookie, "admin_session"))
