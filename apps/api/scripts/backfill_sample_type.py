"""一次性回填：按标题/来源字样标记案例卡的 sample_type。

规则：含「合成脱敏」→ synthetic；含「结构样本/synthetic/structural/测试样本」→ structural；其余保持 unknown。
只更新 sample_type=unknown 的记录，可重复执行（幂等）。
"""

from __future__ import annotations

from sqlalchemy import select

from app.casetypes import SAMPLE_MARKERS, is_sample_case
from app.db import SessionLocal
from app.models import CaseCard


def main() -> int:
    db = SessionLocal()
    cards = list(db.scalars(select(CaseCard).where(CaseCard.deleted_at.is_(None))))
    changed = 0
    for card in cards:
        if (card.sample_type or "unknown") != "unknown":
            continue
        if not is_sample_case(card):
            continue
        text = f"{card.title} {card.number_source} {card.baseline_source}"
        card.sample_type = "synthetic" if "合成脱敏" in text else "structural"
        changed += 1
    db.commit()
    rows = db.execute(
        select(CaseCard.sample_type).where(CaseCard.deleted_at.is_(None))
    ).all()
    stat: dict[str, int] = {}
    for (t,) in rows:
        stat[t or "unknown"] = stat.get(t or "unknown", 0) + 1
    print(f"updated={changed} markers={len(SAMPLE_MARKERS)} stat={stat}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
