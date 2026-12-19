"""文件上传 / 列表 / 受控下载。"""

from __future__ import annotations

import hashlib
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, pdftext
from ..config import get_settings
from ..db import get_db
from ..deps import any_user, write_user
from ..models import Enterprise, FileObject, IntakeItem, Project, User, utcnow
from ..schemas import FileOut
from ..storage import ObjectStorage, StorageError, get_storage

router = APIRouter(tags=["files"])

TEXT_EXT = {"txt", "md", "markdown", "csv"}
UNSUPPORTED_EXT = {"doc", "docx", "wav", "mp3", "m4a", "mp4", "amr", "flac"}


def _intake_item(db: Session, enterprise_id: str, item_key: str) -> IntakeItem | None:
    """取清单项；首次使用（清单尚未初始化）时先按模板补齐五项。"""
    from .intake import ensure_items

    item = db.scalar(
        select(IntakeItem).where(
            IntakeItem.enterprise_id == enterprise_id,
            IntakeItem.item_key == item_key,
            IntakeItem.deleted_at.is_(None),
        )
    )
    if item is None:
        ensure_items(db, enterprise_id)
        item = db.scalar(
            select(IntakeItem).where(
                IntakeItem.enterprise_id == enterprise_id,
                IntakeItem.item_key == item_key,
                IntakeItem.deleted_at.is_(None),
            )
        )
    return item


@router.get("/files", response_model=list[FileOut])
def list_files(
    enterprise_id: str,
    project_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[FileObject]:
    stmt = select(FileObject).where(
        FileObject.enterprise_id == enterprise_id, FileObject.deleted_at.is_(None)
    )
    if project_id:
        stmt = stmt.where(FileObject.project_id == project_id)
    return list(db.scalars(stmt.order_by(FileObject.created_at.desc())))


@router.post("/files", response_model=FileOut, status_code=201)
async def upload_file(
    enterprise_id: str = Form(...),
    project_id: str | None = Form(default=None),
    upload: UploadFile = File(...),
    intake_item_key: str | None = Form(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
    storage: ObjectStorage = Depends(get_storage),
) -> FileObject:
    ent = db.get(Enterprise, enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(status_code=404, detail="企业不存在")
    if project_id:
        proj = db.get(Project, project_id)
        if proj is None or proj.deleted_at is not None:
            raise HTTPException(status_code=404, detail="项目不存在")

    # 真实样本接入门禁：未脱敏或未授权的清单项禁止上传运行
    if intake_item_key:
        item = _intake_item(db, enterprise_id, intake_item_key)
        if item is None:
            raise HTTPException(status_code=422, detail="未登记该接入清单项，请先在企业详情登记脱敏与授权")
        if not item.desensitized:
            raise HTTPException(status_code=422, detail="未脱敏资料禁止上传：请先完成脱敏确认并登记确认人")
        if item.authorization_scope not in {"internal", "client"}:
            raise HTTPException(status_code=422, detail="未授权资料禁止上传：请先登记授权范围与确认人")

    settings = get_settings()
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="文件超过大小限制")

    filename = upload.filename or "unnamed"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    sha = hashlib.sha256(data).hexdigest()
    key = f"{enterprise_id}/{uuid.uuid4().hex}{('.' + ext) if ext else ''}"

    if ext in TEXT_EXT:
        parse_status = "text"
    elif ext == "pdf":
        parse_status = pdftext.quick_status(data, max_pages=get_settings().max_pdf_pages)
    elif ext in UNSUPPORTED_EXT:
        parse_status = "unsupported"
    else:
        parse_status = "unsupported"

    try:
        storage.put_bytes(key, data, upload.content_type or "application/octet-stream")
    except StorageError as exc:
        raise HTTPException(status_code=502, detail=f"对象存储写入失败：{exc}") from exc

    record = FileObject(
        enterprise_id=enterprise_id,
        project_id=project_id,
        filename=filename,
        content_type=upload.content_type or "application/octet-stream",
        size_bytes=len(data),
        sha256=sha,
        bucket=settings.s3_bucket,
        object_key=key,
        parse_status=parse_status,
        uploaded_by=user.id,
    )
    db.add(record)
    db.flush()
    audit.record(
        db,
        actor=user,
        action="upload",
        entity="file",
        entity_id=record.id,
        after={"filename": filename, "size": len(data), "sha256": sha, "parse_status": parse_status},
    )
    db.commit()
    return record


@router.get("/files/{file_id}", response_model=FileOut)
def get_file(file_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)) -> FileObject:
    obj = db.get(FileObject, file_id)
    if obj is None or obj.deleted_at is not None:
        raise HTTPException(status_code=404, detail="文件不存在")
    return obj


@router.get("/files/{file_id}/download")
def download_file(
    file_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
    storage: ObjectStorage = Depends(get_storage),
) -> dict:
    obj = db.get(FileObject, file_id)
    if obj is None or obj.deleted_at is not None:
        raise HTTPException(status_code=404, detail="文件不存在")
    try:
        url = storage.presigned_url(obj.object_key, expires_in=300)
    except StorageError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    audit.record(db, actor=user, action="download_url", entity="file", entity_id=obj.id)
    db.commit()
    return {"url": url, "expires_in": 300, "filename": obj.filename, "sha256": obj.sha256}


@router.delete("/files/{file_id}", status_code=204)
def delete_file(file_id: str, db: Session = Depends(get_db), user: User = Depends(write_user)) -> None:
    obj = db.get(FileObject, file_id)
    if obj is None or obj.deleted_at is not None:
        raise HTTPException(status_code=404, detail="文件不存在")
    obj.deleted_at = utcnow()
    audit.record(db, actor=user, action="soft_delete", entity="file", entity_id=obj.id)
    db.commit()
