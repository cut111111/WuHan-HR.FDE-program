import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, reasonText } from "./api";
import { AuthSelect, StatusBadge, AuthBadge, Field, statusText } from "./ui";

export interface FieldDef {
  key: string;
  label: string;
  kind?: "text" | "textarea" | "select" | "multiselect" | "lines";
  options?: { value: string; label: string }[];
  required?: boolean;
  hint?: string;
  full?: boolean;
}

interface PaperPanelProps<T extends { id: string; status: string; authorization_status?: string }> {
  title: string;
  hint?: string;
  endpoint: string;
  query?: string;
  fields: FieldDef[];
  initial: Record<string, unknown>;
  refOptions?: Record<string, { value: string; label: string }[]>;
  rowTitle: (item: T) => string;
  rowExtra?: (item: T) => React.ReactNode;
  refCount?: (item: T) => number;
  emptyText: string;
  formToPayload?: (form: Record<string, unknown>) => Record<string, unknown>;
  onChanged?: () => void;
  canWrite?: boolean;
  canReview?: boolean;
}

function toForm(item: Record<string, unknown>, fields: FieldDef[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    const v = item[f.key];
    if (f.kind === "multiselect") out[f.key] = Array.isArray(v) ? v : [];
    else if (f.kind === "lines")
      out[f.key] = Array.isArray(v)
        ? v.map((x) => (typeof x === "string" ? x : (x as Record<string, string>).text ?? JSON.stringify(x)))
        : [];
    else out[f.key] = v ?? "";
  }
  return out;
}

