"""A1~A8 八个 Agent 单元与运行器。

硬约束：
- 先检查模型是否配置，未配置直接抛 NeedsConfiguration，绝不产出内容。
- 所有产出都是 draft，必须人工确认后才可能导出。
- 模型输出必须经过结构校验与引用校验，不通过的部分丢弃并记 flags。
- A1/A2/A3/A4/A5/A6/A7 以证据卡为基；A8 以能力台账 + 已授权案例为基（线索匹配不引入证据卡）。
- 只读 content，reasoning_content 一律不进工件、导出与业务日志。
"""

from __future__ import annotations

import csv
import io
import re
import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import pdftext, pii
from .casetypes import partition_cases
from .config import get_settings
from .llm import LLMClient, LLMError, estimate_cost
from .models import (
    Artifact,
    ArtifactVersion,
    CapabilityItem,
    CaseCard,
    EnterpriseWorksheet,
    EvidenceCard,
    FileObject,
    RankingWeightVersion,
    User,
)
from .storage import ObjectStorage, StorageError

CLIENT_AUTH = {"client_approved", "public"}

SUPPORTED_TEXT = {"txt", "md", "markdown", "csv"}
SUPPORTED_PDF = {"pdf"}
UNSUPPORTED_EXT = {"doc", "docx", "wav", "mp3", "m4a", "mp4", "amr", "flac"}


@dataclass
class UnitResult:
    artifact: Artifact
    evidence_refs: list[str] = field(default_factory=list)
    flags: list[dict] = field(default_factory=list)
    authorization_status: str = "internal_only"
    created_cards: int = 0
    meta: dict = field(default_factory=dict)


def _sum_usage(meta_list: list[dict]) -> dict:
    """把多次调用的 token 数相加；任一次缺字段就保持 None，不补零。"""
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
    total: dict[str, int | None] = {}
    for k in keys:
        vals = [m.get("usage", {}).get(k) for m in meta_list if m]
        if not vals or any(v is None for v in vals):
            total[k] = None
        else:
            total[k] = sum(int(v) for v in vals)
    return total


def _aggregate_meta(metas: list[dict], *, quote_hit_rate: float | None = None) -> dict:
    """汇总一次运行的模型指标；缺失值保持 None/未知。"""
    usage = _sum_usage(metas)
    last = metas[-1] if metas else {}
    return {
        "model": last.get("model") or (metas[0].get("model") if metas else ""),
        "reasoning_effort": last.get("reasoning_effort"),
        "finish_reason": last.get("finish_reason"),
        "usage": usage,
        "duration_ms": sum(int(m.get("duration_ms") or 0) for m in metas),
        "requests": sum(int(m.get("requests") or 0) for m in metas),
        "parse_retries": sum(int(m.get("parse_retries") or 0) for m in metas),
        "max_completion_tokens": last.get("max_completion_tokens"),
        "truncation_bump": any(bool(m.get("truncation_bump")) for m in metas),
        "quote_hit_rate": quote_hit_rate,
        "cost": estimate_cost(usage),
    }


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _create_artifact(
    db: Session,
    *,
    enterprise_id: str,
    project_id: str | None,
    run_id: str | None,
    kind: str,
    title: str,
    content_md: str,
    content_json: dict,
    evidence_refs: list[str],
    authorization_status: str,
    user: User,
) -> Artifact:
    artifact = Artifact(
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind=kind,
        title=title,
        status="draft",
        current_version=1,
        authorization_status=authorization_status,
        created_by=user.id,
    )
    db.add(artifact)
    db.flush()
    db.add(
        ArtifactVersion(
            artifact_id=artifact.id,
            version=1,
            content_md=content_md,
            content_json=content_json,
            evidence_refs=evidence_refs,
            created_by=user.id,
        )
    )
    db.flush()
    return artifact


# ---------------------------------------------------------------- A1
A1_SYSTEM = """你是企业访谈证据卡抽取器。只从给定原文中抽取可核对的事实，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) quote 必须是原文中逐字出现的片段，不得改写、不得拼接、不得翻译。
2) conclusion 只能描述 quote 直接支持的内容，禁止推断、禁止补充原文没有的数字。
3) 每条卡必须保留说话人、来源类型、待确认人。
4) 抽不出可靠证据就返回空数组，不要编造。
5) 只抽取受访者陈述或文件记载的事实；被具体语句标注为“推测/假设/访谈人判断/可能/也许”
   的内容不是客户事实，不得生成证据卡（忽略该句即可，其余句子照常抽取）。
   注意：文件整体注明“脱敏样本/结构样本/示例/虚构”只影响对外使用，不代表其中陈述都是推测，
   仍应按原文逐句抽取；不要因为文件性质说明而把整份文件判为空。
输出格式：{"cards":[{"conclusion":"","quote":"","locator":"","speaker":"","source_type":"","authorization_status":"internal_only","confirmer":"","pending_item":""}]}
authorization_status 只能取 unknown / internal_only / client_confidential / client_approved / public。"""


def _chunks(text: str, limit: int = 6000) -> list[str]:
    paras = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n")]
    out: list[str] = []
    buf = ""
    for p in paras:
        if not p:
            continue
        if len(buf) + len(p) + 2 > limit:
            if buf:
                out.append(buf)
            buf = p[:limit]
        else:
            buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        out.append(buf)
    return out or ([text[:limit]] if text.strip() else [])


def _quote_present(quote: str, source: str) -> bool:
    q = " ".join(quote.split())
    s = " ".join(source.split())
    return bool(q) and q in s


