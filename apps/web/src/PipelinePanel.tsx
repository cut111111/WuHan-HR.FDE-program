import { useCallback, useEffect, useState } from "react";
import { api, ApiError, reasonText } from "./api";
import type { AgentRun, FileItem, RankingWeights, Unit } from "./types";
import { statusText } from "./ui";

const UNITS: { unit: Unit; label: string }[] = [
  { unit: "A1", label: "证据抽取" },
  { unit: "A2", label: "访谈提纲" },
  { unit: "A3", label: "需求摘要" },
  { unit: "A4", label: "流程与场景池" },
  { unit: "A5", label: "排序与取舍" },
  { unit: "A6", label: "方案包组装" },
  { unit: "A7", label: "案例卡" },
  { unit: "A8", label: "线索与匹配" },
];

const WEIGHT_KEYS: { key: string; label: string }[] = [
  { key: "value", label: "业务价值" },
  { key: "feasibility", label: "落地可行性" },
  { key: "data_readiness", label: "数据可得性" },
  { key: "risk_control", label: "风险可控度" },
];

export function PipelinePanel(props: {
  enterpriseId: string;
  files: FileItem[];
  canWrite: boolean;
  onRun: (unit: Unit, fileIds?: string[]) => Promise<void>;
  onOpenArtifact: (id: string) => void;
}) {
  const { enterpriseId, files, canWrite, onRun, onOpenArtifact } = props;
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [weights, setWeights] = useState<Record<string, number> | null>(null);
  const [version, setVersion] = useState(0);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [leadFile, setLeadFile] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [rs, w] = await Promise.all([
        api.get<AgentRun[]>(`/agent-runs?enterprise_id=${enterpriseId}`),
        api.get<RankingWeights>(`/ranking-weights/effective?enterprise_id=${enterpriseId}`),
      ]);
      setRuns(rs);
      setWeights(w.weights);
      setVersion(w.version);
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    }
  }, [enterpriseId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(unit: Unit) {
    setErr("");
    setMsg("");
    setBusy(true);
    try {
      const fileIds = unit === "A8" ? (leadFile ? [leadFile] : []) : undefined;
      if (unit === "A8" && !fileIds?.length) {
        setErr("A8 需要先选择一份脱敏线索 CSV");
        return;
      }
      await onRun(unit, fileIds);
      await load();
    } finally {
      setBusy(false);
    }
  }

  async function saveWeights() {
    if (!weights) return;
    setErr("");
    setMsg("");
    try {
      const res = await api.post<RankingWeights>("/ranking-weights", {
        enterprise_id: enterpriseId,
        weights,
        note: note.trim(),
      });
      setVersion(res.version);
      setWeights(res.weights);
      setNote("");
      setMsg(`已保存权重 v${res.version}（历史版本保留，A5 会记录所用版本）`);
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    }
  }

  const csvFiles = files.filter((f) => f.filename.toLowerCase().endsWith(".csv"));

  return (
    <div className="stack">
      {err && <div className="alert error">{err}</div>}
      {msg && <div className="alert ok">{msg}</div>}

      <section className="card">
        <h3>单元流水线</h3>
        <p className="muted small">
          按 A1→A8 顺序推进：每步产出 draft 工件，人工确认后才作为下游输入；无数据的单元显示空状态。
        </p>
        <table className="table">
          <thead>
            <tr>
              <th>单元</th>
              <th>最新状态</th>
              <th>档位/模型</th>
              <th>耗时</th>
              <th>命中率</th>
              <th>dropped / pending</th>
              <th>工件</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {UNITS.map(({ unit, label }) => {
              const mine = runs.filter((r) => r.unit === unit);
              const latest = mine[0];
              return (
                <tr key={unit}>
                  <td>
                    <b>{unit}</b> <span className="muted small">{label}</span>
                  </td>
                  <td>{latest ? statusText(latest.status) : <span className="muted">未运行</span>}</td>
                  <td className="small">
                    {latest ? `${latest.reasoning_effort || "—"} / ${latest.model || "—"}` : "—"}
                  </td>
                  <td className="small">{latest?.duration_ms ? `${(latest.duration_ms / 1000).toFixed(1)}s` : "—"}</td>
                  <td className="small">
                    {latest?.quote_hit_rate != null ? latest.quote_hit_rate.toFixed(2) : "—"}
                  </td>
                  <td className="small">
                    {latest ? `${latest.dropped_quote_count ?? 0} / ${latest.pending_evidence_count ?? 0}` : "—"}
                  </td>
                  <td>
                    {latest?.draft_artifact_id ? (
                      <button className="link" onClick={() => onOpenArtifact(latest.draft_artifact_id!)}>
                        打开草稿
                      </button>
                    ) : (
                      <span className="muted small">—</span>
                    )}
                  </td>
                  <td>
                    <button className="primary ghost" disabled={!canWrite || busy} onClick={() => void run(unit)}>
                      运行 {unit}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="row" style={{ marginTop: 12 }}>
          <label className="small">A8 线索 CSV</label>
          <select value={leadFile} onChange={(e) => setLeadFile(e.target.value)}>
            <option value="">（未选择）</option>
            {csvFiles.map((f) => (
              <option key={f.id} value={f.id}>
                {f.filename}
              </option>
            ))}
          </select>
          {csvFiles.length === 0 && <span className="muted small">先在「文件」页上传脱敏线索 CSV</span>}
        </div>
      </section>

      <section className="card">
        <h3>A5 排序权重</h3>
        <p className="muted small">
          当前生效版本：v{version || "默认"}。权重会归一化，A5 只给 1–5 分，总分由服务端计算。
        </p>
        {weights && (
          <div className="grid4">
            {WEIGHT_KEYS.map(({ key, label }) => (
              <label key={key} className="small">
                {label}
                <input
                  type="number"
                  step="0.05"
                  min="0"
                  max="1"
                  value={weights[key] ?? 0}
                  onChange={(e) => setWeights({ ...weights, [key]: Number(e.target.value) })}
                />
              </label>
            ))}
          </div>
        )}
        <div className="row" style={{ marginTop: 12 }}>
          <input placeholder="调整原因（留痕用）" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="primary" disabled={!canWrite} onClick={() => void saveWeights()}>
            保存新版本
          </button>
        </div>
      </section>
    </div>
  );
}
