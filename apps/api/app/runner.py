"""Agent 运行执行器：由 Worker 调用，也可在测试里直接调用。

状态机：queued -> running -> succeeded | needs_configuration | failed
失败原因必须落库（error + flags），不吞异常、不伪造产出。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .llm import LLMError
from .models import AgentRun, User
from .storage import ObjectStorage
from .units import run_a1, run_a2, run_a3, run_a4, run_a5, run_a6, run_a7, run_a8


class _SystemUser:
    """created_by 缺失时的占位主体，只用于写入 created_by 字段。"""

    id = "system"
    name = "system"
    email = "system@localhost"
    role = "system"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _finish(db: Session, run: AgentRun, status: str, *, error: str = "", flags: list | None = None) -> None:
    run.status = status
    run.finished_at = _now()
    if error:
        run.error = error[:1000]
    if flags:
        run.flags = list(run.flags or []) + flags
    audit.record(
        db,
        actor=None,
        action="agent_run",
        entity="agent_run",
        entity_id=run.id,
        after={"unit": run.unit, "status": status, "artifact": run.draft_artifact_id},
    )
    db.commit()


def execute_run(db: Session, run: AgentRun, storage: ObjectStorage) -> AgentRun:
    """同步执行一次运行；调用方负责提交事务边界。"""
    settings = get_settings()

    if run.status not in {"queued", "running"}:
        return run

    # 参数落库，便于事后审计每次运行实际用了什么档位与上限
    # 允许单次运行显式覆盖档位（校准用）；未覆盖时按单元配置
    run.reasoning_effort = run.reasoning_effort or settings.effort_for(run.unit)
    run.max_completion_tokens = run.max_completion_tokens or settings.max_completion_tokens_for(run.unit)

    if not settings.llm_configured:
        run.model = ""
        run.cost = None
        _finish(
            db,
            run,
            "needs_configuration",
            error="模型未配置：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 缺失，本单元不产出任何内容",
            flags=[
                {
                    "code": "needs_configuration",
                    "message": "模型未配置，未产出任何内容；配置后重试",
                }
            ],
        )
        return run

    user = db.get(User, run.created_by) if run.created_by else None
    actor = user or _SystemUser()

    run.status = "running"
    run.started_at = _now()
    run.model = settings.llm_model
    db.commit()

    kwargs = dict(
        enterprise_id=run.enterprise_id,
        project_id=run.project_id,
        user=actor,  # type: ignore[arg-type]
        run_id=run.id,
    )
    handlers = {
        "A1": run_a1,
        "A2": run_a2,
        "A3": run_a3,
        "A4": run_a4,
        "A5": run_a5,
        "A6": run_a6,
        "A7": run_a7,
        "A8": run_a8,
    }
    handler = handlers.get(run.unit)
    if handler is None:
        _finish(db, run, "failed", error=f"unknown_unit:{run.unit}")
        return run

    extra = dict(
        effort=run.reasoning_effort,
        max_completion_tokens=run.max_completion_tokens,
        **kwargs,
    )
    if run.unit == "A1":
        call = lambda: run_a1(db, storage, file_ids=run.input_refs or [], **extra)  # noqa: E731
    else:
        call = lambda: handler(db, storage, input_refs=run.input_refs or [], **extra)  # noqa: E731

    attempts = max(0, settings.llm_max_retries) + 1
    for attempt in range(1, attempts + 1):
        run.attempt = attempt
        try:
            result = call()
        except LLMError as exc:
            db.rollback()
            run = db.get(AgentRun, run.id)
            if attempt < attempts:
                time.sleep(min(2 ** attempt, 8))
                continue
            code = exc.code or "llm_error"
            _finish(
                db,
                run,
                "failed",
                error=f"llm_error:{code}: {exc}",
                flags=[{"code": code, "message": str(exc)}],
            )
            return run
        except ValueError as exc:
            db.rollback()
            run = db.get(AgentRun, run.id)
            # ValueError 文案形如「code：可读原因」；把原因透给用户，不要只给泛化提示
            raw = str(exc)
            code, _, detail = raw.partition("：")
            _finish(
                db,
                run,
                "failed",
                error=f"input_invalid:{raw}",
                flags=[{"code": code or raw, "message": detail or "输入或产出不满足单元要求，未生成草稿"}],
            )
            return run
        except Exception as exc:  # noqa: BLE001 - 失败必须落库
            db.rollback()
            run = db.get(AgentRun, run.id)
            _finish(
                db,
                run,
                "failed",
                error=f"{type(exc).__name__}: {exc}"[:500],
                flags=[{"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"[:300]}],
            )
            return run

        meta = result.meta or {}
        usage = meta.get("usage") or {}
        run.draft_artifact_id = result.artifact.id
        run.evidence_refs = result.evidence_refs
        run.authorization_status = result.authorization_status
        run.flags = list(run.flags or []) + list(result.flags)
        run.model = meta.get("model") or settings.llm_model
        run.reasoning_effort = meta.get("reasoning_effort") or run.reasoning_effort
        run.max_completion_tokens = int(meta.get("max_completion_tokens") or run.max_completion_tokens or 0)
        run.finish_reason = meta.get("finish_reason") or ""
        run.usage = usage
        run.duration_ms = int(meta.get("duration_ms") or 0)
        run.quote_hit_rate = meta.get("quote_hit_rate")
        run.dropped_quote_count = int(meta.get("dropped_quote_not_found") or 0)
        run.pending_evidence_count = int(meta.get("pending_evidence_count") or 0)
        run.retry_count = int(meta.get("parse_retries") or 0)
        run.cost = {
            "model": run.model,
            "reasoning_effort": run.reasoning_effort,
            "finish_reason": run.finish_reason,
            "max_completion_tokens": run.max_completion_tokens,
            "usage": usage,
            "duration_ms": run.duration_ms,
            "quote_hit_rate": run.quote_hit_rate,
            "dropped_quote_not_found": run.dropped_quote_count,
            "pending_evidence": run.pending_evidence_count,
            "parse_retries": run.retry_count,
            "requests": meta.get("requests"),
            "truncation_bump": bool(meta.get("truncation_bump")),
            "cost": meta.get("cost"),
            "note": "成本为按公开单价估算，以账单为准；usage 缺失即未知，不编造",
        }
        _finish(db, run, "succeeded")
        return run

    _finish(db, run, "failed", error="retry_exhausted")
    return run