def run_a1(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    file_ids: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    stmt = select(FileObject).where(
        FileObject.enterprise_id == enterprise_id, FileObject.deleted_at.is_(None)
    )
    if file_ids:
        stmt = stmt.where(FileObject.id.in_(file_ids))
    elif project_id:
        stmt = stmt.where(FileObject.project_id == project_id)
    files = list(db.scalars(stmt))

    if not files:
        raise ValueError("no_input_files")

    client = LLMClient()
    flags: list[dict] = []
    created: list[EvidenceCard] = []
    blocks: list[str] = []
    metas: list[dict] = []
    budget = settings.llm_run_budget_seconds
    started = time.monotonic()
    stopped_early = False
    quotes_total = 0
    quotes_matched = 0
    dropped_quote = 0
    truncated = 0
    needs_ocr_files: list[str] = []
    unreadable_files: list[str] = []
    effort = effort or settings.effort_for("A1")
    max_tokens = max_completion_tokens or settings.max_completion_tokens_for("A1")

    for f in files:
        if stopped_early:
            break
        ext = _ext(f.filename)
        segments: list[tuple[str, str, int | None]] = []
        if ext in SUPPORTED_TEXT:
            try:
                raw = storage.get_bytes(f.object_key)
                text = raw.decode("utf-8", errors="replace")
            except (StorageError, UnicodeDecodeError):
                flags.append({"code": "unreadable_file", "message": f"{f.filename}：读取或解码失败"})
                continue
            segments = [(f.filename, text, None)]
        elif ext in SUPPORTED_PDF:
            try:
                raw = storage.get_bytes(f.object_key)
            except StorageError:
                flags.append({"code": "unreadable_file", "message": f"{f.filename}：读取失败"})
                continue
            pdf = pdftext.extract_text(raw, max_pages=get_settings().max_pdf_pages)
            if pdf.status == "needs_ocr":
                # 扫描件不假装解析成功：明确报错，不生成任何证据卡
                needs_ocr_files.append(f.filename)
                flags.append(
                    {
                        "code": "needs_ocr",
                        "message": f"{f.filename}：无文本层（{pdf.reason}），需 OCR 后才能抽取证据",
                    }
                )
                continue
            if pdf.status != "ok":
                code = pdf.code or "corrupt"
                unreadable_files.append(f"{f.filename}：{pdf.reason}")
                flags.append({"code": f"pdf_{code}", "message": f"{f.filename}：{pdf.reason}"})
                continue
            segments = [
                (f"{f.filename}（第 {no} 页）", page_text, no)
                for no, page_text in pdf.pages
                if page_text.strip()
            ]
        else:
            flags.append(
                {
                    "code": "unsupported_format",
                    "message": f"{f.filename}：暂支持 txt/md/csv/pdf，音频与 Office 未接入",
                }
            )
            continue

        for seg_label, seg_text, page_no in segments:
            for idx, chunk in enumerate(_chunks(seg_text)):
                if time.monotonic() - started > budget:
                    flags.append(
                        {
                            "code": "chunk_budget_exceeded",
                            "message": f"超过单次运行 {budget} 秒预算，{seg_label} 后续切片未处理",
                        }
                    )
                    stopped_early = True
                    break
                user_prompt = (
                    f"来源文件：{seg_label}\n"
                    f"企业：{enterprise_id}\n\n===== 原文开始 =====\n{chunk}\n===== 原文结束 =====\n"
                    "请按要求抽取证据卡 JSON。"
                )
                try:
                    data, meta = client.complete_json(
                        A1_SYSTEM,
                        user_prompt,
                        effort=effort,
                        max_completion_tokens=max_tokens,
                    )
                except LLMError as exc:
                    if exc.code == "output_truncated":
                        truncated += 1
                    # 单块失败不拖垮整次运行：记 flag 后继续下一块，已抽到的卡照常保留
                    flags.append(
                        {
                            "code": exc.code or "chunk_failed",
                            "message": f"{seg_label} 第 {idx + 1} 块：{exc}",
                        }
                    )
                    continue
                metas.append(meta)
                for item in (data or {}).get("cards", []) if isinstance(data, dict) else []:
                    quote = str(item.get("quote", "")).strip()
                    conclusion = str(item.get("conclusion", "")).strip()
                    quotes_total += 1
                    if not quote or not conclusion:
                        flags.append({"code": "dropped_empty_field", "message": f"{seg_label}：缺 quote/conclusion"})
                        continue
                    if not _quote_present(quote, seg_text):
                        dropped_quote += 1
                        flags.append(
                            {
                                "code": "dropped_quote_not_found",
                                "message": f"{seg_label}：模型给出的片段未在原文中逐字出现，已丢弃",
                            }
                        )
                        continue
                    quotes_matched += 1
                    auth = str(item.get("authorization_status") or "internal_only")
                    if auth not in {"unknown", "internal_only", "client_confidential", "client_approved", "public"}:
                        auth = "internal_only"
                    locator = str(item.get("locator", "")).strip()[:255]
                    if not locator and page_no:
                        locator = f"第 {page_no} 页"
                    card = EvidenceCard(
                        code="",
                        enterprise_id=enterprise_id,
                        project_id=project_id,
                        file_id=f.id,
                        conclusion=conclusion,
                        quote=quote,
                        quote_locator=locator,
                        speaker=str(item.get("speaker", ""))[:120],
                        source_type=str(item.get("source_type", ""))[:60],
                        source_file=f.filename,
                        authorization_status=auth,
                        external_use="仅内部",
                        confirmer=str(item.get("confirmer", ""))[:80],
                        pending_item=str(item.get("pending_item", ""))[:500],
                        collector=user.name or user.email,
                        collected_at="",
                        channel="文件上传",
                        evidence_refs=[f.id],
                        status="draft",
                        created_by=user.id,
                    )
                    db.add(card)
                    created.append(card)
                    blocks.append(
                        f"- 结论：{conclusion}\n  - 原文：{quote}\n  - 来源：{f.filename} {card.quote_locator}"
                    )

    if not created:
        if needs_ocr_files and not metas:
            raise ValueError("needs_ocr：文件无文本层（疑似扫描件），需 OCR 后才能抽取证据")
        if unreadable_files and not metas:
            raise ValueError("pdf_unreadable：" + "；".join(unreadable_files))
        if truncated:
            raise LLMError(
                "output_truncated：全部切片输出被截断，未生成任何证据卡",
                code="output_truncated",
            )
        raise ValueError("no_evidence_extracted")

    db.flush()
    for c in created:
        c.code = c.code or f"EV-{c.id[:8]}"

    auth_values = {c.authorization_status for c in created}
    artifact_auth = "client_approved" if auth_values <= CLIENT_AUTH else "internal_only"
    content_md = "# A1 证据卡草稿\n\n> 全部为 draft，需人工逐条确认后才可使用。\n\n" + "\n".join(blocks)
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A1_evidence",
        title="A1 证据卡草稿",
        content_md=content_md,
        content_json={"cards": [c.id for c in created]},
        evidence_refs=[c.id for c in created],
        authorization_status=artifact_auth,
        user=user,
    )
    hit_rate = round(quotes_matched / quotes_total, 4) if quotes_total else None
    meta = _aggregate_meta(metas, quote_hit_rate=hit_rate)
    meta.update(
        {
            "quotes_total": quotes_total,
            "quotes_matched": quotes_matched,
            "dropped_quote_not_found": dropped_quote,
            "chunks": len(metas),
            "truncated_chunks": truncated,
        }
    )
    return UnitResult(
        artifact=artifact,
        evidence_refs=[c.id for c in created],
        flags=flags,
        authorization_status=artifact_auth,
        created_cards=len(created),
        meta=meta,
    )


# ---------------------------------------------------------------- A3
A3_SYSTEM = """你是企业需求摘要撰写器。只能使用给定证据卡，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 每条结论必须挂 evidence_refs，值为给定证据卡的 id。
2) 证据不足的地方写 pending_evidence，并留空，不得补写客户事实、数字、系统名。
3) 不写营销话术，不写无法从证据推出的因果。
输出格式：{"title":"","summary":[{"section":"","point":"","evidence_refs":[""],"confidence":"高|中|低","pending_evidence":false}]}"""


