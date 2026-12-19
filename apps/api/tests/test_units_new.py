"""A2/A4/A5/A6/A8 纯逻辑测试：替换 LLM 客户端，不调用真实模型。

重点验证「不信任模型」的部分：诱导问句过滤、N16/N17 强制人工核查、
服务端加权算分、禁用语删除、A8 的 PII 拒绝与 basis 门禁。
"""

from __future__ import annotations

import pytest

from app import units
from app.gates import check_export
from app.models import (
    Artifact,
    ArtifactVersion,
    CapabilityItem,
    CaseCard,
    Enterprise,
    EvidenceCard,
    FileObject,
    Project,
)


class FakeSettings:
    llm_configured = True
    llm_model = "MiniMax-M3.1-Flash"
    llm_price_label = "测试价"

    def effort_for(self, unit: str) -> str:  # noqa: ARG002
        return "medium"

    def max_completion_tokens_for(self, unit: str) -> int:  # noqa: ARG002
        return 1200


META = {
    "model": "MiniMax-M3.1-Flash",
    "reasoning_effort": "medium",
    "finish_reason": "stop",
    "usage": {"input_tokens": 10, "cached_tokens": 0, "output_tokens": 20},
    "duration_ms": 5,
    "requests": 1,
    "parse_retries": 0,
    "max_completion_tokens": 1200,
}


@pytest.fixture()
def fake_llm(monkeypatch):
    payload: dict = {"data": {}}

    class _Client:
        def __init__(self, model=None):  # 对齐 LLMClient(model=...) 影子对比参数
            self.model = model

        def complete_json(self, system, user, **kwargs):  # noqa: ARG002
            return payload["data"], dict(META)

    monkeypatch.setattr(units, "LLMClient", _Client)
    monkeypatch.setattr(units, "get_settings", lambda: FakeSettings())
    return payload


@pytest.fixture()
def base(db_session, users):
    user = users["consultant"]
    ent = Enterprise(name="脱敏样本企业", created_by=user.id)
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
        forbidden_phrases=["保证节省 50% 人力"],
        status="approved",
    )
    case = CaseCard(
        enterprise_id=ent.id,
        code="CASE-1",
        title="某制造企业考勤自动化",
        scenario="考勤",
        after_value="40 小时降至 8 小时",
        number_source="项目验收单",
        authorization_status="client_approved",
        status="approved",
    )
    db_session.add_all([card, cap, case])
    db_session.commit()
    return {
        "db": db_session,
        "user": user,
        "reviewer": users["reviewer"],
        "ent": ent,
        "proj": proj,
        "card": card,
        "cap": cap,
        "case": case,
    }


def _make_artifact(db, ent, user, kind, content_json, refs, *, auth="client_approved"):
    art = Artifact(
        enterprise_id=ent.id,
        kind=kind,
        title=kind,
        status="approved",
        current_version=1,
        authorization_status=auth,
        created_by=user.id,
    )
    db.add(art)
    db.flush()
    db.add(
        ArtifactVersion(
            artifact_id=art.id,
            version=1,
            content_md="# 已确认内容\n每月手工整理考勤约 40 小时。",
            content_json=content_json,
            evidence_refs=refs,
            created_by=user.id,
        )
    )
    db.commit()
    db.refresh(art)
    return art


# ---------------------------------------------------------------- A2
def test_a2_drops_leading_question(base, fake_llm):
    fake_llm["data"] = {
        "questions": [
            {
                "question": "是不是因为考勤太慢才要上系统？",
                "purpose": "确认动机",
                "evidence_refs": [base["card"].id],
                "gap": "",
                "role": "HR 负责人",
                "expected_output": "动机说明",
            },
            {
                "question": "目前考勤整理具体由谁在什么时间完成？",
                "purpose": "还原现状",
                "evidence_refs": [base["card"].id],
                "gap": "",
                "role": "HR 专员",
                "expected_output": "流程与耗时",
            },
        ]
    }
    result = units.run_a2(
        base["db"],
        storage=None,
        enterprise_id=base["ent"].id,
        project_id=base["proj"].id,
        input_refs=[],
        user=base["user"],
    )
    rows = result.artifact.current_version and result.artifact.id
    version = base["db"].query(ArtifactVersion).filter_by(artifact_id=rows, version=1).one()
    assert len(version.content_json["questions"]) == 1
    assert version.content_json["dropped_leading"] == 1
    assert any(f["code"] == "leading_question_dropped" for f in result.flags)
    assert "是不是" not in version.content_md


