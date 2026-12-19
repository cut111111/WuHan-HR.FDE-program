"""Agent 运行：POST /agent-runs、查询运行与状态。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..deps import any_user, write_user
from ..llm import LLMError
from ..models import AgentRun, Enterprise, Project, User
from ..schemas import AgentRunCreate, AgentRunOut
from ..storage import ObjectStorage, get_storage
from ..units import run_a1, run_a3, run_a7

router = APIRouter(tags=["agent-runs"])


@router.post("/agent-runs", response_model=AgentRunOut, status_code=201)
def create_run(
    payload: AgentRunCreate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
    storage: ObjectStorage = Depends(get_storage),
) -> AgentRun:
    ent = db.get(Enterprise, payload.enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(status_code=404, detail="企业不存在")
    if payload.project_id:
        proj = db.get(Project, payload.project_id)
        if proj is None or proj.deleted_at is not None:
            raise HTTPException(status_code=404, detail="项目不存在")

    run = AgentRun(
        trace_id=uuid.uuid4().hex,
        enterprise_id=payload.enterprise_id,
        project_id=payload.project_id,
        unit=payload.unit,
        input_refs=payload.input_refs,
        semantic_version=payload.semantic_version,
        gate=payload.gate,
        status="queued",
        created_by=user.id,
    )
    db.add(run)
    db.flush()

    settings = get_settings()
    if not settings.llm_configured:
        run.status = "needs_configuration"
        run.error = "模型未配置：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 缺失，本单元不产出任何内容"
        run.flags = [{"code": "needs_configuration", "message": run.error}]
        run.cost = None
        run.finished_at = datetime.now(timezone.utc)
        audit.record(
            db, actor=user, action="agent_run", entity="agent_run", entity_id=run.id,
            after={"unit": run.unit, "status": run.status},
        )
        db.commit()
        return run

    run.status = "running"
    run.model = settings.llm_model
    run.started_at = datetime.now(timezone.utc)
    db.flush()

    try:
        if payload.unit == "A1":
            result = run_a1(
                db, storage,
                enterprise_id=payload.enterprise_id,
                project_id=payload.project_id,
                file_ids=payload.input_refs,
                user=user,
                run_id=run.id,
            )
        elif payload.unit == "A3":
            result = run_a3(
                db, storage,
                enterprise_id=payload.enterprise_id,
                project_id=payload.project_id,
                input_refs=payload.input_refs,
                user=user,
                run_id=run.id,
            )
        elif payload.unit == "A7":
            result = run_a7(
                db, storage,
                enterprise_id=payload.enterprise_id,
                project_id=payload.project_id,
                input_refs=payload.input_refs,
                user=user,
                run_id=run.id,
            )
        else:  # pragma: no cover - schema 已限定
            raise ValueError("unknown_unit")

        run.status = "succeeded"
        run.draft_artifact_id = result.artifact.id
        run.evidence_refs = result.evidence_refs
        run.authorization_status = result.authorization_status
        run.flags = result.flags
        run.cost = {
            "model": settings.llm_model,
            "cost": None,
            "note": "未接入计费口径，未知即为 null，不编造",
        }
    except ValueError as exc:
        run.status = "failed"
        run.error = f"input_invalid:{exc}"
        run.flags = [{"code": str(exc), "message": "输入或产出不满足单元要求，未生成草稿"}]
    except LLMError as exc:
        run.status = "failed"
        run.error = f"llm_error:{exc}"
        run.flags = [{"code": "llm_error", "message": str(exc)}]
    except Exception as exc:  # noqa: BLE001 - 运行失败要落库，不能静默
        db.rollback()
        run = db.get(AgentRun, run.id)
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"[:500]
        run.flags = [{"code": "internal_error", "message": run.error}]
    finally:
        run.finished_at = datetime.now(timezone.utc)
        audit.record(
            db, actor=user, action="agent_run", entity="agent_run", entity_id=run.id,
            after={"unit": run.unit, "status": run.status, "artifact": run.draft_artifact_id},
        )
        db.commit()

    return run


@router.get("/agent-runs", response_model=list[AgentRunOut])
def list_runs(
    enterprise_id: str | None = None,
    project_id: str | None = None,
    limit: int = Query(default=50, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[AgentRun]:
    stmt = select(AgentRun)
    if enterprise_id:
        stmt = stmt.where(AgentRun.enterprise_id == enterprise_id)
    if project_id:
        stmt = stmt.where(AgentRun.project_id == project_id)
    return list(db.scalars(stmt.order_by(AgentRun.created_at.desc()).limit(limit)))


@router.get("/agent-runs/{run_id}", response_model=AgentRunOut)
def get_run(run_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)) -> AgentRun:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return run