def run_a3(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
    model: str | None = None,
) -> UnitResult:
    if not get_settings().llm_configured:
        raise RuntimeError("needs_configuration")

    stmt = select(EvidenceCard).where(
        EvidenceCard.enterprise_id == enterprise_id,
        EvidenceCard.deleted_at.is_(None),
        EvidenceCard.status.in_(["approved", "in_review"]),
    )
    if input_refs:
        stmt = stmt.where(EvidenceCard.id.in_(input_refs))
    elif project_id:
        stmt = stmt.where(EvidenceCard.project_id == project_id)
    cards = list(db.scalars(stmt))
    if not cards:
        raise ValueError("no_evidence_cards")

    payload = "\n".join(
        f"[{c.id}] 结论：{c.conclusion}\n原文：{c.quote}\n来源：{c.source_file}\n授权：{c.authorization_status}"
        for c in cards
    )
    client = LLMClient(model=model)
    settings = get_settings()
    data, meta = client.complete_json(
        A3_SYSTEM,
        f"企业：{enterprise_id}\n可用证据卡如下：\n{payload}\n\n请生成需求摘要 JSON。",
        effort=effort or settings.effort_for("A3"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A3"),
    )

    valid_ids = {c.id for c in cards}
    flags: list[dict] = []
    rows: list[dict] = []
    for item in (data or {}).get("summary", []) if isinstance(data, dict) else []:
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        pending = bool(item.get("pending_evidence")) or not refs
        if not refs:
            flags.append({"code": "pending_evidence", "message": f"{item.get('section','')}：无证据，保留待补"})
        rows.append(
            {
                "section": str(item.get("section", "")),
                "point": str(item.get("point", "")),
                "evidence_refs": refs,
                "confidence": str(item.get("confidence", "")),
                "pending_evidence": pending,
            }
        )
    if not rows:
        raise ValueError("empty_summary")

    md = ["# A3 需求摘要草稿", "", "> 仅基于已录入证据卡生成；草稿需人工确认。", ""]
    for r in rows:
        tag = "（待补证据）" if r["pending_evidence"] else ""
        refs = "、".join(r["evidence_refs"]) or "无"
        md.append(f"## {r['section'] or '未分类'}{tag}")
        md.append(r["point"])
        md.append(f"- 证据：{refs}")
        md.append("")

    all_refs = sorted({r for row in rows for r in row["evidence_refs"]})
    auth = "client_approved" if cards and all(c.authorization_status in CLIENT_AUTH for c in cards) else "internal_only"
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A3_summary",
        title="A3 需求摘要草稿",
        content_md="\n".join(md),
        content_json={"summary": rows},
        evidence_refs=all_refs,
        authorization_status=auth,
        user=user,
    )
    if any(r["pending_evidence"] for r in rows):
        flags.append({"code": "has_pending_evidence", "message": "摘要中存在待补证据条目"})
    pending_count = sum(1 for r in rows if r["pending_evidence"])
    agg = _aggregate_meta([meta])
    agg["pending_evidence_count"] = pending_count
    return UnitResult(
        artifact=artifact,
        evidence_refs=all_refs,
        flags=flags,
        authorization_status=auth,
        meta=agg,
    )


# ---------------------------------------------------------------- A7
A7_SYSTEM = """你是 FDE 案例卡撰写器。只能基于给定证据卡与能力台账，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 效果数字必须有 baseline_value、baseline_source、after_value、number_source 四项，
   缺任何一项就把数字留空并在 risks 里写明“数字缺少基线来源，需补齐”。
2) 不得把未授权案例写成可对外案例。
3) 不写客户未授权的品牌名与可识别信息。
输出格式：{"title":"","scenario":"","original_process":"","approach":"","human_kept_steps":"","effect_metric":"","baseline_value":"","baseline_source":"","after_value":"","number_source":"","risks":"","capability_ids":[],"evidence_refs":[],"extrapolation":"","exclusions":""}"""


def run_a7(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
    model: str | None = None,
) -> UnitResult:
    if not get_settings().llm_configured:
        raise RuntimeError("needs_configuration")

    stmt = select(EvidenceCard).where(
        EvidenceCard.enterprise_id == enterprise_id,
        EvidenceCard.deleted_at.is_(None),
        EvidenceCard.status.in_(["approved", "in_review"]),
    )
    if input_refs:
        stmt = stmt.where(EvidenceCard.id.in_(input_refs))
    elif project_id:
        stmt = stmt.where(EvidenceCard.project_id == project_id)
    cards = list(db.scalars(stmt))
    if not cards:
        raise ValueError("no_evidence_cards")

    caps = list(
        db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None)))
    )
    cap_txt = "\n".join(
        f"[{c.code or c.id}] {c.name}｜{c.one_liner}｜状态{c.maturity}｜边界{c.boundaries}｜禁用词{'、'.join(c.forbidden_phrases or [])}"
        for c in caps
    ) or "（能力台账为空）"
    ev_txt = "\n".join(
        f"[{c.id}] {c.conclusion}\n原文：{c.quote}\n授权：{c.authorization_status}" for c in cards
    )
    client = LLMClient(model=model)
    settings = get_settings()
    data, meta = client.complete_json(
        A7_SYSTEM,
        f"证据卡：\n{ev_txt}\n\n能力台账：\n{cap_txt}\n\n请生成案例卡 JSON。",
        effort=effort or settings.effort_for("A7"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A7"),
    )

    valid_ids = {c.id for c in cards}
    flags: list[dict] = []
    item = data if isinstance(data, dict) else {}
    refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
    if set(item.get("evidence_refs") or []) - valid_ids:
        flags.append({"code": "dropped_invalid_evidence_refs", "message": "模型引用了不存在的证据卡，已剔除"})

    need_numbers = ["baseline_value", "baseline_source", "after_value", "number_source"]
    present = [k for k in need_numbers if str(item.get(k, "")).strip()]
    if present and len(present) < len(need_numbers):
        flags.append({"code": "missing_baseline_source", "message": "效果数字缺基线/来源，已清空数字"})
        for k in need_numbers:
            item[k] = ""

    auth = (
        "client_approved"
        if cards and all(c.authorization_status in CLIENT_AUTH for c in cards)
        else "internal_only"
    )
    title = str(item.get("title") or "A7 案例卡草稿")

    card = CaseCard(
        code=f"EX-{run_id[:8] if run_id else 'draft'}",
        enterprise_id=enterprise_id,
        project_id=project_id,
        title=title[:200],
        scenario=str(item.get("scenario", ""))[:200],
        original_process=str(item.get("original_process", "")),
        approach=str(item.get("approach", "")),
        human_kept_steps=str(item.get("human_kept_steps", "")),
        effect_metric=str(item.get("effect_metric", ""))[:200],
        baseline_value=str(item.get("baseline_value", ""))[:120],
        baseline_source=str(item.get("baseline_source", "")),
        after_value=str(item.get("after_value", ""))[:120],
        number_source=str(item.get("number_source", "")),
        risks=str(item.get("risks", "")),
        capability_ids=list(item.get("capability_ids") or []),
        evidence_refs=refs,
        authorization_status=auth,
        extrapolation=str(item.get("extrapolation", "")),
        exclusions=str(item.get("exclusions", "")),
        author=user.name or user.email,
        confirmer="",
        status="draft",
        created_by=user.id,
    )
    db.add(card)
    db.flush()

    md = "\n".join(
        [
            f"# {title}",
            "",
            "> A7 案例卡草稿：未授权时只能内部使用，禁止客户版导出。",
            "",
            f"- 场景：{card.scenario}",
            f"- 原流程：{card.original_process}",
            f"- 做法：{card.approach}",
            f"- 保留人工环节：{card.human_kept_steps}",
            f"- 效果指标：{card.effect_metric}",
            f"- 基线：{card.baseline_value}（来源：{card.baseline_source}）",
            f"- 改造后：{card.after_value}（来源：{card.number_source}）",
            f"- 风险：{card.risks}",
            f"- 授权状态：{auth}",
            "",
            "## 证据",
            *[f"- {r}" for r in refs],
        ]
    )
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A7_case",
        title=title,
        content_md=md,
        content_json={"case_card_id": card.id},
        evidence_refs=refs,
        authorization_status=auth,
        user=user,
    )
    return UnitResult(
        artifact=artifact,
        evidence_refs=refs,
        flags=flags,
        authorization_status=auth,
        meta=_aggregate_meta([meta]),
    )


