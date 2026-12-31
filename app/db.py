import os
import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4
from postgrest.exceptions import APIError
from supabase import create_client, Client
from app.game import Game, Status
from app.GameState import GameState
from app.user import User
from app.utils import bytesToHexString, hexStringToBytes


class Db:
    url: str = os.environ.get("SUPABASE_URL")
    key: str = os.environ.get("SUPABASE_KEY")
    supabase: Client = create_client(url, key)

    _USER_COLUMNS = (
        "id",
        "username",
        "email",
        "password",
        "status",
        "is_admin",
        "created_at",
        "password_changed_at",
        "deactivated_at",
        "deactivated_by",
        "blocked_at",
        "blocked_by",
        "deleted_at",
        "logged_out_at",
        "is_bot",
        "bot_strategy",
        "google_id",
        "email_verified_at",
        "managed_by",
        "owner_id",
    )

    @staticmethod
    def _row_to_user(row: dict) -> User:
        password_bytes = hexStringToBytes(row.get("password")) or None
        return User.from_dict(
            {
                "id": row.get("id"),
                "username": row.get("username"),
                "email": row.get("email"),
                "password_hash": password_bytes,
                "status": row.get("status", "active"),
                "is_admin": row.get("is_admin", False),
                "created_at": row.get("created_at"),
                "password_changed_at": row.get("password_changed_at"),
                "deactivated_at": row.get("deactivated_at"),
                "deactivated_by": row.get("deactivated_by"),
                "blocked_at": row.get("blocked_at"),
                "blocked_by": row.get("blocked_by"),
                "deleted_at": row.get("deleted_at"),
                "logged_out_at": row.get("logged_out_at"),
                "is_bot": row.get("is_bot", False),
                "bot_strategy": row.get("bot_strategy"),
                "google_id": row.get("google_id"),
                "email_verified_at": row.get("email_verified_at"),
                "managed_by": row.get("managed_by"),
                "owner_id": row.get("owner_id"),
            }
        )

    def add_user(self, user: User) -> bool:
        if user.is_bot or not user._password_hash:
            password_value = None
        else:
            password_value = bytesToHexString(user._password_hash)
        row = {
            "id": str(user.id),
            "username": user.username,
            "email": user.email,
            "password": password_value,
            "status": user.status,
            "is_admin": user.is_admin,
            "is_bot": user.is_bot,
            "bot_strategy": user.bot_strategy,
        }
        if user.google_id:
            row["google_id"] = user.google_id
        if user.email_verified_at:
            row["email_verified_at"] = user.email_verified_at
        if getattr(user, "managed_by", None):
            row["managed_by"] = str(user.managed_by)
        if getattr(user, "owner_id", None):
            row["owner_id"] = str(user.owner_id)
        response = self.supabase.table("users").insert(row).execute()
        return len(response.data) == 1

    def get_user_by_username(self, username: str) -> User | None:
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .eq("username", username)
            .execute()
        )
        logging.debug(f"user_by_username response from db {response}")
        if len(response.data) == 1:
            return self._row_to_user(response.data[0])
        return None

    def get_user_by_id(self, id: UUID) -> User | None:
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .eq("id", str(id))
            .execute()
        )
        if len(response.data) == 1:
            return self._row_to_user(response.data[0])
        return None

    def get_users_by_ids(self, ids: set[UUID]) -> list[User]:
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .in_("id", [str(i) for i in ids])
            .execute()
        )
        return [self._row_to_user(row) for row in response.data]

    def get_users(self) -> list[User]:
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .neq("status", "deleted")
            .order("created_at", desc=True)
            .limit(1000)
            .execute()
        )
        return [self._row_to_user(row) for row in response.data]

    def get_bot_by_strategy(self, strategy: str) -> User | None:
        """Find an existing active bot user for the given strategy."""
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .eq("is_bot", True)
            .eq("bot_strategy", strategy)
            .eq("status", "active")
            .limit(1)
            .execute()
        )
        if len(response.data) >= 1:
            return self._row_to_user(response.data[0])
        return None

    # --- AI bots and their personal access tokens (app/ai_bots.py) ---

    _TOKEN_COLUMNS = (
        "id",
        "bot_id",
        "owner_id",
        "name",
        "token_hash",
        "token_prefix",
        "scopes",
        "created_at",
        "expires_at",
        "last_used_at",
        "revoked_at",
    )

    def get_ai_bots_by_owner(self, owner_id: UUID) -> list[User]:
        """The AI bots a player made, newest first (retired ones too)."""
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .eq("owner_id", str(owner_id))
            .eq("is_bot", True)
            .order("created_at", desc=True)
            .execute()
        )
        return [self._row_to_user(row) for row in response.data]

    def retire_ai_bot(self, bot_id: UUID, owner_id: UUID) -> bool:
        """Retire an AI bot: it keeps its place in old games but can't play."""
        response = (
            self.supabase.table("users")
            .update(
                {
                    "status": "deactivated",
                    "deactivated_at": self._now(),
                    "deactivated_by": str(owner_id),
                }
            )
            .eq("id", str(bot_id))
            .eq("owner_id", str(owner_id))
            .execute()
        )
        return len(response.data) == 1

    def add_access_token(self, row: dict) -> None:
        self.supabase.table("personal_access_tokens").insert(row).execute()

    def get_access_token_by_hash(self, token_hash: str) -> dict | None:
        response = (
            self.supabase.table("personal_access_tokens")
            .select(*self._TOKEN_COLUMNS)
            .eq("token_hash", token_hash)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None

    def get_access_tokens_by_bot(self, bot_id: UUID) -> list[dict]:
        response = (
            self.supabase.table("personal_access_tokens")
            .select(*self._TOKEN_COLUMNS)
            .eq("bot_id", str(bot_id))
            .order("created_at", desc=True)
            .execute()
        )
        return response.data

    def revoke_access_token(self, token_id: UUID, bot_id: UUID) -> bool:
        response = (
            self.supabase.table("personal_access_tokens")
            .update({"revoked_at": self._now()})
            .eq("id", str(token_id))
            .eq("bot_id", str(bot_id))
            .is_("revoked_at", "null")
            .execute()
        )
        return len(response.data) == 1

    def revoke_access_tokens_for_bot(self, bot_id: UUID) -> None:
        (
            self.supabase.table("personal_access_tokens")
            .update({"revoked_at": self._now()})
            .eq("bot_id", str(bot_id))
            .is_("revoked_at", "null")
            .execute()
        )

    def touch_access_token(self, token_id: UUID) -> None:
        (
            self.supabase.table("personal_access_tokens")
            .update({"last_used_at": self._now()})
            .eq("id", str(token_id))
            .execute()
        )

    def get_bot_users_by_ids(self, ids: set[UUID]) -> list[User]:
        """Return only bot users from the given IDs."""
        if not ids:
            return []
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .in_("id", [str(i) for i in ids])
            .eq("is_bot", True)
            .execute()
        )
        return [self._row_to_user(row) for row in response.data]

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def forget_oauth_agents(self, user_id: UUID) -> None:
        """Disconnect every AI agent the player signed in with OAuth.

        Deletes their grants, tokens, codes and sessions (``oauth.artifacts``,
        written by the auth service; see docs/oauth.md). Never raises: the
        account change it goes with has already happened, and the MCP server
        refuses tokens for accounts that can't play anyway.
        """
        try:
            self.supabase.rpc(
                "oauth_forget_account", {"p_account_id": str(user_id)}
            ).execute()
        except Exception as e:  # don't log the response: it may name the account
            logging.warning(
                "Couldn't forget a player's OAuth agents: %s", type(e).__name__
            )
        try:
            self.supabase.table("poppy_sessions").delete().eq(
                "player_id", str(user_id)
            ).execute()
        except Exception as e:
            logging.warning(
                "Couldn't forget a player's Poppy sessions: %s", type(e).__name__
            )

    # Poppy Sessions the MCP server has seen (app/poppy_sessions.py). Keyed by
    # a hash; these raise on failure, and the caller answers 503.

    def get_poppy_session(self, key: str) -> dict | None:
        response = (
            self.supabase.table("poppy_sessions")
            .select("player_id,last_used_at,ended_at")
            .eq("key", key)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None

    def start_poppy_session(self, row: dict) -> None:
        """Insert, leaving an existing row alone (another instance won)."""
        self.supabase.table("poppy_sessions").upsert(
            row, on_conflict="key", ignore_duplicates=True
        ).execute()

    def update_poppy_session(self, key: str, fields: dict) -> None:
        self.supabase.table("poppy_sessions").update(fields).eq("key", key).execute()

    def get_oauth_grant(self, grant_id: str) -> dict | None:
        """The live OAuth grant ``grant_id`` (account_id, client_id, payload,
        expires_at), or None if it's gone, expired or can't be read.

        Read on every OAuth call to /mcp, so Disconnect takes effect at once.
        """
        if not grant_id or not isinstance(grant_id, str) or len(grant_id) > 200:
            return None
        try:
            response = self.supabase.rpc(
                "oauth_grant", {"p_grant_id": grant_id}
            ).execute()
        except Exception as e:  # never log the grant id: it names a sign-in
            logging.warning("Couldn't read an OAuth grant: %s", type(e).__name__)
            return None
        rows = response.data or []
        if isinstance(rows, dict):
            rows = [rows]
        return rows[0] if rows else None

    def delete_user(self, user_id: UUID) -> bool:
        """Removes a player's details; keeps the ID for game history."""
        response = (
            self.supabase.table("users")
            .update(
                {
                    "status": "deleted",
                    "username": None,
                    "email": None,
                    "password": None,
                    "google_id": None,
                    "deleted_at": self._now(),
                }
            )
            .eq("id", str(user_id))
            .execute()
        )
        if response.data:
            self.forget_play(user_id)
            self.forget_invites(user_id)
            self.forget_oauth_agents(user_id)
        return len(response.data) == 1

    def deactivate_user(self, target_id: UUID, admin_id: UUID) -> bool:
        response = (
            self.supabase.table("users")
            .update(
                {
                    "status": "deactivated",
                    "deactivated_at": self._now(),
                    "deactivated_by": str(admin_id),
                }
            )
            .eq("id", str(target_id))
            .execute()
        )
        if response.data:
            self.forget_oauth_agents(target_id)
        return len(response.data) == 1

    def reactivate_user(self, target_id: UUID) -> bool:
        response = (
            self.supabase.table("users")
            .update(
                {
                    "status": "active",
                    "deactivated_at": None,
                    "deactivated_by": None,
                }
            )
            .eq("id", str(target_id))
            .execute()
        )
        return len(response.data) == 1

    def block_user(self, target_id: UUID, admin_id: UUID) -> bool:
        response = (
            self.supabase.table("users")
            .update({"blocked_at": self._now(), "blocked_by": str(admin_id)})
            .eq("id", str(target_id))
            .execute()
        )
        if response.data:
            self.forget_oauth_agents(target_id)
        return len(response.data) == 1

    def unblock_user(self, target_id: UUID) -> bool:
        response = (
            self.supabase.table("users")
            .update({"blocked_at": None, "blocked_by": None})
            .eq("id", str(target_id))
            .execute()
        )
        return len(response.data) == 1

    def cut_off_access(self, user_id: UUID) -> None:
        """Ends everything someone else may have set up while they were using
        the account: every login, open links and unlocked admin browsers,
        devices getting its notifications, its AI bots' tokens and AI agents.
        For when its owner takes it back (a password reset, linking Google)."""
        self.logout_user(user_id)
        self.use_all_email_verifications(user_id)
        (
            self.supabase.table("push_subscriptions")
            .delete()
            .eq("user_id", str(user_id))
            .execute()
        )
        for bot in self.get_ai_bots_by_owner(user_id):
            self.revoke_access_tokens_for_bot(bot.id)
        self.forget_oauth_agents(user_id)

    def logout_user(self, user_id: UUID) -> bool:
        response = (
            self.supabase.table("users")
            .update({"logged_out_at": self._now()})
            .eq("id", str(user_id))
            .execute()
        )
        return len(response.data) == 1

    def update_password(self, user_id: UUID, new_hash: bytes) -> bool:
        response = (
            self.supabase.table("users")
            .update(
                {
                    "password": bytesToHexString(new_hash),
                    "password_changed_at": "now()",
                }
            )
            .eq("id", str(user_id))
            .execute()
        )
        return len(response.data) == 1

    def clear_password(self, user_id: UUID) -> bool:
        """Removes a user's password, so it can no longer be used to log in."""
        response = (
            self.supabase.table("users")
            .update({"password": None, "password_changed_at": "now()"})
            .eq("id", str(user_id))
            .execute()
        )
        return len(response.data) == 1

    def get_user_by_google_id(self, google_id: str) -> User | None:
        response = (
            self.supabase.table("users")
            .select(",".join(self._USER_COLUMNS))
            .eq("google_id", google_id)
            .is_("deleted_at", "null")
            .execute()
        )
        if len(response.data) != 1:
            return None
        return self._row_to_user(response.data[0])

    def link_google_id(self, user_id: UUID, google_id: str) -> bool:
        """Links a Google account to a user. False if it already has one."""
        response = (
            self.supabase.table("users")
            .update({"google_id": google_id})
            .eq("id", str(user_id))
            .is_("google_id", "null")
            .execute()
        )
        return len(response.data) == 1

    def get_user_by_email(self, email: str) -> User | None:
        """The active or deactivated account using ``email``, ignoring case."""
        # ilike without wildcards: escape the characters it treats specially.
        pattern = email.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        response = (
            self.supabase.table("users")
            .select(",".join(self._USER_COLUMNS))
            .ilike("email", pattern)
            .is_("deleted_at", "null")
            .execute()
        )
        if len(response.data) != 1:
            return None
        return self._row_to_user(response.data[0])

    def add_password_reset(
        self, user_id: UUID, token_hash: str, expires_at: datetime
    ) -> bool:
        response = (
            self.supabase.table("password_resets")
            .insert(
                {
                    "user_id": str(user_id),
                    "token_hash": token_hash,
                    "expires_at": expires_at.isoformat(),
                }
            )
            .execute()
        )
        return len(response.data) == 1

    def count_password_resets_since(self, user_id: UUID, since: datetime) -> int:
        response = (
            self.supabase.table("password_resets")
            .select("id")
            .eq("user_id", str(user_id))
            .gte("created_at", since.isoformat())
            .execute()
        )
        return len(response.data)

    def get_password_reset(self, token_hash: str) -> dict | None:
        response = (
            self.supabase.table("password_resets")
            .select("id,user_id,expires_at,used_at")
            .eq("token_hash", token_hash)
            .execute()
        )
        return response.data[0] if len(response.data) == 1 else None

    def use_password_reset(self, reset_id: str) -> bool:
        """Marks the link used. False if it already was."""
        response = (
            self.supabase.table("password_resets")
            .update({"used_at": self._now()})
            .eq("id", str(reset_id))
            .is_("used_at", "null")
            .execute()
        )
        return len(response.data) == 1

    def use_all_password_resets(self, user_id: UUID) -> None:
        (
            self.supabase.table("password_resets")
            .update({"used_at": self._now()})
            .eq("user_id", str(user_id))
            .is_("used_at", "null")
            .execute()
        )

    def mark_email_verified(self, user_id: UUID, email: str) -> bool:
        """Records that the player owns ``email``, if it is still their email."""
        response = (
            self.supabase.table("users")
            .update({"email_verified_at": self._now()})
            .eq("id", str(user_id))
            .eq("email", email)
            .execute()
        )
        return len(response.data) == 1

    def change_verified_email(self, user_id: UUID, email: str) -> bool:
        """Changes a player's email to one they have just shown is theirs."""
        response = (
            self.supabase.table("users")
            .update({"email": email, "email_verified_at": self._now()})
            .eq("id", str(user_id))
            .execute()
        )
        return len(response.data) == 1

    def add_email_verification(
        self,
        user_id: UUID,
        email: str,
        token_hash: str,
        expires_at: datetime,
        purpose: str = "verify",
        new_email: str | None = None,
        approved_by: str | None = None,
    ) -> bool:
        """Stores a link sent to ``email`` (see app/email_verification.py)."""
        response = (
            self.supabase.table("email_verifications")
            .insert(
                {
                    "user_id": str(user_id),
                    "email": email,
                    "token_hash": token_hash,
                    "expires_at": expires_at.isoformat(),
                    "purpose": purpose,
                    "new_email": new_email,
                    "approved_by": approved_by,
                }
            )
            .execute()
        )
        return len(response.data) == 1

    def count_email_verifications_since(self, user_id: UUID, since: datetime) -> int:
        """Links sent, except those an approval sent to a new email (and
        unlocked admin browsers, which aren't links)."""
        response = (
            self.supabase.table("email_verifications")
            .select("id")
            .eq("user_id", str(user_id))
            .is_("approved_by", "null")
            .neq("purpose", "admin_session")
            .gte("created_at", since.isoformat())
            .execute()
        )
        return len(response.data)

    def get_email_verification(self, token_hash: str) -> dict | None:
        response = (
            self.supabase.table("email_verifications")
            .select("id,user_id,email,expires_at,used_at,purpose,new_email,approved_by")
            .eq("token_hash", token_hash)
            .execute()
        )
        return response.data[0] if len(response.data) == 1 else None

    def use_email_verification(self, verification_id: str) -> bool:
        """Marks the link used. False if it already was."""
        response = (
            self.supabase.table("email_verifications")
            .update({"used_at": self._now()})
            .eq("id", str(verification_id))
            .is_("used_at", "null")
            .execute()
        )
        return len(response.data) == 1

    def use_all_email_verifications(
        self, user_id: UUID, purpose: str | None = None
    ) -> None:
        """Ends the player's unused links and unlocked admin browsers, or only
        those for ``purpose``."""
        query = (
            self.supabase.table("email_verifications")
            .update({"used_at": self._now()})
            .eq("user_id", str(user_id))
            .is_("used_at", "null")
        )
        if purpose:
            query = query.eq("purpose", purpose)
        query.execute()

    # --- Families (app/family.py) ---

    def get_family_asks_by_parent(self, parent_id: UUID) -> list[str]:
        """The emails a parent is asking for, oldest first."""
        response = (
            self.supabase.table("family_asks")
            .select("email")
            .eq("parent_id", str(parent_id))
            .order("created_at")
            .execute()
        )
        return [row["email"] for row in response.data]

    def get_family_asks_by_email(self, email: str) -> list[UUID]:
        """The parents asking for ``email`` (lower case), oldest first."""
        response = (
            self.supabase.table("family_asks")
            .select("parent_id")
            .eq("email", email)
            .order("created_at")
            .execute()
        )
        return [UUID(row["parent_id"]) for row in response.data]

    def add_family_ask(self, parent_id: UUID, email: str) -> None:
        (
            self.supabase.table("family_asks")
            .upsert(
                {"parent_id": str(parent_id), "email": email},
                on_conflict="parent_id,email",
                ignore_duplicates=True,
            )
            .execute()
        )

    def delete_family_ask(self, parent_id: UUID, email: str) -> bool:
        response = (
            self.supabase.table("family_asks")
            .delete()
            .eq("parent_id", str(parent_id))
            .eq("email", email)
            .execute()
        )
        return len(response.data) >= 1

    def get_family_children(self, parent_id: UUID) -> list[UUID]:
        response = (
            self.supabase.table("family_links")
            .select("child_id")
            .eq("parent_id", str(parent_id))
            .order("created_at")
            .execute()
        )
        return [UUID(row["child_id"]) for row in response.data]

    def get_family_parents(self, child_id: UUID) -> list[UUID]:
        response = (
            self.supabase.table("family_links")
            .select("parent_id")
            .eq("child_id", str(child_id))
            .order("created_at")
            .execute()
        )
        return [UUID(row["parent_id"]) for row in response.data]

    def add_family_link(self, parent_id: UUID, child_id: UUID) -> None:
        (
            self.supabase.table("family_links")
            .upsert(
                {"parent_id": str(parent_id), "child_id": str(child_id)},
                on_conflict="parent_id,child_id",
                ignore_duplicates=True,
            )
            .execute()
        )

    def delete_family_link(self, parent_id: UUID, child_id: UUID) -> bool:
        response = (
            self.supabase.table("family_links")
            .delete()
            .eq("parent_id", str(parent_id))
            .eq("child_id", str(child_id))
            .execute()
        )
        return len(response.data) >= 1

    # --- Break reminders (app/breaks.py) ---

    _BREAK_COLUMNS = (
        "user_id,enabled,play_minutes,break_minutes,snooze_minutes,can_dismiss,"
        "show_clock"
    )

    def get_break_settings(self, user_id: UUID) -> dict | None:
        """A player's saved break reminder settings, or None for the defaults."""
        response = (
            self.supabase.table("break_settings")
            .select(self._BREAK_COLUMNS)
            .eq("user_id", str(user_id))
            .execute()
        )
        return response.data[0] if response.data else None

    def get_break_settings_many(self, user_ids: list[UUID]) -> dict[UUID, dict]:
        """Saved settings for each of ``user_ids`` that has any, by id."""
        response = (
            self.supabase.table("break_settings")
            .select(self._BREAK_COLUMNS)
            .in_("user_id", [str(i) for i in user_ids])
            .execute()
        )
        return {UUID(row["user_id"]): row for row in response.data}

    def save_break_settings(self, user_id: UUID, row: dict, by: UUID) -> None:
        """Change some of a player's settings (``row``: column -> value),
        keeping the rest. ``by`` is who changed them: the player or a parent."""
        (
            self.supabase.table("break_settings")
            .upsert(
                {
                    **row,
                    "user_id": str(user_id),
                    "updated_by": str(by),
                    "updated_at": self._now(),
                },
                on_conflict="user_id",
            )
            .execute()
        )

    # --- Usage (app/usage.py) ---

    def record_play(
        self,
        user_id: UUID,
        game: str,
        started: datetime,
        ended: datetime,
        seconds: int,
    ) -> None:
        """Adds a stretch of play to the player's sitting on a game."""
        self.supabase.rpc(
            "record_play",
            {
                "p_user_id": str(user_id),
                "p_game": game,
                "p_started_at": started.isoformat(),
                "p_ended_at": ended.isoformat(),
                "p_seconds": seconds,
            },
        ).execute()

    def forget_play(self, user_id: UUID) -> None:
        """Deletes what a player played. Never raises: their account has
        already gone, and with it the name this would be shown under."""
        try:
            self.supabase.table("play_sessions").delete().eq(
                "user_id", str(user_id)
            ).execute()
        except Exception as e:
            logging.warning("Couldn't forget a player's play: %s", type(e).__name__)

    def get_play_sessions(self, since: datetime, limit: int) -> list[dict]:
        """Sittings that ended after ``since``, newest first, with each
        player's name and whether it's a child account. At most ``limit``."""
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        page = 1000  # the most Supabase gives at once
        rows: list[dict] = []
        while len(rows) < limit:
            got = (
                self.supabase.table("play_sessions")
                .select(
                    "user_id,game,started_at,ended_at,seconds,"
                    "users(username,managed_by)"
                )
                .gte("ended_at", stamp)
                .order("ended_at", desc=True)
                .order("id", desc=True)
                .range(len(rows), min(len(rows) + page, limit) - 1)
                .execute()
            ).data
            rows += got
            if len(got) < page:
                break
        return rows

    def get_play_totals(self, since: datetime) -> dict[str, tuple[int, int]]:
        """Each game's seconds of play and number of sittings, counting
        sittings that ended after ``since``."""
        rows = (
            self.supabase.rpc("popular_games", {"p_since": since.isoformat()})
            .execute()
            .data
        )
        return {row["game"]: (row["seconds"], row["plays"]) for row in rows}

    def get_public_key(self, kid: str) -> bytes | None:
        response = (
            self.supabase.table("public_keys")
            .select("public_key")
            .eq("kid", str(kid))
            .eq("valid", True)
            .execute()
        )
        if len(response.data) == 1:
            return hexStringToBytes(response.data[0].get("public_key"))
        else:
            return None

    def add_public_key(self, kid: UUID, public_key: bytes) -> bool:
        response = (
            self.supabase.table("public_keys")
            .insert({"kid": str(kid), "public_key": bytesToHexString(public_key)})
            .execute()
        )
        return len(response.data) == 1

    _GAME_COLUMNS = "id, host, players, status, latest_state, created_at, seats"

    def create_game(self, game: Game, rematch_of: UUID | None = None) -> bool:
        """Create a game in the database. False if it's to be the rematch of a
        game that already has one."""
        row = {
            "id": str(game.id),
            "host": str(game.host),
            "players": [str(id) for id in game.players],
            "status": game.status.name,
            "latest_state": game.game_state.to_dict(),
            "seats": game.seats,
        }
        if rematch_of is not None:
            row["rematch_of"] = str(rematch_of)
        try:
            self.supabase.table("games").insert(row).execute()
        except APIError as e:
            if rematch_of is not None and e.code == "23505":  # unique_violation
                return False
            raise
        return True

    def get_rematch(self, game_id: UUID) -> Game | None:
        """The rematch of a finished game, unless that's over too."""
        response = (
            self.supabase.table("games")
            .select(self._GAME_COLUMNS)
            .eq("rematch_of", str(game_id))
            .neq("status", "ENDED")
            .execute()
        )
        return self.game_response_to_game(response.data[0]) if response.data else None

    @staticmethod
    def game_response_to_game(game_data) -> Game:
        game_state = GameState.from_dict(game_data["latest_state"])
        return Game(
            id=UUID(game_data["id"]),
            host=UUID(game_data["host"]),
            players=set(UUID(p) for p in game_data["players"]),
            status=Status[game_data["status"]],
            game_state=game_state,
            created=game_data["created_at"],
            seats=game_data.get("seats"),
        )

    def get_game(self, game_id: UUID) -> Game | None:
        """Get a single game by ID"""
        response = (
            self.supabase.table("games")
            .select(self._GAME_COLUMNS)
            .eq("id", str(game_id))
            .execute()
        )

        if len(response.data) == 1:
            game_data = response.data[0]
            return Db.game_response_to_game(game_data)

        return None

    def get_games(
        self,
        page: int = 1,
        page_size: int = 20,
        status: list[str] | str | None = None,
        player_id: UUID | None = None,
    ) -> tuple[list[Game], int]:
        """Get paginated games with optional filters. Returns (games, total_count)."""
        offset = (page - 1) * page_size
        query = (
            self.supabase.table("games")
            .select(
                self._GAME_COLUMNS,
                count="exact",
            )
            .order("created_at", desc=True)
        )
        if status:
            if isinstance(status, list):
                query = query.in_("status", status)
            else:
                query = query.eq("status", status)
        if player_id:
            query = query.contains("players", [str(player_id)])
        response = query.range(offset, offset + page_size - 1).execute()
        games = [Db.game_response_to_game(g) for g in response.data]
        total = response.count or 0
        return games, total

    def start_game(self, game_id: UUID, game_state: GameState) -> str:
        """Start a game: atomically set status=STARTED, save initial_state and latest_state.
        Returns 'ok' | 'not_found' | 'not_new'"""
        state_dict = game_state.to_dict()
        response = (
            self.supabase.table("games")
            .update(
                {
                    "status": "STARTED",
                    "latest_state": state_dict,
                    "initial_state": state_dict,
                }
            )
            .eq("id", str(game_id))
            .eq("status", "NEW")
            .execute()
        )
        if len(response.data) == 1:
            return "ok"
        check = (
            self.supabase.table("games").select("id").eq("id", str(game_id)).execute()
        )
        if not check.data:
            return "not_found"
        return "not_new"

    def update_game_state(self, game_id: UUID, game_state: GameState) -> bool:
        """Overwrite latest_state after a game action. Also sets status=ENDED if there is a winner."""
        update_data: dict = {"latest_state": game_state.to_dict()}
        if game_state.winner is not None:
            update_data["status"] = "ENDED"
        response = (
            self.supabase.table("games")
            .update(update_data)
            .eq("id", str(game_id))
            .execute()
        )
        return len(response.data) == 1

    def end_game(self, game_id: UUID, game_state: GameState) -> bool:
        """End a game (cancel or quit): save state and set status=ENDED."""
        response = (
            self.supabase.table("games")
            .update({"latest_state": game_state.to_dict(), "status": "ENDED"})
            .eq("id", str(game_id))
            .execute()
        )
        return len(response.data) == 1

    def get_next_move_number(self, game_id: UUID, turn_number: int) -> int:
        """Return the next move_number for (game_id, turn_number), starting at 1."""
        resp = (
            self.supabase.table("game_moves")
            .select("move_number")
            .eq("game_id", str(game_id))
            .eq("turn_number", turn_number)
            .order("move_number", desc=True)
            .limit(1)
            .execute()
        )
        return (resp.data[0]["move_number"] + 1) if resp.data else 1

    def add_game_move(
        self,
        game_id: UUID,
        turn_number: int,
        move_number: int,
        player_id: UUID,
        action_type: str,
        action_payload: dict,
        state_before: dict,
    ) -> bool:
        """Append a MoveRecord to game_moves."""
        action = {"type": action_type, **action_payload}
        response = (
            self.supabase.table("game_moves")
            .insert(
                {
                    "id": str(uuid4()),
                    "game_id": str(game_id),
                    "turn_number": turn_number,
                    "move_number": move_number,
                    "player_id": str(player_id),
                    "action": action,
                    "state_before": state_before,
                }
            )
            .execute()
        )
        return len(response.data) == 1

    def get_game_moves(self, game_id: UUID) -> list[dict]:
        """Return all MoveRecords for a game, ordered by (turn_number, move_number) ascending."""
        response = (
            self.supabase.table("game_moves")
            .select("id, turn_number, move_number, player_id, action, created_at")
            .eq("game_id", str(game_id))
            .order("turn_number", desc=False)
            .order("move_number", desc=False)
            .execute()
        )
        return response.data or []

    def get_state_at_turn(self, game_id: UUID, turn_number: int) -> dict | None:
        """Return the reconstructed game state immediately after turn_number completed.

        turn_number=0  → initial state (before any moves)
        turn_number=N  → state_before from the first move of internal turn_number N
                         (each move stores the pre-action turn_number, so move N's
                         state_before is the state after the previous turn completed)
        """
        if turn_number == 0:
            # Return the initial state snapshot
            resp = (
                self.supabase.table("games")
                .select("initial_state")
                .eq("id", str(game_id))
                .execute()
            )
            if not resp.data:
                return None
            return resp.data[0].get("initial_state")

        # State after the N-th completed turn = state_before of the first move
        # that uses internal turn_number N (the next turn's opening state).
        next_move = (
            self.supabase.table("game_moves")
            .select("state_before")
            .eq("game_id", str(game_id))
            .eq("turn_number", turn_number)
            .order("move_number", desc=False)
            .limit(1)
            .execute()
        )
        if next_move.data:
            return next_move.data[0]["state_before"]

        # N is the last turn — only valid if N ≤ current turn_number
        resp = (
            self.supabase.table("games")
            .select("latest_state")
            .eq("id", str(game_id))
            .execute()
        )
        if not resp.data:
            return None
        latest = resp.data[0].get("latest_state")
        if latest is None:
            return None
        if turn_number > latest.get("turn_number", 0):
            return None
        return latest

    # ─── Undo requests ────────────────────────────────────────────────────────

    def get_pending_undo(self, game_id: UUID) -> dict | None:
        """Return the pending UndoRequest for a game, or None."""
        resp = (
            self.supabase.table("undo_requests")
            .select("*")
            .eq("game_id", str(game_id))
            .eq("status", "pending")
            .execute()
        )
        return resp.data[0] if resp.data else None

    def create_undo_request(
        self,
        game_id: UUID,
        target_turn_number: int,
        proposed_by: UUID,
        target_move_number: int | None = None,
    ) -> dict:
        """Create a new pending UndoRequest. Proposer implicitly votes agree."""
        record = {
            "id": str(uuid4()),
            "game_id": str(game_id),
            "target_turn_number": target_turn_number,
            "target_move_number": target_move_number,
            "proposed_by": str(proposed_by),
            "votes": {str(proposed_by): "agree"},
            "status": "pending",
        }
        self.supabase.table("undo_requests").insert(record).execute()
        return record

    def vote_on_undo(self, request_id: str, player_id: UUID, vote: str) -> dict | None:
        """Record a player's vote on an undo request. Returns updated request or None."""
        # Fetch current request
        resp = (
            self.supabase.table("undo_requests")
            .select("*")
            .eq("id", request_id)
            .eq("status", "pending")
            .execute()
        )
        if not resp.data:
            return None
        request = resp.data[0]
        votes: dict = dict(request.get("votes") or {})
        votes[str(player_id)] = vote

        new_status = "pending"
        if vote == "disagree":
            new_status = "rejected"

        updated = (
            self.supabase.table("undo_requests")
            .update({"votes": votes, "status": new_status})
            .eq("id", request_id)
            .execute()
        )
        return updated.data[0] if updated.data else None

    def approve_undo(self, request_id: str, votes: dict) -> bool:
        """Mark an undo request as approved."""
        resp = (
            self.supabase.table("undo_requests")
            .update({"votes": votes, "status": "approved"})
            .eq("id", request_id)
            .execute()
        )
        return len(resp.data) == 1

    def get_state_before_turn(self, game_id: UUID, turn_number: int) -> dict | None:
        """Return the state_before from the first move of the given turn_number."""
        resp = (
            self.supabase.table("game_moves")
            .select("state_before")
            .eq("game_id", str(game_id))
            .eq("turn_number", turn_number)
            .order("move_number", desc=False)
            .limit(1)
            .execute()
        )
        return resp.data[0]["state_before"] if resp.data else None

    def get_move_state_before(
        self, game_id: UUID, turn_number: int, move_number: int
    ) -> dict | None:
        """Return the state_before of one move."""
        resp = (
            self.supabase.table("game_moves")
            .select("state_before")
            .eq("game_id", str(game_id))
            .eq("turn_number", turn_number)
            .eq("move_number", move_number)
            .limit(1)
            .execute()
        )
        return resp.data[0]["state_before"] if resp.data else None

    def reject_pending_undo(self, game_id: UUID) -> None:
        """Reject a game's pending undo request, if it has one."""
        (
            self.supabase.table("undo_requests")
            .update({"status": "rejected"})
            .eq("game_id", str(game_id))
            .eq("status", "pending")
            .execute()
        )

    def reject_undo(self, request_id: str) -> bool:
        """Mark a pending undo request as rejected."""
        resp = (
            self.supabase.table("undo_requests")
            .update({"status": "rejected"})
            .eq("id", request_id)
            .execute()
        )
        return len(resp.data) == 1

    def get_max_turn_number(self, game_id: UUID) -> int:
        """Return the highest turn_number recorded in game_moves for this game, or 0."""
        resp = (
            self.supabase.table("game_moves")
            .select("turn_number")
            .eq("game_id", str(game_id))
            .order("turn_number", desc=True)
            .limit(1)
            .execute()
        )
        return resp.data[0]["turn_number"] if resp.data else 0

    # ─── Push subscriptions ───────────────────────────────────────────────────

    def save_push_subscription(
        self, user_id: UUID, endpoint: str, p256dh: str, auth: str
    ) -> bool:
        """Upsert a push subscription for a user. Returns True on success."""
        response = (
            self.supabase.table("push_subscriptions")
            .upsert(
                {
                    "user_id": str(user_id),
                    "endpoint": endpoint,
                    "p256dh": p256dh,
                    "auth": auth,
                },
                on_conflict="endpoint",
            )
            .execute()
        )
        return len(response.data) >= 1

    def mark_seen(self, user_id: UUID, now: datetime, away_since: datetime) -> bool:
        """Records that a user was seen. True if they had been away since
        ``away_since`` (or never seen): only one request can get True."""
        # UTC with a Z: a "+00:00" offset would need escaping in the filter.
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        cutoff = away_since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        back = (
            self.supabase.table("users")
            .update({"last_seen_at": stamp})
            .eq("id", str(user_id))
            .or_(f"last_seen_at.is.null,last_seen_at.lt.{cutoff}")
            .execute()
        )
        if back.data:
            return True
        (
            self.supabase.table("users")
            .update({"last_seen_at": stamp})
            .eq("id", str(user_id))
            .lt("last_seen_at", stamp)
            .execute()
        )
        return False

    def mark_guest_seen(self, key: str, now: datetime, away_since: datetime) -> bool:
        """Like ``mark_seen``, for a guest known by ``key`` (game and name)."""
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        cutoff = away_since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        new = (
            self.supabase.table("guest_visits")
            .upsert(
                {"key": key, "last_seen_at": stamp},
                on_conflict="key",
                ignore_duplicates=True,
            )
            .execute()
        )
        if new.data:
            return True
        back = (
            self.supabase.table("guest_visits")
            .update({"last_seen_at": stamp})
            .eq("key", key)
            .lt("last_seen_at", cutoff)
            .execute()
        )
        if back.data:
            return True
        (
            self.supabase.table("guest_visits")
            .update({"last_seen_at": stamp})
            .eq("key", key)
            .lt("last_seen_at", stamp)
            .execute()
        )
        return False

    def get_push_subscriptions(self, user_id: UUID) -> list[dict]:
        """Return all push subscriptions for a user."""
        response = (
            self.supabase.table("push_subscriptions")
            .select("endpoint, p256dh, auth")
            .eq("user_id", str(user_id))
            .execute()
        )
        return response.data or []

    def delete_push_subscription(self, endpoint: str) -> bool:
        """Delete a push subscription by endpoint (e.g. after a 404/410 response)."""
        response = (
            self.supabase.table("push_subscriptions")
            .delete()
            .eq("endpoint", endpoint)
            .execute()
        )
        return len(response.data) >= 1

    def get_vapid_keys(self) -> dict | None:
        """The key pair that signs push notifications, or None if there isn't one yet."""
        response = (
            self.supabase.table("vapid_keys")
            .select("public_key, private_key")
            .eq("id", 1)
            .execute()
        )
        return response.data[0] if response.data else None

    def save_vapid_keys(self, keys: dict) -> None:
        """Save a key pair, unless one has been saved already."""
        self.supabase.table("vapid_keys").upsert(
            {
                "id": 1,
                "public_key": keys["public_key"],
                "private_key": keys["private_key"],
            },
            on_conflict="id",
            ignore_duplicates=True,
        ).execute()

    def add_player_to_game(self, game_id: UUID, player_id: UUID) -> str:
        """Add a player to an existing game. Returns a text code: 'ok' | 'not_found' | 'not_new' | 'duplicate' | 'full' | 'held'"""
        response = self.supabase.rpc(
            "add_player_to_game", {"game_id": str(game_id), "player_id": str(player_id)}
        ).execute()
        return response.data

    def remove_player_from_game(
        self, game_id: UUID, requester_id: UUID, player_id: UUID
    ) -> str:
        """Remove a player from an existing game. Returns a text code: 'ok' | 'not_found' | 'not_host' | 'not_in_game' | 'is_host'"""
        response = self.supabase.rpc(
            "remove_player_from_game",
            {
                "game_id": str(game_id),
                "requester_id": str(requester_id),
                "player_id": str(player_id),
            },
        ).execute()
        return response.data

    # --- Invitations and the number of players (app/invites.py) ---

    def set_game_seats(self, game_id: UUID, host_id: UUID, seats: int) -> str:
        """Returns 'ok' | 'not_found' | 'not_host' | 'not_new' | 'too_few'"""
        response = self.supabase.rpc(
            "set_game_seats",
            {"p_game_id": str(game_id), "p_host": str(host_id), "p_seats": seats},
        ).execute()
        return response.data

    def invite_to_game(self, game_id: UUID, host_id: UUID, player_id: UUID) -> str:
        """Returns 'ok' | 'again' | 'not_found' | 'not_host' | 'not_new' |
        'in_game' | 'pending' | 'declined' | 'full'"""
        response = self.supabase.rpc(
            "invite_to_game",
            {
                "p_game_id": str(game_id),
                "p_host": str(host_id),
                "p_player": str(player_id),
            },
        ).execute()
        return response.data

    def close_invite(self, game_id: UUID, player_id: UUID, status: str) -> bool:
        """Ends a pending invitation ('declined' or 'withdrawn'), freeing its
        seat. False if there wasn't one."""
        response = (
            self.supabase.table("game_invites")
            .update({"status": status})
            .eq("game_id", str(game_id))
            .eq("player_id", str(player_id))
            .eq("status", "pending")
            .execute()
        )
        return len(response.data) == 1

    def get_pending_invites(self, game_ids: list[UUID]) -> dict[UUID, list[UUID]]:
        """Who has a pending invitation to each of these games, oldest first."""
        if not game_ids:
            return {}
        response = (
            self.supabase.table("game_invites")
            .select("game_id, player_id")
            .in_("game_id", [str(g) for g in game_ids])
            .eq("status", "pending")
            .order("created_at")
            .execute()
        )
        found: dict[UUID, list[UUID]] = {}
        for row in response.data:
            found.setdefault(UUID(row["game_id"]), []).append(UUID(row["player_id"]))
        return found

    def get_games_invited_to(self, player_id: UUID) -> list[Game]:
        """Games waiting to start that the player has a pending invitation to,
        the latest invitation first."""
        response = (
            self.supabase.table("game_invites")
            .select("game_id")
            .eq("player_id", str(player_id))
            .eq("status", "pending")
            .order("created_at", desc=True)
            .limit(100)
            .execute()
        )
        ids = [row["game_id"] for row in response.data]
        if not ids:
            return []
        response = (
            self.supabase.table("games")
            .select(self._GAME_COLUMNS)
            .in_("id", ids)
            .eq("status", "NEW")
            .execute()
        )
        games = [Db.game_response_to_game(g) for g in response.data]
        return sorted(games, key=lambda g: ids.index(str(g.id)))

    def count_invites_sent_since(self, host_id: UUID, since: datetime) -> int:
        response = (
            self.supabase.table("game_invites")
            .select("game_id", count="exact")
            .eq("invited_by", str(host_id))
            .gte("created_at", since.isoformat())
            .limit(1)
            .execute()
        )
        return response.count or 0

    def was_emailed_invite_since(self, player_id: UUID, since: datetime) -> bool:
        response = (
            self.supabase.table("game_invites")
            .select("game_id")
            .eq("player_id", str(player_id))
            .gte("emailed_at", since.isoformat())
            .limit(1)
            .execute()
        )
        return bool(response.data)

    def mark_invite_emailed(self, game_id: UUID, player_id: UUID) -> None:
        (
            self.supabase.table("game_invites")
            .update({"emailed_at": self._now()})
            .eq("game_id", str(game_id))
            .eq("player_id", str(player_id))
            .execute()
        )

    def forget_invites(self, user_id: UUID) -> None:
        """Deletes invitations to and from a player. Never raises: their
        account has already gone."""
        try:
            for column in ("player_id", "invited_by"):
                self.supabase.table("game_invites").delete().eq(
                    column, str(user_id)
                ).execute()
        except Exception as e:
            logging.warning("Couldn't forget a player's invites: %s", type(e).__name__)

    def get_played_with(self, player_id: UUID, games: int = 50) -> list[UUID]:
        """Everyone in the player's latest games, the most recent first."""
        response = (
            self.supabase.table("games")
            .select("players")
            .contains("players", [str(player_id)])
            .order("created_at", desc=True)
            .limit(games)
            .execute()
        )
        seen = dict.fromkeys(UUID(p) for row in response.data for p in row["players"])
        seen.pop(player_id, None)
        return list(seen)

    def find_player(self, name: str) -> User | None:
        """A player by name, whatever the capitals (an exact match first)."""
        exact = self.get_user_by_username(name)
        if exact:
            return exact
        # Names hold only letters, numbers, spaces, - and _ (User); _ is a
        # wildcard here.
        response = (
            self.supabase.table("users")
            .select(*self._USER_COLUMNS)
            .ilike("username", name.replace("_", "\\_"))
            .limit(2)
            .execute()
        )
        if len(response.data) == 1:
            return self._row_to_user(response.data[0])
        return None

    # --- Bot policy persistence ---

    def get_bot_policy(self, key: str = "mcts_policy") -> dict | None:
        """Load bot policy data from database."""
        try:
            response = (
                self.supabase.table("bot_policy")
                .select("value")
                .eq("key", key)
                .execute()
            )
            if response.data:
                return response.data[0]["value"]
        except Exception:
            pass
        return None

    def save_bot_policy(self, data: dict, key: str = "mcts_policy") -> bool:
        """Save bot policy data to database."""
        try:
            self.supabase.table("bot_policy").upsert(
                {
                    "key": key,
                    "value": data,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).execute()
            return True
        except Exception:
            return False


db = Db()
