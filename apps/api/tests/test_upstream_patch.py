"""上游补丁的三条硬校验：只吃已确认版、stale 拦截、授权撤销无豁免。"""

from __future__ import annotations

import pytest

from app import units
from app.gates import check_export
from app.models import Artifact, ArtifactVersion, CaseCard, EvidenceCard


class FakeSettings:
    llm_configured = True
    llm_model = "MiniMax-M3.1-Flash"
    llm_price_label = "测试价"

    def effort_for(self, unit: str) -> str:  # noqa: ARG002
        return "medium"

    def max_completion_tokens_for(self, unit: str) -> int:  # noqa: ARG002
        return 1200


@pytest.fixture()
def llm(monkeypatch):
    payload: dict = {"data": {}}

    class _Client:
        def complete_json(self, system, user, **kwargs):  # noqa: ARG002
            return payload["data"], {
                "model": "MiniMax-M3.1-Flash",
                "reasoning_effort": "medium",
                "finish_reason": "stop",
                "usage": {"input_tokens": 1, "cached_tokens": 0, "output_tokens": 1},
                "duration_ms": 1,
                "requests": 1,
                "parse_retries": 0,
                "max_completion_tokens": 1200,
            }

    monkeypatch.setattr(units, "LLMClient", _Client)
    monkeypatch.setattr(units, "get_settings", lambda: FakeSettings())
    return payload


def _artifact(db, ent, user, kind, content, refs, auth="client_approved"):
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
            content_md="# 内容\n每月手工整理考勤约 40 小时。",
            content_json=content,
            evidence_refs=refs,
            created_by=user.id,
        )
    )
    db.commit()
    db.refresh(art)
    return art


def _version(db, art):
    return db.query(ArtifactVersion).filter_by(artifact_id=art.id, version=art.current_version).one()


def _prepare(db, ent, user, *, card_status="approved", case_auth="client_approved"):
    card = EvidenceCard(
        enterprise_id=ent.id,
        conclusion="考勤耗时",
        quote="每月手工整理考勤约 40 小时",
        source_file="a.txt",
        status=card_status,
        authorization_status="client_approved",
    )
    case = CaseCard(
        enterprise_id=ent.id,
        code="CASE-1",
        title="案例一",
        scenario="考勤",
        authorization_status=case_auth,
        status="approved",
    )
    db.add_all([card, case])
    db.commit()
    return card, case


# 1) 下游只吃已确认版
def test_a2_rejects_draft_cards(db_session, users, llm):
    from app.models import Enterprise, Project

    user = users["consultant"]
    ent = Enterprise(name="脱敏企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    proj = Project(enterprise_id=ent.id, name="P", created_by=user.id)
    db_session.add(proj)
    db_session.commit()
    _prepare(db_session, ent, user, card_status="in_review")

    with pytest.raises(ValueError, match="no_evidence_cards"):
        units.run_a2(
            db_session,
            storage=None,
            enterprise_id=ent.id,
            project_id=proj.id,
            input_refs=[],
            user=user,
        )


# 2) 上游出现新版本 → 客户版 stale 拦截，内部版放行
def test_gate_blocks_stale_upstream_for_client(db_session, users):
    from app.models import Enterprise

    user = users["consultant"]
    ent = Enterprise(name="脱敏企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    _prepare(db_session, ent, user)

    a4 = _artifact(db_session, ent, user, "A4_scenarios", {"scenarios": [{"name": "考勤"}]}, [])
    a5 = _artifact(
        db_session,
        ent,
        user,
        "A5_ranking",
        {
            "items": [{"rank": 1, "scenario": "考勤"}],
            "source_scenario_artifact": a4.id,
            "source_scenario_version": 1,
        },
        [],
    )
    # 上游 A4 出新版本
    a4.current_version = 2
    db_session.add(
        ArtifactVersion(
            artifact_id=a4.id,
            version=2,
            content_md="# 新版本",
            content_json={"scenarios": [{"name": "考勤"}]},
            evidence_refs=[],
            created_by=user.id,
        )
    )
    db_session.commit()

    client_codes = [r["code"] for r in check_export(db_session, a5, _version(db_session, a5), "client")]
    internal_codes = [r["code"] for r in check_export(db_session, a5, _version(db_session, a5), "internal")]
    assert "stale_upstream" in client_codes
    assert "stale_upstream" not in internal_codes


# 3) 授权撤销无豁免：案例卡从 client_approved 改成 internal_only 后客户版被拦
def test_gate_blocks_revoked_case_for_client(db_session, users):
    from app.models import Enterprise

    user = users["consultant"]
    ent = Enterprise(name="脱敏企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    card, case = _prepare(db_session, ent, user)

    a3 = _artifact(db_session, ent, user, "A3_summary", {"summary": []}, [card.id])
    a5 = _artifact(db_session, ent, user, "A5_ranking", {"items": []}, [card.id])
    a6 = _artifact(
        db_session,
        ent,
        user,
        "A6_package",
        {
            "sections": {"title": "方案"},
            "case_refs": ["CASE-1"],
            "source_summary_artifact": a3.id,
            "source_summary_version": 1,
            "source_ranking_artifact": a5.id,
            "source_ranking_version": 1,
        },
        [card.id],
    )
    assert "unauthorized_case" not in [
        r["code"] for r in check_export(db_session, a6, _version(db_session, a6), "client")
    ]

    case.authorization_status = "internal_only"
    db_session.commit()

    codes = [r["code"] for r in check_export(db_session, a6, _version(db_session, a6), "client")]
    assert "unauthorized_case" in codes


# 4) 缺基线来源的效果数字：客户版必须拦，内部版放行
def test_gate_blocks_number_without_source_for_client(db_session, users):
    from app.models import Enterprise

    user = users["consultant"]
    ent = Enterprise(name="脱敏企业", created_by=user.id)
    db_session.add(ent)
    db_session.commit()
    card, case = _prepare(db_session, ent, user)

    case.effect_metric = "月度考勤整理工时"
    case.after_value = "下降 60%"
    case.baseline_value = ""
    case.baseline_source = ""
    case.number_source = ""
    db_session.commit()

    a7 = _artifact(db_session, ent, user, "A7_case", {"case_card_id": case.id}, [card.id])
    version = _version(db_session, a7)

    client_codes = [r["code"] for r in check_export(db_session, a7, version, "client")]
    internal_reasons = check_export(db_session, a7, version, "internal")
    assert "number_without_source" in client_codes
    # 内部版：记录但只作为 client_only 标记，不拦截
    internal_hit = [r for r in internal_reasons if r["code"] == "number_without_source"]
    assert internal_hit and internal_hit[0]["severity"] == "client_only"
    assert [r for r in internal_reasons if r.get("severity", "block") == "block"] == []

    # 补齐基线来源后放行，证明拦截指向的是缺源而非其它条件
    case.baseline_value = "40 小时/月"
    case.baseline_source = "客户自述（脱敏样本）"
    case.number_source = "验收单（脱敏样本）"
    db_session.commit()
    assert "number_without_source" not in [
        r["code"] for r in check_export(db_session, a7, version, "client")
    ]
    assert "number_without_source" not in [
        r["code"] for r in check_export(db_session, a7, version, "internal")
    ]