# ================================================================ 公共工具
DEFAULT_WEIGHTS: dict[str, float] = {
    "value": 0.4,
    "feasibility": 0.3,
    "data_readiness": 0.2,
    "risk_control": 0.1,
}

WEIGHT_LABELS = {
    "value": "业务价值",
    "feasibility": "落地可行性",
    "data_readiness": "数据可得性",
    "risk_control": "风险可控度",
}

# 诱导性提问：把结论塞进问题里，属于必须拦截的写法
LEADING_MARKERS = (
    "是不是",
    "难道",
    "显然",
    "已经证明",
    "肯定是",
    "一定是",
    "毫无疑问",
    "众所周知",
    "不正是",
    "难道不是",
)

# 线索表里不允许进入模型的联系类列（个人信息）
CONTACT_HEADERS = (
    "姓名",
    "联系人",
    "手机",
    "电话",
    "邮箱",
    "email",
    "微信",
    "wechat",
    "linkedin",
    "职务",
    "title",
)


def _norm_weights(raw: dict | None) -> dict[str, float]:
    """权重归一化：缺项用默认，非法值剔除，总和归一到 1。"""
    merged = dict(DEFAULT_WEIGHTS)
    for k in DEFAULT_WEIGHTS:
        v = (raw or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            merged[k] = float(v)
    total = sum(merged.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: round(v / total, 4) for k, v in merged.items()}


def _weights_for(db: Session, enterprise_id: str) -> tuple[dict[str, float], int]:
    row = db.scalar(
        select(RankingWeightVersion)
        .where(RankingWeightVersion.enterprise_id == enterprise_id)
        .order_by(RankingWeightVersion.version.desc())
        .limit(1)
    )
    if row is None:
        return dict(DEFAULT_WEIGHTS), 0
    return _norm_weights(row.weights), row.version


def _approved_cards(db: Session, enterprise_id: str, input_refs: list[str]) -> list[EvidenceCard]:
    """下游单元只吃「已人工确认」的证据卡，草稿与待审卡一律不进入。"""
    stmt = select(EvidenceCard).where(
        EvidenceCard.enterprise_id == enterprise_id,
        EvidenceCard.deleted_at.is_(None),
        EvidenceCard.status == "approved",
    )
    if input_refs:
        stmt = stmt.where(EvidenceCard.id.in_(input_refs))
    return list(db.scalars(stmt))


def _latest_artifact(db: Session, enterprise_id: str, kind: str) -> tuple[Artifact, ArtifactVersion] | None:
    art = db.scalar(
        select(Artifact)
        .where(
            Artifact.enterprise_id == enterprise_id,
            Artifact.kind == kind,
            Artifact.status == "approved",
            Artifact.deleted_at.is_(None),
        )
        .order_by(Artifact.created_at.desc())
        .limit(1)
    )
    if art is None:
        return None
    ver = db.scalar(
        select(ArtifactVersion).where(
            ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version
        )
    )
    if ver is None:
        return None
    return art, ver


def _cards_context(cards: list[EvidenceCard]) -> str:
    return "\n".join(
        f"[{c.id}] {c.conclusion}\n原文：{c.quote}\n来源：{c.source_file}\n授权：{c.authorization_status}"
        for c in cards
    )


def _is_client_safe(cards: list[EvidenceCard]) -> bool:
    return bool(cards) and all(c.authorization_status in CLIENT_AUTH for c in cards)


def _leading(text: str) -> bool:
    t = text or ""
    return any(m in t for m in LEADING_MARKERS)


# ================================================================ A2 访谈提纲
A2_SYSTEM = """你是企业访谈提纲撰写器。只基于给定企业底稿、已确认证据卡与待补缺口提问，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 每个问题必须能对应到已给证据卡（evidence_refs 用证据卡 id）或明确缺口（gap 非空）；两者都没有的问题不要输出。
2) 禁止诱导性提问：不得把结论当既定事实塞进问题（如“是不是因为…”“显然…”“已经证明…”），
   应改为开放式、可核查的问法。
3) 不得把推测、假设、访谈人判断写成事实；这类内容只能作为“需要核实”的问题，写进 gap。
4) 每个问题标注：目的 purpose、受访角色 role、预期产出 expected_output。
输出格式：{"title":"","questions":[{"question":"","purpose":"","evidence_refs":[""],"gap":"","role":"","expected_output":""}]}"""


def run_a2(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    cards = _approved_cards(db, enterprise_id, input_refs)
    if not cards:
        raise ValueError("no_evidence_cards")

    worksheet = db.scalar(
        select(EnterpriseWorksheet)
        .where(
            EnterpriseWorksheet.enterprise_id == enterprise_id,
            EnterpriseWorksheet.deleted_at.is_(None),
        )
        .order_by(EnterpriseWorksheet.created_at.desc())
        .limit(1)
    )
    ws_txt = (
        f"阶段：{worksheet.stage}\n卡点：{worksheet.blocker}\n下一步：{worksheet.next_step}\n"
        f"痛点假设：{'；'.join(str(p.get('text', '')) for p in (worksheet.pain_hypotheses or []) if isinstance(p, dict))}"
        if worksheet
        else "（未录入企业底稿）"
    )
    gaps = sorted({c.pending_item.strip() for c in cards if (c.pending_item or "").strip()})
    a3 = _latest_artifact(db, enterprise_id, "A3_summary")
    if a3:
        for row in (a3[1].content_json or {}).get("summary", []):
            if row.get("pending_evidence"):
                gaps.append(f"A3 待补：{row.get('section', '')}")

    data, meta = LLMClient().complete_json(
        A2_SYSTEM,
        f"企业：{enterprise_id}\n\n企业底稿：\n{ws_txt}\n\n证据卡：\n{_cards_context(cards)}\n\n"
        f"已知缺口：\n{chr(10).join(gaps) or '（无）'}\n\n请生成访谈提纲 JSON。",
        effort=effort or settings.effort_for("A2"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A2"),
    )

    valid_ids = {c.id for c in cards}
    flags: list[dict] = []
    rows: list[dict] = []
    dropped_leading = 0
    dropped_nobasis = 0
    for item in (data or {}).get("questions", []) if isinstance(data, dict) else []:
        q = str(item.get("question", "")).strip()
        if not q:
            continue
        if _leading(q):
            dropped_leading += 1
            flags.append({"code": "leading_question_dropped", "message": "问题含诱导性表述，已丢弃"})
            continue
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        gap = str(item.get("gap", "")).strip()
        if not refs and not gap:
            dropped_nobasis += 1
            flags.append({"code": "question_without_basis", "message": "问题既无证据也无缺口，已丢弃"})
            continue
        rows.append(
            {
                "question": q,
                "purpose": str(item.get("purpose", "")).strip(),
                "evidence_refs": refs,
                "gap": gap,
                "role": str(item.get("role", "")).strip(),
                "expected_output": str(item.get("expected_output", "")).strip(),
            }
        )
    if not rows:
        raise ValueError("no_outline_questions")

    md = [
        "# A2 访谈提纲草稿",
        "",
        "> 仅基于已录入证据卡与已知缺口生成；草稿需人工确认。",
        "",
    ]
    for i, r in enumerate(rows, 1):
        md.append(f"## {i}. {r['question']}")
        md.append(f"- 目的：{r['purpose'] or '待补'}")
        md.append(f"- 依据：{('、'.join(r['evidence_refs'])) or '—'}")
        if r["gap"]:
            md.append(f"- 待核实缺口：{r['gap']}")
        md.append(f"- 受访角色：{r['role'] or '待确认'}")
        md.append(f"- 预期产出：{r['expected_output'] or '待确认'}")
        md.append("")

    refed = [c for c in cards if c.id in {x for r in rows for x in r["evidence_refs"]}]
    auth = "client_approved" if _is_client_safe(refed) and not any(r["gap"] for r in rows) else "internal_only"
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A2_outline",
        title="A2 访谈提纲草稿",
        content_md="\n".join(md),
        content_json={
            "questions": rows,
            "dropped_leading": dropped_leading,
            "dropped_without_basis": dropped_nobasis,
        },
        evidence_refs=sorted({x for r in rows for x in r["evidence_refs"]}),
        authorization_status=auth,
        user=user,
    )
    agg = _aggregate_meta([meta])
    agg["pending_evidence_count"] = sum(1 for r in rows if r["gap"])
    return UnitResult(
        artifact=artifact,
        evidence_refs=sorted({x for r in rows for x in r["evidence_refs"]}),
        flags=flags,
        authorization_status=auth,
        meta=agg,
    )


# ================================================================ A4 流程与场景池
A4_SYSTEM = """你是企业流程梳理与 AI 场景池撰写器。只能使用给定证据卡与需求摘要，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 每个流程节点、每个场景都必须挂 evidence_refs（证据卡 id）；没有证据的不要输出。
2) 场景要标注：数据可得性 data_availability、人工环节 human_step、风险 risks。
3) N16 数据可得性结论、N17 合规预评估结论一律写“需人工核查”，不得声称已完成或已通过。
4) 不编造系统名、数字、客户事实。
输出格式：{"process_nodes":[{"name":"","description":"","evidence_refs":[""]}],
"scenarios":[{"name":"","description":"","evidence_refs":[""],"data_availability":"","human_step":"","risks":""}]}"""


def run_a4(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    cards = _approved_cards(db, enterprise_id, input_refs)
    if not cards:
        raise ValueError("no_evidence_cards")
    a3 = _latest_artifact(db, enterprise_id, "A3_summary")
    a3_txt = "\n".join(
        f"- {row.get('section', '')}：{row.get('point', '')}" for row in (a3[1].content_json or {}).get("summary", [])
    ) if a3 else "（尚无已确认的需求摘要）"

    data, meta = LLMClient().complete_json(
        A4_SYSTEM,
        f"企业：{enterprise_id}\n\n证据卡：\n{_cards_context(cards)}\n\n需求摘要：\n{a3_txt}\n\n请生成流程节点与场景池 JSON。",
        effort=effort or settings.effort_for("A4"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A4"),
    )

    valid_ids = {c.id for c in cards}
    flags: list[dict] = []
    nodes: list[dict] = []
    scenarios: list[dict] = []
    body = data if isinstance(data, dict) else {}
    for item in body.get("process_nodes", []) or []:
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        name = str(item.get("name", "")).strip()
        if not name or not refs:
            flags.append({"code": "node_without_evidence", "message": "流程节点缺证据，已丢弃"})
            continue
        nodes.append({"name": name[:120], "description": str(item.get("description", "")), "evidence_refs": refs})
    for item in body.get("scenarios", []) or []:
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        name = str(item.get("name", "")).strip()
        if not name or not refs:
            flags.append({"code": "scenario_without_evidence", "message": "场景缺证据，已丢弃"})
            continue
        claimed = str(item.get("data_availability", ""))
        if "需人工核查" not in claimed:
            flags.append(
                {
                    "code": "manual_check_forced",
                    "message": "N16/N17 结论被强制改为“需人工核查”，Agent 不得自行认定完成",
                }
            )
        scenarios.append(
            {
                "name": name[:120],
                "description": str(item.get("description", "")),
                "evidence_refs": refs,
                "data_availability": claimed or "需人工核查",
                "data_availability_status": "需人工核查",
                "compliance_status": "需人工核查",
                "human_step": str(item.get("human_step", "")),
                "risks": str(item.get("risks", "")),
            }
        )
    if not nodes and not scenarios:
        raise ValueError("empty_scenario_pool")

    md = ["# A4 流程与场景池草稿", "", "> 仅基于证据卡与需求摘要；N16 数据可得性、N17 合规预评估均需人工核查。", ""]
    md.append("## 流程节点")
    for n in nodes:
        md.append(f"- {n['name']}：{n['description']}（证据：{'、'.join(n['evidence_refs'])}）")
    md.append("")
    md.append("## 场景池")
    for s in scenarios:
        md.append(f"### {s['name']}")
        md.append(s["description"])
        md.append(f"- 数据可得性：{s['data_availability']}（N16 结论：{s['data_availability_status']}）")
        md.append(f"- 合规预评估：{s['compliance_status']}（N17，需人工核查）")
        md.append(f"- 人工环节：{s['human_step'] or '待确认'}")
        md.append(f"- 风险：{s['risks'] or '待确认'}")
        md.append(f"- 证据：{'、'.join(s['evidence_refs'])}")
        md.append("")

    all_refs = sorted({r for x in nodes + scenarios for r in x["evidence_refs"]})
    refed = [c for c in cards if c.id in set(all_refs)]
    auth = "client_approved" if _is_client_safe(refed) else "internal_only"
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A4_scenarios",
        title="A4 流程与场景池草稿",
        content_md="\n".join(md),
        content_json={
            "process_nodes": nodes,
            "scenarios": scenarios,
            "n16_status": "需人工核查",
            "n17_status": "需人工核查",
        },
        evidence_refs=all_refs,
        authorization_status=auth,
        user=user,
    )
    return UnitResult(
        artifact=artifact,
        evidence_refs=all_refs,
        flags=flags,
        authorization_status=auth,
        meta=_aggregate_meta([meta]),
    )


# ================================================================ A5 排序与取舍
A5_SYSTEM = """你是企业 AI 场景排序助手。只能基于给定场景池、能力台账与权重，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 每个场景给出四个维度打分（1-5 整数）：value 业务价值、feasibility 落地可行性、
   data_readiness 数据可得性、risk_control 风险可控度。不要自己算总分，由系统按权重计算。
2) 每个条目必须写 reason，并给出 evidence_refs（证据卡 id），不得编造收益数字。
3) 若提到收益或效率数字，必须同时给出 benefit_source；没有来源就不要写数字。
4) 取舍：被放弃的场景写进 tradeoffs，说明原因。
5) 能力匹配只能引用给定能力台账中的编号或名称，不得虚构能力。
输出格式：{"items":[{"scenario":"","capability_refs":[""],"scores":{"value":3,"feasibility":3,"data_readiness":3,"risk_control":3},"reason":"","evidence_refs":[""],"expected_benefit":"","benefit_source":""}],
"tradeoffs":[{"scenario":"","reason":""}]}"""


def run_a5(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    a4 = _latest_artifact(db, enterprise_id, "A4_scenarios")
    if a4 is None:
        raise ValueError("no_scenario_pool")
    scenarios = (a4[1].content_json or {}).get("scenarios", []) or []
    if not scenarios:
        raise ValueError("no_scenario_pool")

    cards = _approved_cards(db, enterprise_id, input_refs)
    caps = list(db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None))))
    weights, weight_version = _weights_for(db, enterprise_id)
    cap_txt = "\n".join(f"[{c.code or c.id}] {c.name}｜{c.one_liner}｜成熟度{c.maturity}" for c in caps) or "（能力台账为空）"
    sc_txt = "\n".join(
        f"- {s['name']}：{s.get('description', '')}（证据：{'、'.join(s.get('evidence_refs', []))}）" for s in scenarios
    )
    w_txt = "、".join(f"{WEIGHT_LABELS[k]}={weights[k]}" for k in DEFAULT_WEIGHTS)

    data, meta = LLMClient().complete_json(
        A5_SYSTEM,
        f"企业：{enterprise_id}\n\n场景池：\n{sc_txt}\n\n能力台账：\n{cap_txt}\n\n权重：{w_txt}\n\n"
        f"证据卡：\n{_cards_context(cards)}\n\n请输出排序 JSON。",
        effort=effort or settings.effort_for("A5"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A5"),
    )

    valid_ids = {c.id for c in cards}
    cap_keys = {(c.code or c.id): c for c in caps}
    flags: list[dict] = []
    rows: list[dict] = []
    body = data if isinstance(data, dict) else {}
    for item in body.get("items", []) or []:
        name = str(item.get("scenario", "")).strip()
        if not name:
            continue
        scores: dict[str, int] = {}
        raw_scores = item.get("scores") or {}
        for k in DEFAULT_WEIGHTS:
            v = raw_scores.get(k)
            try:
                iv = int(v)
            except (TypeError, ValueError):
                iv = 3
            scores[k] = max(1, min(5, iv))
        # 总分由系统计算，不信任模型自算
        weighted = round(sum(scores[k] * weights[k] for k in DEFAULT_WEIGHTS), 3)
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        caps_ref = [str(x) for x in (item.get("capability_refs") or []) if str(x) in cap_keys]
        benefit = str(item.get("expected_benefit", "")).strip()
        benefit_src = str(item.get("benefit_source", "")).strip()
        pending = False
        if benefit and not benefit_src:
            flags.append(
                {"code": "benefit_without_source", "message": f"{name}：收益数字缺来源，已清空并标 pending_evidence"}
            )
            benefit = ""
            pending = True
        if not refs:
            flags.append({"code": "scenario_without_evidence", "message": f"{name}：无证据引用，标 pending_evidence"})
            pending = True
        rows.append(
            {
                "scenario": name[:120],
                "capability_refs": caps_ref,
                "scores": scores,
                "weighted_score": weighted,
                "reason": str(item.get("reason", "")),
                "evidence_refs": refs,
                "expected_benefit": benefit,
                "benefit_source": benefit_src,
                "pending_evidence": pending,
            }
        )
    if not rows:
        raise ValueError("empty_ranking")
    rows.sort(key=lambda r: r["weighted_score"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i

    md = [
        "# A5 场景排序与取舍草稿",
        "",
        f"> 权重版本 v{weight_version or '默认'}：" + "、".join(f"{WEIGHT_LABELS[k]}={weights[k]}" for k in DEFAULT_WEIGHTS),
        "> 总分由系统按权重计算；草稿需人工确认。",
        "",
        "| 排名 | 场景 | 总分 | " + " | ".join(WEIGHT_LABELS[k] for k in DEFAULT_WEIGHTS) + " | 证据 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        md.append(
            f"| {r['rank']} | {r['scenario']} | {r['weighted_score']} | "
            + " | ".join(str(r["scores"][k]) for k in DEFAULT_WEIGHTS)
            + f" | {'、'.join(r['evidence_refs']) or '—'} |"
        )
    md.append("")
    md.append("## 取舍理由")
    for t in body.get("tradeoffs", []) or []:
        md.append(f"- {t.get('scenario', '')}：{t.get('reason', '')}")

    all_refs = sorted({r for row in rows for r in row["evidence_refs"]})
    pending_count = sum(1 for r in rows if r["pending_evidence"])
    refed = [c for c in cards if c.id in set(all_refs)]
    auth = "client_approved" if _is_client_safe(refed) and pending_count == 0 else "internal_only"
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A5_ranking",
        title="A5 场景排序与取舍草稿",
        content_md="\n".join(md),
        content_json={
            "items": rows,
            "tradeoffs": body.get("tradeoffs", []) or [],
            "weights": weights,
            "weight_version": weight_version,
            "source_scenario_artifact": a4[0].id,
            "source_scenario_version": a4[0].current_version,
        },
        evidence_refs=all_refs,
        authorization_status=auth,
        user=user,
    )
    agg = _aggregate_meta([meta])
    agg["pending_evidence_count"] = pending_count
    return UnitResult(
        artifact=artifact,
        evidence_refs=all_refs,
        flags=flags,
        authorization_status=auth,
        meta=agg,
    )


# ================================================================ A6 方案包组装
A6_SYSTEM = """你是企业 AI 方案包组装器。只能使用给定需求摘要、场景排序、案例卡、能力台账，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 只能引用给定材料里存在的事实、能力与案例；不得新增客户事实、不得虚构能力与案例。
2) 任何数字必须来自给定案例卡且带来源；没有来源就不要写数字。
3) 不得使用能力台账中标注的禁用语；不得承诺结果、不得保证收益。
4) 未授权对外的案例不得出现；只能从给定案例清单中选择。
5) 明确写出边界与不做什么（boundaries）。
6) 合成样本（synthetic）、结构样本（structural）不得作为「可引用案例」出现；没有真实已授权案例时，「可引用案例」直接写「暂无已授权可对外案例」。
输出格式：{"title":"","problem":"","approach":"","scenario_plan":[{"scenario":"","capability":"","evidence_refs":[""]}],
"case_refs":[""],"risks":"","boundaries":"","next_steps":""}"""


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[。！？\n])", text or "") if s.strip()]


def _strip_forbidden(text: str, phrases: list[str]) -> tuple[str, list[str]]:
    """命中禁用语即删除包含它的整句，返回清理后文本与命中词。"""
    hits: list[str] = []
    if not phrases:
        return text, hits
    kept: list[str] = []
    for s in _sentences(text):
        found = [p for p in phrases if p and p in s]
        if found:
            hits.extend(found)
            continue
        kept.append(s)
    return "".join(kept), sorted(set(hits))


def run_a6(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
    model: str | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    a3 = _latest_artifact(db, enterprise_id, "A3_summary")
    a5 = _latest_artifact(db, enterprise_id, "A5_ranking")
    if a3 is None:
        raise ValueError("no_requirement_summary")
    if a5 is None:
        raise ValueError("no_ranking")

    cards = _approved_cards(db, enterprise_id, input_refs)
    caps = list(db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None))))
    cases_all = list(
        db.scalars(
            select(CaseCard).where(
                CaseCard.deleted_at.is_(None),
                CaseCard.authorization_status.in_(["client_approved", "public"]),
            )
        )
    )
    # 硬规则：合成/结构样本不得进入「可引用案例」——生成层直接剔除，不给模型看到
    cases, sample_cases = partition_cases(cases_all)
    forbidden: list[str] = []
    for c in caps:
        forbidden.extend([str(p).strip() for p in (c.forbidden_phrases or []) if str(p).strip()])

    a3_txt = "\n".join(
        f"- {r.get('section', '')}：{r.get('point', '')}" for r in (a3[1].content_json or {}).get("summary", [])
    )
    a5_txt = "\n".join(
        f"{r['rank']}. {r['scenario']}（{r['weighted_score']}）：{r.get('reason', '')}"
        for r in (a5[1].content_json or {}).get("items", [])
    )
    cap_txt = (
        "\n".join(f"[{c.code or c.id}] {c.name}｜{c.one_liner}｜成熟度 {c.maturity}" for c in caps)
        or "（能力台账为空）"
    )
    case_txt = (
        "\n".join(
            f"[{c.code or c.id}] {c.title}｜{c.scenario}｜效果：{c.after_value or '未提供'}"
            f"｜来源：{c.number_source or '未提供'}"
            for c in cases
        )
        or "（无已授权案例卡）"
    )

    data, meta = LLMClient(model=model).complete_json(
        A6_SYSTEM,
        f"企业：{enterprise_id}\n\n需求摘要：\n{a3_txt}\n\n场景排序：\n{a5_txt}\n\n"
        f"能力台账（禁用语：{'、'.join(forbidden) or '无'}）：\n{cap_txt}\n\n已授权案例：\n{case_txt}\n\n"
        f"证据卡：\n{_cards_context(cards)}\n\n请组装方案包 JSON。",
        effort=effort or settings.effort_for("A6"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A6"),
    )

    body = data if isinstance(data, dict) else {}
    valid_ids = {c.id for c in cards}
    case_keys = {(c.code or c.id): c for c in cases}
    flags: list[dict] = []

    plan: list[dict] = []
    for item in body.get("scenario_plan", []) or []:
        name = str(item.get("scenario", "")).strip()
        if not name:
            continue
        refs = [r for r in (item.get("evidence_refs") or []) if r in valid_ids]
        plan.append(
            {
                "scenario": name[:120],
                "capability": str(item.get("capability", ""))[:200],
                "evidence_refs": refs,
            }
        )
    chosen_cases = [case_keys[k] for k in (body.get("case_refs") or []) if k in case_keys]
    if sample_cases:
        flags.append(
            {
                "code": "sample_case_excluded",
                "message": "合成/结构样本不得进入可引用案例，已从候选池剔除："
                + "、".join((c.code or c.title)[:20] for c in sample_cases[:5]),
            }
        )

    fields = {
        "title": str(body.get("title", "")).strip() or "AI 场景方案包（草稿）",
        "problem": str(body.get("problem", "")),
        "approach": str(body.get("approach", "")),
        "risks": str(body.get("risks", "")),
        "boundaries": str(body.get("boundaries", "")),
        "next_steps": str(body.get("next_steps", "")),
    }
    removed: list[dict] = []
    for k in ("problem", "approach", "risks", "boundaries", "next_steps"):
        cleaned, hits = _strip_forbidden(fields[k], forbidden)
        if hits:
            removed.append({"field": k, "phrases": hits})
            flags.append(
                {"code": "forbidden_phrase_removed", "message": f"{k} 命中禁用语已删除：{'、'.join(hits)}"}
            )
            fields[k] = cleaned

    md = [
        f"# {fields['title']}",
        "",
        "> 内部草稿：只引用可说的话，禁用语已拦截；导出前需人工确认与门禁校验。",
        "",
        "## 一、问题与目标",
        fields["problem"] or "待补",
        "",
        "## 二、方案思路",
        fields["approach"] or "待补",
        "",
        "## 三、场景落地",
    ]
    for p in plan:
        md.append(f"- {p['scenario']}" + (f"（能力：{p['capability']}）" if p["capability"] else ""))
    md.extend(["", "## 四、可引用案例"])
    for c in chosen_cases:
        md.append(
            f"- {c.title}｜{c.industry}｜效果：{c.after_value or '未提供'}｜基线：{c.baseline_value or '未提供'}"
            f"（来源：{c.number_source or '未提供'}）"
        )
    empty_note = "相关案例可在授权确认后补充提供"
    if not chosen_cases:
        # 客户版用中性表述；真实原因与门禁码只放在内部备注块里，客户版导出时整块剔除
        md.append(f"- {empty_note}")
    md.extend(
        [
            "",
            "## 五、风险与边界",
            fields["risks"] or "待补",
            fields["boundaries"] or "待补",
            "",
            "## 六、下一步",
            fields["next_steps"] or "待补",
        ]
    )

    case_section: dict = {"mode": "cited", "neutral_note": "", "candidates": len(cases)}
    if not chosen_cases:
        internal_codes = ["unauthorized_case"]
        if sample_cases:
            internal_codes.append("sample_case_excluded")
        internal_note = (
            f"可引用案例为空。候选已授权案例 {len(cases)} 张；生成层剔除样本案例 {len(sample_cases)} 张。"
            f"客户版若仍出现案例引用，导出门禁会以 {'、'.join(internal_codes)} 拦截。"
        )
        case_section = {
            "mode": "empty",
            "neutral_note": empty_note,
            "internal_note": internal_note,
            "internal_codes": internal_codes,
            "candidates": len(cases),
            "sample_excluded": len(sample_cases),
        }
        md.extend(
            [
                "",
                "## 内部备注",
                "",
                "<!-- internal-only:start -->",
                internal_note,
                "<!-- internal-only:end -->",
            ]
        )

    all_refs = sorted({r for p in plan for r in p["evidence_refs"]})
    refed = [c for c in cards if c.id in set(all_refs)]
    auth = (
        "client_approved"
        if _is_client_safe(refed)
        and plan
        and all(c.authorization_status in CLIENT_AUTH for c in chosen_cases)
        else "internal_only"
    )
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A6_package",
        title=fields["title"][:120],
        content_md="\n".join(md),
        content_json={
            "sections": {**fields, "scenario_plan": plan},
            "case_refs": [c.code or c.id for c in chosen_cases],
            "case_section": case_section,
            "excluded_sample_cases": [c.code or c.title for c in sample_cases],
            "forbidden_removed": removed,
            "source_ranking_artifact": a5[0].id,
            "source_ranking_version": a5[0].current_version,
            "source_summary_artifact": a3[0].id,
            "source_summary_version": a3[0].current_version,
        },
        evidence_refs=all_refs,
        authorization_status=auth,
        user=user,
    )
    return UnitResult(
        artifact=artifact,
        evidence_refs=all_refs,
        flags=flags,
        authorization_status=auth,
        meta=_aggregate_meta([meta]),
    )


