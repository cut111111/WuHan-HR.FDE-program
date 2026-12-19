"""A6 空案例措辞：客户版中性、内部版留真实原因与门禁码。"""

from __future__ import annotations

import pytest

from tests.conftest import login
from app import units
from app.models import (
    Artifact,
    ArtifactVersion,
    CapabilityItem,
    CaseCard,
    Enterprise,
    EvidenceCard,
    Project,
)


class _FakeSettings:
    llm_configured = True
    llm_model = "MiniMax-M3.1-Flash"
    llm_price_label = "测试价"

    def effort_for(self, unit: str) -> str:
        return "medium"

    def max_completion_tokens_for(self, unit: str) -> int:
        return 1200


_META = {
    "model": "MiniMax-M3.1-Flash",
    "reasoning_effort": "medium",
    "finish_reason": "stop",
    "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 20},
    "duration_ms": 5,
    "requests": 1,
    "parse_retries": 0,
    "max_completion_tokens": 1200,
}


@pytest.fixture()
def fake_llm(monkeypatch):
    payload: dict = {"data": {}}

    class _Client:
        def __init__(self, model=None):
            self.model = model

        def complete_json(self, system, user, **kwargs):
            return payload["data"], dict(_META)

    monkeypatch.setattr(units, "LLMClient", _Client)
    monkeypatch.setattr(units, "get_settings", lambda: _FakeSettings())
    return payload


@pytest.fixture()
def base(db_session, users):
    user = users["consultant"]
    ent = Enterprise(name="空案例措辞企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    proj = Project(enterprise_id=ent.id, name="P1", created_by=user.id)
    db_session.add(proj)
    card = EvidenceCard(
        enterprise_id=ent.id,
        project_id=proj.id,
        conclusion="考勤人工整理耗时",
        quote="每月手工整理考勤约 40 小时",
        source_file="a.txt",
        status="approved",
        authorization_status="client_approved",
    )
    cap = CapabilityItem(
        name="考勤自动化",
        code="CAP-1",
        one_liner="自动汇总考勤",
        maturity="已交付",
        status="approved",
    )
    # 只有样本案例：不能进可引用案例
    sample = CaseCard(
        enterprise_id=ent.id,
        code="CASE-SYN",
        title="合成脱敏样本考勤项目",
        sample_type="synthetic",
        authorization_status="client_approved",
        status="approved",
    )
    db_session.add_all([card, cap, sample])
    db_session.commit()
    return {"db": db_session, "user": user, "ent": ent, "proj": proj, "card": card, "sample": sample}


def _artifact(db, ent, user, kind, content_json, refs):
    art = Artifact(
        enterprise_id=ent.id,
        kind=kind,
        title=kind,
        status="approved",
        current_version=1,
        authorization_status="client_approved",
        created_by=user.id,
    )
    db.add(art)
    db.flush()
    db.add(
        ArtifactVersion(
            artifact_id=art.id,
            version=1,
            content_md=f"# {kind}",
            content_json=content_json,
            evidence_refs=refs,
            created_by=user.id,
        )
    )
    db.commit()
    return art


def test_a6_empty_cases_uses_neutral_wording(base, fake_llm):
    _artifact(
        base["db"],
        base["ent"],
        base["user"],
        "A3_summary",
        {"summary": [{"section": "现状", "point": "每月手工整理考勤约 40 小时"}]},
        [base["card"].id],
    )
    _artifact(
        base["db"],
        base["ent"],
        base["user"],
        "A5_ranking",
        {"items": [{"rank": 1, "scenario": "考勤自动核算", "weighted_score": 4.0, "reason": "价值高"}]},
        [base["card"].id],
    )
    fake_llm["data"] = {
        "title": "考勤自动化方案",
        "problem": "每月手工整理考勤约 40 小时。",
        "approach": "用自动化汇总替代手工。",
        "scenario_plan": [
            {"scenario": "考勤自动核算", "capability": "CAP-1", "evidence_refs": [base["card"].id]}
        ],
        "case_refs": [],
        "risks": "口径需统一。",
        "boundaries": "不做绩效。",
        "next_steps": "先做一次试运行。",
    }
    result = units.run_a6(
        base["db"],
        storage=None,
        enterprise_id=base["ent"].id,
        project_id=base["proj"].id,
        input_refs=[],
        user=base["user"],
    )
    ver = (
        base["db"].query(ArtifactVersion)
        .filter_by(artifact_id=result.artifact.id, version=1)
        .one()
    )
    md = ver.content_md
    # 客户可读部分：中性措辞，不出现生硬的“暂无”
    assert "相关案例可在授权确认后补充提供" in md
    assert "暂无已授权可对外案例" not in md
    # 内部备注：真实原因 + 门禁码，且被标记块包住
    assert "<!-- internal-only:start -->" in md
    assert "unauthorized_case" in md
    assert "剔除样本案例 1 张" in md
    section = (ver.content_json or {})["case_section"]
    assert section["mode"] == "empty"
    assert section["sample_excluded"] == 1
    assert "unauthorized_case" in section["internal_codes"]


def test_client_export_strips_internal_note(client, users):
    write_h = login(client, "consultant")
    review_h = login(client, "reviewer")
    ent = client.post(
        "/enterprises", json={"name": "空案例导出企业", "industry": "离散制造"}, headers=write_h
    ).json()["id"]
    ev = client.post(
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
    assert ev.status_code in (200, 201), ev.text
    ev_id = ev.json()["id"]
    client.post(f"/evidence-cards/{ev_id}/submit", json={"reason": "确认"}, headers=write_h)
    client.post(f"/evidence-cards/{ev_id}/approve", json={"reason": "确认"}, headers=review_h)

    md = (
        "# 方案包\n\n## 四、可引用案例\n- 相关案例可在授权确认后补充提供\n\n"
        "## 内部备注\n\n<!-- internal-only:start -->\n可引用案例为空。门禁码：unauthorized_case\n"
        "<!-- internal-only:end -->\n"
    )
    art = client.post(
        "/artifacts",
        json={
            "enterprise_id": ent,
            "kind": "A6_package",
            "title": "空案例方案包",
            "content_md": md,
            "evidence_refs": [ev_id],
            "authorization_status": "client_approved",
        },
        headers=write_h,
    )
    assert art.status_code == 201, art.text
    art_id = art.json()["id"]
    appr = client.post(
        f"/artifacts/{art_id}/approvals", json={"action": "approve", "reason": "确认"}, headers=review_h
    )
    assert appr.status_code < 400, appr.text

    client_resp = client.post(f"/artifacts/{art_id}/export?audience=client", headers=write_h)
    assert client_resp.status_code == 200, client_resp.text
    client_md = client_resp.json()["markdown"]
    assert "相关案例可在授权确认后补充提供" in client_md
    assert "internal-only" not in client_md
    assert "unauthorized_case" not in client_md

    internal_resp = client.post(f"/artifacts/{art_id}/export?audience=internal", headers=write_h)
    assert internal_resp.status_code == 200, internal_resp.text
    internal_md = internal_resp.json()["markdown"]
    assert "unauthorized_case" in internal_md
