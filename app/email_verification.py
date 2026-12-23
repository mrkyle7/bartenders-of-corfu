"""Verifying that a player owns their email, and asking it before big changes.

Registering doesn't sign the player in: it emails them a link, and they can
sign in with their password once they've clicked it. Otherwise anyone could
register with someone else's email and keep the account when its owner later
signs in with Google or resets the password.

1. ``send_link(user)``: store the hash of a new random token and email the
   account a link carrying it. Sent on registering, and again whenever the
   player signs in with the right password but hasn't verified yet.
2. ``request_email_change(user, new_email)``: email the account's *current*
   address a link to approve the change. Being signed in isn't enough: whoever
   has the account's email can reset its password, so a copied login cookie
   would otherwise be enough to take the account.
3. ``complete(token)``: if the token matches an unused, unexpired link:
   - one that approves a change: send a link to the new address, which changes
     the email when it's clicked. Nobody is signed in;
   - otherwise mark the email verified (or change to the new one) and return
     the user so the caller can sign them in.
4. ``request_deletion(user)`` and ``complete_deletion(token)``: the same for
   deleting the account, which only happens when the link sent to the
   account's email is clicked. Its links only work here, never in
   ``complete``, so nobody deletes an account by verifying an email.

Signing in with Google and resetting a password also verify the email (both
show the player owns it), in ``google_sign_in`` and ``password_reset``.
"""

import hashlib
import html
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from app import email_sender
from app.db import db
from app.user import User, UserValidationError

logger = logging.getLogger(__name__)

LINK_LIFETIME = timedelta(hours=24)
MAX_LINKS_PER_HOUR = 3
NOT_VERIFIED = (
    "Please verify your email first. We've sent you a link: click it to sign in."
)
INVALID_LINK = (
    "This link has expired or has already been used. Sign in with your name "
    "and password and we'll send you a new one."
)
INVALID_DELETE_LINK = (
    "This link has expired or has already been used. Your account hasn't been deleted."
)
NO_EMAIL = "Your account has no email to confirm this with."
EMAIL_TAKEN = "That email is already used by another account."
TOO_MANY = "You've asked for too many emails. Please try again in an hour."


@dataclass
class ChangeApproved:
    """The current email said yes: a link has gone to the new one."""

    new_email: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _delete_url(token: str) -> str:
    base = os.getenv(
        "DELETE_ACCOUNT_URL", "https://cheetahmoongames.com/delete-account"
    )
    return f"{base}?{urlencode({'token': token})}"


def _verify_url(token: str, next_url: str | None, approving: bool = False) -> str:
    base = os.getenv("VERIFY_EMAIL_URL", "https://cheetahmoongames.com/verify-email")
    params = {"token": token}
    if next_url:
        params["next"] = next_url
    if approving:
        params["approve"] = "1"  # only changes what the page says
    return f"{base}?{urlencode(params)}"


def _email(user: User, url: str, changing: bool) -> tuple[str, str, str]:
    subject = "Verify your Cheetah Moon email"
    name = html.escape(user.username or "")
    link = html.escape(url, quote=True)
    if changing:
        why = "asked to use this email for your Cheetah Moon Games account"
        ignore = "your account keeps its current email"
    else:
        why = "made a Cheetah Moon Games account with this email"
        ignore = "no account will use this email"
    body_html = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#0d0f1c;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#f1f2f8">
<div style="max-width:480px;margin:0 auto;background:#1b2038;border:1px solid #2c3354;border-radius:12px;padding:28px">
<h1 style="margin:0 0 16px;font-size:22px">Verify your email</h1>
<p style="margin:0 0 16px;line-height:1.5">Hi {name}, someone (hopefully you) {why}.</p>
<p style="margin:0 0 24px"><a href="{link}" style="display:inline-block;background:#f3d36b;color:#1a1405;font-weight:700;text-decoration:none;padding:12px 20px;border-radius:6px">Verify my email</a></p>
<p style="margin:0 0 8px;color:#a6acc8;font-size:14px;line-height:1.5">The link works once, for the next 24 hours. If this wasn't you, ignore this email and {ignore}.</p>
<p style="margin:0;color:#a6acc8;font-size:13px;word-break:break-all">{link}</p>
</div></body></html>"""
    body_text = (
        f"Hi {user.username},\n\n"
        f"Someone (hopefully you) {why}. Verify it here:\n\n"
        f"{url}\n\n"
        "The link works once, for the next 24 hours. If this wasn't you, "
        f"ignore this email and {ignore}.\n"
    )
    return subject, body_html, body_text


def _deletion_email(user: User, url: str) -> tuple[str, str, str]:
    subject = "Confirm deleting your Cheetah Moon account"
    name = html.escape(user.username or "")
    link = html.escape(url, quote=True)
    body_html = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#0d0f1c;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#f1f2f8">
<div style="max-width:480px;margin:0 auto;background:#1b2038;border:1px solid #2c3354;border-radius:12px;padding:28px">
<h1 style="margin:0 0 16px;font-size:22px">Delete your account?</h1>
<p style="margin:0 0 16px;line-height:1.5">Hi {name}, someone signed in to your Cheetah Moon Games account asked to delete it. This can't be undone.</p>
<p style="margin:0 0 16px;line-height:1.5"><strong>If this wasn't you, don't click the button.</strong> Your account will stay as it is. Sign out of Cheetah Moon Games and reset your password, as someone else may be using your account.</p>
<p style="margin:0 0 24px"><a href="{link}" style="display:inline-block;background:#f3d36b;color:#1a1405;font-weight:700;text-decoration:none;padding:12px 20px;border-radius:6px">Delete my account</a></p>
<p style="margin:0 0 8px;color:#a6acc8;font-size:14px;line-height:1.5">The link works once, for the next 24 hours.</p>
<p style="margin:0;color:#a6acc8;font-size:13px;word-break:break-all">{link}</p>
</div></body></html>"""
    body_text = (
        f"Hi {user.username},\n\n"
        "Someone signed in to your Cheetah Moon Games account asked to delete "
        "it. This can't be undone.\n\n"
        "If this wasn't you, don't open the link. Your account will stay as it "
        "is. Sign out of Cheetah Moon Games and reset your password, as "
        "someone else may be using your account.\n\n"
        f"If it was you, delete your account here:\n\n{url}\n\n"
        "The link works once, for the next 24 hours.\n"
    )
    return subject, body_html, body_text


