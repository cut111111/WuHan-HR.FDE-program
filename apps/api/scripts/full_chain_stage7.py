from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from app.config import get_settings

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
REPORT = ROOT.parents[1] / "reports" / "stage7-chain-2026-12-19.json"

UNITS = ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"]


def login(client: httpx.Client) -> None:
    s = get_settings()
    r = client.post("/auth/login", json={"email": s.admin_email, "password": s.admin_password})
    r.raise_for_status()
    client.headers["Authorization"] = f"Bearer {r.json()['access_token']}"


def wait_run(client: httpx.Client, run_id: str, timeout: int = 240) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/agent-runs/{run_id}").json()
        if run["status"] in {"succeeded", "failed", "needs_configuration"}:
            return run
        time.sleep(2)
    raise TimeoutError(run_id)


def run_unit(client: httpx.Client, ent: str, unit: str, refs: list[str] | None = None) -> dict:
    r = client.post(
        "/agent-runs",
        json={
            "enterprise_id": ent,
            "unit": unit,
            "input_refs": refs or [],
            "idempotency_key": f"{unit}-{time.time_ns()}",
        },
    )
    r.raise_for_status()
    run = wait_run(client, r.json()["id"])
    return run


def approve_artifact(client: httpx.Client, artifact_id: str) -> None:
    r = client.post(f"/artifacts/{artifact_id}/approvals", json={"action": "approve", "reason": ""})
    r.raise_for_status()


def approve_paper(client: httpx.Client, path: str, item_id: str) -> None:
    client.post(f"{path}/{item_id}/submit", json={"reason": "全链联调：人工确认"}).raise_for_status()
    client.post(f"{path}/{item_id}/approve", json={"reason": "全链联调：人工确认"}).raise_for_status()


def export(client: httpx.Client, artifact_id: str, audience: str) -> dict:
    r = client.post(f"/artifacts/{artifact_id}/export?audience={audience}")
    if r.status_code == 200:
        return {"ok": True, "codes": []}
    detail = r.json().get("detail") or {}
    codes = [x.get("code") for x in (detail.get("reasons") or [])] if isinstance(detail, dict) else []
    return {"ok": False, "codes": codes, "status": r.status_code}


