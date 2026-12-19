"""校准相关：reasoning_effort 覆盖与案例卡数字门禁。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.gates import check_export
from app.models import Artifact, ArtifactVersion, CaseCard, Enterprise, User


def _mk_enterprise(db: Session, user: User) -> Enterprise:
    ent = Enterprise(name="门禁测试企业", industry="测试", size="测试", region="测试", created_by=user.id)
    db.add(ent)
    db.commit()
    return ent


def _mk_case_artifact(db: Session, user: User, ent: Enterprise, card: CaseCard) -> tuple[Artifact, ArtifactVersion]:
    art = Artifact(
        enterprise_id=ent.id,
        kind="A7_case",
        title="案例卡门禁测试",
        status="approved",
        current_version=1,
        authorization_status="client_approved",
        created_by=user.id,
    )
    db.add(art)
    db.flush()
    ver = ArtifactVersion(
        artifact_id=art.id,
        version=1,
        content_md="# 案例卡",
        content_json={"case_card_id": card.id},
        evidence_refs=[],
        created_by=user.id,
    )
    db.add(ver)
    db.commit()
    return art, ver


def test_number_without_source_blocks_client_export(db_session: Session, users: dict[str, User]) -> None:
    user = users["admin"]
    ent = _mk_enterprise(db_session, user)
    card = CaseCard(
        code="EX-TEST-1",
        enterprise_id=ent.id,
        title="缺基线数字的案例",
        effect_metric="排产效率提升",
        baseline_value="",
        baseline_source="",
        after_value="",
        number_source="",
        authorization_status="client_approved",
        status="approved",
        created_by=user.id,
    )
    db_session.add(card)
    db_session.commit()
    art, ver = _mk_case_artifact(db_session, user, ent, card)

    codes = [r["code"] for r in check_export(db_session, art, ver, "client")]
    assert "number_without_source" in codes
    # 内部版不拦截，但按 client_only 记录告警，便于内部复核时提示
    internal = {r["code"]: r for r in check_export(db_session, art, ver, "internal")}
    assert internal.get("number_without_source", {}).get("severity") == "client_only"


def test_complete_numbers_pass_number_gate(db_session: Session, users: dict[str, User]) -> None:
    user = users["admin"]
    ent = _mk_enterprise(db_session, user)
    card = CaseCard(
        code="EX-TEST-2",
        enterprise_id=ent.id,
        title="数字齐全的案例",
        effect_metric="排产效率提升",
        baseline_value="3 小时/日",
        baseline_source="2026-11 访谈记录",
        after_value="1.5 小时/日",
        number_source="试点两周日志",
        authorization_status="client_approved",
        status="approved",
        created_by=user.id,
    )
    db_session.add(card)
    db_session.commit()
    art, ver = _mk_case_artifact(db_session, user, ent, card)

    codes = [r["code"] for r in check_export(db_session, art, ver, "client")]
    assert "number_without_source" not in codes


def test_run_reasoning_effort_override_is_persisted(client, drain) -> None:
    from tests.conftest import login

    headers = login(client, "consultant")
    ent = client.post("/enterprises", json={"name": "覆盖测试企业"}, headers=headers).json()
    run = client.post(
        "/agent-runs",
        json={
            "enterprise_id": ent["id"],
            "unit": "A1",
            "input_refs": [],
            "reasoning_effort": "medium",
            "idempotency_key": "override-effort-1",
        },
        headers=headers,
    ).json()
    drain()
    got = client.get(f"/agent-runs/{run['id']}", headers=headers).json()
    assert got["reasoning_effort"] == "medium"
    assert got["status"] == "needs_configuration"
