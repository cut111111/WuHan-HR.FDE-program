"""用户管理（仅管理员）：创建、改角色、启用/停用、重置密码。密码只写哈希，不入日志。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import admin_user
from ..models import User
from ..schemas import UserCreate, UserOut, UserUpdate
from ..security import hash_password

router = APIRouter(tags=["users"])


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), user: User = Depends(admin_user)) -> list[User]:
    return list(db.scalars(select(User).order_by(User.created_at.desc())))


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate, db: Session = Depends(get_db), user: User = Depends(admin_user)
) -> User:
    email = payload.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="邮箱已存在")
    record = User(
        email=email,
        name=payload.name,
        role=payload.role,
        password_hash=hash_password(payload.password),
    )
    db.add(record)
    db.flush()
    audit.record(db, actor=user, action="create", entity="user", entity_id=record.id, after={"role": record.role})
    db.commit()
    return record


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(admin_user),
) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    data = payload.model_dump(exclude_unset=True)
    if target.id == actor.id and data.get("is_active") is False:
        raise HTTPException(status_code=409, detail="不能停用当前登录账号")

    before: dict = {}
    if "name" in data and data["name"] is not None:
        before["name"] = target.name
        target.name = data["name"]
    if "role" in data and data["role"] is not None:
        before["role"] = target.role
        target.role = data["role"]
    if "is_active" in data and data["is_active"] is not None:
        before["is_active"] = target.is_active
        target.is_active = data["is_active"]
    if data.get("password"):
        target.password_hash = hash_password(data["password"])
        before["password"] = "changed"  # 只记“已改”，不记值

    audit.record(
        db,
        actor=actor,
        action="update",
        entity="user",
        entity_id=target.id,
        before=before,
        after={k: getattr(target, k) for k in before if k != "password"},
    )
    db.commit()
    return target
