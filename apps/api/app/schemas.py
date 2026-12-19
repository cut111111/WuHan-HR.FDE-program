"""Pydantic 视图与入参校验。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["admin", "consultant", "reviewer", "viewer"]
Status = Literal["draft", "in_review", "approved", "rejected"]
AuthorizationStatus = Literal[
    "unknown", "internal_only", "client_confidential", "client_approved", "public"
]
Unit = Literal["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------- auth / users ----------------
class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str


class UserOut(ORMModel):
    id: str
    email: str
    name: str
    role: str
    is_active: bool


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=255)
    name: str = ""
    password: str = Field(min_length=8, max_length=200)
    role: Role = "consultant"


# ---------------- enterprise / project ----------------
class EnterpriseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    code: str = ""
    industry: str = ""
    size: str = ""
    region: str = ""
    stage: str = ""
    hr_system: str = ""
    lead_source: str = ""
    owner: str = ""
    notes: str = ""
    authorization_status: AuthorizationStatus = "unknown"


class EnterpriseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = None
    industry: str | None = None
    size: str | None = None
    region: str | None = None
    stage: str | None = None
    hr_system: str | None = None
    lead_source: str | None = None
    owner: str | None = None
    notes: str | None = None
    authorization_status: AuthorizationStatus | None = None


class EnterpriseOut(ORMModel):
    id: str
    code: str
    name: str
    industry: str
    size: str
    region: str
    stage: str
    hr_system: str
    lead_source: str
    owner: str
    notes: str
    authorization_status: str
    created_at: datetime


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    name: str = Field(min_length=1, max_length=200)
    goal: str = ""
    owner: str = ""
    status: str = "draft"


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    goal: str | None = None
    owner: str | None = None
    status: str | None = None


class ProjectOut(ORMModel):
    id: str
    enterprise_id: str
    name: str
    goal: str
    status: str
    owner: str
    created_at: datetime


# ---------------- files ----------------
class FileOut(ORMModel):
    id: str
    enterprise_id: str
    project_id: str | None
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    parse_status: str
    created_at: datetime


# ---------------- papers ----------------
class EvidenceCardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    file_id: str | None = None
    code: str = ""
    conclusion: str = ""
    quote: str = ""
    quote_locator: str = ""
    quote_timestamp: str = ""
    speaker: str = ""
    source_type: str = ""
    source_file: str = ""
    authorization_status: AuthorizationStatus = "unknown"
    external_use: str = "仅内部"
    confirmer: str = ""
    pending_item: str = ""
    valid_until: str = ""
    collector: str = ""
    collected_at: str = ""
    channel: str = ""
    related_artifact: str = ""
    note: str = ""
    evidence_refs: list[str] = Field(default_factory=list)


class EvidenceCardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conclusion: str | None = None
    quote: str | None = None
    quote_locator: str | None = None
    quote_timestamp: str | None = None
    speaker: str | None = None
    source_type: str | None = None
    source_file: str | None = None
    authorization_status: AuthorizationStatus | None = None
    external_use: str | None = None
    confirmer: str | None = None
    pending_item: str | None = None
    valid_until: str | None = None
    collector: str | None = None
    collected_at: str | None = None
    channel: str | None = None
    related_artifact: str | None = None
    note: str | None = None
    evidence_refs: list[str] | None = None


class EvidenceCardOut(ORMModel):
    id: str
    code: str
    enterprise_id: str
    project_id: str | None
    file_id: str | None
    conclusion: str
    quote: str
    quote_locator: str
    speaker: str
    source_file: str
    authorization_status: str
    external_use: str
    confirmer: str
    pending_item: str
    evidence_refs: list[Any]
    status: str
    created_at: datetime


class CaseCardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    code: str = ""
    title: str = ""
    industry: str = ""
    client_size: str = ""
    deployment: str = ""
    scenario: str = ""
    original_process: str = ""
    approach: str = ""
    human_kept_steps: str = ""
    effect_metric: str = ""
    baseline_value: str = ""
    baseline_source: str = ""
    after_value: str = ""
    number_source: str = ""
    risks: str = ""
    capability_ids: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    authorization_status: AuthorizationStatus = "unknown"
    sample_type: Literal["real", "synthetic", "structural", "unknown"] = "unknown"
    authorization_basis: str = ""
    extrapolation: str = ""
    exclusions: str = ""
    peer_analogy: str = "否"
    author: str = ""
    consultant_signed: str = "待签"
    confirmer: str = ""


class CaseCardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    industry: str | None = None
    client_size: str | None = None
    deployment: str | None = None
    scenario: str | None = None
    original_process: str | None = None
    approach: str | None = None
    human_kept_steps: str | None = None
    effect_metric: str | None = None
    baseline_value: str | None = None
    baseline_source: str | None = None
    after_value: str | None = None
    number_source: str | None = None
    risks: str | None = None
    capability_ids: list[str] | None = None
    evidence_refs: list[str] | None = None
    authorization_status: AuthorizationStatus | None = None
    sample_type: Literal["real", "synthetic", "structural", "unknown"] | None = None
    authorization_basis: str | None = None
    extrapolation: str | None = None
    exclusions: str | None = None
    peer_analogy: str | None = None
    author: str | None = None
    consultant_signed: str | None = None
    confirmer: str | None = None


class CaseCardOut(ORMModel):
    id: str
    code: str
    enterprise_id: str
    project_id: str | None
    title: str
    scenario: str
    effect_metric: str
    baseline_value: str
    baseline_source: str
    after_value: str
    number_source: str
    authorization_status: str
    sample_type: str = "unknown"
    authorization_basis: str
    extrapolation: str
    evidence_refs: list[Any]
    status: str
    created_at: datetime


class CapabilityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = ""
    name: str = Field(min_length=1, max_length=200)
    one_liner: str = ""
    module: str = ""
    maturity: Literal["设想", "仅验证", "已交付"] = "设想"
    validated_on: str = ""
    deployment: str = ""
    industries: str = ""
    sizes: str = ""
    preconditions: str = ""
    boundaries: str = ""
    exclusions: str = ""
    forbidden_phrases: list[str] = Field(default_factory=list)
    allowed_phrases: str = ""
    evidence_card_ids: list[str] = Field(default_factory=list)
    case_card_ids: list[str] = Field(default_factory=list)
    owner: str = ""
    version: str = "0.1"


class CapabilityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    one_liner: str | None = None
    module: str | None = None
    maturity: Literal["设想", "仅验证", "已交付"] | None = None
    validated_on: str | None = None
    deployment: str | None = None
    industries: str | None = None
    sizes: str | None = None
    preconditions: str | None = None
    boundaries: str | None = None
    exclusions: str | None = None
    forbidden_phrases: list[str] | None = None
    allowed_phrases: str | None = None
    evidence_card_ids: list[str] | None = None
    case_card_ids: list[str] | None = None
    owner: str | None = None
    version: str | None = None


class CapabilityOut(ORMModel):
    id: str
    code: str
    name: str
    one_liner: str
    module: str
    maturity: str
    status: str
    boundaries: str
    exclusions: str
    forbidden_phrases: list[Any]
    version: str
    created_at: datetime


class WorksheetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    code: str = ""
    enterprise_name: str = ""
    lead_source: str = ""
    stage: str = ""
    blocker: str = ""
    next_step: str = ""
    decision_maker: str = ""
    owner: str = ""
    industry: str = ""
    size: str = ""
    hr_system: str = ""
    recent_events: str = ""
    profile_sources: dict[str, Any] = Field(default_factory=dict)
    pain_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    reach_level: str = ""
    product_primary: str = ""
    product_backup: str = ""
    case_card_ids: list[str] = Field(default_factory=list)
    authorization_status: AuthorizationStatus = "unknown"
    timeline: str = ""
    latest_output: str = ""
    confirmer: str = ""


class WorksheetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: str | None = None
    blocker: str | None = None
    next_step: str | None = None
    decision_maker: str | None = None
    owner: str | None = None
    recent_events: str | None = None
    profile_sources: dict[str, Any] | None = None
    pain_hypotheses: list[dict[str, Any]] | None = None
    reach_level: str | None = None
    product_primary: str | None = None
    product_backup: str | None = None
    case_card_ids: list[str] | None = None
    authorization_status: AuthorizationStatus | None = None
    timeline: str | None = None
    latest_output: str | None = None
    confirmer: str | None = None


class WorksheetOut(ORMModel):
    id: str
    code: str
    enterprise_id: str
    project_id: str | None
    stage: str
    blocker: str
    next_step: str
    pain_hypotheses: list[Any]
    authorization_status: str
    status: str
    created_at: datetime


class StatusAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = ""


# ---------------- agent runs / artifacts ----------------
class AgentRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    unit: Unit
    input_refs: list[str] = Field(default_factory=list)
    semantic_version: str = "v0.1"
    gate: Literal["draft_only", "client_export_candidate"] = "draft_only"
    idempotency_key: str = Field(default="", max_length=80)
    # 可选：单次运行覆盖该单元的 reasoning_effort（只用于校准对比，默认按单元配置）
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    # 运行性质与链路批次：冒烟/守卫/重试/测试不计入“合格完整链路”
    run_kind: Literal["chain", "smoke", "guard", "retry", "test", "unknown"] = "unknown"
    chain_id: str | None = Field(default=None, max_length=64)


class AgentRunOut(ORMModel):
    id: str
    trace_id: str
    enterprise_id: str
    project_id: str | None
    unit: str
    status: str
    model: str
    draft_artifact_id: str | None
    evidence_refs: list[Any]
    authorization_status: str
    confirmer: str
    flags: list[Any]
    cost: dict[str, Any] | None
    error: str
    semantic_version: str
    gate: str
    idempotency_key: str
    attempt: int
    reasoning_effort: str = ""
    max_completion_tokens: int = 0
    finish_reason: str = ""
    usage: dict[str, Any] = {}
    duration_ms: int = 0
    quote_hit_rate: float | None = None
    dropped_quote_count: int = 0
    pending_evidence_count: int = 0
    retry_count: int = 0
    manual_review_note: str = ""
    run_kind: str = "unknown"
    chain_id: str | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunReviewIn(BaseModel):
    """人工抽样结论：只由人写，模型不得写入。"""

    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=500)


class RankingWeightsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    weights: dict[str, float]
    note: str = Field(default="", max_length=200)


class RankingWeightsOut(ORMModel):
    id: str
    enterprise_id: str
    project_id: str | None
    version: int
    weights: dict[str, Any]
    note: str
    created_by: str | None
    created_at: datetime


class IntakeItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["missing", "provided"] = "missing"
    desensitized: bool = False
    authorization_scope: Literal["none", "internal", "client"] = "none"
    confirmed_by: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=500)


class IntakeItemOut(ORMModel):
    id: str
    enterprise_id: str
    item_key: str
    status: str
    desensitized: bool
    authorization_scope: str
    confirmed_by: str
    note: str


class EvaluationRow(BaseModel):
    unit: str
    model: str
    reasoning_effort: str
    semantic_version: str
    runs: int
    succeeded: int
    success_rate: float
    avg_quote_hit_rate: float | None
    dropped_total: int
    pending_total: int
    avg_duration_ms: int
    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None
    estimated_cost_cny: float | None
    manual_reviews: int
    manual_notes: list[str]


class EvaluationSummary(BaseModel):
    rows: list[EvaluationRow]
    total_runs: int
    succeeded_runs: int
    # 合格完整链路：同一 chain_id 下 A1–A8 全部 succeeded 的不同链路数
    qualified_chains: int
    chain_target: int = 3
    m4_ready: bool = False
    chain_shortfall: int = 3
    # 不计入评估门槛的运行数，按 run_kind 分桶
    excluded_by_kind: dict[str, int] = {}
    price_label: str
    note: str


class ArtifactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    project_id: str | None = None
    kind: Literal["manual", "A1_evidence", "A2_outline", "A3_summary", "A4_scenarios", "A5_ranking", "A6_package", "A7_case", "A8_leads"] = "manual"
    title: str = Field(min_length=1, max_length=200)
    content_md: str
    evidence_refs: list[str] = Field(default_factory=list)
    authorization_status: AuthorizationStatus = "unknown"
    # 人工工件也必须能被门禁核验：只允许显式注入可校验的关联，不接受任意 content_json
    case_card_id: str | None = None
    case_refs: list[str] = Field(default_factory=list)


class ArtifactOut(ORMModel):
    id: str
    enterprise_id: str
    project_id: str | None
    run_id: str | None
    kind: str
    title: str
    status: str
    current_version: int
    authorization_status: str
    gate_flags: list[Any]
    created_at: datetime


class ArtifactVersionOut(ORMModel):
    id: str
    artifact_id: str
    version: int
    content_md: str
    content_json: dict[str, Any]
    evidence_refs: list[Any]
    created_at: datetime


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject"]
    reason: str = ""


class ExportOut(BaseModel):
    artifact_id: str
    version: int
    audience: str
    filename: str
    markdown: str
    warnings: list[Any] = Field(default_factory=list)


class AuditLogOut(ORMModel):
    id: str
    actor_id: str | None
    actor_role: str
    action: str
    entity: str
    entity_id: str
    note: str
    created_at: datetime


class ExportRecordOut(ORMModel):
    id: str
    enterprise_id: str
    artifact_id: str
    artifact_kind: str
    artifact_version: int
    audience: str
    result: str
    gate_codes: list[Any]
    file_sha256: str
    filename: str
    actor_id: str | None
    actor_role: str
    created_at: datetime


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=200)
