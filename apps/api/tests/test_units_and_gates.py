"""A1/A3/A7 单元与导出闸门测试。

模型路径用假 LLM 传输层（monkeypatch）验证解析与校验逻辑，
不产生任何"看似真实"的示例结论；断言只针对结构与门禁行为。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.units import LLMClient

from .conftest import login

SOURCE_TEXT = "客户HR经理说：招聘审批平均要等2.5个工作日，其中1.8天在等签批。\n\n子公司提一次，集团还要再提一次。"


@pytest.fixture()
def llm_on(monkeypatch: pytest.MonkeyPatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:9999/v1", raising=False)
    monkeypatch.setattr(settings, "llm_api_key", "test-key", raising=False)
    monkeypatch.setattr(settings, "llm_model", "test-model", raising=False)
    return settings


def _make_enterprise(client: TestClient, headers: dict, name: str = "单元测试企业") -> str:
    return client.post("/enterprises", json={"name": name}, headers=headers).json()["id"]


def _upload_txt(client: TestClient, headers: dict, enterprise_id: str, text: str) -> str:
    resp = client.post(
        "/files",
        data={"enterprise_id": enterprise_id},
        files={"upload": ("访谈.txt", text.encode("utf-8"), "text/plain")},
        headers=headers,
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def test_a1_creates_cards_and_drops_hallucinated_quote(
    client: TestClient, llm_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    consultant = login(client, "consultant")
    ent = _make_enterprise(client, consultant)
    file_id = _upload_txt(client, consultant, ent, SOURCE_TEXT)

    def fake_complete(self, system: str, user: str):  # noqa: ANN001
        return (
            {
                "cards": [
                    {
                        "conclusion": "招聘审批平均2.5个工作日，其中1.8天在等签批",
                        "quote": "招聘审批平均要等2.5个工作日，其中1.8天在等签批",
                        "locator": "第1段",
                        "speaker": "客户HR经理",
                        "source_type": "访谈",
                        "authorization_status": "internal_only",
                        "confirmer": "李工",
                        "pending_item": "2.5是否为均值",
                    },
                    {
                        "conclusion": "编造的结论",
                        "quote": "这句话原文里根本没有",
                        "locator": "第9段",
                    },
                ]
            },
            {"model": "test-model"},
        )

    monkeypatch.setattr(LLMClient, "complete_json", fake_complete)

    run = client.post(
        "/agent-runs",
        json={"enterprise_id": ent, "unit": "A1", "input_refs": [file_id]},
        headers=consultant,
    )
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["status"] == "succeeded"
    assert body["draft_artifact_id"]
    assert len(body["evidence_refs"]) == 1
    assert any(f["code"] == "dropped_quote_not_found" for f in body["flags"])

    cards = client.get(f"/evidence-cards?enterprise_id={ent}", headers=consultant).json()
    assert len(cards) == 1
    assert cards[0]["source_file"] == "访谈.txt"
    assert cards[0]["status"] == "draft"
    assert cards[0]["authorization_status"] == "internal_only"
    assert cards[0]["quote"].startswith("招聘审批平均要等")


def test_a3_requires_evidence_and_marks_pending(
    client: TestClient, llm_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    consultant = login(client, "consultant")
    reviewer = login(client, "reviewer")
    ent = _make_enterprise(client, consultant, "A3企业")
    file_id = _upload_txt(client, consultant, ent, SOURCE_TEXT)

    card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": ent,
            "conclusion": "审批2.5天",
            "quote": "招聘审批平均要等2.5个工作日",
            "evidence_refs": [file_id],
            "authorization_status": "internal_only",
        },
        headers=consultant,
    ).json()
    client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant)
    client.post(f"/evidence-cards/{card['id']}/approve", json={}, headers=reviewer)

    def fake_complete(self, system: str, user: str):  # noqa: ANN001
        return (
            {
                "summary": [
                    {
                        "section": "招聘审批",
                        "point": "审批链路平均2.5个工作日",
                        "evidence_refs": [card["id"]],
                        "confidence": "中",
                    },
                    {
                        "section": "培训体系",
                        "point": "",
                        "evidence_refs": [],
                        "pending_evidence": True,
                    },
                ]
            },
            {"model": "test-model"},
        )

    monkeypatch.setattr(LLMClient, "complete_json", fake_complete)

    run = client.post(
        "/agent-runs", json={"enterprise_id": ent, "unit": "A3"}, headers=consultant
    ).json()
    assert run["status"] == "succeeded"
    assert card["id"] in run["evidence_refs"]
    assert any(f["code"] == "has_pending_evidence" for f in run["flags"])

    art = client.get(f"/artifacts/{run['draft_artifact_id']}", headers=consultant).json()
    assert art["artifact"]["status"] == "draft"
    assert "待补证据" in art["version"]["content_md"]


def test_a3_without_evidence_fails(client: TestClient, llm_on) -> None:
    consultant = login(client, "consultant")
    ent = _make_enterprise(client, consultant, "空证据企业")
    run = client.post(
        "/agent-runs", json={"enterprise_id": ent, "unit": "A3"}, headers=consultant
    ).json()
    assert run["status"] == "failed"
    assert run["error"].startswith("input_invalid")


def test_a7_numbers_without_baseline_are_cleared(
    client: TestClient, llm_on, monkeypatch: pytest.MonkeyPatch
) -> None:
    consultant = login(client, "consultant")
    reviewer = login(client, "reviewer")
    ent = _make_enterprise(client, consultant, "A7企业")
    file_id = _upload_txt(client, consultant, ent, SOURCE_TEXT)

    card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": ent,
            "conclusion": "审批2.5天",
            "quote": "招聘审批平均要等2.5个工作日",
            "evidence_refs": [file_id],
            "authorization_status": "internal_only",
        },
        headers=consultant,
    ).json()
    client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant)
    client.post(f"/evidence-cards/{card['id']}/approve", json={}, headers=reviewer)

    def fake_complete(self, system: str, user: str):  # noqa: ANN001
        return (
            {
                "title": "招聘审批提效",
                "scenario": "招聘审批",
                "original_process": "人工催办",
                "approach": "自动分诊",
                "human_kept_steps": "最终签批",
                "effect_metric": "单笔审批时长",
                "baseline_value": "2.5天",
                "after_value": "1.1天",
                "baseline_source": "",
                "number_source": "",
                "risks": "",
                "evidence_refs": [card["id"], "not-exist-id"],
            },
            {"model": "test-model"},
        )

    monkeypatch.setattr(LLMClient, "complete_json", fake_complete)

    run = client.post(
        "/agent-runs", json={"enterprise_id": ent, "unit": "A7"}, headers=consultant
    ).json()
    assert run["status"] == "succeeded"
    codes = {f["code"] for f in run["flags"]}
    assert "missing_baseline_source" in codes
    assert "dropped_invalid_evidence_refs" in codes
    assert run["authorization_status"] == "internal_only"

    art = client.get(f"/artifacts/{run['draft_artifact_id']}", headers=consultant).json()
    assert "1.1" not in art["version"]["content_md"].split("改造后")[1].split("\n")[0]


def _approved_artifact(client: TestClient, headers: dict, ent: str, content: str, auth: str, refs: list[str]) -> str:
    art = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent,
            "title": "人工草稿",
            "content_md": content,
            "evidence_refs": refs,
            "authorization_status": auth,
        },
        headers=headers,
    )
    assert art.status_code == 201, art.text
    return art.json()["id"]


def test_export_gates(client: TestClient) -> None:
    consultant = login(client, "consultant")
    reviewer = login(client, "reviewer")
    ent = _make_enterprise(client, consultant, "门禁企业")

    card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": ent,
            "conclusion": "有原文的结论",
            "quote": "招聘审批平均要等2.5个工作日",
            "evidence_refs": ["f-1"],
            "authorization_status": "client_approved",
        },
        headers=consultant,
    ).json()
    client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant)
    client.post(f"/evidence-cards/{card['id']}/approve", json={}, headers=reviewer)

    art = _approved_artifact(client, consultant, ent, "正常内容，无个人信息。", "client_approved", [card["id"]])

    # 未人工确认 → 拦截
    blocked = client.post(f"/artifacts/{art}/export?audience=internal", headers=consultant)
    assert blocked.status_code == 409
    assert "not_approved" in [r["code"] for r in blocked.json()["detail"]["reasons"]]

    client.post(f"/artifacts/{art}/approvals", json={"action": "approve"}, headers=reviewer)

    ok = client.post(f"/artifacts/{art}/export?audience=client", headers=consultant)
    assert ok.status_code == 200
    assert "正常内容" in ok.json()["markdown"]

    # 无证据
    empty = _approved_artifact(client, consultant, ent, "无证据结论", "client_approved", [])
    client.post(f"/artifacts/{empty}/approvals", json={"action": "approve"}, headers=reviewer)
    r = client.post(f"/artifacts/{empty}/export?audience=client", headers=consultant)
    assert r.status_code == 409
    assert "no_evidence" in [x["code"] for x in r.json()["detail"]["reasons"]]

    # 未授权案例进客户版
    unauth = _approved_artifact(client, consultant, ent, "内部案例", "internal_only", [card["id"]])
    client.post(f"/artifacts/{unauth}/approvals", json={"action": "approve"}, headers=reviewer)
    r = client.post(f"/artifacts/{unauth}/export?audience=client", headers=consultant)
    assert r.status_code == 409
    assert "unauthorized_case" in [x["code"] for x in r.json()["detail"]["reasons"]]
    assert client.post(f"/artifacts/{unauth}/export?audience=internal", headers=consultant).status_code == 200

    # 疑似个人信息
    pii_art = _approved_artifact(
        client, consultant, ent, "联系 13800138000 或 hr@example.com", "client_approved", [card["id"]]
    )
    client.post(f"/artifacts/{pii_art}/approvals", json={"action": "approve"}, headers=reviewer)
    r = client.post(f"/artifacts/{pii_art}/export?audience=client", headers=consultant)
    assert r.status_code == 409
    reasons = r.json()["detail"]["reasons"]
    pii_reason = [x for x in reasons if x["code"] == "pii_detected"]
    assert pii_reason
    assert "13800138000" not in pii_reason[0]["message"]  # 不回显原文
