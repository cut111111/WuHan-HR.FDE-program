"""运行评测台账：按 unit / model / effort / semantic_version 汇总，并导出 CSV。

成本按 `.env` 的公开价估算，一律标注“估算，以账单为准”；usage 缺失记未知，不编造。
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..deps import any_user
from ..llm import estimate_cost
from ..models import AgentRun, User
from ..schemas import EvaluationRow, EvaluationSummary, RunReviewIn

router = APIRouter(tags=["evaluations"])

COST_NOTE = "估算，以账单为准"


def _usages(runs: list[AgentRun]) -> dict:
    """汇总 usage；任一缺失即视为未知（None），不拿部分数据冒充总量。"""
    keys = ("input_tokens", "cached_tokens", "output_tokens")
    aliases = {"cached_tokens": "cached_input_tokens"}
    total: dict[str, int | None] = {}
    for k in keys:
        alt = aliases.get(k, k)
        vals = [((r.usage or {}).get(k) if k in (r.usage or {}) else (r.usage or {}).get(alt)) for r in runs]
        total[k] = None if not vals or any(v is None for v in vals) else sum(int(v) for v in vals)
    return {"usage": total, "cost": estimate_cost(total)}


def _rows(db: Session) -> list[EvaluationRow]:
    runs = list(db.scalars(select(AgentRun).order_by(AgentRun.created_at.desc()).limit(5000)))
    groups: dict[tuple, list[AgentRun]] = defaultdict(list)
    for r in runs:
        groups[
            (
                r.unit,
                r.model or "unknown",
                r.reasoning_effort or "unknown",
                r.semantic_version or "",
            )
        ].append(r)

    out: list[EvaluationRow] = []
    for (unit, model, effort, semver), items in sorted(groups.items()):
        ok = [r for r in items if r.status == "succeeded"]
        hits = [r.quote_hit_rate for r in items if r.quote_hit_rate is not None]
        durations = [r.duration_ms for r in items if (r.duration_ms or 0) > 0]
        money = _usages(items)
        notes = [r.manual_review_note for r in items if (r.manual_review_note or "").strip()]
        out.append(
            EvaluationRow(
                unit=unit,
                model=model,
                reasoning_effort=effort,
                semantic_version=semver,
                runs=len(items),
                succeeded=len(ok),
                success_rate=round(len(ok) / len(items), 3) if items else 0.0,
                avg_quote_hit_rate=round(sum(hits) / len(hits), 3) if hits else None,
                dropped_total=sum(int(r.dropped_quote_count or 0) for r in items),
                pending_total=sum(int(r.pending_evidence_count or 0) for r in items),
                avg_duration_ms=int(sum(durations) / len(durations)) if durations else 0,
                input_tokens=money["usage"]["input_tokens"],
                cached_tokens=money["usage"]["cached_tokens"],
                output_tokens=money["usage"]["output_tokens"],
                estimated_cost_cny=money["cost"]["amount"] if money["cost"] else None,
                manual_reviews=len(notes),
                manual_notes=notes[:5],
            )
        )
    return out


@router.get("/evaluations/summary", response_model=EvaluationSummary)
def summary(db: Session = Depends(get_db), user: User = Depends(any_user)) -> EvaluationSummary:
    settings = get_settings()
    rows = _rows(db)
    total = sum(r.runs for r in rows)
    ok = sum(r.succeeded for r in rows)
    return EvaluationSummary(
        rows=rows,
        total_runs=total,
        succeeded_runs=ok,
        m4_eval_min_runs=settings.m4_eval_min_runs,
        m4_hint=ok >= settings.m4_eval_min_runs,
        price_label=settings.llm_price_label,
        note=f"成本按 {settings.llm_price_label} {COST_NOTE}；usage 缺失记为未知。",
    )


@router.get("/evaluations/summary.csv")
def summary_csv(db: Session = Depends(get_db), user: User = Depends(any_user)) -> Response:
    settings = get_settings()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "unit",
            "model",
            "reasoning_effort",
            "semantic_version",
            "runs",
            "succeeded",
            "success_rate",
            "avg_quote_hit_rate",
            "dropped_total",
            "pending_total",
            "avg_duration_ms",
            "input_tokens",
            "cached_tokens",
            "output_tokens",
            "estimated_cost_cny",
            "manual_reviews",
            "manual_notes",
            "cost_note",
        ]
    )
    for r in _rows(db):
        writer.writerow(
            [
                r.unit,
                r.model,
                r.reasoning_effort,
                r.semantic_version,
                r.runs,
                r.succeeded,
                r.success_rate,
                "" if r.avg_quote_hit_rate is None else r.avg_quote_hit_rate,
                r.dropped_total,
                r.pending_total,
                r.avg_duration_ms,
                "未知" if r.input_tokens is None else r.input_tokens,
                "未知" if r.cached_tokens is None else r.cached_tokens,
                "未知" if r.output_tokens is None else r.output_tokens,
                "未知" if r.estimated_cost_cny is None else r.estimated_cost_cny,
                r.manual_reviews,
                " | ".join(r.manual_notes),
                f"{settings.llm_price_label} {COST_NOTE}",
            ]
        )
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agent-evaluations.csv"'},
    )


@router.post("/agent-runs/{run_id}/review")
def review(
    run_id: str,
    payload: RunReviewIn,
    db: Session = Depends(get_db),
    user: User = Depends(any_user),
) -> dict:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(404, detail="run_not_found")
    run.manual_review_note = payload.note.strip()[:500]
    audit.record(
        db,
        actor=user,
        action="agent_run_review",
        entity="agent_run",
        entity_id=run.id,
        after={"manual_review_note": run.manual_review_note},
    )
    db.commit()
    return {"id": run.id, "manual_review_note": run.manual_review_note}
