"""A5 排序权重：权重可人工调整并留版本，历史可追溯。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import any_user, write_user
from ..models import RankingWeightVersion, User
from ..schemas import RankingWeightsIn, RankingWeightsOut
from ..units import DEFAULT_WEIGHTS, _norm_weights

router = APIRouter(prefix="/ranking-weights", tags=["ranking"])


@router.get("", response_model=list[RankingWeightsOut])
def list_weights(
    enterprise_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
):
    stmt = select(RankingWeightVersion)
    if enterprise_id:
        stmt = stmt.where(RankingWeightVersion.enterprise_id == enterprise_id)
    return list(db.scalars(stmt.order_by(RankingWeightVersion.created_at.desc()).limit(200)))


@router.get("/effective")
def effective_weights(
    enterprise_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> dict:
    row = db.scalar(
        select(RankingWeightVersion)
        .where(RankingWeightVersion.enterprise_id == enterprise_id)
        .order_by(RankingWeightVersion.version.desc())
        .limit(1)
    )
    if row is None:
        return {"version": 0, "weights": DEFAULT_WEIGHTS}
    return {"version": row.version, "weights": _norm_weights(row.weights)}


@router.post("", response_model=RankingWeightsOut, status_code=201)
def create_weights(
    payload: RankingWeightsIn,
    db: Session = Depends(get_db),
    user: User = Depends(write_user),
):
    weights = _norm_weights(payload.weights)
    if sum(payload.weights.values()) <= 0:
        raise HTTPException(422, detail="权重之和必须大于 0")
    last = db.scalar(
        select(RankingWeightVersion)
        .where(RankingWeightVersion.enterprise_id == payload.enterprise_id)
        .order_by(RankingWeightVersion.version.desc())
        .limit(1)
    )
    row = RankingWeightVersion(
        enterprise_id=payload.enterprise_id,
        project_id=payload.project_id,
        version=(last.version + 1) if last else 1,
        weights=weights,
        note=payload.note,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        actor=user,
        action="ranking_weights_create",
        entity="ranking_weight_version",
        entity_id=row.id,
        after={"version": row.version, "weights": weights, "note": row.note},
    )
    db.commit()
    return row
