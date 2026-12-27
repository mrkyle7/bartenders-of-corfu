"""
Integration tests for the full user management spec using FastAPI TestClient.
"""

import re
import time
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient
from uuid import UUID

from app import admin_unlock, email_verification
from app.api import app, jwt_handler
from tests.accounts import register
from app.db import db


def _unique(prefix: str) -> str:
    return f"{prefix}_{time.time_ns()}"


class UserManagementTestCase(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def _register(self, username: str, email: str, password: str = "Password1"):
        return register(self.client, username, email, password)

    def _login(self, username: str, password: str = "Password1"):
        return self.client.post(
            "/login", json={"username": username, "password": password}
        )

    def _token(self, response) -> str:
        return response.cookies.get("userjwt")

    def _auth(self, token: str) -> dict:
        return {"userjwt": token, **getattr(self, "admin_cookie", {})}

    def _unlock_admin(self, token: str, trust: bool = False) -> None:
        """Asks for an admin link and uses it, as the admin page does."""
        with patch("app.email_sender.send_email", return_value=True) as send:
            resp = self.client.post(
                "/v1/admin/unlock", json={"trust": trust}, cookies=self._auth(token)
            )
        self.assertEqual(resp.status_code, 202, resp.text)
        link = re.search(r"#unlock=([\w\-]+)(&trust=1)?\s", send.call_args.args[4])
        self.admin_link = link.group(1)
        self.assertEqual(bool(link.group(2)), trust)
        resp = self.client.post(
            "/v1/admin/unlock/confirm",
            json={"token": self.admin_link, "trust": bool(link.group(2))},
            cookies=self._auth(token),
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.admin_set_cookie = resp.headers["set-cookie"]
        self.admin_cookie = {
            admin_unlock.COOKIE_NAME: resp.cookies[admin_unlock.COOKIE_NAME]
        }

    def _make_admin(self, user_id: str) -> None:
        db.supabase.table("users").update({"is_admin": True}).eq(
            "id", user_id
        ).execute()

    def _delete_account(self, token):
        """Asks to delete the account and clicks the emailed link."""
        with patch("app.email_sender.send_email", return_value=True) as send:
            resp = self.client.delete("/v1/users/me", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 202, resp.text)
        link = re.search(r"token=([\w\-]+)", send.call_args.args[4]).group(1)
        return self.client.post(
            "/v1/auth/delete-account/confirm",
            json={"token": link},
            cookies=self._auth(token),
        )


class TestUserListRequiresAuth(UserManagementTestCase):
    def test_list_users_unauthenticated(self):
        resp = self.client.get("/v1/users")
        self.assertEqual(resp.status_code, 401)

    def test_list_users_authenticated(self):
        username = _unique("listuser")
        reg = self._register(username, f"{username}@example.com")
        self.assertEqual(reg.status_code, 200)

        resp = self.client.get("/v1/users", cookies=self._auth(self._token(reg)))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("users", resp.json())
        self.assertTrue(any(u["username"] == username for u in resp.json()["users"]))

    def test_user_list_excludes_deleted(self):
        username = _unique("deleteme")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        self.assertEqual(self._delete_account(token).status_code, 200)

        # Use a different user to list
        other = _unique("other")
        other_reg = self._register(other, f"{other}@example.com")
        resp = self.client.get("/v1/users", cookies=self._auth(self._token(other_reg)))
        self.assertEqual(resp.status_code, 200)
        usernames = [u["username"] for u in resp.json()["users"]]
        self.assertNotIn(username, usernames)

    def test_user_list_includes_status(self):
        username = _unique("statususer")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.get("/v1/users", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)
        user_entry = next(u for u in resp.json()["users"] if u["username"] == username)
        self.assertIn("status", user_entry)
        self.assertEqual(user_entry["status"], "active")


class TestRegistrationNeedsVerifiedEmail(UserManagementTestCase):
    def test_register_does_not_sign_in(self):
        username = _unique("regcookie")
        resp = self.client.post(
            "/register",
            json={
                "username": username,
                "email": f"{username}@example.com",
                "password": "Password1",
            },
        )
        self.assertEqual(resp.status_code, 201)
        self.assertIsNone(self._token(resp))

    def test_verified_user_can_access_protected_endpoint(self):
        username = _unique("regaccess")
        reg = self._register(username, f"{username}@example.com")
        self.assertEqual(reg.status_code, 200)
        resp = self.client.get("/v1/users", cookies=self._auth(self._token(reg)))
        self.assertEqual(resp.status_code, 200)


class TestLoginBlocked(UserManagementTestCase):
    def test_login_blocked_for_deleted_account(self):
        username = _unique("deletedlogin")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        self.assertEqual(self._delete_account(token).status_code, 200)

        resp = self._login(username)
        self.assertEqual(resp.status_code, 401)

    def test_login_blocked_for_deactivated_account(self):
        # Create target user
        username = _unique("deactivatedlogin")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]

        # Create admin
        admin_name = _unique("admin")
        admin_reg = self._register(admin_name, f"{admin_name}@example.com")
        admin_id = admin_reg.json()["id"]
        self._make_admin(admin_id)
        self._unlock_admin(self._token(admin_reg))
        admin_token = self._token(admin_reg)

        # Deactivate the target
        resp = self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 200)

        # Login should be blocked
        resp = self._login(username)
        self.assertEqual(resp.status_code, 401)


