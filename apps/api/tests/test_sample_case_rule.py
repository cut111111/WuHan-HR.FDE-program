"""A6 硬规则：合成/结构样本不得进入「可引用案例」。

两条链路都要守：
1. 生成层：A6 候选池直接剔除样本案例，并在 flags 里记录 sample_case_excluded；
2. 导出门禁：content_json 引用了样本案例，或「可引用案例」正文出现样本标识，一律拦截（内部版也拦）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.casetypes import is_sample_case, partition_cases
from app.gates import check_export
from app.models import Artifact, ArtifactVersion, CaseCard, Enterprise, User


def _mk_enterprise(db: Session, user: User) -> Enterprise:
    ent = Enterprise(name="样本案例规则企业", industry="测试", size="测试", region="测试", created_by=user.id)
    db.add(ent)
    db.commit()
    return ent


def _mk_case(
    db: Session,
    user: User,
    ent: Enterprise,
    *,
    code: str,
    title: str,
    sample_type: str,
    number_source: str = "客户验收单",
) -> CaseCard:
    card = CaseCard(
        code=code,
        enterprise_id=ent.id,
        title=title,
        industry="离散制造",
        scenario="考勤统计",
        effect_metric="月度考勤整理工时",
        baseline_value="40 小时/月",
        baseline_source="客户台账",
        after_value="8 小时/月",
        number_source=number_source,
        authorization_status="client_approved",
        sample_type=sample_type,
        status="approved",
        created_by=user.id,
    )
    db.add(card)
    db.commit()
    return card


def _mk_a6(db: Session, user: User, ent: Enterprise, case_refs: list[str], md: str) -> tuple[Artifact, ArtifactVersion]:
    art = Artifact(
        enterprise_id=ent.id,
        kind="A6_package",
        title="方案包样本规则",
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
        content_md=md,
        content_json={"case_refs": case_refs},
        evidence_refs=[],
        created_by=user.id,
    )
    db.add(ver)
    db.commit()
    return art, ver


def test_is_sample_case_by_type_and_marker(db_session: Session, users: dict[str, User]) -> None:
    user = users["admin"]
    ent = _mk_enterprise(db_session, user)
    real = _mk_case(db_session, user, ent, code="C-REAL-1", title="某客户考勤项目", sample_type="real")
    synth = _mk_case(db_session, user, ent, code="C-SYN-1", title="合成样本", sample_type="synthetic")
    struct = _mk_case(db_session, user, ent, code="C-STR-1", title="考勤结构样本", sample_type="unknown")

    assert is_sample_case(real) is False
    assert is_sample_case(synth) is True
    # 未标 sample_type，但标题带「结构样本」也要按样本处理
    assert is_sample_case(struct) is True

    kept, dropped = partition_cases([real, synth, struct])
    assert [c.code for c in kept] == ["C-REAL-1"]
    assert {c.code for c in dropped} == {"C-SYN-1", "C-STR-1"}


def test_export_blocks_sample_case_reference(db_session: Session, users: dict[str, User]) -> None:
    user = users["admin"]
    ent = _mk_enterprise(db_session, user)
    synth = _mk_case(db_session, user, ent, code="C-SYN-2", title="合成样本案例", sample_type="synthetic")
    art, ver = _mk_a6(
        db_session,
        user,
        ent,
        ["C-SYN-2"],
        "# 方案包\n\n## 四、可引用案例\n- 合成样本案例｜效果 8 小时/月\n\n## 五、风险与边界\n待补",
    )

    client_codes = [r["code"] for r in check_export(db_session, art, ver, "client")]
    internal_codes = [r["code"] for r in check_export(db_session, art, ver, "internal")]
    assert "sample_case_in_referencable" in client_codes
    # 内部版同样拦，不留“内部先放着”的口子
    assert "sample_case_in_referencable" in internal_codes
    assert synth.code == "C-SYN-2"


def test_export_blocks_sample_marker_only_in_reference_section(db_session: Session, users: dict[str, User]) -> None:
    user = users["admin"]
    ent = _mk_enterprise(db_session, user)
    real = _mk_case(db_session, user, ent, code="C-REAL-2", title="真实立项客户", sample_type="real")

    # 只在“可引用案例”小节出现样本标识、case_refs 仍指向真实案例：也要拦（防模型改写绕过）
    art, ver = _mk_a6(
        db_session,
        user,
        ent,
        ["C-REAL-2"],
        "# 方案包\n\n## 四、可引用案例\n- 某制造企业（合成脱敏样本）｜效果 8 小时/月\n\n## 五、风险与边界\n待补",
    )
    codes = [r["code"] for r in check_export(db_session, art, ver, "client")]
    assert "sample_case_in_referencable" in codes

    # 样本标识只出现在非引用小节，不触发该规则（避免误伤证据原文引用）
    art2, ver2 = _mk_a6(
        db_session,
        user,
        ent,
        ["C-REAL-2"],
        "# 方案包\n\n## 四、可引用案例\n- 真实立项客户｜效果 8 小时/月\n\n## 五、风险与边界\n本样本为合成脱敏样本，仅用于演练",
    )
    codes2 = [r["code"] for r in check_export(db_session, art2, ver2, "client")]
    assert "sample_case_in_referencable" not in codes2
    assert real.code == "C-REAL-2"
