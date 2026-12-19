"""真实样本接入清单：五项资料逐项登记提供/缺失、脱敏确认、授权范围与确认人。

未脱敏或未授权（authorization_scope=none）的项目，上传接口会拒绝（见 routers/files.py）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import any_user, write_user
from ..models import Enterprise, IntakeItem, User
from ..schemas import IntakeItemIn, IntakeItemOut

router = APIRouter(tags=["intake"])

# 五项必填资料，顺序即界面顺序
INTAKE_TEMPLATE: list[tuple[str, str]] = [
    ("delivery_project", "交付项目脱敏资料"),
    ("product_manual", "产品手册与能力边界"),
    ("case_cards", "合格案例卡"),
    ("event_data", "活动报名与转化数据"),
    ("pricing_roles", "价格档位与内部角色名"),
]

SCOPES = {"none", "internal", "client"}


def ensure_items(db: Session, enterprise_id: str) -> list[IntakeItem]:
    """首次访问时按模板补齐五项，缺失项默认 missing / 未脱敏 / 未授权。"""
    items = {
        i.item_key: i
        for i in db.scalars(
            select(IntakeItem).where(
                IntakeItem.enterprise_id == enterprise_id, IntakeItem.deleted_at.is_(None)
            )
        )
    }
    created = False
    for key, _label in INTAKE_TEMPLATE:
        if key not in items:
            row = IntakeItem(enterprise_id=enterprise_id, item_key=key)
            db.add(row)
            items[key] = row
            created = True
    if created:
        db.commit()
        for row in items.values():
            db.refresh(row)
    return [items[k] for k, _ in INTAKE_TEMPLATE]


@router.get("/enterprises/{enterprise_id}/intake-items", response_model=list[IntakeItemOut])
def list_intake(
    enterprise_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> list[IntakeItem]:
    ent = db.get(Enterprise, enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(404, detail="企业不存在")
    return ensure_items(db, enterprise_id)


@router.put("/enterprises/{enterprise_id}/intake-items/{item_key}", response_model=IntakeItemOut)
def upsert_intake(
    enterprise_id: str,
    item_key: str,
    payload: IntakeItemIn,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> IntakeItem:
    if item_key not in {k for k, _ in INTAKE_TEMPLATE}:
        raise HTTPException(422, detail="未知的清单项")
    if payload.authorization_scope not in SCOPES:
        raise HTTPException(422, detail="授权范围只能是 none/internal/client")
    if payload.status not in {"missing", "provided"}:
        raise HTTPException(422, detail="状态只能是 missing/provided")
    # 标记已提供或已授权，必须有脱敏确认与确认人，避免“口头提供”
    if (payload.status == "provided" or payload.authorization_scope != "none") and not payload.confirmed_by.strip():
        raise HTTPException(422, detail="需填写确认人")
    if payload.authorization_scope != "none" and not payload.desensitized:
        raise HTTPException(422, detail="未脱敏资料不得授权使用")

    item = db.scalar(
        select(IntakeItem).where(
            IntakeItem.enterprise_id == enterprise_id,
            IntakeItem.item_key == item_key,
            IntakeItem.deleted_at.is_(None),
        )
    )
    if item is None:
        raise HTTPException(404, detail="清单项不存在")
    before = {
        "status": item.status,
        "desensitized": item.desensitized,
        "authorization_scope": item.authorization_scope,
        "confirmed_by": item.confirmed_by,
    }
    item.status = payload.status
    item.desensitized = payload.desensitized
    item.authorization_scope = payload.authorization_scope
    item.confirmed_by = payload.confirmed_by.strip()[:80]
    item.note = payload.note[:500]
    audit.record(
        db,
        actor=user,
        action="intake_update",
        entity="intake_item",
        entity_id=item.id,
        before=before,
        after={
            "status": item.status,
            "desensitized": item.desensitized,
            "authorization_scope": item.authorization_scope,
            "confirmed_by": item.confirmed_by,
        },
    )
    db.commit()
    return item