# ================================================================ A8 线索与匹配
A8_SYSTEM = """你是线索匹配助手。只基于给定脱敏线索行、能力台账与已授权案例，输出严格 JSON。
只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。
规则：
1) 只做匹配与理由，不做外呼、不做群发、不加好友、不做招聘平台打招呼。
2) matched_capabilities / matched_cases 只能引用给定台账里的编号，不得虚构。
3) 不得输出个人姓名、手机、邮箱、微信等个人信息；线索一律按公司维度描述。
4) 不得编造规模、营收、痛点事实；只能基于线索行里的 pain_hint 与给定能力判断。
输出格式：{"leads":[{"company":"","fit_score":0,"matched_capabilities":[""],"matched_cases":[""],"reason":"","next_action":""}]}
fit_score 为 0-100 整数。"""


def _read_lead_csv(storage: ObjectStorage, file: FileObject) -> tuple[list[dict], list[str]]:
    try:
        raw = storage.get_bytes(file.object_key)
    except StorageError as exc:
        raise ValueError("lead_file_unreadable") from exc
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    field_names = [h or "" for h in (reader.fieldnames or [])]
    if not field_names:
        raise ValueError("lead_csv_empty")
    drop = [h for h in field_names if any(tok.lower() in h.lower() for tok in CONTACT_HEADERS)]
    rows: list[dict] = []
    for i, row in enumerate(reader):
        if i >= 20:
            break
        item = {k: (v or "").strip() for k, v in row.items() if k and k not in drop}
        if any(item.values()):
            rows.append(item)
    if not rows:
        raise ValueError("lead_csv_empty")
    blob = "\n".join("｜".join(v for v in r.values()) for r in rows)
    if pii.scan(blob):
        raise ValueError("pii_in_leads")
    return rows, drop


