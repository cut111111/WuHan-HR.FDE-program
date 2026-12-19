"""最小闭环冒烟：企业 -> 上传 -> A1/A3/A7 -> 人工确认 -> 导出 Markdown。

只使用脱敏样本与结构样本；不写入任何真实客户事实。
模型未配置时，三个单元必须停在 needs_configuration 且不产出内容。

用法（项目根）：
    apps\\api\\.venv\\Scripts\\python.exe apps\\api\\scripts\\smoke_minimal.py
"""

from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path

import httpx

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))

from app.config import get_settings  # noqa: E402

BASE = "http://127.0.0.1:8000"
SAMPLE = API_DIR / "tests" / "fixtures" / "desensitized_interview.txt"

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> bool:
    RESULTS.append((name, ok, info))
    print(("PASS " if ok else "FAIL ") + name + (f"  :: {info}" if info else ""))
    return ok


def export_codes(resp: httpx.Response) -> list[str]:
    if resp.status_code != 409:
        return []
    detail = resp.json().get("detail") or {}
    return [r.get("code", "") for r in detail.get("reasons", [])]


def wait_run(client: httpx.Client, run_id: str, timeout: float = 120.0) -> dict:
    """轮询异步运行直到终态；Worker 未启动时会超时，如实返回最后状态。"""
    import time

    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/agent-runs/{run_id}")
        if resp.status_code == 200:
            body = resp.json()
            if body.get("status") in {"succeeded", "needs_configuration", "failed"}:
                return body
        time.sleep(1.0)
    return body


