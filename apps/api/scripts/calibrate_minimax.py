"""MiniMax 校准脚本（只用脱敏构造样本，不接触任何真实客户资料）。

流程：
  建企业/项目 -> 上传脱敏样本 -> A1(low) -> A1(medium) -> 人工确认证据卡
  -> A3(medium) -> A7(medium) -> 人工确认工件 -> 内部版/客户版导出与门禁校验
  -> 记录全部指标到 reports/calibration-<date><tag>.{json,md}

运行：cd apps\\api && .\\.venv\\Scripts\\python.exe scripts\\calibrate_minimax.py [--version v0.2] [--tag -v02]
前提：API(8000) 与 Worker 已启动，.env 三项 LLM 配置非空。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

API_DIR = Path(__file__).resolve().parents[1]
REPO = API_DIR.parents[1]
sys.path.insert(0, str(API_DIR))

from app.config import get_settings  # noqa: E402

BASE = "http://127.0.0.1:8000"
SAMPLE = API_DIR / "tests" / "fixtures" / "calibration_chenhai_20261219.txt"
OUT_DIR = REPO / "reports"
STAMP = "2026-12-19"

parser = argparse.ArgumentParser()
parser.add_argument("--version", default="v0.1", help="semantic_version")
parser.add_argument("--tag", default="", help="报告文件与幂等键后缀")
args = parser.parse_args()
SEMVER = args.version
TAG = args.tag

settings = get_settings()
client = httpx.Client(base_url=BASE, timeout=180)
token = ""
results: list[dict] = []
checks: list[dict] = []


def log(msg: str) -> None:
    print(msg, flush=True)


def auth() -> dict:
    return {"Authorization": f"Bearer {token}"}


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    log(f"{'PASS' if ok else 'FAIL'} {name} :: {detail}")


def request(method: str, path: str, **kw):
    return client.request(method, path, headers=auth(), **kw)


def wait_run(run_id: str, timeout: int = 300) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        r = request("GET", f"/agent-runs/{run_id}")
        r.raise_for_status()
        last = r.json()
        if last["status"] in {"succeeded", "failed", "needs_configuration"}:
            return last
        time.sleep(2)
    return last


def run_unit(unit: str, *, effort: str | None, file_ids=None, input_refs=None,
             project_id=None, enterprise_id=None, key_suffix="") -> dict:
    body = {
        "enterprise_id": enterprise_id,
        "project_id": project_id,
        "unit": unit,
        "input_refs": input_refs or file_ids or [],
        "semantic_version": SEMVER,
        "gate": "draft_only",
        "idempotency_key": f"calib-{STAMP}{TAG}-{unit}-{effort or 'default'}{key_suffix}",
    }
    if effort:
        body["reasoning_effort"] = effort
    r = request("POST", "/agent-runs", json=body)
    if r.status_code != 201:
        raise SystemExit(f"创建 {unit} 运行失败：{r.status_code} {r.text[:400]}")
    run = r.json()
    check(f"{unit} 入队 queued", run["status"] == "queued", f"run_id={run['id'][:8]}")
    final = wait_run(run["id"])
    log(f"    -> {unit} {effort} 终态 {final['status']}，model={final.get('model')}")
    return final


def metric_row(run: dict) -> dict:
    usage = run.get("usage") or {}
    cost = run.get("cost") or {}
    est = cost.get("cost") or {}
    return {
        "run_id": run["id"],
        "unit": run["unit"],
        "status": run["status"],
        "model": run.get("model") or "未知",
        "reasoning_effort": run.get("reasoning_effort") or "未知",
        "max_completion_tokens": run.get("max_completion_tokens"),
        "finish_reason": run.get("finish_reason") or "未知",
        "duration_ms": run.get("duration_ms"),
        "usage": {
            "input_tokens": usage.get("input_tokens"),
            "cached_input_tokens": usage.get("cached_input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "total_tokens": usage.get("total_tokens"),
        },
        "cost_cny_estimated": est.get("amount"),
        "cost_note": est.get("note") or cost.get("note"),
        "quote_hit_rate": run.get("quote_hit_rate"),
        "dropped_quote_not_found": run.get("dropped_quote_count"),
        "pending_evidence": run.get("pending_evidence_count"),
        "retry_count": run.get("retry_count"),
        "flags": [f.get("code") for f in (run.get("flags") or [])],
        "artifact_id": run.get("draft_artifact_id"),
        "authorization_status": run.get("authorization_status"),
    }


def artifact_version(artifact_id: str) -> dict:
    r = request("GET", f"/artifacts/{artifact_id}/versions/1")
    r.raise_for_status()
    return r.json()


def approve_artifact(artifact_id: str) -> None:
    r = request("POST", f"/artifacts/{artifact_id}/approvals",
                json={"action": "approve", "reason": "校准用人工确认"})
    if r.status_code != 200:
        raise SystemExit(f"工件确认失败：{r.status_code} {r.text[:300]}")


def approve_cards(card_ids: list[str]) -> None:
    for cid in card_ids:
        s = request("POST", f"/evidence-cards/{cid}/submit", json={})
        if s.status_code >= 400:
            raise SystemExit(f"证据卡提交失败 {cid}: {s.status_code} {s.text[:200]}")
        a = request("POST", f"/evidence-cards/{cid}/approve", json={})
        if a.status_code >= 400:
            raise SystemExit(f"证据卡确认失败 {cid}: {a.status_code} {a.text[:200]}")


def export(artifact_id: str, audience: str) -> tuple[int, dict]:
    r = request("POST", f"/artifacts/{artifact_id}/export", params={"audience": audience})
    try:
        body = r.json()
    except Exception:
        body = {"raw": r.text[:300]}
    return r.status_code, body


def main() -> int:
    global token
    log(f"样本：{SAMPLE.name}（脱敏构造） semantic_version={SEMVER} tag={TAG or '-'}")
    if not settings.llm_configured:
        log("模型未配置，脚本退出")
        return 2

    r = client.post("/auth/login", json={"email": settings.admin_email, "password": settings.admin_password})
    r.raise_for_status()
    token = r.json()["access_token"]

    r = request("POST", "/enterprises", json={
        "name": f"校准-辰海精密（脱敏构造）{STAMP}{TAG}",
        "industry": "离散制造（虚构）",
        "size": "中型（虚构）",
        "region": "华中（虚构）",
        "notes": "仅用于 MiniMax 参数校准，非真实客户",
    })
    r.raise_for_status()
    ent = r.json()
    r = request("POST", "/projects", json={
        "enterprise_id": ent["id"],
        "name": "排产与工单协同（虚构）",
        "status": "active",
        "owner": "校准脚本",
        "goal": "验证 A1/A3/A7 参数与门禁",
    })
    r.raise_for_status()
    proj = r.json()
    log(f"企业 {ent['id'][:8]} / 项目 {proj['id'][:8]}")

    with SAMPLE.open("rb") as fh:
        r = client.post(
            "/files",
            headers=auth(),
            data={"enterprise_id": ent["id"], "project_id": proj["id"]},
            files={"upload": (SAMPLE.name, fh, "text/plain")},
        )
    r.raise_for_status()
    file_rec = r.json()
    check("样本上传到 RustFS", bool(file_rec.get("sha256")),
          f"sha={file_rec['sha256'][:12]} parse={file_rec['parse_status']}")

    a1_low = run_unit("A1", effort="low", file_ids=[file_rec["id"]], project_id=proj["id"],
                      enterprise_id=ent["id"], key_suffix="-low")
    a1_mid = run_unit("A1", effort="medium", file_ids=[file_rec["id"]], project_id=proj["id"],
                      enterprise_id=ent["id"], key_suffix="-medium")
    rows = [metric_row(a1_low), metric_row(a1_mid)]

    low_cards, mid_cards = [], []
    if a1_low.get("draft_artifact_id"):
        low_cards = artifact_version(a1_low["draft_artifact_id"])["evidence_refs"] or []
    if a1_mid.get("draft_artifact_id"):
        mid_cards = artifact_version(a1_mid["draft_artifact_id"])["evidence_refs"] or []
    check("A1 low 产出证据卡", bool(low_cards), f"cards={len(low_cards)}")
    check("A1 medium 产出证据卡", bool(mid_cards), f"cards={len(mid_cards)}")

    if mid_cards:
        approve_cards(mid_cards)
        log(f"已确认证据卡 {len(mid_cards)} 张")

    a3 = run_unit("A3", effort="medium", input_refs=mid_cards, project_id=proj["id"], enterprise_id=ent["id"])
    rows.append(metric_row(a3))
    a7 = run_unit("A7", effort="medium", input_refs=mid_cards, project_id=proj["id"], enterprise_id=ent["id"])
    rows.append(metric_row(a7))

    exports = []
    for name, run in (("A3", a3), ("A7", a7)):
        aid = run.get("draft_artifact_id")
        if not aid:
            check(f"{name} 产出工件", False, f"status={run['status']}")
            continue
        approve_artifact(aid)
        code_i, _ = export(aid, "internal")
        code_c, body_c = export(aid, "client")
        reasons = (body_c.get("detail", {}) or {}).get("reasons", []) if isinstance(body_c, dict) else []
        exports.append({
            "unit": name, "artifact_id": aid,
            "internal_status": code_i,
            "client_status": code_c,
            "client_codes": [x.get("code") for x in reasons],
            "authorization_status": run.get("authorization_status"),
        })
        check(f"{name} 内部版导出", code_i == 200, f"status={code_i}")
        log(f"    {name} 客户版 -> {code_c} codes={exports[-1]['client_codes']}")

    r = request("POST", "/artifacts", json={
        "enterprise_id": ent["id"], "project_id": proj["id"], "kind": "manual",
        "title": "校准-无证据结论", "content_md": "该企业应在三个月内完成全部产线数字化改造。",
        "evidence_refs": [], "authorization_status": "internal_only",
    })
    r.raise_for_status()
    no_ev = r.json()
    approve_artifact(no_ev["id"])
    code, body = export(no_ev["id"], "internal")
    codes = [x.get("code") for x in (body.get("detail", {}) or {}).get("reasons", [])] if isinstance(body, dict) else []
    check("无证据结论被门禁拦截", code == 409 and "no_evidence" in codes, f"status={code} codes={codes}")
    exports.append({"unit": "manual_no_evidence", "artifact_id": no_ev["id"], "internal_status": code,
                    "client_status": None, "client_codes": codes, "authorization_status": "internal_only"})

    r = request("GET", "/exports", params={"enterprise_id": ent["id"]})
    r.raise_for_status()
    hist = r.json()
    check("导出历史有记录", len(hist) >= 3, f"records={len(hist)}")

    report = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "sample": SAMPLE.name,
        "semantic_version": SEMVER,
        "enterprise_id": ent["id"],
        "project_id": proj["id"],
        "model": (rows[0]["model"] if rows else "未知"),
        "runs": rows,
        "exports": exports,
        "checks": checks,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"calibration-{STAMP}{TAG}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# MiniMax 校准记录（{STAMP}，{SEMVER}）", "",
             f"- 样本：{SAMPLE.name}（脱敏构造）", f"- 模型：{report['model']}", ""]
    lines.append("| 单元 | effort | max_tokens | finish | 耗时(s) | in | cached | out | 估算成本(CNY) | 命中率 | dropped | pending | retries |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for row in rows:
        u = row["usage"]
        lines.append(
            f"| {row['unit']} | {row['reasoning_effort']} | {row['max_completion_tokens']} | {row['finish_reason']} | "
            f"{(row['duration_ms'] or 0)/1000:.2f} | {u['input_tokens']} | {u['cached_input_tokens']} | {u['output_tokens']} | "
            f"{row['cost_cny_estimated']} | {row['quote_hit_rate']} | {row['dropped_quote_not_found']} | {row['pending_evidence']} | {row['retry_count']} |"
        )
    lines += ["", "成本为按公开单价估算，以账单为准；usage 缺失记为未知。", "", "## 门禁与导出", ""]
    for e in exports:
        lines.append(f"- {e['unit']}: internal={e['internal_status']} client={e['client_status']} codes={e['client_codes']} auth={e['authorization_status']}")
    lines += ["", "## 检查项", ""]
    for c in checks:
        lines.append(f"- [{'x' if c['ok'] else ' '}] {c['name']} :: {c['detail']}")
    (OUT_DIR / f"calibration-{STAMP}{TAG}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    failed = [c for c in checks if not c["ok"]]
    log(f"\n检查 {len(checks)} 项，失败 {len(failed)} 项；报告写入 {OUT_DIR}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