class TestChangePassword(UserManagementTestCase):
    def test_change_password_success(self):
        username = _unique("changepw")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.patch(
            "/v1/users/me/password",
            json={"old_password": "Password1", "new_password": "NewPass2"},
            cookies=self._auth(token),
        )
        self.assertEqual(resp.status_code, 200)

        self.assertEqual(self._login(username, "Password1").status_code, 401)
        self.assertEqual(self._login(username, "NewPass2").status_code, 200)

    def test_change_password_wrong_old_password(self):
        username = _unique("wrongpw")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.patch(
            "/v1/users/me/password",
            json={"old_password": "WrongPass1", "new_password": "NewPass2"},
            cookies=self._auth(token),
        )
        self.assertEqual(resp.status_code, 400)

    def test_change_password_requires_auth(self):
        resp = self.client.patch(
            "/v1/users/me/password",
            json={"old_password": "Password1", "new_password": "NewPass2"},
        )
        self.assertEqual(resp.status_code, 401)

    def test_change_password_invalid_new_password(self):
        username = _unique("badnewpw")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.patch(
            "/v1/users/me/password",
            json={"old_password": "Password1", "new_password": "short"},
            cookies=self._auth(token),
        )
        self.assertEqual(resp.status_code, 400)


class TestLogout(UserManagementTestCase):
    def test_logout_clears_cookie(self):
        reg = self._register(_unique("logoutcookie"), f"{_unique('lc')}@example.com")
        token = self._token(reg)
        resp = self.client.post("/logout", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("userjwt", resp.headers.get("set-cookie", ""))

    def test_token_invalidated_after_logout(self):
        username = _unique("invalidate")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        # Token works before logout
        resp = self.client.get("/v1/users", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)

        # Logout — records logged_out_at on the user
        self.client.post("/logout", cookies=self._auth(token))

        # Same token is now rejected (iat <= logged_out_at)
        resp = self.client.get("/v1/users", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 401)

    def test_new_token_valid_after_logout(self):
        username = _unique("relogin")
        reg = self._register(username, f"{username}@example.com")
        old_token = self._token(reg)

        self.client.post("/logout", cookies=self._auth(old_token))

        # Log back in — new token has a later iat
        login_resp = self._login(username)
        new_token = self._token(login_resp)
        self.assertIsNotNone(new_token)

        resp = self.client.get("/v1/users", cookies=self._auth(new_token))
        self.assertEqual(resp.status_code, 200)

    def test_logout_without_token_still_succeeds(self):
        resp = self.client.post("/logout")
        self.assertEqual(resp.status_code, 200)


class TestDeleteAccount(UserManagementTestCase):
    def test_delete_own_account(self):
        username = _unique("selfdelete")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self._delete_account(token)
        self.assertEqual(resp.status_code, 200)

    def test_delete_requires_auth(self):
        resp = self.client.delete("/v1/users/me")
        self.assertEqual(resp.status_code, 401)

    def test_deleted_user_cannot_login(self):
        username = _unique("deletedlogin2")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        self.assertEqual(self._delete_account(token).status_code, 200)

        resp = self._login(username)
        self.assertEqual(resp.status_code, 401)

    def test_delete_clears_cookie_in_response(self):
        username = _unique("cookieclear")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self._delete_account(token)
        self.assertEqual(resp.status_code, 200)
        # FastAPI delete_cookie sets the cookie to empty; verify the Set-Cookie header
        set_cookie = resp.headers.get("set-cookie", "")
        self.assertIn("userjwt", set_cookie)


class TestUserDetails(UserManagementTestCase):
    def test_user_details_returns_full_fields(self):
        username = _unique("details")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.get("/userDetails", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("id", data)
        self.assertIn("username", data)
        self.assertIn("email", data)
        self.assertIn("status", data)
        self.assertIn("is_admin", data)
        self.assertEqual(data["status"], "active")
        self.assertFalse(data["is_admin"])

    def test_user_details_requires_auth(self):
        resp = self.client.get("/userDetails")
        self.assertEqual(resp.status_code, 401)


class TestAdminDeactivateReactivate(UserManagementTestCase):
    def _setup_admin(self):
        admin_name = _unique("admin")
        reg = self._register(admin_name, f"{admin_name}@example.com")
        admin_id = reg.json()["id"]
        self._make_admin(admin_id)
        self._unlock_admin(self._token(reg))
        return self._token(reg), admin_id

    def test_admin_deactivate_blocks_login(self):
        admin_token, _ = self._setup_admin()

        username = _unique("deactivatetarget")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]

        resp = self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._login(username).status_code, 401)

    def test_admin_reactivate_restores_login(self):
        admin_token, _ = self._setup_admin()

        username = _unique("reactivatetarget")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]

        self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(admin_token)
        )
        resp = self.client.post(
            f"/v1/users/{user_id}/reactivate", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._login(username).status_code, 200)

    def test_non_admin_cannot_deactivate(self):
        username = _unique("noadmin")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        target = _unique("target")
        target_reg = self._register(target, f"{target}@example.com")
        user_id = target_reg.json()["id"]

        resp = self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(token)
        )
        self.assertEqual(resp.status_code, 403)

    def test_deactivate_requires_auth(self):
        # Use a fresh client with no cookies so the request is truly unauthenticated
        fresh = TestClient(app)
        from uuid import uuid4

        resp = fresh.post(f"/v1/users/{uuid4()}/deactivate")
        self.assertEqual(resp.status_code, 401)

    def test_reactivate_requires_auth(self):
        fresh = TestClient(app)
        from uuid import uuid4

        resp = fresh.post(f"/v1/users/{uuid4()}/reactivate")
        self.assertEqual(resp.status_code, 401)

    def test_admin_list_users(self):
        admin_token, _ = self._setup_admin()
        resp = self.client.get("/v1/admin/users", cookies=self._auth(admin_token))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("users", data)
        if data["users"]:
            # email must NOT appear — admins cannot see other users' emails
            self.assertNotIn("email", data["users"][0])
            self.assertIn("is_admin", data["users"][0])

    def test_non_admin_cannot_access_admin_list(self):
        username = _unique("noadminlist")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.get("/v1/admin/users", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 403)

    def test_cannot_deactivate_already_deactivated(self):
        admin_token, _ = self._setup_admin()

        username = _unique("alreadydeact")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]

        self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(admin_token)
        )
        resp = self.client.post(
            f"/v1/users/{user_id}/deactivate", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 400)

    def test_cannot_reactivate_active_user(self):
        admin_token, _ = self._setup_admin()

        username = _unique("stillactive")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]

        resp = self.client.post(
            f"/v1/users/{user_id}/reactivate", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 400)