def _approval_email(user: User, url: str, new_email: str) -> tuple[str, str, str]:
    subject = "Approve your new Cheetah Moon email"
    name = html.escape(user.username or "")
    link = html.escape(url, quote=True)
    new = html.escape(new_email)
    body_html = f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#0d0f1c;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#f1f2f8">
<div style="max-width:480px;margin:0 auto;background:#1b2038;border:1px solid #2c3354;border-radius:12px;padding:28px">
<h1 style="margin:0 0 16px;font-size:22px">Approve your new email</h1>
<p style="margin:0 0 16px;line-height:1.5">Hi {name}, someone signed in to your Cheetah Moon Games account asked to change its email to <strong style="word-break:break-all">{new}</strong>.</p>
<p style="margin:0 0 16px;line-height:1.5"><strong>If this wasn't you, don't click the button.</strong> Your email will stay the same. Sign out of Cheetah Moon Games and reset your password, as someone else may be using your account.</p>
<p style="margin:0 0 24px"><a href="{link}" style="display:inline-block;background:#f3d36b;color:#1a1405;font-weight:700;text-decoration:none;padding:12px 20px;border-radius:6px">Approve this change</a></p>
<p style="margin:0 0 8px;color:#a6acc8;font-size:14px;line-height:1.5">The link works once, for the next 24 hours. We'll then email the new address a link to finish the change.</p>
<p style="margin:0;color:#a6acc8;font-size:13px;word-break:break-all">{link}</p>
</div></body></html>"""
    body_text = (
        f"Hi {user.username},\n\n"
        "Someone signed in to your Cheetah Moon Games account asked to change "
        f"its email to {new_email}.\n\n"
        "If this wasn't you, don't open the link. Your email will stay the "
        "same. Sign out of Cheetah Moon Games and reset your password, as "
        "someone else may be using your account.\n\n"
        f"If it was you, approve the change here:\n\n{url}\n\n"
        "The link works once, for the next 24 hours. We'll then email the new "
        "address a link to finish the change.\n"
    )
    return subject, body_html, body_text


def _too_many(user: User) -> bool:
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.count_email_verifications_since(user.id, since) < MAX_LINKS_PER_HOUR:
        return False
    logger.warning("Too many verification emails for user %s; not sending", user.id)
    return True


def _send(
    user: User, email: str, next_url: str | None, approved_by: str | None = None
) -> None:
    token = secrets.token_urlsafe(32)
    db.add_email_verification(
        user.id,
        email,
        _hash(token),
        datetime.now(timezone.utc) + LINK_LIFETIME,
        approved_by=approved_by,
    )
    changing = email.lower() != (user.email or "").lower()
    subject, body_html, body_text = _email(user, _verify_url(token, next_url), changing)
    if email_sender.send_email(email, user.username, subject, body_html, body_text):
        logger.info("Sent a verification email to user %s", user.id)


def send_link(user: User, next_url: str | None = None) -> None:
    """Email the account a link to verify its email. Never raises."""
    try:
        if user.is_bot or not user.email or user.status != "active":
            return
        if _too_many(user):
            return
        _send(user, user.email, next_url)
    except Exception:
        logger.exception("Sending a verification email failed")


def _send_approval(user: User, new_email: str) -> None:
    token = secrets.token_urlsafe(32)
    db.add_email_verification(
        user.id,
        user.email,
        _hash(token),
        datetime.now(timezone.utc) + LINK_LIFETIME,
        purpose="approve_change",
        new_email=new_email,
    )
    subject, body_html, body_text = _approval_email(
        user, _verify_url(token, None, approving=True), new_email
    )
    if email_sender.send_email(
        user.email, user.username, subject, body_html, body_text
    ):
        logger.info("Asked user %s to approve changing their email", user.id)


def _same(a: str | None, b: str | None) -> bool:
    return (a or "").lower() == (b or "").lower()


def request_email_change(user: User, new_email: str) -> bool:
    """Ask the account's current email to approve changing to ``new_email``.

    An account whose email isn't verified yet may ask for its own email again,
    which just sends the link to verify it.

    Returns False if there was nothing to do: it is already the account's
    verified email. Raises UserValidationError with a message for the player.
    """
    email = user._validate_email(new_email)
    same = _same(email, user.email)
    if same and user.email_verified_at:
        return False
    other = db.get_user_by_email(email)
    if other and other.id != user.id:
        raise UserValidationError(EMAIL_TAKEN)
    if _too_many(user):
        raise UserValidationError(TOO_MANY)
    if same or not user.email:
        _send(user, email, None)
    else:
        _send_approval(user, email)
    return True


def request_deletion(user: User) -> None:
    """Email the account's address a link that deletes the account.

    Raises UserValidationError with a message for the player.
    """
    if not user.email:
        raise UserValidationError(NO_EMAIL)
    if _too_many(user):
        raise UserValidationError(TOO_MANY)
    token = secrets.token_urlsafe(32)
    db.add_email_verification(
        user.id,
        user.email,
        _hash(token),
        datetime.now(timezone.utc) + LINK_LIFETIME,
        purpose="delete_account",
    )
    subject, body_html, body_text = _deletion_email(user, _delete_url(token))
    if email_sender.send_email(
        user.email, user.username, subject, body_html, body_text
    ):
        logger.info("Asked user %s to confirm deleting their account", user.id)


def _open_link(token: str, invalid: str) -> tuple[dict, User]:
    """The unused, unexpired link for ``token`` and its active player."""
    if not isinstance(token, str) or not token or len(token) > 200:
        raise UserValidationError(invalid)
    link = db.get_email_verification(_hash(token))
    if not link:
        raise UserValidationError(invalid)
    expires_at = datetime.fromisoformat(link["expires_at"])
    if link.get("used_at") or expires_at <= datetime.now(timezone.utc):
        raise UserValidationError(invalid)
    user = db.get_user_by_id(link["user_id"])
    if not user or user.status != "active" or user.is_bot:
        raise UserValidationError(invalid)
    return link, user


def complete_deletion(token: str) -> User:
    """Delete the account a deletion link was sent to; returns who it was."""
    link, user = _open_link(token, INVALID_DELETE_LINK)
    if link["purpose"] != "delete_account" or not _same(link["email"], user.email):
        raise UserValidationError(INVALID_DELETE_LINK)
    if not db.use_email_verification(link["id"]):
        raise UserValidationError(INVALID_DELETE_LINK)
    db.delete_user(user.id)
    db.use_all_email_verifications(user.id)
    logger.info("Deleted the account of user %s", user.id)
    return user


def complete(token: str) -> User | ChangeApproved:
    """Verify an email, or approve changing it, from a link.

    Raises UserValidationError with a message for the player if the link isn't
    valid.
    """
    link, user = _open_link(token, INVALID_LINK)
    if link["purpose"] not in ("verify", "approve_change"):
        raise UserValidationError(INVALID_LINK)
    if link["purpose"] == "approve_change":
        new_email = link["new_email"]
        # Only the account's email as it is now may approve a change.
        if not _same(link["email"], user.email):
            raise UserValidationError(INVALID_LINK)
        other = db.get_user_by_email(new_email)
        if other and other.id != user.id:
            raise UserValidationError(EMAIL_TAKEN)
        if not db.use_email_verification(link["id"]):
            raise UserValidationError(INVALID_LINK)
        # Doesn't count towards the hourly limit: the approval did.
        _send(user, new_email, None, approved_by=user.email)
        logger.info("User %s approved changing their email", user.id)
        return ChangeApproved(new_email)

    email = link["email"]
    changing = not _same(email, user.email)
    if changing:
        if not _same(link.get("approved_by"), user.email):
            raise UserValidationError(INVALID_LINK)
        other = db.get_user_by_email(email)
        if other and other.id != user.id:
            raise UserValidationError(EMAIL_TAKEN)

    # Claim the link; only one request can.
    if not db.use_email_verification(link["id"]):
        raise UserValidationError(INVALID_LINK)
    if changing:
        try:
            db.change_verified_email(user.id, email)
        except Exception as e:
            if "duplicate key" in str(e):
                raise UserValidationError(EMAIL_TAKEN)
            raise
        # Links to the old email (or other new ones) would now change it back.
        db.use_all_email_verifications(user.id)
        logger.info("Changed the email for user %s", user.id)
    else:
        db.mark_email_verified(user.id, user.email)
        logger.info("Verified the email for user %s", user.id)
    user.email = email
    user.email_verified_at = datetime.now(timezone.utc).isoformat()
    return user
