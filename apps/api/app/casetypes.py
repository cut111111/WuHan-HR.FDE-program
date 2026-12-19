"""案例卡性质判定：区分真实案例与结构样本 / 合成样本。

红线：synthetic（合成脱敏）与 structural（结构样本）**不得**进入 A6「可引用案例」，
生成层过滤 + 导出门禁双拦；也不得作为真实试点对外引用。
"""

from __future__ import annotations

SAMPLE_TYPES = {"synthetic", "structural"}

# 标题/来源里出现这些字样，即使没填 sample_type 也按样本处理（保守优先）
SAMPLE_MARKERS = (
    "合成脱敏",
    "脱敏结构样本",
    "结构样本",
    "synthetic",
    "structural",
    "测试样本",
)


def is_sample_case(card) -> bool:
    """判断案例卡是否为样本（非真实案例）。保守判定：任一信号命中即为样本。"""
    if card is None:
        return False
    sample_type = (getattr(card, "sample_type", "") or "").strip().lower()
    if sample_type in SAMPLE_TYPES:
        return True
    text = " ".join(
        str(getattr(card, f, "") or "")
        for f in ("code", "title", "number_source", "baseline_source", "scenario")
    ).lower()
    return any(m.lower() in text for m in SAMPLE_MARKERS)


def partition_cases(cards) -> tuple[list, list]:
    """拆成 (可用于引用的真实案例, 被排除的样本)。"""
    real, sample = [], []
    for c in cards:
        (sample if is_sample_case(c) else real).append(c)
    return real, sample
