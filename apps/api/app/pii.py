"""疑似个人信息的轻量规则识别。

注意：Presidio 未接通，这里是**正则白名单之外的黑名单兜底**，只做拦截提示，
不承诺召回率；识别结果不落原文，只落类型与计数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PATTERNS: dict[str, re.Pattern[str]] = {
    # 中国大陆手机号
    "phone": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    # 18 位身份证（含 X 结尾）
    "id_card": re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    # 银行卡/长数字串（16~19 位，避免与身份证重复计一次）
    "bank_card": re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
}


@dataclass(frozen=True)
class PiiFinding:
    kind: str
    count: int

    def as_dict(self) -> dict:
        return {"kind": self.kind, "count": self.count}


def scan(text: str) -> list[PiiFinding]:
    """返回疑似个人信息类型与命中次数（不含原文）。"""
    if not text:
        return []
    findings: list[PiiFinding] = []
    seen_spans: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < e and end > s for s, e in seen_spans)

    # 先识别更具体的类型，避免身份证被银行卡规则吞掉
    for kind in ("id_card", "phone", "email", "bank_card"):
        pattern = PATTERNS[kind]
        count = 0
        for m in pattern.finditer(text):
            if overlaps(m.start(), m.end()):
                continue
            seen_spans.append((m.start(), m.end()))
            count += 1
        if count:
            findings.append(PiiFinding(kind=kind, count=count))
    return findings


def describe(findings: list[PiiFinding]) -> list[str]:
    labels = {"phone": "手机号", "id_card": "身份证号", "email": "邮箱", "bank_card": "长数字串"}
    return [f"{labels.get(f.kind, f.kind)}×{f.count}" for f in findings]
