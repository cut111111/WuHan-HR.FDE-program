"""健康检查：API / PostgreSQL / Redis / RustFS，未接通明确标注。"""

from __future__ import annotations

from datetime import datetime, timezone

import redis
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..storage import ObjectStorage, get_storage

router = APIRouter(tags=["system"])


@router.get("/health")
def health(db: Session = Depends(get_db), storage: ObjectStorage = Depends(get_storage)) -> dict:
    settings = get_settings()
    checks: dict[str, str] = {}

    try:
        db.execute(text("select 1"))
        checks["postgres"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error:{type(exc).__name__}"

    try:
        client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password or None,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        checks["redis"] = "ok" if client.ping() else "error:no_pong"
        client.close()
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error:{type(exc).__name__}"

    checks["object_store"] = storage.health()

    unavailable = [k for k, v in checks.items() if v != "ok"]
    capabilities = {
        "llm": "configured" if settings.llm_configured else "not_configured",
        "presidio": "not_connected",
        "langfuse": "not_connected",
        "litellm": "not_connected",
        "ragflow": "not_connected",
        "funasr": "not_connected",
        "docling": "not_connected",
    }
    return {
        "status": "ok" if not unavailable else "degraded",
        "checks": checks,
        "unavailable": unavailable,
        "capabilities": capabilities,
        "auth_ready": settings.auth_configured,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
