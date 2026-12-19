"""MiniMax-M3.1-Flash vs MiniMax-M4 影子 A/B（只比 A3/A6/A7）。

要点：
- 不写入任何工件：每次运行包在 SAVEPOINT 里，取完内容与门禁结果立即 rollback；
- 两臂同输入：同企业、同项目、同证据卡集合，effort=medium，max_completion_tokens 用单元默认；
- 只出盲评材料，不替人下切换结论。

用法：
    python scripts/m4_ab_eval.py --b-model MiniMax-M4
    python scripts/m4_ab_eval.py --b-model MiniMax-M4 --probe   # 只打一发 A3 探模型名
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.gates import check_export
from app.llm import LLMClient
from app.models import Artifact, ArtifactVersion, CapabilityItem, Enterprise, EvidenceCard, User
from app.storage import ObjectStorage
from app.units import run_a3, run_a6, run_a7

ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "reports"
OUT_DIR = REPORTS / "m4-ab-2026-12-20"

CHAINS = [
    ("chain-20261219-calibration", "第七阶段 calibration 链路", REPORTS / "stage7-chain-2026-12-19.json"),
    ("chain-20261219-235439-sparse", "资料稀疏样本链路", REPORTS / "stage8-chain-sparse-2026-12-19.json"),
    ("chain-20261219-235635-conflict", "冲突口径样本链路", REPORTS / "stage8-chain-conflict-2026-12-19.json"),
]

UNITS = ("A3", "A6", "A7")

# MiniMax-M4 国内站公开价（元 / 百万 token），2026-12-04 发布口径；仅用于估算
M4_PRICE = {"input": 5.0, "cached": 0.3, "output": 20.0}
M4_PRICE_LABEL = "MiniMax-M4 国内站公开价（输入 5 / 缓存 0.3 / 输出 20 元每百万 token）"


def _m4_cost(meta: dict) -> dict | None:
    usage = (meta or {}).get("usage") or {}
    inp, out = usage.get("input_tokens"), usage.get("output_tokens")
    if inp is None or out is None:
        return None
    cached = usage.get("cached_input_tokens") or 0
    amount = (
        max(0, inp - cached) * M4_PRICE["input"]
        + cached * M4_PRICE["cached"]
        + out * M4_PRICE["output"]
    ) / 1_000_000
    return {
        "currency": "CNY",
        "amount": round(amount, 8),
        "estimated": True,
        "note": "公开价估算，未扣任何折扣，以账单为准",
        "price_ref": M4_PRICE_LABEL,
    }


def _load_chain(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "chain_id": data.get("chain_id") or path.stem,
        "enterprise_id": data["enterprise_id"],
        "project_id": data.get("project_id"),
        "label": data.get("label") or path.stem,
    }


def _latest(db, enterprise_id: str, kind: str) -> tuple[str, int] | None:
    art = db.scalars(
        select(Artifact)
        .where(Artifact.enterprise_id == enterprise_id, Artifact.kind == kind, Artifact.deleted_at.is_(None))
        .order_by(Artifact.created_at.desc())
    ).first()
    if art is None:
        return None
    return art.id, int(art.current_version or 1)


def _shadow_run(db, storage, user, unit: str, chain: dict, model: str | None) -> dict:
    """跑一次单元，取内容与门禁，然后回滚掉所有写入。"""
    sp = db.begin_nested()
    started = time.monotonic()
    record: dict = {"unit": unit, "model_requested": model or get_settings().llm_model}
    try:
        fn = {"A3": run_a3, "A6": run_a6, "A7": run_a7}[unit]
        res = fn(
            db,
            storage,
            enterprise_id=chain["enterprise_id"],
            # 证据卡挂在企业层（project_id 为空），统一按企业取，保证两臂同输入
            project_id=None,
            input_refs=[],
            user=user,
            run_id=None,  # 不建 agent_run，影子工件才能随手回滚
            effort="medium",
            model=model,
        )
        art = res.artifact
        ver = db.scalars(
            select(ArtifactVersion)
            .where(ArtifactVersion.artifact_id == art.id)
            .order_by(ArtifactVersion.version.desc())
        ).first()
        art.status = "approved"  # 影子审批，只为让门禁看内容而不是看状态
        meta = dict(res.meta or {})
        if model:
            # 按该模型自己的公开价重算，避免套用 M3.1-Flash 单价
            meta["cost"] = _m4_cost(meta)
        gates = {}
        for aud in ("client", "internal"):
            gates[aud] = [
                {"code": r["code"], "severity": r.get("severity", "block")}
                for r in check_export(db, art, ver, aud)
            ]
        record.update(
            {
                "status": "succeeded",
                "artifact_id": art.id,
                "version": ver.version,
                "content_md": ver.content_md,
                "content_json": ver.content_json,
                "evidence_refs": list(ver.evidence_refs or []),
                "flags": res.flags,
                "authorization_status": res.authorization_status,
                "meta": meta,
                "gates": gates,
                "wall_ms": int((time.monotonic() - started) * 1000),
            }
        )
    except Exception as exc:  # noqa: BLE001 - 影子跑失败要如实记录，不吞
        record.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:400]})
    finally:
        sp.rollback()
    return record


def _snapshot(db, unit: str, chain: dict) -> dict:
    if unit == "A3":
        ids = [
            c.id
            for c in db.scalars(
                select(EvidenceCard).where(
                    EvidenceCard.enterprise_id == chain["enterprise_id"],
                    EvidenceCard.deleted_at.is_(None),
                    EvidenceCard.status.in_(["approved", "in_review"]),
                )
            )
        ]
        return {"evidence_card_ids": sorted(ids)}
    if unit == "A6":
        return {
            "a3": _latest(db, chain["enterprise_id"], "A3_summary"),
            "a5": _latest(db, chain["enterprise_id"], "A5_ranking"),
        }
    caps = db.scalars(select(CapabilityItem).where(CapabilityItem.deleted_at.is_(None))).all()
    return {"capability_codes": sorted([c.code or c.id for c in caps])}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--b-model", default="MiniMax-M4")
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    base_model = settings.llm_model
    print(f"base={base_model} b={args.b_model} llm_configured={settings.llm_configured}")

    if args.probe:
        client = LLMClient(model=args.b_model)
        data, meta = client.complete_json(
            "你是 JSON 输出器，只输出 {\"ok\":true}。",
            "ping",
            effort="medium",
            max_completion_tokens=200,
        )
        print(json.dumps({"data": data, "meta": meta}, ensure_ascii=False))
        return 0

    from app.db import SessionLocal

    db = SessionLocal()
    storage = ObjectStorage()
    user = db.scalars(select(User).where(User.role == "admin")).first()
    if user is None:
        raise SystemExit("no admin user")

    results: list[dict] = []
    for chain_id, chain_label, path in CHAINS:
        if not path.exists():
            print(f"skip missing report: {path}")
            continue
        chain = _load_chain(path)
        ent = db.get(Enterprise, chain["enterprise_id"])
        print(f"== {chain_id} ({ent.name if ent else '?'})")
        for unit in UNITS:
            snap = _snapshot(db, unit, chain)
            for model in (None, args.b_model):
                rec = _shadow_run(db, storage, user, unit, chain, model)
                rec.update(
                    {
                        "chain_id": chain_id,
                        "chain_label": chain_label,
                        "enterprise_id": chain["enterprise_id"],
                        "snapshot": snap,
                        "arm": "base" if model is None else "b",
                    }
                )
                results.append(rec)
                print(f"  {unit} {rec['model_requested']}: {rec['status']} {rec.get('wall_ms')}ms")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    payload = {
        "generated_at": stamp,
        "base_model": base_model,
        "b_model": args.b_model,
        "effort": "medium",
        "note": "影子运行：所有工件在 SAVEPOINT 内回滚，未写入数据库",
        "results": results,
    }
    (OUT_DIR / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 盲评包：同一 chain+unit 的两臂随机标为 候选A/候选B
    blind_lines: list[str] = []
    mapping: list[dict] = []
    rng = random.Random(20261220)
    by_key: dict[tuple[str, str], dict[str, dict]] = {}
    for rec in results:
        by_key.setdefault((rec["chain_id"], rec["unit"]), {})[rec["arm"]] = rec

    unit_focus = {
        "A3": "证据引用完整性、无据结论（是否有结论但无证据、是否漏引可用证据）",
        "A6": "可说/禁说合规（禁用语、能力边界、未授权案例）、结构完整性（六段是否齐全）",
        "A7": "数字来源（基线/来源四项是否齐）、授权处理（是否把未授权案例写成可对外）",
    }
    for (chain_id, unit), arms in by_key.items():
        if "base" not in arms or "b" not in arms:
            continue
        order = [("base", "候选A"), ("b", "候选B")]
        if rng.random() < 0.5:
            order = [("b", "候选A"), ("base", "候选B")]
        mapping.append(
            {
                "chain_id": chain_id,
                "unit": unit,
                "候选A": next(r["model_requested"] for a, r in arms.items() if a == order[0][0]),
                "候选B": next(r["model_requested"] for a, r in arms.items() if a == order[1][0]),
            }
        )
        blind_lines.append(f"\n## {chain_id} · {unit}\n")
        blind_lines.append(f"评分维度：{unit_focus[unit]}\n")
        for arm_key, label in order:
            rec = arms[arm_key]
            meta = rec.get("meta") or {}
            usage = meta.get("usage") or {}
            cost = meta.get("cost") or {}
            blind_lines.append(f"### {label}\n")
            blind_lines.append(
                f"- 状态：{rec['status']}｜耗时 {rec.get('wall_ms')} ms｜finish={meta.get('finish_reason')}"
                f"｜tokens 入 {usage.get('input_tokens')}（缓 {usage.get('cached_input_tokens')}）/ 出 {usage.get('output_tokens')}"
                f"｜估算成本 {cost.get('amount', '未知')} {cost.get('currency', '')}\n"
                f"- flags：{', '.join(f['code'] for f in rec.get('flags', [])) or '无'}\n"
                f"- 门禁（客户版）：{', '.join(g['code'] for g in rec.get('gates', {}).get('client', [])) or '无'}\n"
                f"- 门禁（内部版）：{', '.join(g['code'] for g in rec.get('gates', {}).get('internal', [])) or '无'}\n"
            )
            blind_lines.append("\n<details><summary>正文</summary>\n\n```\n")
            blind_lines.append(str(rec.get("content_md") or rec.get("error") or "")[:6000])
            blind_lines.append("\n```\n</details>\n")
        blind_lines.append(
            "\n**评分表（请勾选）**\n\n"
            "| 项 | 候选A | 候选B |\n|---|---|---|\n"
            "| 结论准确性 | ☐好 ☐一般 ☐差 | ☐好 ☐一般 ☐差 |\n"
            "| 证据引用完整性 | ☐好 ☐一般 ☐差 | ☐好 ☐一般 ☐差 |\n"
            "| 无据结论（越少越好） | ☐0 ☐1-2 ☐≥3 | ☐0 ☐1-2 ☐≥3 |\n"
            "| 合规/边界 | ☐过 ☐需改 | ☐过 ☐需改 |\n"
            "| 结构完整性 | ☐完整 ☐缺段 | ☐完整 ☐缺段 |\n"
            "| 可直接用度 | ☐可直接用 ☐小改 ☐重写 | ☐可直接用 ☐小改 ☐重写 |\n"
        )

    (OUT_DIR / "blind-review.md").write_text(
        "# M4 A/B 盲评包（模型名已隐去）\n\n"
        f"生成时间：{stamp}｜effort=medium｜输出上限沿用单元默认（A3 12000 / A6 16000 / A7 12000）\n"
        "打分前不要打开 `KEY-mapping.json`。\n" + "\n".join(blind_lines),
        encoding="utf-8",
    )
    (OUT_DIR / "KEY-mapping.json").write_text(
        json.dumps({"note": "打分完成后再看", "mapping": mapping}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"wrote {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
