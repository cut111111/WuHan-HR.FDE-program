"""门禁：导出前与运行前的硬校验。

原则：宁可拦住，不放过。任何一条不满足都不给客户版导出。
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import pii
from .casetypes import SAMPLE_MARKERS, is_sample_case
from .models import Artifact, ArtifactVersion, CapabilityItem, CaseCard, EvidenceCard

CLIENT_ALLOWED_AUTH = {"client_approved", "public"}

REFERENCE_HEADING = "可引用案例"


def _sample_case_hits(db: Session, artifact: Artifact, version: ArtifactVersion) -> list[str]:
    """结构/合成样本进入「可引用案例」即拦。

    两条来源：
    1) content_json 里引用的案例卡是样本（case_refs / case_card_id / basis.case_card_ids）；
    2) 「可引用案例」小节正文出现样本标识字样（防模型改写绕过 case_refs）。
    """
    if artifact.kind not in {"A6_package", "A7_case", "A8_leads"}:
        return []
    data = version.content_json or {}
    refs: list[str] = []
    refs.extend(str(x) for x in (data.get("case_refs") or []))
    if data.get("case_card_id"):
        refs.append(str(data["case_card_id"]))
    refs.extend(str(x) for x in ((data.get("basis") or {}).get("case_card_ids") or []))
    refs = [r for r in refs if r.strip()]

    hits: list[str] = []
    if refs:
        cards = list(
            db.scalars(
                select(CaseCard).where(
                    CaseCard.deleted_at.is_(None),
                    (CaseCard.code.in_(refs)) | (CaseCard.id.in_(refs)),
                )
            )
        )
        for card in cards:
            if is_sample_case(card):
                hits.append(card.code or card.title or card.id)

    section = _reference_section(version.content_md or "")
    if section:
        for marker in SAMPLE_MARKERS:
            if marker and marker in section:
                hits.append(f"正文含样本标识「{marker}」")
                break
    return sorted(set(hits))


def _reference_section(md: str) -> str:
    """取出「可引用案例」小节正文（到下一个二级标题为止）。"""
    lines = md.splitlines()
    collected: list[str] = []
    inside = False
    for line in lines:
        if line.strip().startswith("## "):
            if inside:
                break
            inside = REFERENCE_HEADING in line
            continue
        if inside:
            collected.append(line)
    return "\n".join(collected).strip()


def _reason(code: str, message: str, severity: str = "block") -> dict:
    """severity: block=内外都拦；client_only=客户版拦、内部版仅标记。"""
    return {"code": code, "message": message, "severity": severity}


def _forbidden_phrases(db: Session) -> list[str]:
    out: list[str] = []
    for cap in db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None))):
        out.extend([str(p).strip() for p in (cap.forbidden_phrases or []) if str(p).strip()])
    return out


STALE_KEYS = (
    ("source_scenario_artifact", "source_scenario_version"),
    ("source_ranking_artifact", "source_ranking_version"),
    ("source_summary_artifact", "source_summary_version"),
)


def _stale_sources(db: Session, version: ArtifactVersion) -> list[str]:
    """下游工件引用的上游版本落后于上游当前版本时，返回陈旧的上游工件标识。"""
    body = version.content_json or {}
    stale: list[str] = []
    for id_key, ver_key in STALE_KEYS:
        source_id = body.get(id_key)
        used_version = body.get(ver_key)
        if not source_id or used_version is None:
            continue
        source = db.get(Artifact, source_id)
        if source is None or source.deleted_at is not None:
            stale.append(f"{id_key}:missing")
            continue
        if int(used_version) != int(source.current_version):
            stale.append(f"{id_key}:v{used_version}->v{source.current_version}")
    return stale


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
    is_a8 = artifact.kind == "A8_leads"

    if is_a8:
        # A8 以能力台账 + 已授权案例为基，不引入证据卡，用 basis 替代 no_evidence 校验
        basis = (version.content_json or {}).get("basis") or {}
        cap_ids = [str(x) for x in (basis.get("capability_ids") or []) if str(x).strip()]
        case_ids = [str(x) for x in (basis.get("case_card_ids") or []) if str(x).strip()]
        if not cap_ids:
            reasons.append(_reason("no_basis", "线索匹配缺少能力台账依据（basis.capability_ids），不可导出"))
        else:
            known = {
                (c.code or c.id)
                for c in db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None)))
            }
            unknown = [x for x in cap_ids if x not in known]
            if unknown:
                reasons.append(
                    _reason("capability_missing", f"引用的能力台账不存在：{', '.join(unknown[:5])}")
                )
        for lead in (version.content_json or {}).get("leads", []) or []:
            if "人工跟进" not in str(lead.get("next_action", "")):
                reasons.append(
                    _reason("auto_outreach_blocked", "线索匹配出现自动触达动作，已拦截（只允许人工跟进）")
                )
                break
        if audience == "client" and case_ids:
            approved_cases = {
                (c.code or c.id)
                for c in db.scalars(
                    select(CaseCard).where(
                        CaseCard.deleted_at.is_(None),
                        CaseCard.authorization_status.in_(CLIENT_ALLOWED_AUTH),
                    )
                )
            }
            blocked = [x for x in case_ids if x not in approved_cases]
            if blocked:
                reasons.append(
                    _reason("unauthorized_case", f"未授权案例不得进入客户版：{', '.join(blocked[:5])}")
                )
    elif not refs:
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

    # 案例卡效果数字必须带基线来源：客户版硬拦，内部版放行但打标记（故不放在 client 分支内）
    if artifact.kind == "A7_case":
        case_id = (version.content_json or {}).get("case_card_id")
        card = db.get(CaseCard, case_id) if case_id else None
        if card is None:
            reasons.append(
                _reason(
                    "number_without_source",
                    "案例工件未关联 case_card_id，无法核对基线来源，不得进入客户版",
                    severity="client_only",
                )
            )
        elif (card.effect_metric or "").strip():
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
                        "效果数字缺少基线或来源（"
                        + "、".join(missing_numbers)
                        + "），不得进入客户版",
                        severity="client_only",
                    )
                )

    # 结构样本 / 合成样本不得进入「可引用案例」：生成层已过滤，这里再兜一次（内部版也拦）
    sample_hits = _sample_case_hits(db, artifact, version)
    if sample_hits:
        reasons.append(
            _reason(
                "sample_case_in_referencable",
                "合成/结构样本不得作为可引用案例：" + "、".join(sample_hits[:5]),
            )
        )

    # 禁用语：能力台账里明确不许说的话，出现即硬拦（内部版、客户版都拦）
    text_all = (version.content_md or "") + "\n" + json.dumps(version.content_json or {}, ensure_ascii=False)
    hits = [p for p in _forbidden_phrases(db) if p in text_all]
    if hits:
        reasons.append(_reason("forbidden_phrase", "命中能力台账禁用语，禁止导出：" + "、".join(hits[:5])))

    # 上游版本陈旧：下游引用的上游工件已有更新版本，客户版直接拦截（授权撤销无豁免）
    stale = _stale_sources(db, version)
    if stale and audience == "client":
        reasons.append(
            _reason(
                "stale_upstream",
                "下游引用的上游工件已有新版本，请重跑后再导出客户版：" + "、".join(stale[:5]),
            )
        )

    # A6 方案包：客户版必须逐条复核案例授权，授权被撤销即拦截，不给任何豁免
    if audience == "client" and artifact.kind == "A6_package":
        refs = [str(x) for x in ((version.content_json or {}).get("case_refs") or [])]
        if refs:
            ok_cases = {
                (c.code or c.id)
                for c in db.scalars(
                    select(CaseCard).where(
                        CaseCard.deleted_at.is_(None),
                        CaseCard.authorization_status.in_(CLIENT_ALLOWED_AUTH),
                    )
                )
            }
            revoked = [r for r in refs if r not in ok_cases]
            if revoked:
                reasons.append(
                    _reason("unauthorized_case", f"案例授权已撤销或不足，不得进入客户版：{', '.join(revoked[:5])}")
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
