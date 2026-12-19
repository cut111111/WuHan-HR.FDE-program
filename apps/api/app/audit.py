"""审计日志：关键写操作与状态流转。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .models import AuditLog, User


def record(
    db: Session,
    *,
    actor: User | None,
    action: str,
    entity: str,
    entity_id: str = "",
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    note: str = "",
) -> AuditLog:
    log = AuditLog(
        actor_id=actor.id if actor else None,
        actor_role=actor.role if actor else "",
        action=action,
        entity=entity,
        entity_id=entity_id,
        before=before,
        after=after,
        note=note[:400],
    )
    db.add(log)
    return log
