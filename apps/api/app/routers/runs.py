"""Agent 运行：入队（异步）、查询状态、幂等去重。"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import any_user, get_enqueuer, write_user
from ..models import AgentRun, Enterprise, Project, User
from ..schemas import AgentRunCreate, AgentRunOut

router = APIRouter(tags=["agent-runs"])


@router.post("/agent-runs", response_model=AgentRunOut, status_code=201)
def create_run(
    payload: AgentRunCreate,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
    enqueue: Callable[[str, str], bool] = Depends(get_enqueuer),
) -> AgentRun:
    """创建运行并入队。请求带 idempotency_key 时，同企业 + 同 unit + 同 key 只生成一次。"""
    ent = db.get(Enterprise, payload.enterprise_id)
    if ent is None or ent.deleted_at is not None:
        raise HTTPException(status_code=404, detail="企业不存在")
    if payload.project_id:
        proj = db.get(Project, payload.project_id)
        if proj is None or proj.deleted_at is not None:
            raise HTTPException(status_code=404, detail="项目不存在")

    key = (payload.idempotency_key or "").strip()
    if key:
        existing = db.scalar(
            select(AgentRun).where(
                AgentRun.enterprise_id == payload.enterprise_id,
                AgentRun.unit == payload.unit,
                AgentRun.idempotency_key == key,
            )
        )
        if existing is not None:
            return existing

    run = AgentRun(
        trace_id=uuid.uuid4().hex,
        enterprise_id=payload.enterprise_id,
        project_id=payload.project_id,
        unit=payload.unit,
        input_refs=payload.input_refs,
        semantic_version=payload.semantic_version,
        gate=payload.gate,
        status="queued",
        idempotency_key=key,
        reasoning_effort=payload.reasoning_effort or "",
        run_kind=payload.run_kind,
        chain_id=payload.chain_id,
        created_by=user.id,
    )
    db.add(run)
    db.flush()
    audit.record(
        db,
        actor=user,
        action="agent_run_enqueue",
        entity="agent_run",
        entity_id=run.id,
        after={"unit": run.unit, "idempotency_key": key or None},
    )
    db.commit()

    if not enqueue(run.id, run.trace_id):
        run.status = "failed"
        run.error = "queue_unavailable"
        run.flags = [{"code": "queue_unavailable", "message": "Redis 队列不可用，任务未入队"}]
        audit.record(
            db, actor=user, action="agent_run", entity="agent_run", entity_id=run.id,
            after={"status": run.status},
        )
        db.commit()
        raise HTTPException(status_code=503, detail="任务队列不可用，运行未开始")

    return run


@router.get("/agent-runs", response_model=list[AgentRunOut])
def list_runs(
    enterprise_id: str | None = None,
    project_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> list[AgentRun]:
    stmt = select(AgentRun)
    if enterprise_id:
        stmt = stmt.where(AgentRun.enterprise_id == enterprise_id)
    if project_id:
        stmt = stmt.where(AgentRun.project_id == project_id)
    if status:
        stmt = stmt.where(AgentRun.status == status)
    return list(db.scalars(stmt.order_by(AgentRun.created_at.desc()).limit(limit)))


@router.get("/agent-runs/{run_id}", response_model=AgentRunOut)
def get_run(run_id: str, db: Session = Depends(get_db), user: User = Depends(any_user)) -> AgentRun:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return run