class TestAdminBlockUnblock(TestAdminDeactivateReactivate):
    """A block is temporary and only flags the account: it can still sign in."""

    def _details(self, token):
        return self.client.get("/userDetails", cookies=self._auth(token)).json()

    @staticmethod
    def _decode_kid(token):
        import jwt

        return jwt.decode(token, options={"verify_signature": False})["kid"]

    def test_blocked_player_signs_in_but_the_login_is_dead_everywhere(self):
        admin_token, _ = self._setup_admin()
        username = _unique("blocktarget")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]
        before = self._token(self._login(username))

        resp = self.client.post(
            f"/v1/users/{user_id}/block", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 200)

        # Signing in still works, and says the account is blocked...
        login = self._login(username)
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.json()["blocked"])
        # ...but the cookie it sets is signed with a key no game can find, and
        # an earlier login stops working too.
        dead = self._token(login)
        self.assertNotEqual(
            self._decode_kid(dead), str(jwt_handler.kid), "must not use the real key"
        )
        self.assertIsNone(db.get_public_key(UUID(self._decode_kid(dead))))
        self.assertEqual(
            self.client.get("/userDetails", cookies=self._auth(dead)).status_code, 401
        )
        self.assertEqual(
            self.client.get("/userDetails", cookies=self._auth(before)).status_code, 401
        )

    def test_admin_unblock_clears_the_flag(self):
        admin_token, _ = self._setup_admin()
        username = _unique("unblocktarget")
        reg = self._register(username, f"{username}@example.com")
        user_id = reg.json()["id"]
        self.client.post(f"/v1/users/{user_id}/block", cookies=self._auth(admin_token))

        resp = self.client.post(
            f"/v1/users/{user_id}/unblock", cookies=self._auth(admin_token)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self._details(self._token(self._login(username)))["blocked"])

    def test_non_admin_cannot_block_or_unblock(self):
        username = _unique("noadminblock")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)
        target = _unique("blockvictim")
        user_id = self._register(target, f"{target}@example.com").json()["id"]
        for action in ("block", "unblock"):
            resp = self.client.post(
                f"/v1/users/{user_id}/{action}", cookies=self._auth(token)
            )
            self.assertEqual(resp.status_code, 403)

    def test_block_and_unblock_require_auth(self):
        from uuid import uuid4

        fresh = TestClient(app)
        for action in ("block", "unblock"):
            self.assertEqual(
                fresh.post(f"/v1/users/{uuid4()}/{action}").status_code, 401
            )

    def test_cannot_block_yourself_or_block_twice_or_unblock_the_unblocked(self):
        admin_token, admin_id = self._setup_admin()
        auth = self._auth(admin_token)
        self.assertEqual(
            self.client.post(f"/v1/users/{admin_id}/block", cookies=auth).status_code,
            400,
        )
        username = _unique("blocktwice")
        user_id = self._register(username, f"{username}@example.com").json()["id"]
        self.assertEqual(
            self.client.post(f"/v1/users/{user_id}/unblock", cookies=auth).status_code,
            400,
        )
        self.client.post(f"/v1/users/{user_id}/block", cookies=auth)
        self.assertEqual(
            self.client.post(f"/v1/users/{user_id}/block", cookies=auth).status_code,
            400,
        )


