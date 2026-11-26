"""Password hashing (bcrypt) and JWT creation/decoding (PyJWT)."""
import secrets
import string
from datetime import timedelta

import bcrypt
import jwt

from lms.config import settings
from lms.core.time import now_utc


def hash_password(plain: str) -> str:
    """Hash a password with bcrypt (random salt)."""
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    """Check a password against its bcrypt hash."""
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(user_id: int, role: str, library_id: int | None) -> str:
    """Create a signed JWT carrying the user's id, role and library (the only source of scope)."""
    payload = {
        "sub": str(user_id),
        "role": role,
        "lib": library_id,
        "exp": now_utc() + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict:
    """Decode and verify a JWT; raises jwt.PyJWTError when invalid or expired."""
    return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])


def generate_temp_password() -> str:
    """A random temporary password (16 chars, above the 12-character minimum) for new or reset accounts."""
    alphabet = string.ascii_letters + string.digits
    # Guarantee a letter, a digit and a symbol so it also satisfies common complexity checks.
    core = "".join(secrets.choice(alphabet) for _ in range(13))
    return f"{core}{secrets.choice('!@#$%')}A1"
