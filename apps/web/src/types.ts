export type Role = "admin" | "consultant" | "reviewer" | "viewer";
export type Status = "draft" | "in_review" | "approved" | "rejected";

export const AUTH_OPTIONS = [
  "unknown",
  "internal_only",
  "client_confidential",
  "client_approved",
  "public",
] as const;

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  is_active: boolean;
}

export interface Enterprise {
  id: string;
  name: string;
  industry: string;
  size: string;
  stage: string;
  authorization_status: string;
  created_at: string;
}

export interface Project {
  id: string;
  enterprise_id: string;
  name: string;
  goal: string;
  status: string;
}

export interface FileItem {
  id: string;
  filename: string;
  size_bytes: number;
  sha256: string;
  parse_status: string;
  created_at: string;
}

export interface EvidenceCard {
  id: string;
  code: string;
  enterprise_id?: string;
  project_id?: string | null;
  file_id?: string | null;
  conclusion: string;
  quote: string;
  quote_locator?: string;
  speaker?: string;
  source_file: string;
  authorization_status: string;
  external_use?: string;
  confirmer?: string;
  pending_item?: string;
  evidence_refs?: unknown[];
  status: string;
  created_at: string;
}

export interface CaseCard {
  id: string;
  code: string;
  enterprise_id: string;
  title: string;
  scenario: string;
  effect_metric: string;
  baseline_value: string;
  baseline_source: string;
  after_value: string;
  number_source: string;
  authorization_status: string;
  authorization_basis: string;
  extrapolation: string;
  evidence_refs: unknown[];
  status: string;
  created_at: string;
  capability_ids?: string[];
  original_process?: string;
  approach?: string;
  human_kept_steps?: string;
  risks?: string;
  exclusions?: string;
}

export interface CapabilityItem {
  id: string;
  code: string;
  name: string;
  one_liner: string;
  module: string;
  maturity: string;
  status: string;
  authorization_status?: string;
  boundaries: string;
  exclusions: string;
  forbidden_phrases: unknown[];
  version: string;
  created_at: string;
  preconditions?: string;
  deployment?: string;
  industries?: string;
  allowed_phrases?: string;
  owner?: string;
  validated_on?: string;
}

export interface Worksheet {
  id: string;
  code: string;
  enterprise_id: string;
  project_id?: string | null;
  stage: string;
  blocker: string;
  next_step: string;
  pain_hypotheses: unknown[];
  authorization_status: string;
  status: string;
  created_at: string;
  decision_maker?: string;
  owner?: string;
  recent_events?: string;
  reach_level?: string;
  product_primary?: string;
  product_backup?: string;
  timeline?: string;
  latest_output?: string;
}

export interface Artifact {
  id: string;
  kind: string;
  title: string;
  status: string;
  authorization_status: string;
  current_version: number;
  created_at: string;
}

export interface ArtifactVersion {
  id: string;
  artifact_id: string;
  version: number;
  content_md: string;
  content_json: Record<string, unknown>;
  evidence_refs: string[];
  created_at: string;
}

export interface AgentRun {
  id: string;
  unit: string;
  status: string;
  model: string;
  draft_artifact_id: string | null;
  error: string;
  flags: { code: string; message: string }[];
  cost?: Record<string, unknown> | null;
  authorization_status?: string;
  trace_id?: string;
  reasoning_effort?: string;
  max_completion_tokens?: number;
  finish_reason?: string;
  usage?: {
    input_tokens: number | null;
    cached_tokens: number | null;
    output_tokens: number | null;
  };
  duration_ms?: number;
  quote_hit_rate?: number | null;
  dropped_quote_count?: number;
  pending_evidence_count?: number;
  retry_count?: number;
  manual_review_note?: string;
  created_at: string;
}

export type Unit = "A1" | "A2" | "A3" | "A4" | "A5" | "A6" | "A7" | "A8";

export interface EvaluationRow {
  unit: string;
  model: string;
  reasoning_effort: string;
  semantic_version: string;
  runs: number;
  succeeded: number;
  success_rate: number;
  avg_quote_hit_rate: number | null;
  dropped_total: number;
  pending_total: number;
  avg_duration_ms: number;
  input_tokens: number | null;
  cached_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_cny: number | null;
  manual_reviews: number;
  manual_notes: string[];
}

export interface EvaluationSummary {
  rows: EvaluationRow[];
  total_runs: number;
  succeeded_runs: number;
  // 合格完整链路：不同 chain_id 下 A1–A8 全部成功的链路数
  qualified_chains: number;
  chain_target: number;
  m4_ready: boolean;
  chain_shortfall: number;
  excluded_by_kind: Record<string, number>;
  price_label: string;
  note: string;
}

export interface IntakeItem {
  id: string;
  enterprise_id: string;
  item_key: string;
  status: "missing" | "provided" | string;
  desensitized: boolean;
  authorization_scope: "none" | "internal" | "client" | string;
  confirmed_by: string;
  note: string;
}

export interface RankingWeights {
  id?: string;
  enterprise_id?: string;
  project_id?: string | null;
  version: number;
  weights: Record<string, number>;
  note?: string;
  created_at?: string;
}

export interface ExportRecord {
  id: string;
  enterprise_id: string;
  artifact_id: string;
  artifact_kind: string;
  artifact_version: number;
  audience: string;
  result: string;
  gate_codes: string[];
  file_sha256: string;
  filename: string;
  actor_id: string | null;
  actor_role: string;
  created_at: string;
}

export interface EnterpriseDetail {
  enterprise: Enterprise;
  projects: Project[];
  files: FileItem[];
  evidence_cards: EvidenceCard[];
  case_cards: CaseCard[];
  enterprise_worksheets: Worksheet[];
  capability_items: CapabilityItem[];
  agent_runs: AgentRun[];
  artifacts: Artifact[];
  counts: { evidence_cards: number; case_cards: number };
}

export interface HealthReport {
  status: string;
  checks: Record<string, string>;
  unavailable: string[];
  capabilities: Record<string, string>;
  queue_depth?: number | null;
}