export function PaperPanel<T extends { id: string; status: string; authorization_status?: string }>({
  title,
  hint,
  endpoint,
  query = "",
  fields,
  initial,
  refOptions = {},
  rowTitle,
  rowExtra,
  refCount,
  emptyText,
  formToPayload,
  onChanged,
  canWrite = true,
  canReview = true,
}: PaperPanelProps<T>) {
  const [items, setItems] = useState<T[]>([]);
  const [form, setForm] = useState<Record<string, unknown>>(initial);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejectReason, setRejectReason] = useState("");

  const load = useCallback(async () => {
    try {
      setItems(await api.get<T[]>(`${endpoint}${query}`));
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    }
  }, [endpoint, query]);

  useEffect(() => {
    void load();
  }, [load]);

  function reset() {
    setForm(initial);
    setEditingId(null);
  }

  function fail(err: unknown) {
    setError(reasonText(err instanceof ApiError ? err.detail : err));
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setNotice("");
    const missing = fields.filter((f) => f.required && !String(form[f.key] ?? "").trim());
    if (missing.length) {
      setError(`请填写：${missing.map((f) => f.label).join("、")}`);
      return;
    }
    setBusy(true);
    try {
      const payload = formToPayload ? formToPayload(form) : form;
      if (editingId) {
        await api.patch(`${endpoint}/${editingId}`, payload);
        setNotice("已保存修改（状态仍为草稿，需重新提交确认）");
      } else {
        await api.post(endpoint, payload);
        setNotice("已保存草稿");
      }
      reset();
      await load();
      onChanged?.();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function action(item: T, act: "submit" | "approve" | "reject" | "delete") {
    setError("");
    setNotice("");
    if (act === "reject" && !rejectReason.trim()) {
      setError("驳回必须写明原因（在表格上方填写）");
      return;
    }
    try {
      if (act === "delete") {
        if (!window.confirm("确认删除（软删除，可在数据库留痕）？")) return;
        await api.del(`${endpoint}/${item.id}`);
      } else {
        await api.post(`${endpoint}/${item.id}/${act}`, act === "reject" ? { reason: rejectReason } : {});
      }
      await load();
      onChanged?.();
      setNotice(
        act === "submit" ? "已提交人工确认" : act === "approve" ? "已确认" : act === "reject" ? "已驳回" : "已删除"
      );
    } catch (err) {
      fail(err);
    }
  }

  const refTotal = useMemo(() => items.reduce((n, it) => n + (refCount ? refCount(it) : 0), 0), [items, refCount]);

  return (
    <section className="card">
      <div className="page-head tight">
        <h3>
          {title}
          <span className="muted small"> · {items.length} 条</span>
        </h3>
        {refCount && <span className="muted small">证据引用合计 {refTotal}</span>}
      </div>
      {hint && <p className="muted small">{hint}</p>}

      {error && <div className="alert error">{error}</div>}
      {notice && <div className="alert ok">{notice}</div>}

      {canWrite && (
        <form className="form-grid" onSubmit={save}>
          {fields.map((f) => {
            const value = form[f.key];
            const opts = f.options ?? refOptions[f.key] ?? [];
            return (
              <Field key={f.key} label={f.label} hint={f.hint} required={f.required}>
                {f.kind === "textarea" || f.kind === "lines" ? (
                  <textarea
                    className={f.full ? "full" : ""}
                    value={
                      f.kind === "lines" ? (Array.isArray(value) ? value.join("\n") : "") : String(value ?? "")
                    }
                    onChange={(e) =>
                      setForm({
                        ...form,
                        [f.key]: f.kind === "lines" ? e.target.value.split("\n").filter((s) => s.trim()) : e.target.value,
                      })
                    }
                  />
                ) : f.kind === "select" ? (
                  <select value={String(value ?? "")} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}>
                    {opts.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                ) : f.kind === "multiselect" ? (
                  <select
                    multiple
                    size={Math.min(6, Math.max(3, opts.length))}
                    value={Array.isArray(value) ? (value as string[]) : []}
                    onChange={(e) =>
                      setForm({ ...form, [f.key]: Array.from(e.target.selectedOptions).map((o) => o.value) })
                    }
                  >
                    {opts.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                ) : f.key === "authorization_status" ? (
                  <AuthSelect value={String(value ?? "unknown")} onChange={(v) => setForm({ ...form, [f.key]: v })} />
                ) : (
                  <input value={String(value ?? "")} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                )}
              </Field>
            );
          })}
          <div className="form-actions">
            <button className="primary" type="submit" disabled={busy}>
              {editingId ? "保存修改" : "新建草稿"}
            </button>
            {editingId && (
              <button type="button" className="ghost" onClick={reset}>
                取消编辑
              </button>
            )}
            <span className="muted small">新建后状态为 draft，提交并人工确认后才可导出。</span>
          </div>
        </form>
      )}

      <div className="row wrap reject-row">
        <span className="muted small">驳回原因（驳回时必须填写）</span>
        <input value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="例如：缺少原文出处" />
      </div>

      {items.length === 0 ? (
        <div className="empty">{emptyText}</div>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>内容</th>
              <th>授权</th>
              <th>状态</th>
              {refCount && <th>证据</th>}
              {canWrite && <th>操作</th>}
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td className="clip">
                  {rowTitle(item)}
                  {rowExtra?.(item)}
                </td>
                <td>
                  <AuthBadge value={item.authorization_status ?? "unknown"} />
                </td>
                <td>
                  <StatusBadge status={item.status} />
                </td>
                {refCount && <td className="small">{refCount(item)}</td>}
                {canWrite && (
                  <td className="ops">
                    {item.status !== "approved" && (
                      <button className="link" onClick={() => { setEditingId(item.id); setForm(toForm(item as unknown as Record<string, unknown>, fields)); setNotice(""); setError(""); }}>
                        编辑
                      </button>
                    )}
                    {(item.status === "draft" || item.status === "rejected") && (
                      <button className="link" onClick={() => void action(item, "submit")}>
                        提交确认
                      </button>
                    )}
                    {canReview && item.status !== "approved" && (
                      <>
                        <button className="link" onClick={() => void action(item, "approve")}>
                          通过
                        </button>
                        <button className="link danger" onClick={() => void action(item, "reject")}>
                          驳回
                        </button>
                      </>
                    )}
                    <button className="link danger" onClick={() => void action(item, "delete")}>
                      删除
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">
        当前状态说明：{["draft", "in_review", "approved", "rejected"].map((s) => statusText(s)).join(" / ")}
      </p>
    </section>
  );
}
