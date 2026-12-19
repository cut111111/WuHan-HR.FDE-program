"""四张纸（证据卡 / 案例卡 / 能力台账 / 企业底稿）的通用 CRUD 与状态流转。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import any_user, review_user, write_user
from ..models import Enterprise, User, utcnow
from ..schemas import StatusAction

TRANSITIONS = {
    "draft": {"in_review", "rejected"},
    "in_review": {"approved", "rejected"},
    "approved": set(),
    "rejected": {"draft", "in_review"},
}


def build_paper_router(
    *,
    prefix: str,
    tag: str,
    model: type,
    create_schema: type[BaseModel],
    update_schema: type[BaseModel],
    out_schema: type[BaseModel],
    entity_name: str,
    has_enterprise: bool = True,
    has_refs: bool = True,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[tag])

    def _get(db: Session, item_id: str):
        obj = db.get(model, item_id)
        if obj is None or obj.deleted_at is not None:
            raise HTTPException(status_code=404, detail=f"{entity_name}不存在")
        return obj

    def _check_transition(obj, target: str) -> None:
        current = getattr(obj, "status", "draft") or "draft"
        if target not in TRANSITIONS.get(current, set()):
            raise HTTPException(
                status_code=409,
                detail=f"状态流转不允许：{current} → {target}",
            )

    @router.get("", response_model=list[out_schema])
    def list_items(
        enterprise_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        db: Session = Depends(get_db),
        user: User = Depends(any_user),
    ):
        stmt = select(model).where(model.deleted_at.is_(None))
        if has_enterprise:
            if enterprise_id:
                stmt = stmt.where(model.enterprise_id == enterprise_id)
            if project_id:
                stmt = stmt.where(model.project_id == project_id)
        if status and hasattr(model, "status"):
            stmt = stmt.where(model.status == status)
        return list(db.scalars(stmt.order_by(model.created_at.desc()).limit(500)))

    @router.post("", response_model=out_schema, status_code=201)
    def create_item(
        payload: dict[str, Any] = Body(...),
        db: Session = Depends(get_db),
        user: User = Depends(write_user),
    ):
        try:
            parsed = create_schema.model_validate(payload)  # type: ignore[attr-defined]
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        data: dict[str, Any] = parsed.model_dump()
        if has_enterprise:
            ent = db.get(Enterprise, data.get("enterprise_id", ""))
            if ent is None or ent.deleted_at is not None:
                raise HTTPException(status_code=404, detail="企业不存在")
        obj = model(**data, **({"created_by": user.id} if hasattr(model, "created_by") else {}))
        if hasattr(obj, "status"):
            obj.status = "draft"
        db.add(obj)
        db.flush()
        audit.record(
            db, actor=user, action="create", entity=entity_name, entity_id=obj.id,
            after={"status": getattr(obj, "status", "draft")},
        )
        db.commit()
        return obj

    @router.get("/{item_id}", response_model=out_schema)
    def get_item(item_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)):
        return _get(db, item_id)

    @router.patch("/{item_id}", response_model=out_schema)
    def update_item(
        item_id: str,
        payload: dict[str, Any] = Body(...),
        db: Session = Depends(get_db),
        user: User = Depends(write_user),
    ):
        obj = _get(db, item_id)
        try:
            parsed = update_schema.model_validate(payload)  # type: ignore[attr-defined]
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        changes = parsed.model_dump(exclude_unset=True)
        if getattr(obj, "status", "draft") == "approved":
            raise HTTPException(status_code=409, detail="已确认的记录不可直接修改，请先驳回")
        before = {k: getattr(obj, k) for k in changes}
        for k, v in changes.items():
            setattr(obj, k, v)
        audit.record(
            db, actor=user, action="update", entity=entity_name, entity_id=obj.id,
            before=before, after=changes,
        )
        db.commit()
        return obj

    @router.delete("/{item_id}", status_code=204)
    def delete_item(item_id: str, db: Session = Depends(get_db), user: User = Depends(write_user)):
        obj = _get(db, item_id)
        obj.deleted_at = utcnow()
        audit.record(db, actor=user, action="soft_delete", entity=entity_name, entity_id=obj.id)
        db.commit()

    @router.post("/{item_id}/submit", response_model=out_schema)
    def submit(
        item_id: str,
        payload: StatusAction,
        db: Session = Depends(get_db),
        user: User = Depends(write_user),
    ):
        obj = _get(db, item_id)
        if has_refs:
            refs = getattr(obj, "evidence_refs", None) or []
            if not refs:
                raise HTTPException(
                    status_code=409,
                    detail="无证据不生成：缺少 evidence_refs，不能提交人工确认",
                )
        _check_transition(obj, "in_review")
        obj.status = "in_review"
        audit.record(
            db, actor=user, action="submit", entity=entity_name, entity_id=obj.id,
            after={"status": obj.status}, note=payload.reason,
        )
        db.commit()
        return obj

    @router.post("/{item_id}/approve", response_model=out_schema)
    def approve(
        item_id: str,
        payload: StatusAction,
        db: Session = Depends(get_db),
        user: User = Depends(review_user),
    ):
        obj = _get(db, item_id)
        _check_transition(obj, "approved")
        obj.status = "approved"
        if hasattr(obj, "confirmer"):
            obj.confirmer = user.name or user.email
        if hasattr(obj, "consultant_signed"):
            obj.consultant_signed = user.name or user.email
        audit.record(
            db, actor=user, action="approve", entity=entity_name, entity_id=obj.id,
            after={"status": "approved"}, note=payload.reason,
        )
        db.commit()
        return obj

    @router.post("/{item_id}/reject", response_model=out_schema)
    def reject(
        item_id: str,
        payload: StatusAction,
        db: Session = Depends(get_db),
        user: User = Depends(review_user),
    ):
        obj = _get(db, item_id)
        if not payload.reason.strip():
            raise HTTPException(status_code=422, detail="驳回必须写明原因")
        _check_transition(obj, "rejected")
        obj.status = "rejected"
        audit.record(
            db, actor=user, action="reject", entity=entity_name, entity_id=obj.id,
            after={"status": "rejected"}, note=payload.reason,
        )
        db.commit()
        return obj

    return router
