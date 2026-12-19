import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError, reasonText } from "./api";
import type { Artifact, ArtifactVersion, EnterpriseDetail as Detail, FileItem } from "./types";
import { Shell } from "./App";

const TABS = ["概览", "文件", "证据卡", "工件与摘要", "案例卡", "能力台账", "运行记录"] as const;
type Tab = (typeof TABS)[number];

function StatusBadge({ status }: { status: string }) {
  const map: Record<string, string> = {
    draft: "草稿",
    in_review: "待确认",
    approved: "已确认",
    rejected: "已驳回",
  };
  return <span className={`badge st-${status}`}>{map[status] ?? status}</span>;
}

function AuthBadge({ value }: { value: string }) {
  const map: Record<string, string> = {
    unknown: "授权不明",
    internal_only: "仅内部",
    client_confidential: "客户机密",
    client_approved: "可对外",
    public: "公开",
  };
  return <span className={`badge auth-${value}`}>{map[value] ?? value}</span>;
}

export function EnterpriseDetail() {
  const { id = "" } = useParams();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [tab, setTab] = useState<Tab>("概览");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const [artifact, setArtifact] = useState<{ artifact: Artifact; version: ArtifactVersion } | null>(null);
  const [gateDetail, setGateDetail] = useState<string[]>([]);

  const [cardForm, setCardForm] = useState({ conclusion: "", quote: "", fileId: "" });

  const load = useCallback(async () => {
    try {
      setDetail(await api.get<Detail>(`/enterprises/${id}/detail`));
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  function fail(err: unknown) {
    if (err instanceof ApiError && err.status === 409 && typeof err.detail === "object" && err.detail) {
      const d = err.detail as { reasons?: { message: string }[] };
      if (d.reasons) {
        setGateDetail(d.reasons.map((r) => r.message));
        return;
      }
    }
    setError(reasonText(err instanceof ApiError ? err.detail : err));
  }

  async function upload(file: File) {
    if (!detail) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const form = new FormData();
      form.append("enterprise_id", detail.enterprise.id);
      form.append("upload", file);
      const res = await api.upload<FileItem>("/files", form);
      setNotice(
        res.parse_status === "unsupported"
          ? `已上传，但 ${res.filename} 的格式本阶段不支持解析（PDF/音频/Office 明确返回 unsupported）`
          : `已上传 ${res.filename}（SHA256 ${res.sha256.slice(0, 12)}…）`
      );
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function runUnit(unit: "A1" | "A3" | "A7") {
    if (!detail) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const run = await api.post<{ status: string; error: string; flags: { message: string }[] }>(
        "/agent-runs",
        { enterprise_id: detail.enterprise.id, unit }
      );
      if (run.status === "needs_configuration") {
        setNotice(`模型未配置，${unit} 停在 needs_configuration：未生成任何内容。请在 .env 配置 LLM_* 后重试。`);
      } else if (run.status === "failed") {
        setNotice(`${unit} 运行失败：${run.error}`);
      } else {
        setNotice(`${unit} 运行完成，产出 draft 工件，待人工确认。`);
      }
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function cardAction(cardId: string, action: "submit" | "approve" | "reject") {
    setError("");
    try {
      const body = action === "reject" ? { reason: "人工驳回：需补充证据" } : {};
      await api.post(`/evidence-cards/${cardId}/${action}`, body);
      await load();
    } catch (err) {
      fail(err);
    }
  }

  async function createCard(e: React.FormEvent) {
    e.preventDefault();
    if (!detail || !cardForm.conclusion.trim() || !cardForm.quote.trim()) return;
    try {
      await api.post("/evidence-cards", {
        enterprise_id: detail.enterprise.id,
        conclusion: cardForm.conclusion,
        quote: cardForm.quote,
        source_file: detail.files.find((f) => f.id === cardForm.fileId)?.filename ?? "",
        evidence_refs: cardForm.fileId ? [cardForm.fileId] : [],
        authorization_status: "internal_only",
      });
      setCardForm({ conclusion: "", quote: "", fileId: "" });
      await load();
    } catch (err) {
      fail(err);
    }
  }

  async function openArtifact(id: string) {
    setGateDetail([]);
    try {
      const data = await api.get<{ artifact: Artifact; version: ArtifactVersion }>(`/artifacts/${id}`);
      setArtifact(data);
    } catch (err) {
      fail(err);
    }
  }

  async function decideArtifact(action: "approve" | "reject") {
    if (!artifact) return;
    try {
      await api.post(`/artifacts/${artifact.artifact.id}/approvals`, {
        action,
        reason: action === "reject" ? "人工驳回" : "",
      });
      await openArtifact(artifact.artifact.id);
      await load();
    } catch (err) {
      fail(err);
    }
  }

  async function exportArtifact(audience: "internal" | "client") {
    if (!artifact) return;
    setGateDetail([]);
    try {
      const res = await api.post<{ markdown: string; filename: string }>(
        `/artifacts/${artifact.artifact.id}/export?audience=${audience}`
      );
      const blob = new Blob([res.markdown], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = res.filename;
      a.click();
      URL.revokeObjectURL(url);
      setNotice(`已导出（${audience === "client" ? "客户版" : "内部版"}）`);
    } catch (err) {
      fail(err);
    }
  }

  if (!detail) {
    return (
      <Shell>
        {error ? <div className="alert error">{error}</div> : <p className="muted">加载中…</p>}
      </Shell>
    );
  }

  const ent = detail.enterprise;

  return (
    <Shell>
      <div className="page-head">
        <div>
          <h2>{ent.name}</h2>
          <p className="muted small">
            {ent.industry || "行业未填"} · 阶段 {ent.stage || "未填"} · <AuthBadge value={ent.authorization_status} />
          </p>
        </div>
        <div className="run-actions">
          {(["A1", "A3", "A7"] as const).map((u) => (
            <button key={u} className="primary ghost" disabled={busy} onClick={() => void runUnit(u)}>
              运行 {u}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="alert error">{error}</div>}
      {notice && <div className="alert warn">{notice}</div>}

      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? "tab active" : "tab"} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>

      {tab === "概览" && (
        <div className="grid2">
          <section className="card">
            <h3>四张纸</h3>
            <ul className="kv">
              <li>
                证据卡 <b>{detail.counts.evidence_cards}</b>
              </li>
              <li>
                案例卡 <b>{detail.counts.case_cards}</b>
              </li>
              <li>
                企业底稿 <b>{detail.enterprise_worksheets.length}</b>
              </li>
              <li>
                能力台账 <b>{detail.capability_items.length}</b>
              </li>
              <li>
                上传文件 <b>{detail.files.length}</b>
              </li>
              <li>
                工件 <b>{detail.artifacts.length}</b>
              </li>
            </ul>
          </section>
          <section className="card">
            <h3>项目</h3>
            {detail.projects.length === 0 ? (
              <p className="muted">暂无项目</p>
            ) : (
              <ul className="list">
                {detail.projects.map((p) => (
                  <li key={p.id}>
                    {p.name} <span className="muted small">{p.goal}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}

      {tab === "文件" && (
        <section className="card">
          <div className="row">
            <input
              type="file"
              disabled={busy}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void upload(f);
                e.target.value = "";
              }}
            />
            <span className="muted small">支持 txt / md / csv；PDF 与音频本阶段返回 unsupported</span>
          </div>
          {detail.files.length === 0 ? (
            <div className="empty">还没有文件。上传一份脱敏访谈记录开始。</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>文件名</th>
                  <th>大小</th>
                  <th>SHA256</th>
                  <th>解析</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {detail.files.map((f) => (
                  <tr key={f.id}>
                    <td>{f.filename}</td>
                    <td>{(f.size_bytes / 1024).toFixed(1)} KB</td>
                    <td className="mono small">{f.sha256.slice(0, 12)}…</td>
                    <td>
                      <span className={`badge ${f.parse_status === "text" ? "ok" : "warn"}`}>
                        {f.parse_status === "text" ? "可解析" : "未接通"}
                      </span>
                    </td>
                    <td>
                      <button
                        className="link"
                        onClick={async () => {
                          try {
                            const res = await api.get<{ url: string }>(`/files/${f.id}/download`);
                            window.open(res.url, "_blank");
                          } catch (err) {
                            fail(err);
                          }
                        }}
                      >
                        下载
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "证据卡" && (
        <section className="card">
          <form className="stack" onSubmit={createCard}>
            <h3>手动登记证据卡（不经过模型）</h3>
            <textarea
              placeholder="结论"
              value={cardForm.conclusion}
              onChange={(e) => setCardForm({ ...cardForm, conclusion: e.target.value })}
            />
            <textarea
              placeholder="原文依据（逐字摘录）"
              value={cardForm.quote}
              onChange={(e) => setCardForm({ ...cardForm, quote: e.target.value })}
            />
            <select
              value={cardForm.fileId}
              onChange={(e) => setCardForm({ ...cardForm, fileId: e.target.value })}
            >
              <option value="">关联文件（可选）</option>
              {detail.files.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.filename}
                </option>
              ))}
            </select>
            <button className="primary" type="submit">
              保存草稿
            </button>
          </form>

          {detail.evidence_cards.length === 0 ? (
            <div className="empty">还没有证据卡。A1 运行成功会生成草稿，也可以手动登记。</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>结论</th>
                  <th>原文</th>
                  <th>来源</th>
                  <th>授权</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {detail.evidence_cards.map((c) => (
                  <tr key={c.id}>
                    <td>{c.conclusion}</td>
                    <td className="clip">{c.quote}</td>
                    <td className="small">{c.source_file || "—"}</td>
                    <td>
                      <AuthBadge value={c.authorization_status} />
                    </td>
                    <td>
                      <StatusBadge status={c.status} />
                    </td>
                    <td className="ops">
                      {c.status === "draft" && (
                        <button className="link" onClick={() => void cardAction(c.id, "submit")}>
                          提交确认
                        </button>
                      )}
                      {(c.status === "in_review" || c.status === "draft") && (
                        <>
                          <button className="link" onClick={() => void cardAction(c.id, "approve")}>
                            通过
                          </button>
                          <button className="link danger" onClick={() => void cardAction(c.id, "reject")}>
                            驳回
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "工件与摘要" && (
        <div className="grid2 wide-left">
          <section className="card">
            <h3>工件</h3>
            {detail.artifacts.length === 0 ? (
              <div className="empty">还没有工件。运行 A1/A3/A7 或人工新建草稿。</div>
            ) : (
              <ul className="list">
                {detail.artifacts.map((a) => (
                  <li key={a.id} className={artifact?.artifact.id === a.id ? "selected" : ""}>
                    <button className="link" onClick={() => void openArtifact(a.id)}>
                      {a.title || a.kind}
                    </button>
                    <span className="muted small">v{a.current_version}</span>
                    <StatusBadge status={a.status} />
                    <AuthBadge value={a.authorization_status} />
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card">
            <h3>草稿内容</h3>
            {!artifact ? (
              <p className="muted">选择左侧工件查看内容、确认或导出。</p>
            ) : (
              <>
                <div className="row wrap">
                  <StatusBadge status={artifact.artifact.status} />
                  <AuthBadge value={artifact.artifact.authorization_status} />
                  <span className="muted small">引用证据 {artifact.version.evidence_refs.length} 条</span>
                </div>
                <pre className="md">{artifact.version.content_md}</pre>
                <div className="row wrap">
                  <button className="primary" onClick={() => void decideArtifact("approve")}>
                    人工确认
                  </button>
                  <button className="ghost" onClick={() => void decideArtifact("reject")}>
                    驳回
                  </button>
                  <button className="ghost" onClick={() => void exportArtifact("internal")}>
                    导出内部版
                  </button>
                  <button className="primary" onClick={() => void exportArtifact("client")}>
                    导出客户版
                  </button>
                </div>
                {gateDetail.length > 0 && (
                  <div className="alert error">
                    导出被门禁拦截：
                    <ul>
                      {gateDetail.map((m) => (
                        <li key={m}>{m}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {tab === "案例卡" && (
        <section className="card">
          {detail.case_cards.length === 0 ? (
            <div className="empty">还没有案例卡。A7 运行成功会生成 draft 案例卡。</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>标题</th>
                  <th>授权</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {detail.case_cards.map((c) => (
                  <tr key={c.id}>
                    <td>{c.title}</td>
                    <td>
                      <AuthBadge value={c.authorization_status} />
                    </td>
                    <td>
                      <StatusBadge status={c.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "能力台账" && (
        <section className="card">
          {detail.capability_items.length === 0 ? (
            <div className="empty">能力台账为空。可用 API 或后续页面录入。</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>编号</th>
                  <th>能力</th>
                  <th>成熟度</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {detail.capability_items.map((c) => (
                  <tr key={c.id}>
                    <td className="mono small">{c.code || "—"}</td>
                    <td>{c.name}</td>
                    <td>{c.maturity}</td>
                    <td>
                      <StatusBadge status={c.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "运行记录" && (
        <section className="card">
          {detail.agent_runs.length === 0 ? (
            <div className="empty">还没有运行记录。</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>单元</th>
                  <th>状态</th>
                  <th>模型</th>
                  <th>说明</th>
                  <th>时间</th>
                </tr>
              </thead>
              <tbody>
                {detail.agent_runs.map((r) => (
                  <tr key={r.id}>
                    <td>{r.unit}</td>
                    <td>
                      <span className={`badge ${r.status === "succeeded" ? "ok" : "warn"}`}>{r.status}</span>
                    </td>
                    <td className="small">{r.model || "—"}</td>
                    <td className="small">{r.error || (r.flags?.[0]?.message ?? "—")}</td>
                    <td className="small">{new Date(r.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </Shell>
  );
}
