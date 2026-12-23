from uuid import UUID, uuid4
import jwt
from datetime import datetime, timedelta, timezone
from typing import Optional
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.backends import default_backend
from app.db import db

from app.user import User, TokenUser


# Renewing a login (/refresh-token) can't keep it going longer than this after
# the player really signed in, so a copied one runs out.
MAX_SIGN_IN = timedelta(days=30)


class JWTHandler:
    def __init__(
        self,
        private_key: Optional[str] = None,
        algorithm: str = "RS256",
        expiration_hours: int = 24 * 7,
    ):
        self.public_keys = {}
        if private_key:
            self.private_key = serialization.load_pem_private_key(
                private_key.encode(), password=None, backend=default_backend()
            )
        else:
            # Generate new RSA key pair
            self.private_key: rsa.RSAPrivateKey = rsa.generate_private_key(
                public_exponent=65537, key_size=2048, backend=default_backend()
            )

        self.public_key: rsa.RSAPublicKey = self.private_key.public_key()
        self.algorithm = algorithm
        self.expiration_hours = expiration_hours
        self.kid: UUID = uuid4()
        db.add_public_key(
            self.kid,
            self.public_key.public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            ),
        )
        self.public_keys[str(self.kid)] = self.public_key

    def sign(
        self,
        user: User,
        parent: Optional[User] = None,
        signed_in_at: Optional[datetime] = None,
    ) -> str:
        """Sign a JWT token with a User. Returns the JWT string.

        ``parent``: a parent playing as their child account (``user``); the
        token says who they are, so they can switch back.
        ``signed_in_at``: when they really signed in, if this only carries on
        from an earlier login; now if not given.
        """
        now = datetime.now(timezone.utc)
        if getattr(user, "blocked_at", None):
            return self._sign_dead(user, now)
        signed_in_at = signed_in_at or now
        payload = {
            "sub": user.username,
            "id": str(user.id),
            "iat": now,
            "iat_us": now.timestamp(),  # microsecond-precision float for invalidation checks
            "auth_time": int(signed_in_at.timestamp()),
            "exp": min(
                now + timedelta(hours=self.expiration_hours),
                signed_in_at + MAX_SIGN_IN,
            ),
            "kid": str(self.kid),
        }
        if parent is not None:
            payload["parent"] = str(parent.id)
        # PyJWT v2 returns a string
        token = jwt.encode(payload, self.private_key, algorithm=self.algorithm)
        return token

    def _sign_dead(self, user: User, now: datetime) -> str:
        """A token for a blocked account that nothing accepts.

        A blocked player can still sign in (the home page then shows them a
        page saying so), but every game checks the login cookie by looking up
        the public key for its ``kid``. This one is signed with a throwaway key
        that is never published, so no game (and not this server) finds a key,
        and to all of them the player is signed out: they're sent to sign in,
        and signing in sends them to the blocked page. Games need no change.
        """
        throwaway = rsa.generate_private_key(
            public_exponent=65537, key_size=2048, backend=default_backend()
        )
        payload = {
            "sub": user.username,
            "id": str(user.id),
            "iat": now,
            "exp": now + timedelta(hours=self.expiration_hours),
            "kid": str(uuid4()),
        }
        return jwt.encode(payload, throwaway, algorithm=self.algorithm)

    def verify(self, token: str) -> Optional[TokenUser]:
        """Verify a JWT token and return the username (sub), or None if invalid/expired."""
        try:
            details = jwt.decode(token, options={"verify_signature": False})
            kid = details.get("kid")
            public_key = self.public_keys.get(kid)
            if public_key is None:
                public_key = db.get_public_key(UUID(kid))
                if public_key is None:
                    raise jwt.InvalidTokenError
            self.public_keys[kid] = public_key
            payload = jwt.decode(token, public_key, algorithms=[self.algorithm])
            iat_us = payload.get("iat_us")
            iat = (
                datetime.fromtimestamp(iat_us, tz=timezone.utc)
                if iat_us is not None
                else None
            )
            return TokenUser(
                payload.get("sub"),
                payload.get("id"),
                iat=iat,
                parent_id=payload.get("parent"),
                signed_in_at=datetime.fromtimestamp(
                    payload.get("auth_time", payload["iat"]), tz=timezone.utc
                )
                if "iat" in payload
                else None,
            )
        except jwt.ExpiredSignatureError:
            return None
        except jwt.InvalidTokenError:
            return None

    def get_public_key_pem(self) -> str:
        """Extract and return the public key in PEM format."""
        public_pem = self.public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return public_pem.decode()