def main() -> int:
    metrics: list[dict] = []
    gates: list[dict] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")

    with httpx.Client(base_url=BASE, timeout=60) as client:
        login(client)

        ent = client.post(
            "/enterprises",
            json={
                "name": f"脱敏结构样本-全链联调-{stamp}",
                "industry": "离散制造（脱敏）",
                "stage": "需求澄清",
                "authorization_status": "internal_only",
            },
        ).json()
        proj = client.post(
            "/projects",
            json={"enterprise_id": ent["id"], "name": "全链联调", "goal": "A1-A8 闭环验证"},
        ).json()

        client.post(
            "/enterprise-worksheets",
            json={
                "enterprise_id": ent["id"],
                "project_id": proj["id"],
                "enterprise_name": ent["name"],
                "stage": "需求澄清",
                "blocker": "考勤与入离职流程依赖手工",
                "next_step": "访谈 HR 负责人",
                "pain_hypotheses": [{"text": "考勤统计耗时（待核实）"}],
            },
        ).raise_for_status()

        client.post(
            "/capability-items",
            json={
                "name": "考勤自动化",
                "code": "CAP-TEST-1",
                "one_liner": "自动汇总考勤并输出异常清单",
                "maturity": "仅验证",
                "forbidden_phrases": ["保证节省50%人力"],
            },
        ).raise_for_status()
        caps = [c for c in client.get("/capability-items").json() if c["code"] == "CAP-TEST-1"]
        if caps:
            approve_paper(client, "/capability-items", caps[0]["id"])

        case = None

        with (FIXTURES / "calibration_chenhai_20261219.txt").open("rb") as fh:
            up = client.post(
                "/files",
                data={"enterprise_id": ent["id"], "project_id": proj["id"]},
                files={"upload": ("calibration_sample.txt", fh, "text/plain")},
            )
        up.raise_for_status()
        src = up.json()

        # A1
        run = run_unit(client, ent["id"], "A1", [src["id"]])
        metrics.append({"unit": "A1", "run": run})
        if run["status"] != "succeeded":
            raise SystemExit(f"A1 failed: {run['error']}")
        cards = [c for c in client.get(f"/evidence-cards?enterprise_id={ent['id']}").json() if c["status"] != "deleted"]
        for c in cards:
            approve_paper(client, "/evidence-cards", c["id"])

        case = client.post(
            "/case-cards",
            json={
                "enterprise_id": ent["id"],
                "code": "CASE-TEST-1",
                "title": "某制造企业考勤自动化（脱敏结构样本）",
                "industry": "离散制造",
                "scenario": "考勤统计",
                "effect_metric": "月度考勤整理工时",
                "baseline_value": "40 小时/月",
                "baseline_source": "客户自述（脱敏样本）",
                "after_value": "8 小时/月",
                "number_source": "项目验收单（脱敏样本）",
                "authorization_status": "client_approved",
                "evidence_refs": [c["id"] for c in cards][:3],
            },
        )
        if case.status_code >= 400:
            raise SystemExit(f"case-card create {case.status_code}: {case.text[:400]}")
        approve_paper(client, "/case-cards", case.json()["id"])

        # A2
        run = run_unit(client, ent["id"], "A2")
        metrics.append({"unit": "A2", "run": run})
        if run["status"] == "succeeded":
            approve_artifact(client, run["draft_artifact_id"])

        # A3
        run = run_unit(client, ent["id"], "A3")
        metrics.append({"unit": "A3", "run": run})
        if run["status"] == "succeeded":
            approve_artifact(client, run["draft_artifact_id"])

        # A4
        run = run_unit(client, ent["id"], "A4")
        metrics.append({"unit": "A4", "run": run})
        if run["status"] == "succeeded":
            approve_artifact(client, run["draft_artifact_id"])

        # A5
        run = run_unit(client, ent["id"], "A5")
        metrics.append({"unit": "A5", "run": run})
        if run["status"] == "succeeded":
            approve_artifact(client, run["draft_artifact_id"])

        # A6
        run = run_unit(client, ent["id"], "A6")
        metrics.append({"unit": "A6", "run": run})
        a6_id = run.get("draft_artifact_id")
        if run["status"] == "succeeded":
            approve_artifact(client, a6_id)
            for aud in ("internal", "client"):
                gates.append({"target": f"A6-{aud}", **export(client, a6_id, aud)})

        # A7
        run = run_unit(client, ent["id"], "A7")
        metrics.append({"unit": "A7", "run": run})
        if run["status"] == "succeeded":
            approve_artifact(client, run["draft_artifact_id"])

        # A8
        with (FIXTURES / "desensitized_leads.csv").open("rb") as fh:
            up = client.post(
                "/files",
                data={"enterprise_id": ent["id"], "project_id": proj["id"]},
                files={"upload": ("desensitized_leads.csv", fh, "text/csv")},
            )
        up.raise_for_status()
        leads = up.json()
        run = run_unit(client, ent["id"], "A8", [leads["id"]])
        metrics.append({"unit": "A8", "run": run})
        a8_id = run.get("draft_artifact_id")
        if run["status"] == "succeeded":
            approve_artifact(client, a8_id)
            for aud in ("internal", "client"):
                gates.append({"target": f"A8-{aud}", **export(client, a8_id, aud)})

        report = {
            "enterprise_id": ent["id"],
            "project_id": proj["id"],
            "sample": "calibration_chenhai_20261219.txt（脱敏结构样本）",
            "metrics": [
                {
                    "unit": m["unit"],
                    "status": m["run"]["status"],
                    "model": m["run"]["model"],
                    "reasoning_effort": m["run"].get("reasoning_effort"),
                    "max_completion_tokens": m["run"].get("max_completion_tokens"),
                    "finish_reason": m["run"].get("finish_reason"),
                    "duration_ms": m["run"].get("duration_ms"),
                    "usage": m["run"].get("usage"),
                    "cost": m["run"].get("cost"),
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
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