def test_a2_all_dropped_raises(base, fake_llm):
    fake_llm["data"] = {
        "questions": [{"question": "难道不是显然要上系统吗？", "evidence_refs": [base["card"].id]}]
    }
    with pytest.raises(ValueError, match="no_outline_questions"):
        units.run_a2(
            base["db"],
            storage=None,
            enterprise_id=base["ent"].id,
            project_id=base["proj"].id,
            input_refs=[],
            user=base["user"],
        )


# ---------------------------------------------------------------- A4
def test_a4_forces_manual_check_and_drops_no_evidence(base, fake_llm):
    fake_llm["data"] = {
        "process_nodes": [
            {"name": "考勤汇总", "description": "月度汇总", "evidence_refs": [base["card"].id]},
            {"name": "拍脑袋节点", "description": "无证据", "evidence_refs": []},
        ],
        "scenarios": [
            {
                "name": "考勤自动核算",
                "description": "自动汇总",
                "evidence_refs": [base["card"].id],
                "data_availability": "已完成评估",
                "human_step": "异常确认",
                "risks": "口径不一",
            }
        ],
    }
    result = units.run_a4(
        base["db"],
        storage=None,
        enterprise_id=base["ent"].id,
        project_id=base["proj"].id,
        input_refs=[],
        user=base["user"],
    )
    version = (
        base["db"].query(ArtifactVersion).filter_by(artifact_id=result.artifact.id, version=1).one()
    )
    scenario = version.content_json["scenarios"][0]
    assert scenario["data_availability_status"] == "需人工核查"
    assert scenario["compliance_status"] == "需人工核查"
    assert version.content_json["n16_status"] == "需人工核查"
    assert len(version.content_json["process_nodes"]) == 1
    assert any(f["code"] == "manual_check_forced" for f in result.flags)


# ---------------------------------------------------------------- A5
def test_a5_server_side_weighted_score(base, fake_llm):
    _make_artifact(
        base["db"],
        base["ent"],
        base["user"],
        "A4_scenarios",
        {"scenarios": [{"name": "考勤自动核算", "evidence_refs": [base["card"].id]}]},
        [base["card"].id],
    )
    fake_llm["data"] = {
        "items": [
            {
                "scenario": "考勤自动核算",
                "capability_refs": ["CAP-1"],
                "scores": {"value": 5, "feasibility": 4, "data_readiness": 3, "risk_control": 2},
                "reason": "价值高",
                "evidence_refs": [base["card"].id],
                "expected_benefit": "节省 30% 工时",
                "benefit_source": "",
            }
        ],
        "tradeoffs": [],
    }
    result = units.run_a5(
        base["db"],
        storage=None,
        enterprise_id=base["ent"].id,
        project_id=base["proj"].id,
        input_refs=[],
        user=base["user"],
    )
    version = (
        base["db"].query(ArtifactVersion).filter_by(artifact_id=result.artifact.id, version=1).one()
    )
    item = version.content_json["items"][0]
    # 0.4*5 + 0.3*4 + 0.2*3 + 0.1*2 = 4.0
    assert item["weighted_score"] == pytest.approx(4.0)
    assert item["expected_benefit"] == ""
    assert item["pending_evidence"] is True
    assert any(f["code"] == "benefit_without_source" for f in result.flags)


