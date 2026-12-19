"""真实样本接入清单：五项齐全登记、脱敏与授权校验、上传门禁。

覆盖：
1. 首次访问自动补齐五项，默认缺失 / 未脱敏 / 未授权；
2. 标记已提供但没有确认人 → 422；未脱敏却授权 → 422；
3. 未脱敏或未授权的清单项上传 → 422 拦截，提示明确；
4. 完成脱敏确认与授权后上传放行，且清单项按 item_key 记录。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import login

ITEMS = ["delivery_project", "product_manual", "case_cards", "event_data", "pricing_roles"]


def _enterprise(client: TestClient, headers: dict[str, str]) -> str:
    resp = client.post(
        "/enterprises",
        json={"name": "合成脱敏样本-清单", "industry": "离散制造"},
        headers=headers,
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def test_intake_defaults_and_validation(client: TestClient) -> None:
    h = login(client, "consultant")
    ent = _enterprise(client, h)

    items = client.get(f"/enterprises/{ent}/intake-items", headers=h)
    assert items.status_code == 200, items.text
    rows = items.json()
    assert [r["item_key"] for r in rows] == ITEMS
    assert all(r["status"] == "missing" and not r["desensitized"] for r in rows)
    assert all(r["authorization_scope"] == "none" for r in rows)

    # 已提供但没有确认人
    bad = client.put(
        f"/enterprises/{ent}/intake-items/delivery_project",
        json={"status": "provided", "desensitized": True, "authorization_scope": "internal", "confirmed_by": ""},
        headers=h,
    )
    assert bad.status_code == 422

    # 未脱敏却给授权
    bad2 = client.put(
        f"/enterprises/{ent}/intake-items/delivery_project",
        json={"status": "provided", "desensitized": False, "authorization_scope": "client", "confirmed_by": "张三"},
        headers=h,
    )
    assert bad2.status_code == 422

    # 未知清单项
    unknown = client.put(
        f"/enterprises/{ent}/intake-items/not_exists",
        json={"status": "provided", "desensitized": True, "authorization_scope": "internal", "confirmed_by": "张三"},
        headers=h,
    )
    assert unknown.status_code == 422


def test_upload_blocked_until_desensitized_and_authorized(client: TestClient) -> None:
    h = login(client, "consultant")
    ent = _enterprise(client, h)

    blocked = client.post(
        "/files",
        data={"enterprise_id": ent, "intake_item_key": "delivery_project"},
        files={"upload": ("sample.txt", b"demo content", "text/plain")},
        headers=h,
    )
    assert blocked.status_code == 422
    assert "未脱敏" in blocked.json()["detail"]

    # 仅脱敏但未授权
    client.put(
        f"/enterprises/{ent}/intake-items/delivery_project",
        json={"status": "provided", "desensitized": True, "authorization_scope": "none", "confirmed_by": "张三"},
        headers=h,
    )
    blocked2 = client.post(
        "/files",
        data={"enterprise_id": ent, "intake_item_key": "delivery_project"},
        files={"upload": ("sample.txt", b"demo content", "text/plain")},
        headers=h,
    )
    assert blocked2.status_code == 422
    assert "未授权" in blocked2.json()["detail"]

    # 脱敏 + 授权后放行
    ok = client.put(
        f"/enterprises/{ent}/intake-items/delivery_project",
        json={"status": "provided", "desensitized": True, "authorization_scope": "internal", "confirmed_by": "张三"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["confirmed_by"] == "张三"

    up = client.post(
        "/files",
        data={"enterprise_id": ent, "intake_item_key": "delivery_project"},
        files={"upload": ("sample.txt", b"demo content", "text/plain")},
        headers=h,
    )
    assert up.status_code == 201, up.text
