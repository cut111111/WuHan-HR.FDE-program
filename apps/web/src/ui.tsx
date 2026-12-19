import { AUTH_OPTIONS } from "./types";

const STATUS_TEXT: Record<string, string> = {
  draft: "草稿",
  in_review: "待确认",
  approved: "已确认",
  rejected: "已驳回",
  queued: "排队中",
  running: "运行中",
  needs_configuration: "未配置模型",
  succeeded: "已完成",
  failed: "失败",
};

const AUTH_TEXT: Record<string, string> = {
  unknown: "授权不明",
  internal_only: "仅内部",
  client_confidential: "客户机密",
  client_approved: "可对外",
  public: "公开",
};

export function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status;
}

export function authText(value: string): string {
  return AUTH_TEXT[value] ?? value;
}

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge st-${status}`}>{statusText(status)}</span>;
}

export function AuthBadge({ value }: { value: string }) {
  return <span className={`badge auth-${value}`}>{authText(value)}</span>;
}

export function AuthSelect({
  value,
  onChange,
  id,
}: {
  value: string;
  onChange: (v: string) => void;
  id?: string;
}) {
  return (
    <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      {AUTH_OPTIONS.map((v) => (
        <option key={v} value={v}>
          {authText(v)}
        </option>
      ))}
    </select>
  );
}

export function Field({
  label,
  hint,
  required,
  children,
}: {
  label: string;
  hint?: string;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <label className="field">
      <span className="field-label">
        {label}
        {required && <em className="req"> *</em>}
        {hint && <span className="muted small"> · {hint}</span>}
      </span>
      {children}
    </label>
  );
}

export function statusTone(status: string): string {
  if (status === "approved" || status === "succeeded") return "ok";
  if (status === "rejected" || status === "failed") return "error";
  if (status === "needs_configuration") return "warn";
  return "warn";
}
