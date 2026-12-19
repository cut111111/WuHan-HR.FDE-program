"""门禁：导出前与运行前的硬校验。

原则：宁可拦住，不放过。任何一条不满足都不给客户版导出。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import pii
from .models import Artifact, ArtifactVersion, CaseCard, EvidenceCard

CLIENT_ALLOWED_AUTH = {"client_approved", "public"}


def _reason(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def resolve_evidence(db: Session, refs: list[str], enterprise_id: str) -> tuple[list[EvidenceCard], list[str]]:
    """按 id 或 code 解析证据卡，返回 (命中列表, 缺失引用)。"""
    found: list[EvidenceCard] = []
    missing: list[str] = []
    for ref in refs or []:
        card = db.get(EvidenceCard, ref)
        if card is None:
            card = db.scalar(
                select(EvidenceCard).where(
                    EvidenceCard.code == ref,
                    EvidenceCard.enterprise_id == enterprise_id,
                    EvidenceCard.deleted_at.is_(None),
                )
            )
        if card is None or card.deleted_at is not None:
            missing.append(ref)
        else:
            found.append(card)
    return found, missing


def check_export(
    db: Session,
    artifact: Artifact,
    version: ArtifactVersion,
    audience: str,
) -> list[dict]:
    reasons: list[dict] = []

    if artifact.status != "approved":
        reasons.append(_reason("not_approved", "工件尚未人工确认（approved），不可导出"))

    refs = list(version.evidence_refs or [])
    if not refs:
        reasons.append(_reason("no_evidence", "结论缺少 evidence_refs，无证据不生成"))

    cards, missing = resolve_evidence(db, refs, artifact.enterprise_id)
    if missing:
        reasons.append(
            _reason("evidence_missing", f"引用的证据卡不存在：{', '.join(missing[:5])}")
        )
    not_approved = [c.code or c.id for c in cards if c.status != "approved"]
    if not_approved:
        reasons.append(
            _reason(
                "evidence_not_approved",
                f"引用的证据卡尚未人工确认：{', '.join(not_approved[:5])}",
            )
        )
    no_quote = [c.code or c.id for c in cards if not (c.quote or "").strip()]
    if no_quote:
        reasons.append(_reason("evidence_without_quote", f"证据卡缺原文依据：{', '.join(no_quote[:5])}"))

    if audience == "client":
        if artifact.authorization_status not in CLIENT_ALLOWED_AUTH:
            reasons.append(
                _reason(
                    "unauthorized_case",
                    f"授权状态为 {artifact.authorization_status}，未授权案例不得进入客户版",
                )
            )
        weak = [
            c.code or c.id
            for c in cards
            if c.authorization_status not in CLIENT_ALLOWED_AUTH
        ]
        if weak:
            reasons.append(
                _reason(
                    "unauthorized_evidence",
                    f"证据卡授权不足：{', '.join(weak[:5])}",
                )
            )

        # 案例卡效果数字必须带基线来源，否则不得进入客户版
        if artifact.kind == "A7_case":
            case_id = (version.content_json or {}).get("case_card_id")
            card = db.get(CaseCard, case_id) if case_id else None
            if card is not None and (card.effect_metric or "").strip():
                numbers = {
                    "baseline_value": card.baseline_value,
                    "baseline_source": card.baseline_source,
                    "after_value": card.after_value,
                    "number_source": card.number_source,
                }
                missing_numbers = [k for k, v in numbers.items() if not (v or "").strip()]
                if missing_numbers:
                    reasons.append(
                        _reason(
                            "number_without_source",
                            "效果数字缺少基线或来源（" + "、".join(missing_numbers) + "），不得进入客户版",
                        )
                    )

    findings = pii.scan(version.content_md or "")
    if findings:
        reasons.append(
            _reason(
                "pii_detected",
                "疑似个人信息进入导出内容：" + "、".join(pii.describe(findings)) + "（Presidio 未接通，规则拦截）",
            )
        )

    return reasons


def check_run_input(text: str) -> list[dict]:
    """运行前的轻量检查：疑似个人信息只提示，不阻断内部 draft。"""
    findings = pii.scan(text or "")
    if not findings:
        return []
    return [
        _reason(
            "pii_suspected",
            "上传内容疑似含个人信息：" + "、".join(pii.describe(findings)) + "（仅内部 draft，禁止客户版）",
        )
    ]
