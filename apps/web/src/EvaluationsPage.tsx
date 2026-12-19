import { useCallback, useEffect, useState } from "react";
import { api, ApiError, downloadCsv, reasonText } from "./api";
import { Shell } from "./App";
import type { EvaluationSummary } from "./types";

export function EvaluationsPage() {
  const [data, setData] = useState<EvaluationSummary | null>(null);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await api.get<EvaluationSummary>("/evaluations/summary"));
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Shell>
      <div className="page-head">
        <div>
          <h2>运行评测</h2>
          <p className="muted small">按 unit / model / effort / semantic_version 汇总；成本为估算值，以账单为准。</p>
        </div>
        <button
          className="primary ghost"
          onClick={() => {
            void downloadCsv("/evaluations/summary.csv", "agent-evaluations.csv");
          }}
        >
          导出 CSV
        </button>
      </div>

      {err && <div className="alert error">{err}</div>}

      {data && (
        <div className={data.m4_ready ? "alert warn" : "alert info"}>
          {data.m4_ready
            ? `合格完整链路 ${data.qualified_chains}/${data.chain_target}：可做 MiniMax-M3.1-Flash 与 MiniMax-M4 同输入 A/B（只比 A3/A6/A7），系统不会自动切换模型。`
            : `合格完整链路 ${data.qualified_chains}/${data.chain_target}，还差 ${data.chain_shortfall} 条（需不同脱敏样本的完整 A1→A8 链路 + 人工抽样结论）。冒烟 / 守卫 / 重试 / 单单元校准不计入门槛。`}
        </div>
      )}

      {data && Object.keys(data.excluded_by_kind).length > 0 && (
        <p className="muted small">
          不计入链路统计的运行：
          {Object.entries(data.excluded_by_kind)
            .map(([k, v]) => `${k} ${v} 次`)
            .join("；")}
        </p>
      )}

      {!data ? (
        <p className="muted">加载中…</p>
      ) : data.rows.length === 0 ? (
        <section className="card">
          <p className="muted">暂无运行记录。跑过任一单元后，这里会出现汇总。</p>
        </section>
      ) : (
        <section className="card">
          <p className="muted small">
            累计运行 {data.total_runs} 次，成功 {data.succeeded_runs} 次；{data.note}
          </p>
          <table className="table">
            <thead>
              <tr>
                <th>单元</th>
                <th>模型 / 档位</th>
                <th>semantic</th>
                <th>次数</th>
                <th>成功率</th>
                <th>命中率</th>
                <th>dropped</th>
                <th>pending</th>
                <th>平均耗时</th>
                <th>token（入/缓/出）</th>
                <th>估算成本</th>
                <th>人工结论</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={`${r.unit}-${r.model}-${r.reasoning_effort}-${r.semantic_version}`}>
                  <td>
                    <b>{r.unit}</b>
                  </td>
                  <td className="small">
                    {r.model}
                    <br />
                    {r.reasoning_effort}
                  </td>
                  <td className="small">{r.semantic_version || "—"}</td>
                  <td>{r.runs}</td>
                  <td>{(r.success_rate * 100).toFixed(0)}%</td>
                  <td>{r.avg_quote_hit_rate == null ? "—" : r.avg_quote_hit_rate.toFixed(2)}</td>
                  <td>{r.dropped_total}</td>
                  <td>{r.pending_total}</td>
                  <td>{(r.avg_duration_ms / 1000).toFixed(1)}s</td>
                  <td className="small">
                    {r.input_tokens ?? "未知"} / {r.cached_tokens ?? "未知"} / {r.output_tokens ?? "未知"}
                  </td>
                  <td className="small">
                    {r.estimated_cost_cny == null ? "未知" : `¥${r.estimated_cost_cny.toFixed(4)}`}
                  </td>
                  <td className="small">{r.manual_reviews ? `${r.manual_reviews} 条` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </Shell>
  );
}
