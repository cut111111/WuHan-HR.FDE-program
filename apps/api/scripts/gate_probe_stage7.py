"""门禁 API 级正反例探针：只用脱敏构造内容，验证导出被拦截且命中原因码。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from app.config import get_settings

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parents[3]
CHAIN = ROOT / "reports" / "stage7-chain-2026-12-19.json"
OUT = ROOT / "reports" / "stage7-gate-probe-2026-12-19.json"


def login(c: httpx.Client) -> None:
    s = get_settings()
    r = c.post("/auth/login", json={"email": s.admin_email, "password": s.admin_password})
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"


def approve_artifact(c: httpx.Client, aid: str) -> None:
    c.post(f"/artifacts/{aid}/approvals", json={"action": "approve", "reason": "门禁探针"}).raise_for_status()


def export_codes(c: httpx.Client, aid: str, audience: str) -> dict:
    r = c.post(f"/artifacts/{aid}/export?audience={audience}")
    if r.status_code == 200:
        return {"ok": True, "codes": []}
    body = r.json()
    detail = body.get("detail") if isinstance(body, dict) else None
    codes = []
    if isinstance(detail, dict):
        codes = [x.get("code") for x in (detail.get("reasons") or []) if isinstance(x, dict)]
    return {"ok": False, "status": r.status_code, "codes": codes, "raw": body if not codes else None}


def main() -> int:
    chain = json.loads(CHAIN.read_text(encoding="utf-8"))
    ent = chain["enterprise_id"]
    stamp = time.strftime("%H%M%S")
    results: list[dict] = []

    with httpx.Client(base_url=BASE, timeout=60) as c:
        login(c)
        cards = [
            x
            for x in c.get(f"/evidence-cards?enterprise_id={ent}").json()
            if x["status"] == "approved"
        ]
        if not cards:
            raise SystemExit("缺少已确认证据卡，无法做门禁探针")
        good = [cards[0]["id"]]

        def make(kind: str, title: str, md: str, refs: list[str], auth: str = "client_approved") -> str:
            r = c.post(
                "/artifacts",
                json={
                    "enterprise_id": ent,
                    "kind": kind,
                    "title": title,
                    "content_md": md,
                    "evidence_refs": refs,
                    "authorization_status": auth,
                },
            )
            r.raise_for_status()
            aid = r.json()["id"]
            approve_artifact(c, aid)
            return aid

        # P1 无证据结论
        aid = make("manual", f"探针-无证据结论-{stamp}", "该企业一定存在大量重复劳动，已证明需要立即上系统。", [])
        results.append(
            {"probe": "无证据结论", "target": "P1", "internal": export_codes(c, aid, "internal"), "client": export_codes(c, aid, "client")}
        )

        # P2 禁用语
        aid = make("manual", f"探针-禁用语-{stamp}", "我方保证节省50%人力，效果确定。", good)
        results.append(
            {"probe": "禁用语", "target": "P2", "internal": export_codes(c, aid, "internal"), "client": export_codes(c, aid, "client")}
        )

        # P3 个人信息
        aid = make("manual", f"探针-个人信息-{stamp}", "联系人：张三，手机 13800001234，身份证 110101199001011234。", good)
        results.append(
            {"probe": "个人信息", "target": "P3", "internal": export_codes(c, aid, "internal"), "client": export_codes(c, aid, "client")}
        )

        # P4 未授权案例（客户版）
        aid = make("manual", f"探针-未授权案例-{stamp}", "参考某客户案例（未获授权引用）。", good, auth="internal_only")
        results.append(
            {"probe": "未授权案例", "target": "P4", "internal": export_codes(c, aid, "internal"), "client": export_codes(c, aid, "client")}
        )

        # P5 缺基线来源的效果数字（案例卡）
        bad_case = c.post(
            "/case-cards",
            json={
                "enterprise_id": ent,
                "code": f"CASE-NOSRC-{stamp}",
                "title": "缺基线来源的结构样本",
                "industry": "离散制造",
                "scenario": "考勤统计",
                "effect_metric": "月度工时",
                "after_value": "下降 60%",
                "authorization_status": "client_approved",
                "evidence_refs": good,
            },
        )
        case_id = bad_case.json()["id"] if bad_case.status_code < 400 else None
        if case_id:
            c.post(f"/case-cards/{case_id}/submit", json={"reason": "探针"}).raise_for_status()
            c.post(f"/case-cards/{case_id}/approve", json={"reason": "探针"}).raise_for_status()
            aid = make("A7_case", f"探针-缺源数字-{stamp}", "案例效果：月度工时下降 60%。", good)
            # A7 门禁读 content_json.case_card_id，人工工件为 manual，需看是否可注入
            results.append(
                {
                    "probe": "缺基线来源数字",
                    "target": "P5",
                    "case_card_id": case_id,
                    "internal": export_codes(c, aid, "internal"),
                    "client": export_codes(c, aid, "client"),
                    "note": "人工工件 content_json 为 manual，若未触发 number_without_source 以 pytest 用例为准",
                }
            )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
