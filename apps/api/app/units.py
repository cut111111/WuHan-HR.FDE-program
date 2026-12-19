"""A1/A3/A7 三个 Agent 单元与运行器。

硬约束：
- 先检查模型是否配置，未配置直接抛 NeedsConfiguration，绝不产出内容。
- 所有产出都是 draft，必须人工确认后才可能导出。
- 模型输出必须经过结构校验与引用校验，不通过的部分丢弃并记 flags。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .llm import LLMClient, LLMError, estimate_cost
from .models import (
    Artifact,
    ArtifactVersion,
    CapabilityItem,
    CaseCard,
    EvidenceCard,
    FileObject,
    User,
)
from .storage import ObjectStorage, StorageError

CLIENT_AUTH = {"client_approved", "public"}

SUPPORTED_TEXT = {"txt", "md", "markdown", "csv"}
UNSUPPORTED_EXT = {"pdf", "doc", "docx", "wav", "mp3", "m4a", "mp4", "amr", "flac"}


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
    effort = effort or settings.effort_for("A1")
    max_tokens = max_completion_tokens or settings.max_completion_tokens_for("A1")

    for f in files:
        if stopped_early:
            break
        if _ext(f.filename) not in SUPPORTED_TEXT:
            flags.append(
                {
                    "code": "unsupported_format",
                    "message": f"{f.filename}：本阶段仅支持 txt/md/csv，PDF/音频未接入解析",
                }
            )
            continue
        try:
            raw = storage.get_bytes(f.object_key)
            text = raw.decode("utf-8", errors="replace")
        except (StorageError, UnicodeDecodeError):
            flags.append({"code": "unreadable_file", "message": f"{f.filename}：读取或解码失败"})
            continue

        for idx, chunk in enumerate(_chunks(text)):
            if time.monotonic() - started > budget:
                flags.append(
                    {
                        "code": "chunk_budget_exceeded",
                        "message": f"超过单次运行 {budget} 秒预算，{f.filename} 后续切片未处理",
                    }
                )
                stopped_early = True
                break
            user_prompt = (
                f"来源文件：{f.filename}\n"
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
                        "message": f"{f.filename} 第 {idx + 1} 块：{exc}",
                    }
                )
                continue
            metas.append(meta)
            for item in (data or {}).get("cards", []) if isinstance(data, dict) else []:
                quote = str(item.get("quote", "")).strip()
                conclusion = str(item.get("conclusion", "")).strip()
                quotes_total += 1
                if not quote or not conclusion:
                    flags.append({"code": "dropped_empty_field", "message": f"{f.filename}：缺 quote/conclusion"})
                    continue
                if not _quote_present(quote, text):
                    dropped_quote += 1
                    flags.append(
                        {
                            "code": "dropped_quote_not_found",
                            "message": f"{f.filename}：模型给出的片段未在原文中逐字出现，已丢弃",
                        }
                    )
                    continue
                quotes_matched += 1
                auth = str(item.get("authorization_status") or "internal_only")
                if auth not in {"unknown", "internal_only", "client_confidential", "client_approved", "public"}:
                    auth = "internal_only"
                card = EvidenceCard(
                    code="",
                    enterprise_id=enterprise_id,
                    project_id=project_id,
                    file_id=f.id,
                    conclusion=conclusion,
                    quote=quote,
                    quote_locator=str(item.get("locator", ""))[:255],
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
    client = LLMClient()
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
    client = LLMClient()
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
