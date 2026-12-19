"""工件版本、人工确认/驳回、Markdown 导出与审计日志。"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, gates
from ..db import get_db
from ..deps import admin_user, any_user, review_user, write_user
from ..models import (
    Approval,
    Artifact,
    ArtifactVersion,
    AuditLog,
    CaseCard,
    Enterprise,
    ExportRecord,
    User,
)
from ..schemas import (
    ApprovalIn,
    ArtifactCreate,
    ArtifactOut,
    ArtifactVersionOut,
    AuditLogOut,
    ExportOut,
    ExportRecordOut,
)

router = APIRouter(tags=["artifacts"])

_INTERNAL_BLOCK = re.compile(
    r"<!--\s*internal-only:start\s*-->.*?<!--\s*internal-only:end\s*-->", re.S
)


def _strip_internal_blocks(md: str) -> str:
    """客户版导出剔除内部备注块（含真实原因与门禁码），并压掉多余空行。"""
    cleaned = _INTERNAL_BLOCK.sub("", md)
    return re.sub(r"\n{3,}", "\n\n", cleaned).rstrip() + "\n"


def _get_artifact(db: Session, artifact_id: str) -> Artifact:
    art = db.get(Artifact, artifact_id)
    if art is None or art.deleted_at is not None:
        raise HTTPException(status_code=404, detail="工件不存在")
    return art


def _current_version(db: Session, art: Artifact) -> ArtifactVersion:
    ver = db.scalar(
        select(ArtifactVersion)
        .where(ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version)
        .order_by(ArtifactVersion.created_at.desc())
    )
    if ver is None:
        raise HTTPException(status_code=500, detail="工件缺少版本记录")
    return ver


@router.get("/artifacts", response_model=list[ArtifactOut])
def list_artifacts(
    enterprise_id: str | None = None,
    project_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[Artifact]:
    stmt = select(Artifact).where(Artifact.deleted_at.is_(None))
    if enterprise_id:
        stmt = stmt.where(Artifact.enterprise_id == enterprise_id)
    if project_id:
        stmt = stmt.where(Artifact.project_id == project_id)
    if kind:
        stmt = stmt.where(Artifact.kind == kind)
    if status:
        stmt = stmt.where(Artifact.status == status)
    return list(db.scalars(stmt.order_by(Artifact.created_at.desc()).limit(200)))


@router.post("/artifacts", response_model=ArtifactOut, status_code=201)
def create_artifact(
    payload: ArtifactCreate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> Artifact:
    """人工撰写草稿：不调用模型，仅登记人写内容，仍为 draft。

    人工工件同样要能被门禁核验：`content_json` 不接受任意注入，
    只接受显式且已校验的关联字段（case_card_id / case_refs），避免用 manual 绕过校验。
    """
    ent = db.get(Enterprise, payload.enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(status_code=404, detail="企业不存在")

    content_json: dict = {"source": "manual"}

    if payload.case_card_id:
        case = db.get(CaseCard, payload.case_card_id)
        if case is None or case.deleted_at is not None:
            raise HTTPException(status_code=422, detail="case_card_id 不存在")
        if case.enterprise_id != ent.id:
            raise HTTPException(status_code=422, detail="case_card_id 不属于该企业")
        content_json["case_card_id"] = case.id

    if payload.case_refs:
        resolved: list[str] = []
        for ref in payload.case_refs:
            case = db.get(CaseCard, ref) or db.scalar(
                select(CaseCard).where(
                    CaseCard.code == ref,
                    CaseCard.enterprise_id == ent.id,
                    CaseCard.deleted_at.is_(None),
                )
            )
            if case is None or case.deleted_at is not None:
                raise HTTPException(status_code=422, detail=f"case_ref 不存在：{ref}")
            if case.enterprise_id != ent.id:
                raise HTTPException(status_code=422, detail=f"case_ref 不属于该企业：{ref}")
            resolved.append(case.code or case.id)
        content_json["case_refs"] = resolved

    art = Artifact(
        enterprise_id=payload.enterprise_id,
        project_id=payload.project_id,
        kind=payload.kind,
        title=payload.title,
        status="draft",
        current_version=1,
        authorization_status=payload.authorization_status,
        created_by=user.id,
    )
    db.add(art)
    db.flush()
    db.add(
        ArtifactVersion(
            artifact_id=art.id,
            version=1,
            content_md=payload.content_md,
            content_json=content_json,
            evidence_refs=payload.evidence_refs,
            created_by=user.id,
        )
    )
    audit.record(db, actor=user, action="create", entity="artifact", entity_id=art.id, after={"title": art.title})
    db.commit()
    return art


@router.get("/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> dict:
    art = _get_artifact(db, artifact_id)
    ver = _current_version(db, art)
    return {
        "artifact": ArtifactOut.model_validate(art).model_dump(),
        "version": ArtifactVersionOut.model_validate(ver).model_dump(),
    }


@router.get("/artifacts/{artifact_id}/versions", response_model=list[ArtifactVersionOut])
def list_versions(
    artifact_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> list[ArtifactVersion]:
    _get_artifact(db, artifact_id)
    return list(
        db.scalars(
            select(ArtifactVersion)
            .where(ArtifactVersion.artifact_id == artifact_id)
            .order_by(ArtifactVersion.version.desc())
        )
    )


@router.get("/artifacts/{artifact_id}/versions/{version}", response_model=ArtifactVersionOut)
def get_version(
    artifact_id: str, version: int, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> ArtifactVersion:
    ver = db.scalar(
        select(ArtifactVersion).where(
            ArtifactVersion.artifact_id == artifact_id, ArtifactVersion.version == version
        )
    )
    if ver is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    return ver


@router.post("/artifacts/{artifact_id}/approvals", response_model=ArtifactOut)
def approve_or_reject(
    artifact_id: str,
    payload: ApprovalIn,
    db: Session = Depends(get_db),
    user: User = Depends(review_user),
) -> Artifact:
    art = _get_artifact(db, artifact_id)
    if art.status == "approved":
        raise HTTPException(status_code=409, detail="该工件已确认，不可重复审核")
    if payload.action == "reject" and not payload.reason.strip():
        raise HTTPException(status_code=422, detail="驳回必须写明原因")

    if payload.action == "approve":
        if art.status not in {"draft", "in_review"}:
            raise HTTPException(status_code=409, detail=f"当前状态 {art.status} 不可确认")
        art.status = "approved"
    else:
        art.status = "rejected"

    db.add(
        Approval(
            artifact_id=art.id,
            artifact_version=art.current_version,
            action=payload.action,
            actor_id=user.id,
            actor_role=user.role,
            reason=payload.reason,
        )
    )
    audit.record(
        db, actor=user, action=f"artifact_{payload.action}", entity="artifact",
        entity_id=art.id, after={"status": art.status}, note=payload.reason,
    )
    db.commit()
    return art


@router.post("/artifacts/{artifact_id}/export", response_model=ExportOut)
def export_markdown(
    artifact_id: str,
    audience: str = Query(default="internal", pattern="^(internal|client)$"),
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> ExportOut:
    art = _get_artifact(db, artifact_id)
    ver = _current_version(db, art)

    reasons = gates.check_export(db, art, ver, audience)
    blocking = [r for r in reasons if audience == "client" or r.get("severity", "block") == "block"]
    warnings = [r for r in reasons if r not in blocking]

    if blocking:
        db.add(
            ExportRecord(
                enterprise_id=art.enterprise_id,
                artifact_id=art.id,
                artifact_kind=art.kind,
                artifact_version=art.current_version,
                audience=audience,
                result="blocked",
                gate_codes=[r["code"] for r in reasons],
                file_sha256="",
                filename="",
                actor_id=user.id,
                actor_role=user.role,
            )
        )
        audit.record(
            db, actor=user, action="export_blocked", entity="artifact", entity_id=art.id,
            after={"codes": [r["code"] for r in reasons]}, note=audience,
        )
        db.commit()
        raise HTTPException(
            status_code=409,
            detail={"code": "export_blocked", "audience": audience, "reasons": reasons},
        )

    header = "\n".join(
        [
            f"<!-- exported_at: {datetime.now(timezone.utc).isoformat()} -->",
            f"<!-- artifact: {art.id} v{art.current_version} audience: {audience} -->",
            "",
        ]
    )
    markdown = header + (_strip_internal_blocks(ver.content_md or "") if audience == "client" else (ver.content_md or ""))
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    filename = f"{art.kind}-{art.id[:8]}-v{art.current_version}.md"
    db.add(
        ExportRecord(
            enterprise_id=art.enterprise_id,
            artifact_id=art.id,
            artifact_kind=art.kind,
            artifact_version=art.current_version,
            audience=audience,
            result="ok",
            gate_codes=[r["code"] for r in warnings],
            file_sha256=digest,
            filename=filename,
            actor_id=user.id,
            actor_role=user.role,
        )
    )
    audit.record(
        db, actor=user, action="export", entity="artifact", entity_id=art.id,
        after={"audience": audience, "sha256": digest, "warnings": [r["code"] for r in warnings]},
        note=audience,
    )
    db.commit()
    return ExportOut(
        artifact_id=art.id,
        version=art.current_version,
        audience=audience,
        filename=filename,
        markdown=markdown,
        warnings=warnings,
    )


@router.get("/exports", response_model=list[ExportRecordOut])
def list_exports(
    enterprise_id: str | None = None,
    artifact_id: str | None = None,
    result: str | None = None,
    limit: int = Query(default=100, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[ExportRecord]:
    stmt = select(ExportRecord)
    if enterprise_id:
        stmt = stmt.where(ExportRecord.enterprise_id == enterprise_id)
    if artifact_id:
        stmt = stmt.where(ExportRecord.artifact_id == artifact_id)
    if result:
        stmt = stmt.where(ExportRecord.result == result)
    return list(db.scalars(stmt.order_by(ExportRecord.created_at.desc()).limit(limit)))


@router.get("/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    entity: str | None = None,
    limit: int = Query(default=100, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(admin_user),
) -> list[AuditLog]:
    stmt = select(AuditLog)
    if entity:
        stmt = stmt.where(AuditLog.entity == entity)
    return list(db.scalars(stmt.order_by(AuditLog.created_at.desc()).limit(limit)))
