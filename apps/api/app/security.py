"""密码哈希与 JWT。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from .config import get_settings

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: str, role: str) -> tuple[str, int]:
    settings = get_settings()
    if not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET 未配置")
    expires_minutes = settings.jwt_expires_minutes
    expire = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    token = jwt.encode(
        {"sub": user_id, "role": role, "exp": expire, "iss": "hr-fde-workbench"},
        settings.jwt_secret,
        algorithm=ALGORITHM,
    )
    return token, expires_minutes * 60


def decode_token(token: str) -> dict:
    settings = get_settings()
    if not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET 未配置")
    return jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
