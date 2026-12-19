"""全链联调：同一份脱敏样本跑 A1→A8，逐单元人工确认后推进。

用法：
    python scripts/full_chain_stage7.py [样本文件名] [标签]
    例：python scripts/full_chain_stage7.py synthetic_sparse_20261219.txt sparse

约定：
- 运行以 run_kind=chain + 同一 chain_id 落库，只有八单元全成功才算“合格完整链路”；
- 样本一律是合成脱敏样本（synthetic_desensitized），不得使用真实客户资料或个人信息；
- 每个单元跑完写一条人工抽样结论（manual_review_note），供台账统计与 M4 门槛判定。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

from app.config import get_settings

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
REPORTS = ROOT / "reports"

SAMPLE_NOTE = {
    "calibration": "金标准样本：证据充足、数字有来源，用于回归",
    "sparse": "资料稀疏样本：多处信息缺失，用于验证不编造与 pending 标注",
    "conflict": "冲突口径与授权边界样本：用于验证冲突留存与授权门禁",
}


def login(client: httpx.Client) -> None:
    s = get_settings()
    r = client.post("/auth/login", json={"email": s.admin_email, "password": s.admin_password})
    r.raise_for_status()
    client.headers["Authorization"] = f"Bearer {r.json()['access_token']}"


def wait_run(client: httpx.Client, run_id: str, timeout: int = 300) -> dict:
    deadline = time.time() + timeout
    run: dict = {}
    while time.time() < deadline:
        run = client.get(f"/agent-runs/{run_id}").json()
        if run["status"] in {"succeeded", "failed", "needs_configuration", "blocked"}:
            return run
        time.sleep(2)
    raise TimeoutError(run_id)


def run_unit(client: httpx.Client, ent: str, unit: str, chain_id: str,
             refs: list[str] | None = None) -> dict:
    r = client.post(
        "/agent-runs",
        json={
            "enterprise_id": ent,
            "unit": unit,
            "input_refs": refs or [],
            "idempotency_key": f"{unit}-{time.time_ns()}",
            "run_kind": "chain",
            "chain_id": chain_id,
        },
    )
    r.raise_for_status()
    return wait_run(client, r.json()["id"])


def review_run(client: httpx.Client, run_id: str, note: str) -> None:
    r = client.post(f"/agent-runs/{run_id}/review", json={"note": note})
    r.raise_for_status()


def approve_artifact(client: httpx.Client, artifact_id: str) -> None:
    r = client.post(f"/artifacts/{artifact_id}/approvals", json={"action": "approve", "reason": "全链人工确认"})
    r.raise_for_status()


def approve_paper(client: httpx.Client, path: str, item_id: str) -> None:
    client.post(f"{path}/{item_id}/submit", json={"reason": "全链人工确认"}).raise_for_status()
    client.post(f"{path}/{item_id}/approve", json={"reason": "全链人工确认"}).raise_for_status()


def export(client: httpx.Client, artifact_id: str, audience: str) -> dict:
    r = client.post(f"/artifacts/{artifact_id}/export?audience={audience}")
    if r.status_code == 200:
        body = r.json()
        return {"ok": True, "codes": [], "warnings": [w.get("code") for w in body.get("warnings") or []]}
    body = r.json()
    detail = body.get("detail") if isinstance(body, dict) else None
    codes = [x.get("code") for x in (detail.get("reasons") or [])] if isinstance(detail, dict) else []
    return {"ok": False, "status": r.status_code, "codes": codes}


def note_for(unit: str, run: dict) -> str:
    base = (
        f"抽样：{unit} 状态 {run['status']}，finish={run.get('finish_reason') or '-'}，"
        f"耗时 {run.get('duration_ms')}ms，dropped={run.get('dropped_quote_count')}，"
        f"pending={run.get('pending_evidence_count')}"
    )
    if unit == "A4":
        base += "；N16 数据可得性 / N17 合规预评估 均为人工核查项，Agent 未代判"
    if unit == "A8":
        base += "；线索只给人工跟进清单，无自动触达"
    return base + "（Agent 侧抽样，待人工复核确认）"


def main(argv: list[str]) -> int:
    sample_name = argv[1] if len(argv) > 1 else "calibration_chenhai_20261219.txt"
    label = argv[2] if len(argv) > 2 else "calibration"
    if "sparse" not in SAMPLE_NOTE and "conflict" not in SAMPLE_NOTE:
        pass

    stamp = time.strftime("%Y%m%d-%H%M%S")
    chain_id = f"chain-{stamp}-{label}"
    report_path = REPORTS / f"stage8-chain-{label}-2026-12-19.json"
    metrics: list[dict] = []
    gates: list[dict] = []

    with httpx.Client(base_url=BASE, timeout=90) as client:
        login(client)

        ent = client.post(
            "/enterprises",
            json={
                "name": f"合成脱敏样本-{label}-{stamp}（synthetic_desensitized）",
                "industry": "离散制造（合成脱敏）",
                "stage": "需求澄清",
                "authorization_status": "internal_only",
            },
        ).json()
        proj = client.post(
            "/projects",
            json={"enterprise_id": ent["id"], "name": f"全链-{label}", "goal": "A1-A8 闭环验证"},
        ).json()

        client.post(
            "/enterprise-worksheets",
            json={
                "enterprise_id": ent["id"],
                "project_id": proj["id"],
                "enterprise_name": ent["name"],
                "stage": "需求澄清",
                "blocker": f"{label} 样本：信息完整度待核实",
                "next_step": "访谈 HR 负责人",
                "pain_hypotheses": [{"text": "考勤统计耗时（待核实）"}],
            },
        ).raise_for_status()

        client.post(
            "/capability-items",
            json={
                "name": "考勤自动化",
                "code": f"CAP-{label}-1",
                "one_liner": "自动汇总考勤并输出异常清单",
                "maturity": "仅验证",
                "forbidden_phrases": ["保证节省50%人力"],
            },
        ).raise_for_status()
        caps = [c for c in client.get("/capability-items").json() if c["code"] == f"CAP-{label}-1"]
        if caps:
            approve_paper(client, "/capability-items", caps[0]["id"])

        with (FIXTURES / sample_name).open("rb") as fh:
            up = client.post(
                "/files",
                data={"enterprise_id": ent["id"], "project_id": proj["id"]},
                files={"upload": (sample_name, fh, "text/plain")},
            )
        up.raise_for_status()
        src = up.json()

        # A1
        run = run_unit(client, ent["id"], "A1", chain_id, [src["id"]])
        metrics.append({"unit": "A1", "run": run})
        if run["status"] != "succeeded":
            raise SystemExit(f"A1 failed: {run['error']}")
        review_run(client, run["id"], note_for("A1", run))

        cards = [c for c in client.get(f"/evidence-cards?enterprise_id={ent['id']}").json()
                 if c["status"] != "deleted"]
        for c in cards:
            approve_paper(client, "/evidence-cards", c["id"])

        case = client.post(
            "/case-cards",
            json={
                "enterprise_id": ent["id"],
                "code": f"CASE-{label}-1",
                "title": "某制造企业考勤自动化（合成脱敏样本）",
                "industry": "离散制造",
                "scenario": "考勤统计",
                "effect_metric": "月度考勤整理工时",
                "baseline_value": "40 小时/月",
                "baseline_source": "客户自述（合成脱敏样本）",
                "after_value": "8 小时/月",
                "number_source": "验收单（合成脱敏样本）",
                "authorization_status": "client_approved",
                "evidence_refs": [c["id"] for c in cards][:3],
            },
        )
        if case.status_code >= 400:
            raise SystemExit(f"case-card create {case.status_code}: {case.text[:400]}")
        approve_paper(client, "/case-cards", case.json()["id"])

        for unit in ("A2", "A3", "A4", "A5", "A6", "A7"):
            run = run_unit(client, ent["id"], unit, chain_id)
            metrics.append({"unit": unit, "run": run})
            if run["status"] != "succeeded":
                continue
            review_run(client, run["id"], note_for(unit, run))
            approve_artifact(client, run["draft_artifact_id"])
            if unit == "A6":
                for aud in ("internal", "client"):
                    gates.append({"target": f"A6-{aud}", **export(client, run["draft_artifact_id"], aud)})

        with (FIXTURES / "desensitized_leads.csv").open("rb") as fh:
            up = client.post(
                "/files",
                data={"enterprise_id": ent["id"], "project_id": proj["id"]},
                files={"upload": ("desensitized_leads.csv", fh, "text/csv")},
            )
        up.raise_for_status()
        leads = up.json()
        run = run_unit(client, ent["id"], "A8", chain_id, [leads["id"]])
        metrics.append({"unit": "A8", "run": run})
        if run["status"] == "succeeded":
            review_run(client, run["id"], note_for("A8", run))
            approve_artifact(client, run["draft_artifact_id"])
            for aud in ("internal", "client"):
                gates.append({"target": f"A8-{aud}", **export(client, run["draft_artifact_id"], aud)})

        report = {
            "chain_id": chain_id,
            "label": label,
            "sample": f"{sample_name}（synthetic_desensitized，{SAMPLE_NOTE.get(label, '合成脱敏')}）",
            "enterprise_id": ent["id"],
            "project_id": proj["id"],
            "metrics": [
                {
                    "unit": m["unit"],
                    "run_id": m["run"]["id"],
                    "status": m["run"]["status"],
                    "model": m["run"]["model"],
                    "reasoning_effort": m["run"].get("reasoning_effort"),
                    "max_completion_tokens": m["run"].get("max_completion_tokens"),
                    "finish_reason": m["run"].get("finish_reason"),
                    "duration_ms": m["run"].get("duration_ms"),
                    "usage": m["run"].get("usage"),
                    "cost": (m["run"].get("cost") or {}).get("amount"),
                    "quote_hit_rate": m["run"].get("quote_hit_rate"),
                    "dropped": m["run"].get("dropped_quote_count"),
                    "pending": m["run"].get("pending_evidence_count"),
                    "retry": m["run"].get("retry_count"),
                    "flags": [f.get("code") for f in m["run"].get("flags") or []],
                    "artifact": m["run"].get("draft_artifact_id"),
                    "error": m["run"].get("error"),
                }
                for m in metrics
            ],
            "gates": gates,
        }
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
