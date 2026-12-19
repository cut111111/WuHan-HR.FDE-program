"""可用性与安全：登录限流锁定、异步队列、幂等、导出历史、用户管理、模型适配层。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import llm as llm_module
from app.config import get_settings
from app.deps import get_enqueuer
from app.llm import LLMClient, LLMError
from app.main import app

from .conftest import PASSWORD, login


# ---------- 登录限流 / 锁定 ----------


def test_login_lockout_after_max_failures(client: TestClient) -> None:
    settings = get_settings()
    max_failures = max(1, settings.login_max_failures)

    for i in range(max_failures):
        resp = client.post(
            "/auth/login", json={"email": "reviewer@test.local", "password": "wrong-pass"}
        )
        assert resp.status_code == 401, resp.text

    blocked = client.post(
        "/auth/login", json={"email": "reviewer@test.local", "password": PASSWORD}
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0
    # 锁定期间即使密码正确也不放行
    assert blocked.json()["detail"]

    admin = login(client, "admin")
    logs = client.get("/audit-logs?entity=user", headers=admin).json()
    actions = {row["action"] for row in logs}
    assert "login_failed" in actions and "login_blocked" in actions


def test_login_success_resets_failure_window(client: TestClient) -> None:
    for _ in range(2):
        assert (
            client.post(
                "/auth/login", json={"email": "viewer@test.local", "password": "wrong"}
            ).status_code
            == 401
        )
    ok = client.post("/auth/login", json={"email": "viewer@test.local", "password": PASSWORD})
    assert ok.status_code == 200
    # 成功登录后重新计数，不会立刻被锁
    again = client.post("/auth/login", json={"email": "viewer@test.local", "password": "wrong"})
    assert again.status_code == 401


# ---------- 异步队列与幂等 ----------


def test_agent_run_idempotency_key_dedupes(client: TestClient, queue_ids: list[str]) -> None:
    consultant = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "幂等企业"}, headers=consultant).json()
    payload = {
        "enterprise_id": ent["id"],
        "unit": "A1",
        "input_refs": [],
        "idempotency_key": "req-001",
    }
    first = client.post("/agent-runs", json=payload, headers=consultant)
    second = client.post("/agent-runs", json=payload, headers=consultant)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert queue_ids == [first.json()["id"]]

    runs = client.get(f"/agent-runs?enterprise_id={ent['id']}", headers=consultant).json()
    assert len(runs) == 1


def test_queue_unavailable_marks_run_failed(client: TestClient) -> None:
    app.dependency_overrides[get_enqueuer] = lambda: (lambda run_id, trace_id: False)
    try:
        consultant = login(client, "consultant")
        ent = client.post("/enterprises", json={"name": "队列故障企业"}, headers=consultant).json()
        resp = client.post(
            "/agent-runs", json={"enterprise_id": ent["id"], "unit": "A1"}, headers=consultant
        )
        assert resp.status_code == 503
        runs = client.get(f"/agent-runs?enterprise_id={ent['id']}", headers=consultant).json()
        assert runs[0]["status"] == "failed"
        assert runs[0]["error"] == "queue_unavailable"
    finally:
        app.dependency_overrides.pop(get_enqueuer, None)


def test_run_status_filter(client: TestClient, queue_ids: list[str]) -> None:
    consultant = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "状态筛选企业"}, headers=consultant).json()
    client.post("/agent-runs", json={"enterprise_id": ent["id"], "unit": "A3"}, headers=consultant)
    queued = client.get("/agent-runs?status=queued", headers=consultant).json()
    assert len(queued) == 1
    assert client.get("/agent-runs?status=succeeded", headers=consultant).json() == []


# ---------- 导出历史 ----------


def test_export_history_records_blocked_and_ok(client: TestClient) -> None:
    consultant = login(client, "consultant")
    reviewer = login(client, "reviewer")
    ent = client.post("/enterprises", json={"name": "导出历史企业"}, headers=consultant).json()

    card = client.post(
        "/evidence-cards",
        json={
            "enterprise_id": ent["id"],
            "conclusion": "有原文的结论",
            "quote": "招聘审批平均要等2.5个工作日",
            "evidence_refs": ["f-1"],
            "authorization_status": "client_approved",
        },
        headers=consultant,
    ).json()
    client.post(f"/evidence-cards/{card['id']}/submit", json={}, headers=consultant)
    client.post(f"/evidence-cards/{card['id']}/approve", json={}, headers=reviewer)

    art = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent["id"],
            "title": "导出历史草稿",
            "content_md": "不含个人信息的内容。",
            "evidence_refs": [card["id"]],
            "authorization_status": "client_approved",
        },
        headers=consultant,
    ).json()

    blocked = client.post(f"/artifacts/{art['id']}/export?audience=client", headers=consultant)
    assert blocked.status_code == 409

    client.post(f"/artifacts/{art['id']}/approvals", json={"action": "approve"}, headers=reviewer)
    ok = client.post(f"/artifacts/{art['id']}/export?audience=client", headers=consultant)
    assert ok.status_code == 200

    records = client.get(f"/exports?enterprise_id={ent['id']}", headers=consultant).json()
    assert len(records) == 2
    by_result = {row["result"]: row for row in records}

    assert by_result["blocked"]["gate_codes"]
    assert by_result["blocked"]["file_sha256"] == ""
    assert by_result["blocked"]["actor_role"] == "consultant"

    good = by_result["ok"]
    assert len(good["file_sha256"]) == 64
    assert good["audience"] == "client"
    assert good["filename"].endswith(".md")
    assert good["artifact_version"] == 1

    only_ok = client.get(f"/exports?enterprise_id={ent['id']}&result=ok", headers=consultant).json()
    assert len(only_ok) == 1


# ---------- 用户与角色 ----------


def test_admin_updates_user_role_and_deactivation(client: TestClient) -> None:
    admin = login(client, "admin")
    users = client.get("/users", headers=admin).json()
    viewer = next(u for u in users if u["email"] == "viewer@test.local")

    forbidden = client.patch(f"/users/{viewer['id']}", json={"role": "consultant"}, headers=login(client, "consultant"))
    assert forbidden.status_code == 403

    promoted = client.patch(f"/users/{viewer['id']}", json={"role": "consultant"}, headers=admin)
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "consultant"

    admin_me = client.get("/auth/me", headers=admin).json()
    self_off = client.patch(f"/users/{admin_me['id']}", json={"is_active": False}, headers=admin)
    assert self_off.status_code == 409

    off = client.patch(f"/users/{viewer['id']}", json={"is_active": False}, headers=admin)
    assert off.status_code == 200
    denied = client.post(
        "/auth/login", json={"email": "viewer@test.local", "password": PASSWORD}
    )
    assert denied.status_code == 401


# ---------- 模型适配层（MiniMax / OpenAI 兼容） ----------


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict:
        return self._payload


@pytest.fixture()
def llm_env(monkeypatch: pytest.MonkeyPatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:9999/v1", raising=False)
    monkeypatch.setattr(settings, "llm_api_key", "test-key", raising=False)
    monkeypatch.setattr(settings, "llm_model", "minimax-test", raising=False)
    monkeypatch.setattr(settings, "llm_max_retries", 0, raising=False)
    monkeypatch.setattr(settings, "llm_parse_retries", 2, raising=False)
    monkeypatch.setattr(settings, "llm_truncation_bump_cap", 24000, raising=False)
    return settings


def test_llm_ignores_reasoning_content_and_reads_content(
    llm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None):  # noqa: ANN001
        captured["url"] = url
        captured["json"] = json
        return _FakeResponse(
            {
                "model": "MiniMax-M2",
                "choices": [
                    {
                        "message": {
                            "content": '{"cards": []}',
                            "reasoning_content": "内部思考不应进入工件",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 7,
                    "total_tokens": 18,
                    "prompt_tokens_details": {"cached_tokens": 3},
                },
            }
        )

    monkeypatch.setattr(llm_module.httpx, "post", fake_post)

    data, meta = LLMClient().complete_json("system", "user", effort="low", max_completion_tokens=8000)
    assert data == {"cards": []}
    assert meta["reasoning_present"] is True
    assert "内部思考" not in str(data)
    assert meta["usage"] == {
        "input_tokens": 11,
        "cached_input_tokens": 3,
        "output_tokens": 7,
        "total_tokens": 18,
    }
    # 估算成本：未缓存 8 * 1 + 缓存 3 * 0.1 + 输出 7 * 4 = 36.3 => 0.0000363 元
    assert meta["cost"]["estimated"] is True
    assert meta["cost"]["note"] == "估算，以账单为准"
    assert meta["cost"]["amount"] == pytest.approx(0.0000363)
    assert meta["finish_reason"] == "stop"
    # 请求体：显式 effort + max_completion_tokens；不发 temperature/top_p/response_format
    body = captured["json"]
    assert body["reasoning_effort"] == "low"
    assert body["max_completion_tokens"] == 8000
    for forbidden in ("temperature", "top_p", "response_format"):
        assert forbidden not in body
    assert "test-key" not in str(body)
    assert captured["url"].endswith("/chat/completions")


def test_llm_rejects_empty_content_and_missing_usage(
    llm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        llm_module.httpx,
        "post",
        lambda *a, **k: _FakeResponse(
            {
                "choices": [
                    {"message": {"content": "", "reasoning_content": "只有思考"}, "finish_reason": "stop"}
                ],
                "usage": {},
            }
        ),
    )
    with pytest.raises(LLMError):
        LLMClient().complete_json("s", "u", effort="medium", max_completion_tokens=12000)

    monkeypatch.setattr(
        llm_module.httpx,
        "post",
        lambda *a, **k: _FakeResponse(
            {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
        ),
    )
    data, meta = LLMClient().complete_json("s", "u", effort="medium", max_completion_tokens=12000)
    assert data == {}
    assert meta["usage"] == {
        "input_tokens": None,
        "cached_input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
    }
    assert meta["cost"] is None


def test_llm_truncation_bumps_budget_once_then_succeeds(
    llm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    budgets: list[int] = []

    def fake_post(url, json=None, headers=None, timeout=None):  # noqa: ANN001
        budgets.append(json["max_completion_tokens"])
        if len(budgets) == 1:
            return _FakeResponse(
                {
                    "choices": [{"message": {"content": '{"partial":'}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 8000, "total_tokens": 8005},
                }
            )
        return _FakeResponse(
            {
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15},
            }
        )

    monkeypatch.setattr(llm_module.httpx, "post", fake_post)
    data, meta = LLMClient().complete_json("s", "u", effort="low", max_completion_tokens=8000)
    assert data == {"ok": True}
    assert budgets == [8000, 16000]
    assert meta["truncation_bump"] is True


def test_llm_truncation_twice_fails_without_result(
    llm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        llm_module.httpx,
        "post",
        lambda *a, **k: _FakeResponse(
            {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        ),
    )
    with pytest.raises(LLMError) as exc:
        LLMClient().complete_json("s", "u", effort="low", max_completion_tokens=8000)
    assert exc.value.code == "output_truncated"


def test_llm_parse_retry_then_success(llm_env, monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = ["这不是 JSON", '{"cards": []}']

    def fake_post(url, json=None, headers=None, timeout=None):  # noqa: ANN001
        return _FakeResponse(
            {
                "choices": [{"message": {"content": bodies.pop(0)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )

    monkeypatch.setattr(llm_module.httpx, "post", fake_post)
    data, meta = LLMClient().complete_json("s", "u", effort="medium", max_completion_tokens=12000)
    assert data == {"cards": []}
    assert meta["parse_retries"] == 1


def test_llm_parse_retries_exhausted(llm_env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        llm_module.httpx,
        "post",
        lambda *a, **k: _FakeResponse(
            {"choices": [{"message": {"content": "not json"}, "finish_reason": "stop"}]}
        ),
    )
    with pytest.raises(LLMError) as exc:
        LLMClient().complete_json("s", "u", effort="medium", max_completion_tokens=12000)
    assert exc.value.code == "json_unparsable"
