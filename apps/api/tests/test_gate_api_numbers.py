"""API 级门禁：人工工件也逃不过缺源数字校验。

覆盖：
1. 人工 A7 工件注入 case_card_id 后，客户版被 number_without_source 拦、内部版放行并带标记；
2. case_card_id 必须存在且属于同一企业，否则 422；
3. 补齐基线来源后客户版放行，证明拦截只指向缺源。

角色约定：创建/提交用 consultant（写权限），人工确认用 reviewer（复核权限）。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import login


def _enterprise(client: TestClient, headers: dict[str, str]) -> str:
    resp = client.post(
        "/enterprises",
        json={"name": "合成脱敏样本-门禁", "industry": "离散制造"},
        headers=headers,
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _evidence(client: TestClient, write_h: dict[str, str], review_h: dict[str, str], ent: str) -> str:
    resp = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": ent,
            "conclusion": "考勤靠手工汇总",
            "quote": "每月手工整理考勤约 40 小时",
            "source_file": "synthetic.txt",
            "authorization_status": "client_approved",
            "evidence_refs": ["synthetic.txt"],
        },
        headers=write_h,
    )
    assert resp.status_code in (200, 201), resp.text
    card = resp.json()
    sub = client.post(f"/evidence-cards/{card['id']}/submit", json={"reason": "确认"}, headers=write_h)
    assert sub.status_code < 400, sub.text
    appr = client.post(f"/evidence-cards/{card['id']}/approve", json={"reason": "确认"}, headers=review_h)
    assert appr.status_code < 400, appr.text
    return card["id"]


def _case(
    client: TestClient,
    write_h: dict[str, str],
    review_h: dict[str, str],
    ent: str,
    refs: list[str],
    code: str = "CASE-API-1",
    numbers: dict | None = None,
) -> str:
    payload = {
        "enterprise_id": ent,
        "code": code,
        "title": "缺基线来源的合成案例",
        "scenario": "考勤统计",
        "effect_metric": "月度考勤整理工时",
        "after_value": "下降 60%",
        "authorization_status": "client_approved",
        "evidence_refs": refs,
    }
    payload.update(numbers or {})
    resp = client.post("/case-cards", json=payload, headers=write_h)
    assert resp.status_code in (200, 201), resp.text
    case_id = resp.json()["id"]
    sub = client.post(f"/case-cards/{case_id}/submit", json={"reason": "确认"}, headers=write_h)
    assert sub.status_code < 400, sub.text
    appr = client.post(f"/case-cards/{case_id}/approve", json={"reason": "确认"}, headers=review_h)
    assert appr.status_code < 400, appr.text
    return case_id


def test_manual_a7_artifact_cannot_bypass_number_gate(client: TestClient, users):
    write_h = login(client, "consultant")
    review_h = login(client, "reviewer")
    ent = _enterprise(client, write_h)
    card = _evidence(client, write_h, review_h, ent)
    case_id = _case(client, write_h, review_h, ent, [card])

    resp = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent,
            "kind": "A7_case",
            "title": "人工案例工件",
            "content_md": "案例效果：月度考勤整理工时下降 60%。",
            "evidence_refs": [card],
            "authorization_status": "client_approved",
            "case_card_id": case_id,
        },
        headers=write_h,
    )
    assert resp.status_code == 201, resp.text
    art_id = resp.json()["id"]
    appr = client.post(
        f"/artifacts/{art_id}/approvals",
        json={"action": "approve", "reason": "确认"},
        headers=review_h,
    )
    assert appr.status_code < 400, appr.text

    client_resp = client.post(f"/artifacts/{art_id}/export?audience=client", headers=write_h)
    assert client_resp.status_code == 409, client_resp.text
    codes = [r["code"] for r in client_resp.json()["detail"]["reasons"]]
    assert "number_without_source" in codes

    internal_resp = client.post(f"/artifacts/{art_id}/export?audience=internal", headers=write_h)
    assert internal_resp.status_code == 200, internal_resp.text
    body = internal_resp.json()
    assert [w["code"] for w in body["warnings"]] == ["number_without_source"]

    # 已确认记录不可原地改（approved 为终态），用一张基线齐全的案例卡证明放行路径
    full_case = _case(
        client,
        write_h,
        review_h,
        ent,
        [card],
        code="CASE-API-2",
        numbers={
            "baseline_value": "40 小时/月",
            "baseline_source": "客户台账",
            "number_source": "客户验收单",
            # 本条验证的是缺源数字门禁，不掺样本案例规则
            "sample_type": "real",
        },
    )
    full_art = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent,
            "kind": "A7_case",
            "title": "基线齐全的人工案例工件",
            "content_md": "案例效果：月度考勤整理工时下降 60%（基线见案例卡）。",
            "evidence_refs": [card],
            "authorization_status": "client_approved",
            "case_card_id": full_case,
        },
        headers=write_h,
    )
    assert full_art.status_code == 201, full_art.text
    full_id = full_art.json()["id"]
    appr_full = client.post(
        f"/artifacts/{full_id}/approvals",
        json={"action": "approve", "reason": "确认"},
        headers=review_h,
    )
    assert appr_full.status_code < 400, appr_full.text
    ok_resp = client.post(f"/artifacts/{full_id}/export?audience=client", headers=write_h)
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["warnings"] == []


def test_manual_a7_without_case_card_is_blocked_for_client(client: TestClient, users):
    write_h = login(client, "consultant")
    review_h = login(client, "reviewer")
    ent = _enterprise(client, write_h)
    card = _evidence(client, write_h, review_h, ent)

    resp = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent,
            "kind": "A7_case",
            "title": "未关联案例卡的人工工件",
            "content_md": "案例效果：效率提升 3 倍。",
            "evidence_refs": [card],
            "authorization_status": "client_approved",
        },
        headers=write_h,
    )
    assert resp.status_code == 201, resp.text
    art_id = resp.json()["id"]
    appr = client.post(
        f"/artifacts/{art_id}/approvals",
        json={"action": "approve", "reason": "确认"},
        headers=review_h,
    )
    assert appr.status_code < 400, appr.text

    client_resp = client.post(f"/artifacts/{art_id}/export?audience=client", headers=write_h)
    assert client_resp.status_code == 409, client_resp.text
    assert "number_without_source" in [r["code"] for r in client_resp.json()["detail"]["reasons"]]

    internal_resp = client.post(f"/artifacts/{art_id}/export?audience=internal", headers=write_h)
    assert internal_resp.status_code == 200, internal_resp.text


def test_case_card_id_must_belong_to_enterprise(client: TestClient, users):
    write_h = login(client, "consultant")
    review_h = login(client, "reviewer")
    ent_a = _enterprise(client, write_h)
    ent_b = _enterprise(client, write_h)
    card = _evidence(client, write_h, review_h, ent_a)
    case_id = _case(client, write_h, review_h, ent_a, [card])

    resp = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent_b,
            "kind": "A7_case",
            "title": "跨企业注入",
            "content_md": "占位",
            "case_card_id": case_id,
        },
        headers=write_h,
    )
    assert resp.status_code == 422, resp.text
    assert "不属于该企业" in resp.text

    resp = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent_b,
            "kind": "A7_case",
            "title": "不存在的案例",
            "content_md": "占位",
            "case_card_id": "not-exists",
        },
        headers=write_h,
    )
    assert resp.status_code == 422, resp.text
