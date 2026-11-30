from datetime import datetime, timedelta, timezone
from base64 import b64encode
from hashlib import sha256
from typing import Any, Optional

import bcrypt
from jose import jwt
from passlib.hash import pbkdf2_sha256

from app.core.config import settings

ALGORITHM = "HS256"
PASSWORD_PREFIX = "echoai-bcrypt-v1:"


def hash_password(password: str) -> str:
    # Prehash to keep the bcrypt input within its 72-byte limit without truncation.
    return PASSWORD_PREFIX + bcrypt.hashpw(b64encode(sha256(password.encode()).digest()), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        if hashed_password.startswith(PASSWORD_PREFIX):
            return bcrypt.checkpw(b64encode(sha256(password.encode()).digest()), hashed_password[len(PASSWORD_PREFIX):].encode())
        if hashed_password.startswith("$pbkdf2-sha256$"):
            return pbkdf2_sha256.verify(password, hashed_password)
    except ValueError:
        return False
    return False


def create_access_token(subject: str, role: str, expires_minutes: Optional[int] = None,
                        *, session_id: str | None = None) -> str:
    expire_minutes = expires_minutes or settings.access_token_expire_minutes
    expire_at = datetime.now(timezone.utc) + timedelta(minutes=expire_minutes)
    payload: dict[str, Any] = {"sub": subject, "role": role, "exp": expire_at}
    if session_id:
        payload["sid"] = session_id
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)
