"""登录与当前用户：失败限流、临时锁定、审计（不记录密码）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..deps import get_current_user
from ..models import LoginAttempt, User
from ..schemas import LoginIn, TokenOut, UserOut
from ..security import create_access_token, verify_password

router = APIRouter(tags=["auth"])

GENERIC_ERROR = "邮箱或密码错误"


def _window_start(minutes: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


def _recent_failures(db: Session, email: str, minutes: int) -> int:
    since = _window_start(minutes)
    return int(
        db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.email == email,
                LoginAttempt.success.is_(False),
                LoginAttempt.created_at >= since,
            )
        )
        or 0
    )


def _locked_until(db: Session, email: str, minutes: int) -> datetime | None:
    since = _window_start(minutes)
    last_success = db.scalar(
        select(func.max(LoginAttempt.created_at)).where(
            LoginAttempt.email == email, LoginAttempt.success.is_(True)
        )
    )
    last_fail = db.scalar(
        select(func.max(LoginAttempt.created_at)).where(
            LoginAttempt.email == email, LoginAttempt.success.is_(False)
        )
    )
    if last_success and (last_fail is None or last_success > last_fail):
        return None
    oldest = db.scalar(
        select(func.min(LoginAttempt.created_at)).where(
            LoginAttempt.email == email,
            LoginAttempt.success.is_(False),
            LoginAttempt.created_at >= since,
        )
    )
    if oldest is None:
        return None
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)
    return oldest + timedelta(minutes=minutes)


@router.post("/auth/login", response_model=TokenOut)
def login(payload: LoginIn, request: Request, db: Session = Depends(get_db)) -> TokenOut:
    settings = get_settings()
    if not settings.auth_configured:
        raise HTTPException(status_code=503, detail="JWT_SECRET 未配置，登录不可用")

    email = payload.email.strip().lower()
    client = (request.client.host if request.client else "")[:120]
    max_failures = max(1, settings.login_max_failures)
    lock_minutes = max(1, settings.login_lock_minutes)

    failures = _recent_failures(db, email, lock_minutes)
    if failures >= max_failures:
        until = _locked_until(db, email, lock_minutes)
        retry_after = 60
        if until is not None:
            retry_after = max(1, int((until - datetime.now(timezone.utc)).total_seconds()))
        audit.record(
            db,
            actor=None,
            action="login_blocked",
            entity="user",
            entity_id=email,
            after={"failures": failures, "retry_after": retry_after},
        )
        db.commit()
        raise HTTPException(
            status_code=429,
            detail=f"登录失败次数过多，请 {max(1, retry_after // 60)} 分钟后再试",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(select(User).where(User.email == email))
    ok = bool(user and user.is_active and verify_password(payload.password, user.password_hash))

    if not ok:
        db.add(
            LoginAttempt(
                email=email,
                client=client,
                success=False,
                reason="bad_credentials" if user else "unknown_email",
            )
        )
        remaining = max(0, max_failures - (failures + 1))
        audit.record(
            db,
            actor=None,
            action="login_failed",
            entity="user",
            entity_id=email,
            after={"failures": failures + 1, "remaining": remaining},
            note=client,
        )
        db.commit()
        raise HTTPException(
            status_code=401,
            detail=GENERIC_ERROR if remaining > 0 else f"{GENERIC_ERROR}（已达失败上限，账号临时锁定）",
        )

    db.add(LoginAttempt(email=email, client=client, success=True, reason="ok"))
    audit.record(db, actor=user, action="login_success", entity="user", entity_id=user.id, note=client)
    db.commit()

    token, expires_in = create_access_token(user.id, user.role)
    return TokenOut(access_token=token, expires_in=expires_in, user=UserOut.model_validate(user))


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)
