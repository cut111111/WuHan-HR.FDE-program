"""A1 抽取结果的纯逻辑校验：供 Prompt 双样本守卫与测试复用（不调用网络）。

双样本守卫规则（见 AGENTS.md）：
任何 Prompt / semantic_version 改动，必须同时跑「校准样本」与「冒烟样本」，
两者都通过（卡数 ≥1、引用逐字命中、无推测卡）才允许提交。
"""

from __future__ import annotations

SPECULATION_MARKERS = ("推测", "假设", "可能", "也许", "访谈人判断", "我猜")


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def evaluate_cards(data: dict | None, source_text: str) -> dict:
    """校验模型产出的证据卡：逐字命中 + 推测排除 + 命中率。"""
    source = _norm(source_text)
    cards = (data or {}).get("cards") if isinstance(data, dict) else None
    cards = cards or []

    kept: list[dict] = []
    dropped_not_found: list[str] = []
    speculative: list[str] = []
    quotes_total = 0

    for card in cards:
        quote = str(card.get("quote", "")).strip()
        conclusion = str(card.get("conclusion", "")).strip()
        if not quote:
            dropped_not_found.append(conclusion)
            continue
        quotes_total += 1
        if _norm(quote) not in source:
            dropped_not_found.append(quote[:60])
            continue
        if any(m in quote for m in SPECULATION_MARKERS):
            speculative.append(quote[:60])
            continue
        kept.append(card)

    hit_rate = round((len(kept) + len(speculative)) / quotes_total, 3) if quotes_total else 0.0
    return {
        "cards": len(cards),
        "kept": len(kept),
        "dropped_not_found": dropped_not_found,
        "speculative": speculative,
        "quote_hit_rate": round(len(kept) / quotes_total, 3) if quotes_total else 0.0,
        "verbatim_rate": hit_rate,
    }


def guard_passed(result: dict) -> bool:
    """双样本守卫的单样本判定：至少 1 张卡、无捏造引用、无推测卡。"""
    return bool(result.get("kept")) and not result.get("dropped_not_found") and not result.get("speculative")