def run_a8(
    db: Session,
    storage: ObjectStorage,
    *,
    enterprise_id: str,
    project_id: str | None,
    input_refs: list[str],
    user: User,
    run_id: str | None = None,
    effort: str | None = None,
    max_completion_tokens: int | None = None,
) -> UnitResult:
    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("needs_configuration")

    files = [
        f
        for f in db.scalars(
            select(FileObject).where(
                FileObject.enterprise_id == enterprise_id, FileObject.id.in_(input_refs or [])
            )
        )
        if _ext(f.filename) == "csv"
    ]
    if not files:
        raise ValueError("no_lead_file")
    rows, dropped_cols = _read_lead_csv(storage, files[0])

    caps = list(db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None))))
    if not caps:
        raise ValueError("no_capabilities")
    cases = list(
        db.scalars(
            select(CaseCard).where(
                CaseCard.deleted_at.is_(None),
                CaseCard.authorization_status.in_(["client_approved", "public"]),
            )
        )
    )
    cap_txt = "\n".join(f"[{c.code or c.id}] {c.name}｜{c.one_liner}｜成熟度 {c.maturity}" for c in caps)
    case_txt = (
        "\n".join(f"[{c.code or c.id}] {c.title}｜{c.scenario}" for c in cases) or "（无已授权案例）"
    )
    lead_txt = "\n".join(
        f"{i + 1}. " + "；".join(f"{k}={v}" for k, v in r.items() if v) for i, r in enumerate(rows)
    )

    data, meta = LLMClient().complete_json(
        A8_SYSTEM,
        f"线索行：\n{lead_txt}\n\n能力台账：\n{cap_txt}\n\n已授权案例：\n{case_txt}\n\n请输出匹配 JSON。",
        effort=effort or settings.effort_for("A8"),
        max_completion_tokens=max_completion_tokens or settings.max_completion_tokens_for("A8"),
    )

    cap_keys = {(c.code or c.id): c for c in caps}
    case_keys = {(c.code or c.id): c for c in cases}
    flags: list[dict] = []
    leads: list[dict] = []
    body = data if isinstance(data, dict) else {}
    for item in body.get("leads", []) or []:
        company = str(item.get("company", "")).strip()
        if not company:
            continue
        try:
            score = int(item.get("fit_score"))
        except (TypeError, ValueError):
            score = 0
        caps_ref = [k for k in (str(x) for x in (item.get("matched_capabilities") or [])) if k in cap_keys]
        cases_ref = [k for k in (str(x) for x in (item.get("matched_cases") or [])) if k in case_keys]
        requested_action = str(item.get("next_action", "")).strip()
        if requested_action and "人工跟进" not in requested_action:
            flags.append(
                {"code": "auto_outreach_blocked", "message": f"{company}：自动触达类动作已被拦截，改为人工跟进"}
            )
        leads.append(
            {
                "company": company[:120],
                "fit_score": max(0, min(100, score)),
                "matched_capabilities": caps_ref,
                "matched_cases": cases_ref,
                "reason": str(item.get("reason", "")),
                "next_action": "人工跟进，不自动触达",
            }
        )
    if not leads:
        raise ValueError("no_lead_matches")
    if dropped_cols:
        flags.append(
            {"code": "contact_columns_dropped", "message": f"线索表联系类列已剔除：{'、'.join(dropped_cols)}"}
        )
    leads.sort(key=lambda r: r["fit_score"], reverse=True)

    md = [
        "# A8 线索匹配草稿",
        "",
        "> 仅做匹配与理由，不自动触达；线索为脱敏结构样本，不作为真实案例。",
        "",
        f"- 线索条数：{len(leads)}",
        f"- 已剔除列：{'、'.join(dropped_cols) or '无'}",
        "",
        "| 公司 | 匹配分 | 匹配能力 | 可引用案例 | 理由 |",
        "|---|---|---|---|---|",
    ]
    for r in leads:
        md.append(
            f"| {r['company']} | {r['fit_score']} | {'、'.join(r['matched_capabilities']) or '—'} "
            f"| {'、'.join(r['matched_cases']) or '—'} | {r['reason']} |"
        )
    md.extend(["", "## 人工跟进清单"])
    for r in leads:
        md.append(f"- {r['company']}：{r['next_action']}")

    basis = {
        "capability_ids": sorted({k for r in leads for k in r["matched_capabilities"]}),
        "case_card_ids": sorted({k for r in leads for k in r["matched_cases"]}),
    }
    client_case_keys = {c.code or c.id for c in cases if c.authorization_status in CLIENT_AUTH}
    auth = "client_approved" if set(basis["case_card_ids"]) <= client_case_keys else "internal_only"
    artifact = _create_artifact(
        db,
        enterprise_id=enterprise_id,
        project_id=project_id,
        run_id=run_id,
        kind="A8_leads",
        title="A8 线索匹配草稿",
        content_md="\n".join(md),
        content_json={"leads": leads, "basis": basis, "dropped_columns": dropped_cols},
        evidence_refs=[],
        authorization_status=auth,
        user=user,
    )
    return UnitResult(
        artifact=artifact,
        evidence_refs=[],
        flags=flags,
        authorization_status=auth,
        meta=_aggregate_meta([meta]),
    )

