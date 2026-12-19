"""数据模型：字段对齐 schemas/*.csv 表头与 semantic/seeds 语义。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    # admin | consultant | reviewer | viewer
    role: Mapped[str] = mapped_column(String(20), default="consultant", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Enterprise(TimestampMixin, Base):
    __tablename__ = "enterprises"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), default="")
    name: Mapped[str] = mapped_column(String(200), index=True)
    industry: Mapped[str] = mapped_column(String(80), default="")
    size: Mapped[str] = mapped_column(String(80), default="")
    region: Mapped[str] = mapped_column(String(120), default="")
    stage: Mapped[str] = mapped_column(String(80), default="")
    hr_system: Mapped[str] = mapped_column(String(120), default="")
    lead_source: Mapped[str] = mapped_column(String(120), default="")
    owner: Mapped[str] = mapped_column(String(80), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    authorization_status: Mapped[str] = mapped_column(String(40), default="unknown")
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)

    projects: Mapped[list["Project"]] = relationship(back_populates="enterprise")


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="draft")
    owner: Mapped[str] = mapped_column(String(80), default="")
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)

    enterprise: Mapped[Enterprise] = relationship(back_populates="projects")


class FileObject(TimestampMixin, Base):
    __tablename__ = "files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    bucket: Mapped[str] = mapped_column(String(120), default="")
    object_key: Mapped[str] = mapped_column(String(512), default="")
    # text | unsupported
    parse_status: Mapped[str] = mapped_column(String(40), default="pending")
    uploaded_by: Mapped[str | None] = mapped_column(String(32), default=None)


class EvidenceCard(TimestampMixin, Base):
    """证据卡：字段来自 schemas/evidence-card.csv。"""

    __tablename__ = "evidence_cards"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), default="")
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None, index=True)
    file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"), default=None)

    conclusion: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")
    quote_locator: Mapped[str] = mapped_column(String(255), default="")
    quote_timestamp: Mapped[str] = mapped_column(String(60), default="")
    speaker: Mapped[str] = mapped_column(String(120), default="")
    source_type: Mapped[str] = mapped_column(String(60), default="")
    source_file: Mapped[str] = mapped_column(String(255), default="")
    authorization_status: Mapped[str] = mapped_column(String(60), default="unknown")
    external_use: Mapped[str] = mapped_column(String(40), default="仅内部")
    confirmer: Mapped[str] = mapped_column(String(80), default="")
    pending_item: Mapped[str] = mapped_column(Text, default="")
    valid_until: Mapped[str] = mapped_column(String(40), default="")
    collector: Mapped[str] = mapped_column(String(80), default="")
    collected_at: Mapped[str] = mapped_column(String(40), default="")
    channel: Mapped[str] = mapped_column(String(80), default="")
    related_artifact: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)

    # draft | in_review | approved | rejected
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)


class CaseCard(TimestampMixin, Base):
    """案例卡：字段来自 schemas/fde-case-card.csv。"""

    __tablename__ = "case_cards"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), default="")
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None)

    title: Mapped[str] = mapped_column(String(200), default="")
    industry: Mapped[str] = mapped_column(String(80), default="")
    client_size: Mapped[str] = mapped_column(String(80), default="")
    deployment: Mapped[str] = mapped_column(String(80), default="")
    scenario: Mapped[str] = mapped_column(String(200), default="")
    original_process: Mapped[str] = mapped_column(Text, default="")
    approach: Mapped[str] = mapped_column(Text, default="")
    human_kept_steps: Mapped[str] = mapped_column(Text, default="")
    effect_metric: Mapped[str] = mapped_column(String(200), default="")
    baseline_value: Mapped[str] = mapped_column(String(120), default="")
    baseline_source: Mapped[str] = mapped_column(Text, default="")
    after_value: Mapped[str] = mapped_column(String(120), default="")
    number_source: Mapped[str] = mapped_column(Text, default="")
    risks: Mapped[str] = mapped_column(Text, default="")
    capability_ids: Mapped[list] = mapped_column(JSON, default=list)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    authorization_status: Mapped[str] = mapped_column(String(60), default="unknown")
    # real | synthetic | structural | unknown；synthetic/structural 不得进入可引用案例
    sample_type: Mapped[str] = mapped_column(String(20), default="unknown")
    authorization_basis: Mapped[str] = mapped_column(String(200), default="")
    extrapolation: Mapped[str] = mapped_column(Text, default="")
    exclusions: Mapped[str] = mapped_column(Text, default="")
    peer_analogy: Mapped[str] = mapped_column(String(20), default="否")
    author: Mapped[str] = mapped_column(String(80), default="")
    consultant_signed: Mapped[str] = mapped_column(String(40), default="待签")
    confirmer: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)


class CapabilityItem(TimestampMixin, Base):
    """能力台账：字段来自 schemas/capability-ledger.csv。"""

    __tablename__ = "capability_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), default="")
    name: Mapped[str] = mapped_column(String(200))
    one_liner: Mapped[str] = mapped_column(String(400), default="")
    module: Mapped[str] = mapped_column(String(80), default="")
    # 设想 | 仅验证 | 已交付（业务口径）
    maturity: Mapped[str] = mapped_column(String(20), default="设想")
    validated_on: Mapped[str] = mapped_column(String(200), default="")
    deployment: Mapped[str] = mapped_column(String(80), default="")
    industries: Mapped[str] = mapped_column(String(120), default="")
    sizes: Mapped[str] = mapped_column(String(80), default="")
    preconditions: Mapped[str] = mapped_column(Text, default="")
    boundaries: Mapped[str] = mapped_column(Text, default="")
    exclusions: Mapped[str] = mapped_column(Text, default="")
    forbidden_phrases: Mapped[list] = mapped_column(JSON, default=list)
    allowed_phrases: Mapped[str] = mapped_column(Text, default="")
    evidence_card_ids: Mapped[list] = mapped_column(JSON, default=list)
    case_card_ids: Mapped[list] = mapped_column(JSON, default=list)
    owner: Mapped[str] = mapped_column(String(80), default="")
    version: Mapped[str] = mapped_column(String(20), default="0.1")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)


class EnterpriseWorksheet(TimestampMixin, Base):
    """企业工作底稿：字段来自 schemas/enterprise-worksheet.csv。"""

    __tablename__ = "enterprise_worksheets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), default="")
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None)
    enterprise_name: Mapped[str] = mapped_column(String(200), default="")
    lead_source: Mapped[str] = mapped_column(String(120), default="")
    stage: Mapped[str] = mapped_column(String(80), default="")
    blocker: Mapped[str] = mapped_column(Text, default="")
    next_step: Mapped[str] = mapped_column(Text, default="")
    decision_maker: Mapped[str] = mapped_column(String(120), default="")
    owner: Mapped[str] = mapped_column(String(80), default="")
    industry: Mapped[str] = mapped_column(String(80), default="")
    size: Mapped[str] = mapped_column(String(80), default="")
    hr_system: Mapped[str] = mapped_column(String(120), default="")
    recent_events: Mapped[str] = mapped_column(Text, default="")
    profile_sources: Mapped[dict] = mapped_column(JSON, default=dict)
    pain_hypotheses: Mapped[list] = mapped_column(JSON, default=list)
    reach_level: Mapped[str] = mapped_column(String(20), default="")
    product_primary: Mapped[str] = mapped_column(String(80), default="")
    product_backup: Mapped[str] = mapped_column(String(80), default="")
    case_card_ids: Mapped[list] = mapped_column(JSON, default=list)
    authorization_status: Mapped[str] = mapped_column(String(60), default="unknown")
    timeline: Mapped[str] = mapped_column(Text, default="")
    latest_output: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    confirmer: Mapped[str] = mapped_column(String(80), default="")
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    trace_id: Mapped[str] = mapped_column(String(40), index=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None)
    unit: Mapped[str] = mapped_column(String(8))  # A1 | A3 | A7
    input_refs: Mapped[list] = mapped_column(JSON, default=list)
    semantic_version: Mapped[str] = mapped_column(String(60), default="v0.1")
    gate: Mapped[str] = mapped_column(String(40), default="draft_only")
    # queued | running | succeeded | needs_configuration | failed | blocked
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    model: Mapped[str] = mapped_column(String(120), default="")
    draft_artifact_id: Mapped[str | None] = mapped_column(String(32), default=None)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    authorization_status: Mapped[str] = mapped_column(String(60), default="unknown")
    confirmer: Mapped[str] = mapped_column(String(80), default="")
    flags: Mapped[list] = mapped_column(JSON, default=list)
    cost: Mapped[dict | None] = mapped_column(JSON, default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    # 幂等键：同一企业 + 同一 unit + 同一 key 只生成一次
    idempotency_key: Mapped[str] = mapped_column(String(80), default="", index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    # ---- 模型调用参数与指标（每次运行可审计）----
    reasoning_effort: Mapped[str] = mapped_column(String(20), default="")
    max_completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    finish_reason: Mapped[str] = mapped_column(String(40), default="")
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    quote_hit_rate: Mapped[float | None] = mapped_column(Float, default=None)
    dropped_quote_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    # 人工抽样结论（只由人工填写；模型不得写入）
    manual_review_note: Mapped[str] = mapped_column(Text, default="")
    # 运行性质：chain（完整八单元链路）| smoke | guard | retry | test | unknown
    # 只有 chain 才可能计入“合格完整链路”，其余一律不计入评估门槛
    run_kind: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    # 同一批完整链路共享的批次号，用于判定整条链路是否全单元成功
    chain_id: Mapped[str | None] = mapped_column(String(64), default=None, index=True)
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class Artifact(TimestampMixin, Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("agent_runs.id"), default=None)
    # A1_evidence | A3_summary | A7_case | manual
    kind: Mapped[str] = mapped_column(String(20), default="manual")
    title: Mapped[str] = mapped_column(String(200), default="")
    # draft | in_review | approved | rejected
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    gate_flags: Mapped[list] = mapped_column(JSON, default=list)
    authorization_status: Mapped[str] = mapped_column(String(60), default="unknown")
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)


class ArtifactVersion(Base):
    __tablename__ = "artifact_versions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    content_md: Mapped[str] = mapped_column(Text, default="")
    content_json: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"), index=True)
    artifact_version: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(20))  # approve | reject
    actor_id: Mapped[str | None] = mapped_column(String(32), default=None)
    actor_role: Mapped[str] = mapped_column(String(20), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    actor_id: Mapped[str | None] = mapped_column(String(32), default=None)
    actor_role: Mapped[str] = mapped_column(String(20), default="")
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str] = mapped_column(String(64), default="")
    before: Mapped[dict | None] = mapped_column(JSON, default=None)
    after: Mapped[dict | None] = mapped_column(JSON, default=None)
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginAttempt(Base):
    """登录尝试：用于失败限流与临时锁定。只记邮箱与来源，不记密码。"""

    __tablename__ = "login_attempts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), index=True)
    client: Mapped[str] = mapped_column(String(120), default="")
    success: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reason: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RankingWeightVersion(Base):
    """A5 排序权重版本：权重可人工调整，每次调整留一个版本，历史可追溯。"""

    __tablename__ = "ranking_weight_versions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), default=None)
    version: Mapped[int] = mapped_column(Integer, default=1)
    weights: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str | None] = mapped_column(String(32), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExportRecord(Base):
    """导出历史：谁、何时、什么类型、哪个工件版本、门禁结果、文件哈希。"""

    __tablename__ = "export_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    artifact_id: Mapped[str] = mapped_column(String(32), index=True)
    artifact_kind: Mapped[str] = mapped_column(String(20), default="")
    artifact_version: Mapped[int] = mapped_column(Integer, default=1)
    audience: Mapped[str] = mapped_column(String(20), default="internal")  # internal | client
    # ok | blocked
    result: Mapped[str] = mapped_column(String(20), default="ok", index=True)
    gate_codes: Mapped[list] = mapped_column(JSON, default=list)
    file_sha256: Mapped[str] = mapped_column(String(64), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    actor_id: Mapped[str | None] = mapped_column(String(32), default=None)
    actor_role: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class IntakeItem(TimestampMixin, Base):
    """真实样本接入清单：逐项登记是否已提供、是否脱敏、授权范围与确认人。

    未脱敏或未授权的项目禁止上传与运行，上传接口按 item_key 校验。
    """

    __tablename__ = "intake_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    item_key: Mapped[str] = mapped_column(String(40), index=True)
    # missing | provided
    status: Mapped[str] = mapped_column(String(20), default="missing")
    # 是否完成脱敏确认；未脱敏禁止上传
    desensitized: Mapped[bool] = mapped_column(Boolean, default=False)
    # none | internal | client
    authorization_scope: Mapped[str] = mapped_column(String(20), default="none")
    confirmed_by: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
