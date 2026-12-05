from uuid import UUID
from app.user import User, UserValidationError
from app.db import db


class UserManagerUserExistsException(Exception):
    pass


class UserManagerPermissionError(Exception):
    pass


class UserManager:
    def authenticate_user(self, username: str, password: str) -> User | None:
        """Authenticate a user. Returns User only if credentials are valid and account is active."""
        user = self.get_user_by_username(username)
        if (
            user
            and user.status == "active"
            and not user.is_bot
            # A child account can't be signed in to: a parent switches to it.
            and not getattr(user, "managed_by", None)
            and user.verify_secret(password, user._password_hash)
        ):
            return user
        return None

    def get_user_by_username(self, username: str) -> User | None:
        return db.get_user_by_username(username)

    def get_user(self, id: UUID) -> User | None:
        return db.get_user_by_id(id)

    def new_user(self, name, email, password) -> User:
        new_user: User = User(name, email, password)
        try:
            db.add_user(new_user)
        except Exception as e:
            if "duplicate key" in str(e):
                raise UserManagerUserExistsException(
                    "User already exists by name or email"
                )
            else:
                raise e
        return new_user

    def list_users(self) -> list[User]:
        """Returns all non-deleted users."""
        return db.get_users()

    def get_users_by_ids(self, ids: set[UUID]) -> list[User]:
        """Returns users matching the given IDs (single batch query)."""
        if not ids:
            return []
        return db.get_users_by_ids(ids)

    def logout_user(self, user_id: UUID) -> None:
        """Record the logout time so the issued token is server-side invalidated."""
        db.logout_user(user_id)

    def change_password(
        self, user_id: UUID, old_password: str, new_password: str
    ) -> None:
        """Change a user's password. Raises UserValidationError if old password is wrong."""
        user = db.get_user_by_id(user_id)
        if not user or user.status != "active":
            raise UserValidationError("User not found or account is not active")
        user.change_password(old_password, new_password)
        db.update_password(user_id, user._password_hash)

    def delete_user(self, user_id: UUID) -> None:
        """Delete own account: nulls PII, preserves ID for game history."""
        user = db.get_user_by_id(user_id)
        if not user or user.status != "active":
            raise UserValidationError("User not found or account is not active")
        db.delete_user(user_id)

    def deactivate_user(self, admin_id: UUID, target_id: UUID) -> None:
        """Admin deactivates an active account."""
        admin = db.get_user_by_id(admin_id)
        if not admin or not admin.is_admin:
            raise UserManagerPermissionError("Admin access required")
        target = db.get_user_by_id(target_id)
        if not target or target.status != "active":
            raise UserValidationError("Target user not found or is not active")
        db.deactivate_user(target_id, admin_id)

    def block_user(self, admin_id: UUID, target_id: UUID) -> None:
        """Admin blocks an account: it can still sign in, but the home page
        sends it to a page saying it is blocked."""
        admin = db.get_user_by_id(admin_id)
        if not admin or not admin.is_admin:
            raise UserManagerPermissionError("Admin access required")
        if admin_id == target_id:
            raise UserValidationError("You can't block your own account")
        target = db.get_user_by_id(target_id)
        if not target or target.status != "active":
            raise UserValidationError("Target user not found or is not active")
        if target.blocked_at:
            raise UserValidationError("Target user is already blocked")
        db.block_user(target_id, admin_id)

    def unblock_user(self, admin_id: UUID, target_id: UUID) -> None:
        """Admin lifts a block."""
        admin = db.get_user_by_id(admin_id)
        if not admin or not admin.is_admin:
            raise UserManagerPermissionError("Admin access required")
        target = db.get_user_by_id(target_id)
        if not target or not target.blocked_at:
            raise UserValidationError("Target user not found or is not blocked")
        db.unblock_user(target_id)

    _BOT_DISPLAY_NAMES = {
        "random": "Randy Random",
        "karaoke": "Karaoke Kyle",
        "cocktail": "Cocktail Carl",
        "safe": "Safe Sally",
        "aggressive": "Aggressive Andy",
        "specialist": "Specialist Sam",
        "mastermind": "Mastermind Mia",
        "mcts": "Monte Carlo Mike",
        "lookahead": "Lookahead Lucy",
    }

    @staticmethod
    def available_bot_strategies() -> set[str]:
        """Bot strategies that are actually loaded and therefore selectable.

        Derived from the live strategy registry (not a hardcoded list) so a
        strategy that fails to load is never offered or accepted — closing the
        gap that let bots silently fall back to random in production. Importing
        ml registers the ml-backed strategies and fails loudly if ml is missing.
        """
        import ml  # noqa: F401  — registers mcts/lookahead (hard import)

        from playtesting.strategy import STRATEGY_CLASSES

        return set(STRATEGY_CLASSES)

    def get_or_create_bot(self, strategy: str) -> User:
        """Get an existing bot user for the strategy, or create one."""
        valid = self.available_bot_strategies()
        if strategy not in valid:
            raise UserValidationError(
                f"Invalid bot strategy. Must be one of: {', '.join(sorted(valid))}"
            )
        existing = db.get_bot_by_strategy(strategy)
        if existing:
            return existing
        display_name = self._BOT_DISPLAY_NAMES.get(strategy, f"Bot {strategy}")
        bot = User.new_bot(display_name, strategy)
        db.add_user(bot)
        return bot

    def reactivate_user(self, admin_id: UUID, target_id: UUID) -> None:
        """Admin reactivates a deactivated account."""
        admin = db.get_user_by_id(admin_id)
        if not admin or not admin.is_admin:
            raise UserManagerPermissionError("Admin access required")
        target = db.get_user_by_id(target_id)
        if not target or target.status != "deactivated":
            raise UserValidationError("Target user not found or is not deactivated")
        db.reactivate_user(target_id)
