"""通用依赖：当前用户、角色校验、数据库会话。"""

from __future__ import annotations

from collections.abc import Callable

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .db import get_db
from .models import User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

WRITE_ROLES = {"admin", "consultant"}
REVIEW_ROLES = {"admin", "reviewer"}
ALL_ROLES = {"admin", "consultant", "reviewer", "viewer"}


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录：缺少 Bearer Token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_token(creds.credentials)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=401, detail="Token 无效") from exc

    user = db.get(User, payload.get("sub", ""))
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="账号不存在或已停用")
    return user


def require_roles(*roles: str) -> Callable[[User], User]:
    allowed = set(roles)

    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=403, detail=f"无权限：需要角色 {sorted(allowed)}")
        return user

    return _dep


write_user = require_roles(*WRITE_ROLES)
review_user = require_roles(*REVIEW_ROLES)
any_user = require_roles(*ALL_ROLES)
admin_user = require_roles("admin")


def get_enqueuer() -> Callable[[str, str], bool]:
    """任务入队函数；测试里用 dependency_overrides 换成内存实现。"""
    from .queue import enqueue_run

    return enqueue_run
