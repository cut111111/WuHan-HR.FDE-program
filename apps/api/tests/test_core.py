"""核心 API 测试：认证、权限、CRUD、文件、审计、健康。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import login


def test_health_reports_components(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["checks"]["postgres"] == "ok"
    assert "redis" in body["checks"]
    assert body["checks"]["object_store"] == "ok"
    assert body["capabilities"]["presidio"] == "not_connected"
    assert body["capabilities"]["llm"] in {"configured", "not_configured"}


def test_unauthenticated_business_api_is_401(client: TestClient) -> None:
    for path in ("/enterprises", "/evidence-cards", "/agent-runs", "/artifacts"):
        assert client.get(path).status_code == 401
    assert client.post("/enterprises", json={"name": "x"}).status_code == 401


def test_login_and_me(client: TestClient) -> None:
    bad = client.post("/auth/login", json={"email": "consultant@test.local", "password": "wrong"})
    assert bad.status_code == 401
    headers = login(client, "consultant")
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "consultant"


def test_role_permissions(client: TestClient) -> None:
    viewer = login(client, "viewer")
    created = client.post("/enterprises", json={"name": "越权企业"}, headers=viewer)
    assert created.status_code == 403

    consultant = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "某制造企业"}, headers=consultant)
    assert ent.status_code == 201

    card = client.post(
        "/evidence-cards",
        json={"enterprise_id": ent.json()["id"], "conclusion": "c", "evidence_refs": ["f1"]},
        headers=consultant,
    )
    assert card.status_code == 201
    approved = client.post(f"/evidence-cards/{card.json()['id']}/approve", json={}, headers=consultant)
    assert approved.status_code == 403  # 顾问不能自审


def test_enterprise_project_detail_flow(client: TestClient) -> None:
    headers = login(client, "consultant")
    ent = client.post(
        "/enterprises",
        json={"name": "武汉某集团", "industry": "制造", "authorization_status": "internal_only"},
        headers=headers,
    ).json()
    proj = client.post(
        "/projects",
        json={"enterprise_id": ent["id"], "name": "招聘诊断", "goal": "降低审批时长"},
        headers=headers,
    ).json()

    detail = client.get(f"/enterprises/{ent['id']}/detail", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["enterprise"]["name"] == "武汉某集团"
    assert body["projects"][0]["id"] == proj["id"]
    assert body["counts"]["evidence_cards"] == 0

    patched = client.patch(f"/enterprises/{ent['id']}", json={"stage": "已访谈"}, headers=headers)
    assert patched.json()["stage"] == "已访谈"

    assert client.delete(f"/projects/{proj['id']}", headers=headers).status_code == 204
    assert client.get(f"/projects/{proj['id']}", headers=headers).status_code == 404


def test_evidence_card_state_machine(client: TestClient) -> None:
    consultant = login(client, "consultant")
    reviewer = login(client, "reviewer")
    ent = client.post("/enterprises", json={"name": "状态机企业"}, headers=consultant).json()

    card = client.post(
        "/evidence-cards",
        json={"enterprise_id": ent["id"], "conclusion": "结论", "quote": "原文"},
        headers=consultant,
    ).json()

    no_refs = client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant)
    assert no_refs.status_code == 409
    assert "evidence_refs" in no_refs.json()["detail"]

    patched = client.patch(
        f"/evidence-cards/{card['id']}", json={"evidence_refs": ["file-1"]}, headers=consultant
    )
    assert patched.status_code == 200

    assert client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant).status_code == 200
    approved = client.post(f"/evidence-cards/{card['id']}/approve", json={}, headers=reviewer)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["confirmer"]

    locked = client.patch(f"/evidence-cards/{card['id']}", json={"conclusion": "改"}, headers=consultant)
    assert locked.status_code == 409


def test_soft_delete_and_audit_log(client: TestClient) -> None:
    consultant = login(client, "consultant")
    admin = login(client, "admin")
    ent = client.post("/enterprises", json={"name": "待删企业"}, headers=consultant).json()

    assert client.delete(f"/enterprises/{ent['id']}", headers=consultant).status_code == 204
    assert client.get(f"/enterprises/{ent['id']}", headers=consultant).status_code == 404

    logs = client.get("/audit-logs?entity=enterprise", headers=admin)
    assert logs.status_code == 200
    actions = [row["action"] for row in logs.json()]
    assert "create" in actions and "soft_delete" in actions
    assert client.get("/audit-logs", headers=consultant).status_code == 403


def test_file_upload_sha_and_unsupported(client: TestClient) -> None:
    consultant = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "文件企业"}, headers=consultant).json()

    txt = client.post(
        "/files",
        data={"enterprise_id": ent["id"]},
        files={"upload": ("访谈.txt", "客户说审批要等三天".encode("utf-8"), "text/plain")},
        headers=consultant,
    )
    assert txt.status_code == 201
    body = txt.json()
    assert body["parse_status"] == "text"
    assert len(body["sha256"]) == 64

    # PDF 已接入文本层：有文本层判为 pdf（扫描件会判 needs_ocr），docx 仍为 unsupported
    from tests.test_pdf_a1 import make_pdf

    pdf = client.post(
        "/files",
        data={"enterprise_id": ent["id"]},
        files={
            "upload": (
                "合同.pdf",
                make_pdf(["Contract terms are reviewed by the delivery lead."]),
                "application/pdf",
            )
        },
        headers=consultant,
    )
    assert pdf.status_code == 201
    assert pdf.json()["parse_status"] == "pdf"

    docx = client.post(
        "/files",
        data={"enterprise_id": ent["id"]},
        files={"upload": ("说明.docx", b"PK\x03\x04fake", "application/msword")},
        headers=consultant,
    )
    assert docx.status_code == 201
    assert docx.json()["parse_status"] == "unsupported"

    listing = client.get(f"/files?enterprise_id={ent['id']}", headers=consultant).json()
    assert len(listing) == 3

    dl = client.get(f"/files/{body['id']}/download", headers=consultant)
    assert dl.status_code == 200
    assert dl.json()["url"].startswith("http://127.0.0.1:9000/")


def test_agent_run_is_queued_then_needs_configuration(client: TestClient, drain) -> None:
    consultant = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "无模型企业"}, headers=consultant).json()
    run = client.post(
        "/agent-runs",
        json={"enterprise_id": ent["id"], "unit": "A1", "input_refs": []},
        headers=consultant,
    )
    assert run.status_code == 201
    body = run.json()
    assert body["status"] == "queued"
    assert body["draft_artifact_id"] is None
    assert body["cost"] is None

    drained = drain()
    assert drained == [body["id"]]

    got = client.get(f"/agent-runs/{body['id']}", headers=consultant).json()
    assert got["status"] == "needs_configuration"
    assert got["draft_artifact_id"] is None
    assert got["cost"] is None
    assert got["flags"][0]["code"] == "needs_configuration"
