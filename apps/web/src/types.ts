export type Role = "admin" | "consultant" | "reviewer" | "viewer";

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
  conclusion: string;
  quote: string;
  source_file: string;
  authorization_status: string;
  status: string;
  created_at: string;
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
  created_at: string;
}

export interface EnterpriseDetail {
  enterprise: Enterprise;
  projects: Project[];
  files: FileItem[];
  evidence_cards: EvidenceCard[];
  case_cards: { id: string; title: string; status: string; authorization_status: string }[];
  enterprise_worksheets: { id: string; stage: string; status: string }[];
  capability_items: { id: string; code: string; name: string; maturity: string; status: string }[];
  agent_runs: AgentRun[];
  artifacts: Artifact[];
  counts: { evidence_cards: number; case_cards: number };
}

export interface HealthReport {
  status: string;
  checks: Record<string, string>;
  unavailable: string[];
  capabilities: Record<string, string>;
}
