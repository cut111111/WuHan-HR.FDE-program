import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError, reasonText } from "./api";
import type {
  AgentRun,
  Artifact,
  ArtifactVersion,
  EnterpriseDetail as Detail,
  EvidenceCard,
  FileItem,
  Unit,
  User,
} from "./types";
import { Shell } from "./App";
import { AuthBadge, AuthSelect, StatusBadge, statusText } from "./ui";
import { CapabilityPanel, CasePanel, EvidencePanel, WorksheetPanel } from "./paperConfigs";
import { PipelinePanel } from "./PipelinePanel";
import { IntakePanel } from "./IntakePanel";

const TABS = [
  "概览",
  "文件",
  "资料接入",
  "证据卡",
  "工件与摘要",
  "单元流水线",
  "案例卡",
  "能力台账",
  "企业底稿",
  "运行记录",
] as const;
type Tab = (typeof TABS)[number];

const TERMINAL = new Set(["succeeded", "needs_configuration", "failed"]);

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function EnterpriseDetail() {
  const { id = "" } = useParams();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [me, setMe] = useState<User | null>(null);
  const [tab, setTab] = useState<Tab>("概览");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const [artifact, setArtifact] = useState<{ artifact: Artifact; version: ArtifactVersion } | null>(null);
  const [versions, setVersions] = useState<ArtifactVersion[]>([]);
  const [gateDetail, setGateDetail] = useState<string[]>([]);
  const [runNote, setRunNote] = useState<{ unit: string; status: string; text: string } | null>(null);

  const [draftForm, setDraftForm] = useState({
    title: "",
    content_md: "",
    authorization_status: "internal_only",
    evidence_refs: [] as string[],
  });
  const pollTimer = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      setDetail(await api.get<Detail>(`/enterprises/${id}/detail`));
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    }
  }, [id]);

  useEffect(() => {
    void load();
    api
      .get<User>("/auth/me")
      .then(setMe)
      .catch(() => setMe(null));
    return () => {
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
    };
  }, [load]);

  const canReview = me?.role === "admin" || me?.role === "reviewer";

  function fail(err: unknown) {
    if (err instanceof ApiError && err.status === 409 && typeof err.detail === "object" && err.detail) {
      const d = err.detail as { reasons?: { message: string }[] };
      if (d.reasons) {
        setGateDetail(d.reasons.map((r) => r.message));
        setError("");
        return;
      }
    }
    setError(reasonText(err instanceof ApiError ? err.detail : err));
  }

  async function upload(file: File, intakeKey?: string) {
    if (!detail) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const form = new FormData();
      form.append("enterprise_id", detail.enterprise.id);
      form.append("upload", file);
      if (intakeKey) form.append("intake_item_key", intakeKey);
      const res = await api.upload<FileItem>("/files", form);
      const pdfWarn: Record<string, string> = {
        needs_ocr: "未检测到文本层（疑似扫描件），需 OCR 后才能抽取证据",
        too_many_pages: "页数超过上限，请拆分后分批上传",
        encrypted: "文件已加密，请先解密再上传",
        corrupt: "文件无法解析，可能已损坏（或格式异常）",
      };
      setNotice(
        pdfWarn[res.parse_status]
          ? `已上传 ${res.filename}，但${pdfWarn[res.parse_status]}`
          : res.parse_status === "unsupported"
            ? `已上传，但 ${res.filename} 的格式本阶段不支持解析（音频/Office 明确返回 unsupported）`
            : `已上传 ${res.filename}（SHA256 ${res.sha256.slice(0, 12)}…）`
      );
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  /** 提交后轮询 Worker 结果，直到到达终态或超时。 */
  async function pollRun(runId: string, unit: string) {
    for (let i = 0; i < 80; i += 1) {
      await sleep(1500);
      const run = await api.get<AgentRun>(`/agent-runs/${runId}`);
      setRunNote({
        unit,
        status: run.status,
        text:
          run.status === "queued"
            ? "已入队，等待 Worker 领取…"
            : run.status === "running"
              ? "Worker 正在执行…"
              : run.status === "needs_configuration"
                ? "模型未配置：停在 needs_configuration，未生成任何内容。"
                : run.status === "failed"
                  ? `运行失败：${run.error || "未知原因"}`
                  : "已完成，产出 draft 工件，待人工确认。",
      });
      if (TERMINAL.has(run.status)) {
        if (run.draft_artifact_id) {
          await openArtifact(run.draft_artifact_id);
          setTab("工件与摘要");
        }
        await load();
        return;
      }
    }
    setRunNote({ unit, status: "timeout", text: "轮询超时：请到「运行记录」查看最终状态。" });
    await load();
  }

  async function runUnit(unit: Unit, fileIds?: string[]) {
    if (!detail) return;
    setBusy(true);
    setError("");
    setNotice("");
    setGateDetail([]);
    try {
      const run = await api.post<AgentRun>("/agent-runs", {
        enterprise_id: detail.enterprise.id,
        unit,
        input_refs: fileIds ?? [],
        idempotency_key: `${unit}-${Date.now()}`,
      });
      setRunNote({ unit, status: run.status, text: `已提交（${statusText(run.status)}），等待 Worker…` });
      if (run.status === "failed") {
        setRunNote({ unit, status: run.status, text: `入队失败：${run.error}` });
      } else {
        await pollRun(run.id, unit);
      }
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function openArtifact(artifactId: string) {
    setGateDetail([]);
    try {
      const data = await api.get<{ artifact: Artifact; version: ArtifactVersion }>(`/artifacts/${artifactId}`);
      setArtifact(data);
      setVersions(await api.get<ArtifactVersion[]>(`/artifacts/${artifactId}/versions`));
    } catch (err) {
      fail(err);
    }
  }

  async function decideArtifact(action: "approve" | "reject") {
    if (!artifact) return;
    const reason = action === "reject" ? window.prompt("驳回原因") ?? "" : "";
    if (action === "reject" && !reason.trim()) {
      setError("驳回必须写明原因");
      return;
    }
    try {
      await api.post(`/artifacts/${artifact.artifact.id}/approvals`, { action, reason });
      await openArtifact(artifact.artifact.id);
      await load();
      setNotice(action === "approve" ? "已人工确认" : "已驳回");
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
      setNotice(`已导出（${audience === "client" ? "客户版" : "内部版"}），记录已写入导出历史`);
    } catch (err) {
      fail(err);
    }
  }

  async function createManualDraft(e: React.FormEvent) {
    e.preventDefault();
    if (!detail) return;
    if (!draftForm.title.trim() || !draftForm.content_md.trim()) {
      setError("人工草稿需要标题和正文");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const art = await api.post<Artifact>("/artifacts", {
        enterprise_id: detail.enterprise.id,
        kind: "manual",
        title: draftForm.title.trim(),
        content_md: draftForm.content_md,
        authorization_status: draftForm.authorization_status,
        evidence_refs: draftForm.evidence_refs,
      });
      setDraftForm({ title: "", content_md: "", authorization_status: "internal_only", evidence_refs: [] });
      setNotice("已创建人工草稿（draft），提交确认后才可导出");
      await openArtifact(art.id);
      await load();
      setTab("工件与摘要");
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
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
  const evidence: EvidenceCard[] = detail.evidence_cards;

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
          {(["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"] as Unit[]).map((u) => (
            <button key={u} className="primary ghost" disabled={busy} onClick={() => void runUnit(u)}>
              运行 {u}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="alert error">{error}</div>}
      {notice && <div className="alert ok">{notice}</div>}
      {runNote && (
        <div className={`alert ${runNote.status === "failed" ? "error" : runNote.status === "succeeded" ? "ok" : "warn"}`}>
          {runNote.unit}：<b>{runNote.text}</b>（{statusText(runNote.status)}）
        </div>
      )}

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
            <span className="muted small">
              支持 txt / md / csv / PDF（PDF 需有文本层，扫描件会标为「需 OCR」）；音频与 Office 本阶段返回 unsupported。真实客户资料请先到「资料接入」登记脱敏与授权
            </span>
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
                      <span
                        className={`badge ${
                          f.parse_status === "text" || f.parse_status === "pdf" ? "ok" : "warn"
                        }`}
                      >
                        {f.parse_status === "text"
                          ? "可解析"
                          : f.parse_status === "pdf"
                            ? "可解析（PDF）"
                            : f.parse_status === "needs_ocr"
                              ? "需 OCR"
                              : f.parse_status === "too_many_pages"
                                ? "页数超限"
                                : f.parse_status === "encrypted"
                                  ? "已加密"
                                  : f.parse_status === "corrupt"
                                    ? "文件损坏"
                                    : "未接通"}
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

      {tab === "资料接入" && <IntakePanel enterpriseId={ent.id} onUploaded={load} />}

      {tab === "证据卡" && (
        <EvidencePanel enterpriseId={ent.id} files={detail.files} onChanged={load} canReview={canReview} />
      )}

      {tab === "工件与摘要" && (
        <>
          <section className="card">
            <h3>人工新建草稿</h3>
            <form className="stack" onSubmit={createManualDraft}>
              <input
                placeholder="标题"
                value={draftForm.title}
                onChange={(e) => setDraftForm({ ...draftForm, title: e.target.value })}
              />
              <textarea
                placeholder="Markdown 正文（只写有证据支撑的内容）"
                value={draftForm.content_md}
                onChange={(e) => setDraftForm({ ...draftForm, content_md: e.target.value })}
              />
              <div className="row wrap">
                <AuthSelect
                  value={draftForm.authorization_status}
                  onChange={(v) => setDraftForm({ ...draftForm, authorization_status: v })}
                />
                <select
                  multiple
                  size={4}
                  value={draftForm.evidence_refs}
                  onChange={(e) =>
                    setDraftForm({
                      ...draftForm,
                      evidence_refs: Array.from(e.target.selectedOptions).map((o) => o.value),
                    })
                  }
                >
                  {evidence.map((c) => (
                    <option key={c.id} value={c.id}>
                      {(c.conclusion || c.quote).slice(0, 40)}
                    </option>
                  ))}
                </select>
                <button className="primary" type="submit" disabled={busy}>
                  新建草稿
                </button>
              </div>
              <p className="muted small">人工草稿同样需要人工确认后才能导出；无证据引用会被导出闸门拦截。</p>
            </form>
          </section>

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
                    <button className="primary" onClick={() => void decideArtifact("approve")} disabled={!canReview}>
                      人工确认
                    </button>
                    <button className="ghost" onClick={() => void decideArtifact("reject")} disabled={!canReview}>
                      驳回
                    </button>
                    <button className="ghost" onClick={() => void exportArtifact("internal")}>
                      导出内部版
                    </button>
                    <button className="primary" onClick={() => void exportArtifact("client")}>
                      导出客户版
                    </button>
                  </div>
                  {!canReview && <p className="muted small">当前角色只能查看，确认/驳回需要 admin 或 reviewer。</p>}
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
                  <h3 style={{ marginTop: 16 }}>版本</h3>
                  <ul className="list">
                    {versions.map((v) => (
                      <li key={v.id}>
                        v{v.version}
                        <span className="muted small">{new Date(v.created_at).toLocaleString()}</span>
                        <span className="muted small">引用 {v.evidence_refs.length}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          </div>
        </>
      )}

      {tab === "单元流水线" && (
        <PipelinePanel
          enterpriseId={ent.id}
          files={detail.files}
          canWrite={me?.role === "admin" || me?.role === "consultant"}
          onRun={async (unit, fileIds) => {
            await runUnit(unit, fileIds);
          }}
          onOpenArtifact={(artifactId) => {
            void openArtifact(artifactId);
            setTab("工件与摘要");
          }}
        />
      )}

      {tab === "案例卡" && (
        <CasePanel
          enterpriseId={ent.id}
          evidence={evidence}
          capabilities={detail.capability_items}
          onChanged={load}
          canReview={canReview}
        />
      )}

      {tab === "能力台账" && <CapabilityPanel onChanged={load} canReview={canReview} />}

      {tab === "企业底稿" && <WorksheetPanel enterpriseId={ent.id} onChanged={load} canReview={canReview} />}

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
                  <th>档位 / 上限</th>
                  <th>模型</th>
                  <th>结束原因</th>
                  <th>Token（入/缓存/出）</th>
                  <th>命中率</th>
                  <th>耗时</th>
                  <th>说明</th>
                  <th>时间</th>
                </tr>
              </thead>
              <tbody>
                {detail.agent_runs.map((r) => (
                  <tr key={r.id}>
                    <td>{r.unit}</td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                    <td className="small">
                      {r.reasoning_effort || "—"} / {r.max_completion_tokens || "—"}
                    </td>
                    <td className="small">{r.model || "—"}</td>
                    <td className="small">{r.finish_reason || "—"}</td>
                    <td className="small">
                      {r.usage
                        ? `${r.usage.input_tokens ?? "未知"} / ${r.usage.cached_tokens ?? "未知"} / ${
                            r.usage.output_tokens ?? "未知"
                          }`
                        : "未知"}
                    </td>
                    <td className="small">
                      {typeof r.quote_hit_rate === "number" ? `${Math.round(r.quote_hit_rate * 100)}%` : "—"}
                    </td>
                    <td className="small">{r.duration_ms ? `${Math.round(r.duration_ms / 100) / 10}s` : "—"}</td>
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