# ---------------------------------------------------------------- A6
def test_a6_removes_forbidden_phrase(base, fake_llm):
    _make_artifact(
        base["db"],
        base["ent"],
        base["user"],
        "A3_summary",
        {"summary": [{"section": "现状", "point": "每月手工整理考勤约 40 小时"}]},
        [base["card"].id],
    )
    _make_artifact(
        base["db"],
        base["ent"],
        base["user"],
        "A5_ranking",
        {"items": [{"rank": 1, "scenario": "考勤自动核算", "weighted_score": 4.0, "reason": "价值高"}]},
        [base["card"].id],
    )
    fake_llm["data"] = {
        "title": "考勤自动化方案",
        "problem": "每月手工整理考勤约 40 小时。保证节省 50% 人力。",
        "approach": "用自动化汇总替代手工。",
        "scenario_plan": [
            {"scenario": "考勤自动核算", "capability": "CAP-1", "evidence_refs": [base["card"].id]}
        ],
        "case_refs": ["CASE-1"],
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
    version = (
        base["db"].query(ArtifactVersion).filter_by(artifact_id=result.artifact.id, version=1).one()
    )
    assert "保证节省 50% 人力" not in version.content_md
    assert version.content_json["forbidden_removed"]
    assert any(f["code"] == "forbidden_phrase_removed" for f in result.flags)


# ---------------------------------------------------------------- A8
def _lead_file(db, storage, ent, proj, user, body: str) -> FileObject:
    key = f"leads/{abs(hash(body))}.csv"
    storage.put_bytes(key, body.encode("utf-8"), "text/csv")
    f = FileObject(
        enterprise_id=ent.id,
        project_id=proj.id,
        filename="leads.csv",
        content_type="text/csv",
        size_bytes=len(body.encode("utf-8")),
        object_key=key,
        parse_status="text",
        uploaded_by=user.id,
    )
    db.add(f)
    db.commit()
    return f


def test_a8_rejects_pii_in_leads(base, storage, fake_llm):
    f = _lead_file(
        base["db"], storage, base["ent"], base["proj"], base["user"],
        "company,industry,pain_hint\n某制造企业,制造,联系人 13800138000\n",
    )
    with pytest.raises(ValueError, match="pii_in_leads"):
        units.run_a8(
            base["db"],
            storage,
            enterprise_id=base["ent"].id,
            project_id=base["proj"].id,
            input_refs=[f.id],
            user=base["user"],
        )


def test_a8_forces_manual_followup(base, storage, fake_llm):
    f = _lead_file(
        base["db"], storage, base["ent"], base["proj"], base["user"],
        "company,industry,size,pain_hint\n某制造企业,制造,800人,考勤统计耗时\n",
    )
    fake_llm["data"] = {
        "leads": [
            {
                "company": "某制造企业",
                "fit_score": 88,
                "matched_capabilities": ["CAP-1", "NOT-EXIST"],
                "matched_cases": ["CASE-1"],
                "reason": "考勤痛点明确",
                "next_action": "自动外呼并加微信",
            }
        ]
    }
    result = units.run_a8(
        base["db"],
        storage,
        enterprise_id=base["ent"].id,
        project_id=base["proj"].id,
        input_refs=[f.id],
        user=base["user"],
    )
    version = (
        base["db"].query(ArtifactVersion).filter_by(artifact_id=result.artifact.id, version=1).one()
    )
    lead = version.content_json["leads"][0]
    assert lead["next_action"] == "人工跟进，不自动触达"
    assert lead["matched_capabilities"] == ["CAP-1"]
    assert result.evidence_refs == []
    assert any(f["code"] == "auto_outreach_blocked" for f in result.flags)


# ---------------------------------------------------------------- 门禁
def test_gate_a8_requires_basis(base):
    art = _make_artifact(
        base["db"], base["ent"], base["user"], "A8_leads",
        {"leads": [{"company": "A", "next_action": "人工跟进，不自动触达"}], "basis": {"capability_ids": []}},
        [],
    )
    version = base["db"].query(ArtifactVersion).filter_by(artifact_id=art.id, version=1).one()
    codes = [r["code"] for r in check_export(base["db"], art, version, "internal")]
    assert "no_basis" in codes


def test_gate_a8_blocks_unauthorized_case_in_client(base):
    art = _make_artifact(
        base["db"], base["ent"], base["user"], "A8_leads",
        {
            "leads": [{"company": "A", "next_action": "人工跟进，不自动触达"}],
            "basis": {"capability_ids": ["CAP-1"], "case_card_ids": ["CASE-404"]},
        },
        [],
    )
    version = base["db"].query(ArtifactVersion).filter_by(artifact_id=art.id, version=1).one()
    codes = [r["code"] for r in check_export(base["db"], art, version, "client")]
    assert "unauthorized_case" in codes


def test_gate_blocks_forbidden_phrase(base):
    art = _make_artifact(
        base["db"], base["ent"], base["user"], "A6_package",
        {"sections": {"problem": "保证节省 50% 人力"}},
        [base["card"].id],
    )
    version = base["db"].query(ArtifactVersion).filter_by(artifact_id=art.id, version=1).one()
    codes = [r["code"] for r in check_export(base["db"], art, version, "internal")]
    assert "forbidden_phrase" in codes