class TestAdminPowersNeedUnlocking(UserManagementTestCase):
    """The login cookie goes to every game, so it can't use admin powers."""

    def _admin(self):
        name = _unique("lockadmin")
        reg = self._register(name, f"{name}@example.com")
        self._make_admin(reg.json()["id"])
        return self._token(reg)

    def _target(self):
        name = _unique("locktarget")
        return self._register(name, f"{name}@example.com").json()["id"]

    def _attempts(self, token, **kwargs):
        target = self._target()
        yield self.client.get("/v1/admin/users", cookies=self._auth(token), **kwargs)
        for action in ("block", "unblock", "deactivate", "reactivate"):
            yield self.client.post(
                f"/v1/users/{target}/{action}", cookies=self._auth(token), **kwargs
            )

    def _assert_locked(self, token, **kwargs):
        for resp in self._attempts(token, **kwargs):
            self.assertEqual(resp.status_code, 403, resp.request.url)
            self.assertTrue(resp.json()["admin_locked"])

    def test_the_login_cookie_alone_is_refused(self):
        self._assert_locked(self._admin())

    def test_the_unlock_cookie_is_for_bartenders_only(self):
        self._unlock_admin(self._admin())
        header = self.admin_set_cookie.lower()
        self.assertTrue(header.startswith("__host-"))
        self.assertNotIn("domain=", header)
        for flag in ("httponly", "secure", "samesite=strict", "path=/"):
            self.assertIn(flag, header)

    def test_another_games_page_cannot_use_an_unlocked_browser(self):
        token = self._admin()
        self._unlock_admin(token)
        self._assert_locked(
            token, headers={"Origin": "https://snap.cheetahmoongames.com"}
        )
        own = self.client.get(
            "/v1/admin/users",
            cookies=self._auth(token),
            headers={"Origin": "http://testserver"},
        )
        self.assertEqual(own.status_code, 200)

    def test_another_games_page_cannot_show_the_admin_page_inside_its_own(self):
        for path in ("/admin", "/static/admin.html"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(
                resp.headers["content-security-policy"], "frame-ancestors 'none'"
            )
            self.assertEqual(resp.headers["x-frame-options"], "DENY")

    def test_an_unlock_works_once_and_only_for_its_admin(self):
        first, second = self._admin(), self._admin()
        self._unlock_admin(first)
        for token in (first, second):
            resp = self.client.post(
                "/v1/admin/unlock/confirm",
                json={"token": self.admin_link},
                cookies={"userjwt": token},
            )
            self.assertEqual(resp.status_code, 400)
        self._assert_locked(second)  # with the first admin's cookie

    def test_an_unlock_link_cannot_be_used_as_the_cookie(self):
        token = self._admin()
        with patch("app.email_sender.send_email", return_value=True) as send:
            self.client.post("/v1/admin/unlock", cookies=self._auth(token))
        link = re.search(r"#unlock=([\w\-]+)", send.call_args.args[4]).group(1)
        self.admin_cookie = {admin_unlock.COOKIE_NAME: link}
        self._assert_locked(token)

    def _move_expiry(self, by: timedelta) -> None:
        """As if the unlock had been made ``by`` ago."""
        row = db.get_email_verification(
            email_verification._hash(self.admin_cookie[admin_unlock.COOKIE_NAME])
        )
        expires = datetime.fromisoformat(row["expires_at"]) - by
        db.supabase.table("email_verifications").update(
            {"expires_at": expires.isoformat()}
        ).eq("id", row["id"]).execute()

    def _users_status(self, token) -> int:
        return self.client.get("/v1/admin/users", cookies=self._auth(token)).status_code

    def test_a_trusted_device_stays_unlocked_for_90_days(self):
        token = self._admin()
        self._unlock_admin(token, trust=True)
        self.assertIn("max-age=7776000", self.admin_set_cookie.lower())
        self.assertNotIn("domain=", self.admin_set_cookie.lower())
        self._move_expiry(timedelta(days=89))
        self.assertEqual(self._users_status(token), 200)
        self._move_expiry(timedelta(days=1))
        self._assert_locked(token)

    def test_any_other_device_is_locked_after_12_hours(self):
        token = self._admin()
        self._unlock_admin(token)
        self.assertIn("max-age=43200", self.admin_set_cookie.lower())
        self._move_expiry(timedelta(hours=12))
        self._assert_locked(token)

    def test_a_trusted_device_still_needs_the_admins_login(self):
        self._unlock_admin(self._admin(), trust=True)
        signed_out = TestClient(app, cookies=self.admin_cookie)
        self.assertEqual(signed_out.get("/v1/admin/users").status_code, 401)
        self._assert_locked(self._admin())  # another admin's login

    def test_forgetting_devices_locks_every_one(self):
        token = self._admin()
        self._unlock_admin(token, trust=True)
        lost = self.admin_cookie
        self._unlock_admin(token)
        resp = self.client.post("/v1/admin/lock", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("max-age=0", resp.headers["set-cookie"].lower())
        self._assert_locked(token)
        self.admin_cookie = lost
        self._assert_locked(token)

    def test_forgetting_devices_needs_an_unlocked_browser(self):
        token = self._admin()
        self._unlock_admin(token, trust=True)
        for cookies, headers in (
            ({"userjwt": token}, {}),
            (self._auth(token), {"Origin": "https://snap.cheetahmoongames.com"}),
        ):
            resp = self.client.post("/v1/admin/lock", cookies=cookies, headers=headers)
            self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._users_status(token), 200)

    def test_taking_the_account_back_ends_trusted_devices(self):
        token = self._admin()
        self._unlock_admin(token, trust=True)
        user_id = self.client.get("/userDetails", cookies=self._auth(token)).json()[
            "id"
        ]
        db.cut_off_access(UUID(user_id))  # what a password reset does
        fresh = jwt_handler.sign(db.get_user_by_id(UUID(user_id)))
        self._assert_locked(fresh)

    def test_only_admins_can_ask(self):
        name = _unique("notadmin")
        token = self._token(self._register(name, f"{name}@example.com"))
        resp = self.client.post("/v1/admin/unlock", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 403)


class TestRenewingALogin(UserManagementTestCase):
    def test_renewing_keeps_when_they_signed_in(self):
        name = _unique("renew")
        user_id = self._register(name, f"{name}@example.com").json()["id"]
        user = db.get_user_by_id(UUID(user_id))
        signed_in = datetime.now(timezone.utc) - timedelta(days=28)
        old = jwt_handler.sign(user, signed_in_at=signed_in)

        resp = self.client.post("/refresh-token", cookies=self._auth(old))
        self.assertEqual(resp.status_code, 200)
        claims = jwt.decode(
            resp.cookies["userjwt"], options={"verify_signature": False}
        )
        self.assertEqual(claims["auth_time"], int(signed_in.timestamp()))
        self.assertLess(claims["exp"], time.time() + 2 * 24 * 3600 + 60)

    def test_a_login_from_30_days_ago_has_run_out(self):
        name = _unique("runout")
        user_id = self._register(name, f"{name}@example.com").json()["id"]
        old = jwt_handler.sign(
            db.get_user_by_id(UUID(user_id)),
            signed_in_at=datetime.now(timezone.utc) - timedelta(days=30, minutes=1),
        )
        resp = self.client.post("/refresh-token", cookies=self._auth(old))
        self.assertEqual(resp.status_code, 401)


class TestEmailPrivacy(UserManagementTestCase):
    """Email must only be visible to the user themselves via /userDetails."""

    def test_own_user_details_includes_email(self):
        username = _unique("emailself")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.get("/userDetails", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("email", resp.json())
        self.assertEqual(resp.json()["email"], f"{username}@example.com")

    def test_public_user_list_excludes_email(self):
        username = _unique("emailpub")
        reg = self._register(username, f"{username}@example.com")
        token = self._token(reg)

        resp = self.client.get("/v1/users", cookies=self._auth(token))
        self.assertEqual(resp.status_code, 200)
        for user in resp.json()["users"]:
            self.assertNotIn("email", user)

    def test_admin_user_list_excludes_email(self):
        admin_name = _unique("emailadmin")
        admin_reg = self._register(admin_name, f"{admin_name}@example.com")
        admin_id = admin_reg.json()["id"]
        self._make_admin(admin_id)
        admin_token = self._token(admin_reg)
        self._unlock_admin(admin_token)

        target = _unique("emailtarget")
        self._register(target, f"{target}@example.com")

        resp = self.client.get("/v1/admin/users", cookies=self._auth(admin_token))
        self.assertEqual(resp.status_code, 200)
        for user in resp.json()["users"]:
            self.assertNotIn("email", user)


if __name__ == "__main__":
    unittest.main()
