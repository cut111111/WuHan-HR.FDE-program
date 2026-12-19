"""企业、项目与四张纸聚合详情。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import admin_user, any_user, write_user
from ..models import (
    AgentRun,
    Artifact,
    CapabilityItem,
    CaseCard,
    Enterprise,
    EnterpriseWorksheet,
    EvidenceCard,
    FileObject,
    Project,
    User,
)
from ..schemas import (
    EnterpriseCreate,
    EnterpriseOut,
    EnterpriseUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
)

router = APIRouter(tags=["enterprises"])


def _get_enterprise(db: Session, enterprise_id: str) -> Enterprise:
    ent = db.get(Enterprise, enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(status_code=404, detail="企业不存在")
    return ent


def _get_project(db: Session, project_id: str) -> Project:
    proj = db.get(Project, project_id)
    if proj is None or proj.deleted_at is not None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return proj


@router.get("/enterprises", response_model=list[EnterpriseOut])
def list_enterprises(
    q: str | None = None,
    limit: int = Query(default=100, le=500),
    offset: int = 0,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[Enterprise]:
    stmt = select(Enterprise).where(Enterprise.deleted_at.is_(None))
    if q:
        stmt = stmt.where(Enterprise.name.ilike(f"%{q}%"))
    stmt = stmt.order_by(Enterprise.created_at.desc()).limit(limit).offset(offset)
    return list(db.scalars(stmt))


@router.post("/enterprises", response_model=EnterpriseOut, status_code=201)
def create_enterprise(
    payload: EnterpriseCreate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> Enterprise:
    ent = Enterprise(**payload.model_dump(), created_by=user.id)
    db.add(ent)
    db.flush()
    audit.record(db, actor=user, action="create", entity="enterprise", entity_id=ent.id, after={"name": ent.name})
    db.commit()
    return ent


@router.get("/enterprises/{enterprise_id}", response_model=EnterpriseOut)
def get_enterprise(
    enterprise_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> Enterprise:
    return _get_enterprise(db, enterprise_id)


@router.patch("/enterprises/{enterprise_id}", response_model=EnterpriseOut)
def update_enterprise(
    enterprise_id: str,
    payload: EnterpriseUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> Enterprise:
    ent = _get_enterprise(db, enterprise_id)
    before = {k: getattr(ent, k) for k in payload.model_dump(exclude_unset=True)}
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(ent, k, v)
    audit.record(
        db, actor=user, action="update", entity="enterprise", entity_id=ent.id, before=before,
        after={k: getattr(ent, k) for k in before},
    )
    db.commit()
    return ent


@router.delete("/enterprises/{enterprise_id}", status_code=204)
def delete_enterprise(
    enterprise_id: str, db: Session = Depends(get_db), user: User = Depends(write_user)
) -> None:
    ent = _get_enterprise(db, enterprise_id)
    from ..models import utcnow

    ent.deleted_at = utcnow()
    audit.record(db, actor=user, action="soft_delete", entity="enterprise", entity_id=ent.id)
    db.commit()


# ---------------- projects ----------------
@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    enterprise_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[Project]:
    stmt = select(Project).where(Project.deleted_at.is_(None))
    if enterprise_id:
        stmt = stmt.where(Project.enterprise_id == enterprise_id)
    return list(db.scalars(stmt.order_by(Project.created_at.desc())))


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> Project:
    _get_enterprise(db, payload.enterprise_id)
    proj = Project(**payload.model_dump(), created_by=user.id)
    db.add(proj)
    db.flush()
    audit.record(db, actor=user, action="create", entity="project", entity_id=proj.id, after={"name": proj.name})
    db.commit()
    return proj


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)) -> Project:
    return _get_project(db, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
) -> Project:
    proj = _get_project(db, project_id)
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(proj, k, v)
    audit.record(db, actor=user, action="update", entity="project", entity_id=proj.id)
    db.commit()
    return proj


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(
    project_id: str, db: Session = Depends(get_db), user: User = Depends(write_user)
) -> None:
    from ..models import utcnow

    proj = _get_project(db, project_id)
    proj.deleted_at = utcnow()
    audit.record(db, actor=user, action="soft_delete", entity="project", entity_id=proj.id)
    db.commit()


# ---------------- 聚合详情：四张纸 ----------------
@router.get("/enterprises/{enterprise_id}/detail")
def enterprise_detail(
    enterprise_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)
) -> dict:
    ent = _get_enterprise(db, enterprise_id)

    def papers(model, limit: int = 200):
        stmt = (
            select(model)
            .where(model.enterprise_id == enterprise_id, model.deleted_at.is_(None))
            .order_by(model.created_at.desc())
            .limit(limit)
        )
        return list(db.scalars(stmt))

    projects = list(
        db.scalars(
            select(Project).where(Project.enterprise_id == enterprise_id, Project.deleted_at.is_(None))
        )
    )
    files = list(
        db.scalars(
            select(FileObject).where(
                FileObject.enterprise_id == enterprise_id, FileObject.deleted_at.is_(None)
            )
        )
    )
    runs = list(
        db.scalars(
            select(AgentRun)
            .where(AgentRun.enterprise_id == enterprise_id)
            .order_by(AgentRun.created_at.desc())
            .limit(50)
        )
    )
    artifacts = list(
        db.scalars(
            select(Artifact).where(
                Artifact.enterprise_id == enterprise_id, Artifact.deleted_at.is_(None)
            )
        )
    )
    capabilities = list(
        db.scalars(
            select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None)).limit(200)
        )
    )

    def compact(rows, fields: tuple[str, ...]):
        return [{f: getattr(r, f) for f in fields} for r in rows]

    return {
        "enterprise": EnterpriseOut.model_validate(ent).model_dump(),
        "projects": [ProjectOut.model_validate(p).model_dump() for p in projects],
        "files": compact(files, ("id", "filename", "size_bytes", "sha256", "parse_status", "created_at")),
        "evidence_cards": compact(
            papers(EvidenceCard),
            ("id", "code", "conclusion", "quote", "source_file", "authorization_status", "status", "created_at"),
        ),
        "case_cards": compact(
            papers(CaseCard),
            ("id", "code", "title", "scenario", "authorization_status", "status", "created_at"),
        ),
        "enterprise_worksheets": compact(
            papers(EnterpriseWorksheet),
            ("id", "code", "stage", "blocker", "authorization_status", "status", "created_at"),
        ),
        "capability_items": compact(
            capabilities,
            ("id", "code", "name", "one_liner", "maturity", "status", "version"),
        ),
        "agent_runs": compact(
            runs,
            (
                "id",
                "unit",
                "status",
                "model",
                "draft_artifact_id",
                "authorization_status",
                "flags",
                "error",
                "cost",
                "reasoning_effort",
                "max_completion_tokens",
                "finish_reason",
                "usage",
                "duration_ms",
                "quote_hit_rate",
                "dropped_quote_count",
                "pending_evidence_count",
                "retry_count",
                "created_at",
            ),
        ),
        "artifacts": compact(
            artifacts, ("id", "kind", "title", "status", "authorization_status", "current_version")
        ),
        "counts": {
            "evidence_cards": db.scalar(
                select(func.count()).select_from(EvidenceCard).where(
                    EvidenceCard.enterprise_id == enterprise_id, EvidenceCard.deleted_at.is_(None)
                )
            )
            or 0,
            "case_cards": db.scalar(
                select(func.count()).select_from(CaseCard).where(
                    CaseCard.enterprise_id == enterprise_id, CaseCard.deleted_at.is_(None)
                )
            )
            or 0,
        },
    }