def main() -> int:
    settings = get_settings()
    if not settings.admin_seed_configured:
        print("FAIL 缺少 ADMIN_EMAIL / ADMIN_PASSWORD，无法登录")
        return 1

    client = httpx.Client(base_url=BASE, timeout=30.0)

    # 0. 未登录不得访问业务 API
    anon = client.get("/enterprises")
    check("未登录访问 /enterprises 返回 401", anon.status_code == 401, f"status={anon.status_code}")

    # 1. 登录
    login = client.post(
        "/auth/login",
        json={"email": settings.admin_email, "password": settings.admin_password},
    )
    if not check("管理员登录成功", login.status_code == 200, f"status={login.status_code}"):
        return 1
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

    # 2. 健康检查
    health = client.get("/health").json()
    check(
        "health：postgres/redis/object_store 均 ok",
        all(health["checks"].get(k) == "ok" for k in ("postgres", "redis", "object_store")),
        str(health["checks"]),
    )
    check(
        "health：模型未配置状态如实标注",
        health["capabilities"].get("llm") in ("not_configured", "configured"),
        f"llm={health['capabilities'].get('llm')}",
    )

    # 3. 建企业
    ent = client.post(
        "/enterprises",
        json={
            "name": f"脱敏冒烟企业-{uuid.uuid4().hex[:6]}",
            "industry": "制造业（脱敏）",
            "size": "500-1000",
            "authorization_status": "internal_only",
        },
    )
    if not check("新建企业", ent.status_code == 201, f"status={ent.status_code}"):
        return 1
    enterprise_id = ent.json()["id"]

    project = client.post(
        "/projects",
        json={"enterprise_id": enterprise_id, "name": "招聘初筛效率诊断（脱敏）", "goal": "验证最小闭环"},
    )
    check("新建项目", project.status_code == 201, f"status={project.status_code}")
    project_id = project.json()["id"] if project.status_code == 201 else None

    # 4. 上传脱敏样本
    raw = SAMPLE.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    files = {"upload": (SAMPLE.name, raw, "text/plain")}
    data = {"enterprise_id": enterprise_id}
    if project_id:
        data["project_id"] = project_id
    up = client.post("/files", data=data, files=files)
    if not check("上传脱敏 txt 到 RustFS", up.status_code == 201, f"status={up.status_code}"):
        print(up.text[:400])
        return 1
    file_row = up.json()
    check("记录的 SHA256 与本地一致", file_row["sha256"] == sha, file_row["sha256"][:12])
    check("parse_status=text（可解析）", file_row["parse_status"] == "text", file_row["parse_status"])

    # 5. 异步运行：POST 返回 queued，Worker 执行后更新状态
    #    模型未配置时必须停在 needs_configuration，且不产出工件
    before = client.get("/artifacts", params={"enterprise_id": enterprise_id}).json()
    run_status = {}
    run_errors = {}
    for unit in ("A1", "A3", "A7"):
        run = client.post(
            "/agent-runs",
            json={
                "enterprise_id": enterprise_id,
                "project_id": project_id,
                "unit": unit,
                "input_refs": [file_row["id"]],
                "semantic_version": "v0.1",
                "gate": "draft_only",
                "idempotency_key": f"smoke-{unit}-{uuid.uuid4().hex[:8]}",
                "run_kind": "smoke",
            },
        )
        if run.status_code not in (200, 201):
            run_status[unit] = f"http_{run.status_code}"
            continue
        queued = run.json()
        check(f"{unit} 入队返回 queued", queued["status"] == "queued", queued["status"])
        final = wait_run(client, queued["id"])
        run_status[unit] = final.get("status", "timeout")
        run_errors[unit] = final.get("error", "")
        if final.get("status") in {"queued", "running"}:
            check(f"{unit} Worker 在超时前完成", False, "请确认 Worker 已启动")
    if settings.llm_configured:
        # 模型已配置：A1 只依赖文件，必须成功；A3/A7 依赖「已确认证据」，
        # 此刻库里只有刚上传的文件，没有 approved 证据卡，所以合法结果只有
        # succeeded 或 failed，且 failed 必须留下可读的失败原因（不得静默）。
        check("模型已配置时 A1 成功产出", run_status.get("A1") == "succeeded", str(run_status))
        downstream_ok = all(run_status.get(u) in {"succeeded", "failed"} for u in ("A3", "A7"))
        reasons_ok = all(
            str(run_errors.get(u, "")).strip() for u in ("A3", "A7") if run_status.get(u) == "failed"
        )
        check(
            "A3/A7 未成功时留下失败原因（不静默失败）",
            downstream_ok and reasons_ok,
            " | ".join(f"{u}={run_status.get(u)}:{str(run_errors.get(u, ''))[:40]}" for u in ("A3", "A7")),
        )
    else:
        expected = "needs_configuration"
        check(
            f"A1/A3/A7 状态为 {expected}（未配置模型时不伪造输出）",
            all(v == expected for v in run_status.values()),
            str(run_status),
        )
    after = client.get("/artifacts", params={"enterprise_id": enterprise_id}).json()
    if not settings.llm_configured:
        check("needs_configuration 时不产生任何工件", len(after) == 0 == len(before), f"artifacts={len(after)}")

    # 6. 人工登记证据卡 -> 提交 -> 确认
    card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": enterprise_id,
            "project_id": project_id,
            "file_id": file_row["id"],
            "code": "EV-SMOKE-01",
            "conclusion": "初筛依赖人工阅读，标准不统一，是当前最主要的时间消耗点",
            "quote": "最耗时的是初筛，标准不统一，不同 HR 看同一份简历结论会不一样。",
            "source_type": "访谈",
            "source_file": SAMPLE.name,
            "authorization_status": "internal_only",
            "external_use": "仅内部",
            "confirmer": "待确认",
            "evidence_refs": [file_row["id"]],
        },
    )
    if not check("人工登记证据卡（draft）", card.status_code == 201, f"status={card.status_code}"):
        print(card.text[:400])
        return 1
    card_id = card.json()["id"]

    sub = client.post(f"/evidence-cards/{card_id}/submit", json={})
    check("证据卡提交确认（draft -> in_review）", sub.status_code == 200 and sub.json()["status"] == "in_review",
          f"status={sub.status_code}")

    appr = client.post(f"/evidence-cards/{card_id}/approve", json={})
    check("证据卡人工确认（in_review -> approved）", appr.status_code == 200 and appr.json()["status"] == "approved",
          f"status={appr.status_code}")

    # 7. 人工草稿工件 -> 门禁 -> 确认 -> 导出
    art = client.post(
        "/artifacts",
        json={
            "enterprise_id": enterprise_id,
            "project_id": project_id,
            "kind": "A3_summary",
            "title": "需求摘要草稿（人工撰写，脱敏）",
            "content_md": "## 需求摘要（draft）\n\n- 初筛依赖人工，标准不统一。\n- 期望系统先按硬性条件过滤，再由人确认。\n",
            "evidence_refs": [card_id],
            "authorization_status": "internal_only",
        },
    )
    if not check("新建人工草稿工件", art.status_code == 201, f"status={art.status_code}"):
        print(art.text[:400])
        return 1
    artifact_id = art.json()["id"]
    check("工件初始状态为 draft", art.json()["status"] == "draft", art.json()["status"])

    early = client.post(f"/artifacts/{artifact_id}/export", params={"audience": "internal"})
    check("未确认工件导出被拦截（not_approved）", "not_approved" in export_codes(early), str(export_codes(early)))

    appr_art = client.post(f"/artifacts/{artifact_id}/approvals", json={"action": "approve"})
    check("工件人工确认（-> approved）", appr_art.status_code == 200 and appr_art.json()["status"] == "approved",
          f"status={appr_art.status_code}")

    ok_export = client.post(f"/artifacts/{artifact_id}/export", params={"audience": "internal"})
    body = ok_export.json() if ok_export.status_code == 200 else {}
    check("已确认工件导出 Markdown 成功", ok_export.status_code == 200 and "需求摘要" in body.get("markdown", ""),
          f"status={ok_export.status_code} filename={body.get('filename', '')}")

    client_export = client.post(f"/artifacts/{artifact_id}/export", params={"audience": "client"})
    check("未授权（internal_only）工件禁止客户版导出",
          "unauthorized_case" in export_codes(client_export), str(export_codes(client_export)))

    # 7.1 导出历史：放行与被拦截都要留痕，成功记录带文件哈希
    history = client.get("/exports", params={"enterprise_id": enterprise_id}).json()
    ok_records = [r for r in history if r["result"] == "ok"]
    blocked_records = [r for r in history if r["result"] == "blocked"]
    check(
        "导出历史同时记录放行与被拦截",
        bool(ok_records) and bool(blocked_records),
        f"ok={len(ok_records)} blocked={len(blocked_records)}",
    )
    check(
        "导出历史含工件版本、类型与文件哈希",
        bool(ok_records)
        and ok_records[0]["file_sha256"]
        and ok_records[0]["audience"] in {"internal", "client"}
        and ok_records[0]["artifact_version"] >= 1,
        f"sha={ok_records[0]['file_sha256'][:12] if ok_records else '—'}",
    )

    # 8. 门禁：无证据 / 证据未确认 / 疑似个人信息
    no_ev = client.post(
        "/artifacts",
        json={"enterprise_id": enterprise_id, "kind": "manual", "title": "无证据结论", "content_md": "无证据的结论。"},
    )
    client.post(f"/artifacts/{no_ev.json()['id']}/approvals", json={"action": "approve"})
    r = client.post(f"/artifacts/{no_ev.json()['id']}/export", params={"audience": "internal"})
    check("无 evidence_refs 的结论导出被拦截（no_evidence）", "no_evidence" in export_codes(r), str(export_codes(r)))

    draft_card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": enterprise_id,
            "conclusion": "待确认结论",
            "quote": "希望每周能看到各岗位的漏斗数据，而不是月底手工汇总。",
            "source_file": SAMPLE.name,
            "authorization_status": "internal_only",
        },
    ).json()
    unconfirmed = client.post(
        "/artifacts",
        json={
            "enterprise_id": enterprise_id,
            "kind": "manual",
            "title": "引用未确认证据卡",
            "content_md": "引用未确认证据卡的结论。",
            "evidence_refs": [draft_card["id"]],
        },
    ).json()
    client.post(f"/artifacts/{unconfirmed['id']}/approvals", json={"action": "approve"})
    r = client.post(f"/artifacts/{unconfirmed['id']}/export", params={"audience": "internal"})
    check("引用未确认证据卡导出被拦截（evidence_not_approved）",
          "evidence_not_approved" in export_codes(r), str(export_codes(r)))

    pii_art = client.post(
        "/artifacts",
        json={
            "enterprise_id": enterprise_id,
            "kind": "manual",
            "title": "含疑似个人信息",
            "content_md": "联系人手机 13800000000。",
            "evidence_refs": [card_id],
        },
    ).json()
    client.post(f"/artifacts/{pii_art['id']}/approvals", json={"action": "approve"})
    r = client.post(f"/artifacts/{pii_art['id']}/export", params={"audience": "internal"})
    check("疑似个人信息导出被拦截（pii_detected）", "pii_detected" in export_codes(r), str(export_codes(r)))

    # 9. 下载地址可用且内容与上传一致
    dl = client.get(f"/files/{file_row['id']}/download")
    check("受控下载返回签名地址", dl.status_code == 200 and dl.json().get("url"), f"status={dl.status_code}")
    if dl.status_code == 200:
        got = httpx.get(dl.json()["url"], timeout=30.0)
        ok = got.status_code == 200 and hashlib.sha256(got.content).hexdigest() == sha
        check("下载内容 SHA256 与上传一致", ok, f"status={got.status_code}")

    # 10. 四张纸聚合详情
    detail = client.get(f"/enterprises/{enterprise_id}/detail")
    d = detail.json() if detail.status_code == 200 else {}
    check(
        "企业详情聚合四张纸与运行记录",
        detail.status_code == 200
        and d.get("counts", {}).get("evidence_cards", 0) >= 2
        and len(d.get("agent_runs", [])) == 3
        and len(d.get("artifacts", [])) >= 4,
        f"evidence={d.get('counts', {}).get('evidence_cards')} runs={len(d.get('agent_runs', []))}",
    )

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n合计 {len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)} 项，失败 {len(failed)} 项")
    print(f"冒烟企业 ID: {enterprise_id}")
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
