import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, reasonText } from "./api";
import type { Enterprise, ExportRecord } from "./types";
import { Shell } from "./App";
import { StatusBadge } from "./ui";

const AUDIENCE_TEXT: Record<string, string> = { internal: "内部版", client: "客户版" };

export function ExportsPage() {
  const [records, setRecords] = useState<ExportRecord[]>([]);
  const [enterprises, setEnterprises] = useState<Enterprise[]>([]);
  const [enterpriseId, setEnterpriseId] = useState("");
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    const params = new URLSearchParams();
    if (enterpriseId) params.set("enterprise_id", enterpriseId);
    if (result) params.set("result", result);
    try {
      setRecords(await api.get<ExportRecord[]>(`/exports?${params.toString()}`));
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    } finally {
      setLoading(false);
    }
  }, [enterpriseId, result]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    api
      .get<Enterprise[]>("/enterprises")
      .then(setEnterprises)
      .catch(() => setEnterprises([]));
  }, []);

  const names = useMemo(() => Object.fromEntries(enterprises.map((e) => [e.id, e.name])), [enterprises]);

  return (
    <Shell>
      <div className="page-head">
        <div>
          <h2>导出历史</h2>
          <p className="muted small">记录导出人、时间、版本、门禁结果与文件哈希；被拦截的导出同样留痕。</p>
        </div>
      </div>

      <form
        className="card inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          void load();
        }}
      >
        <select value={enterpriseId} onChange={(e) => setEnterpriseId(e.target.value)}>
          <option value="">全部企业</option>
          {enterprises.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name}
            </option>
          ))}
        </select>
        <select value={result} onChange={(e) => setResult(e.target.value)}>
          <option value="">全部结果</option>
          <option value="ok">放行</option>
          <option value="blocked">被拦截</option>
        </select>
        <button className="primary" type="submit">
          刷新
        </button>
      </form>

      {error && <div className="alert error">{error}</div>}

      {loading ? (
        <p className="muted">加载中…</p>
      ) : records.length === 0 ? (
        <div className="empty">还没有导出记录。工件人工确认后导出会在这里留痕。</div>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>时间</th>
              <th>企业</th>
              <th>工件</th>
              <th>类型</th>
              <th>版本</th>
              <th>结果</th>
              <th>门禁</th>
              <th>文件哈希</th>
              <th>导出人</th>
            </tr>
          </thead>
          <tbody>
            {records.map((r) => (
              <tr key={r.id}>
                <td className="small">{new Date(r.created_at).toLocaleString()}</td>
                <td className="small">{names[r.enterprise_id] ?? r.enterprise_id.slice(0, 8)}</td>
                <td className="small">
                  {r.artifact_kind}
                  <div className="muted small mono">{r.artifact_id.slice(0, 8)}</div>
                </td>
                <td>{AUDIENCE_TEXT[r.audience] ?? r.audience}</td>
                <td>v{r.artifact_version}</td>
                <td>
                  <span className={`badge ${r.result === "ok" ? "ok" : "warn"}`}>
                    {r.result === "ok" ? "放行" : "被拦截"}
                  </span>
                </td>
                <td className="small">{r.gate_codes.length ? r.gate_codes.join("、") : "—"}</td>
                <td className="mono small">{r.file_sha256 ? `${r.file_sha256.slice(0, 12)}…` : "—"}</td>
                <td className="small">
                  {r.actor_role}
                  <div className="muted small mono">{r.actor_id ? r.actor_id.slice(0, 8) : "—"}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">
        <StatusBadge status="approved" /> 放行表示门禁通过；被拦截记录保留门禁原因，便于复核。
      </p>
    </Shell>
  );
}
