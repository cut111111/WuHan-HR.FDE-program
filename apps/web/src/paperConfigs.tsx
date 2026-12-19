import type { CapabilityItem, CaseCard, EvidenceCard, FileItem, Worksheet } from "./types";
import { AUTH_OPTIONS } from "./types";
import { PaperPanel, type FieldDef } from "./PaperPanel";
import { authText } from "./ui";

const AUTH_FIELD: FieldDef = {
  key: "authorization_status",
  label: "授权状态",
  kind: "select",
  options: AUTH_OPTIONS.map((v) => ({ value: v, label: authText(v) })),
  hint: "未授权或不明只能内部使用",
};

function refLen(value: unknown): number {
  return Array.isArray(value) ? value.length : 0;
}

export function EvidencePanel({
  enterpriseId,
  files,
  onChanged,
  canReview,
}: {
  enterpriseId: string;
  files: FileItem[];
  onChanged?: () => void;
  canReview: boolean;
}) {
  const fields: FieldDef[] = [
    { key: "conclusion", label: "结论", kind: "textarea", required: true, full: true },
    { key: "quote", label: "原文依据（逐字摘录）", kind: "textarea", required: true, full: true },
    { key: "quote_locator", label: "位置", hint: "段落/时间戳" },
    { key: "speaker", label: "说话人" },
    { key: "source_type", label: "来源类型", hint: "访谈/问卷/系统导出" },
    { key: "source_file", label: "来源文件" },
    AUTH_FIELD,
    { key: "confirmer", label: "待确认人" },
    { key: "pending_item", label: "待核实项" },
    {
      key: "evidence_refs",
      label: "关联文件（证据引用）",
      kind: "multiselect",
      hint: "提交确认前必须有引用",
    },
  ];
  return (
    <PaperPanel<EvidenceCard>
      title="证据卡"
      hint="每条结论都要有原文、来源、授权状态与待确认人。提交确认前必须有证据引用。"
      endpoint="/evidence-cards"
      query={`?enterprise_id=${enterpriseId}`}
      fields={fields}
      initial={{
        conclusion: "",
        quote: "",
        quote_locator: "",
        speaker: "",
        source_type: "",
        source_file: "",
        authorization_status: "internal_only",
        confirmer: "",
        pending_item: "",
        evidence_refs: [],
      }}
      refOptions={{ evidence_refs: files.map((f) => ({ value: f.id, label: f.filename })) }}
      rowTitle={(c) => c.conclusion || c.quote || "(空)"}
      rowExtra={(c) => <div className="muted small">{c.quote}</div>}
      refCount={(c) => refLen(c.evidence_refs)}
      emptyText="还没有证据卡。运行 A1 生成草稿，或在上方手动新建。"
      formToPayload={(form) => ({ ...form, enterprise_id: enterpriseId })}
      onChanged={onChanged}
      canReview={canReview}
    />
  );
}

export function CasePanel({
  enterpriseId,
  evidence,
  capabilities,
  onChanged,
  canReview,
}: {
  enterpriseId: string;
  evidence: EvidenceCard[];
  capabilities: CapabilityItem[];
  onChanged?: () => void;
  canReview: boolean;
}) {
  const fields: FieldDef[] = [
    { key: "title", label: "案例标题", required: true, full: true },
    { key: "scenario", label: "场景" },
    { key: "original_process", label: "原流程" },
    { key: "approach", label: "改造方式" },
    { key: "human_kept_steps", label: "保留的人工环节" },
    { key: "effect_metric", label: "效果指标" },
    { key: "baseline_value", label: "基线值" },
    { key: "baseline_source", label: "基线来源", hint: "数字必须有来源" },
    { key: "after_value", label: "改造后" },
    { key: "number_source", label: "数字来源" },
    AUTH_FIELD,
    { key: "authorization_basis", label: "授权依据" },
    { key: "extrapolation", label: "外推说明" },
    { key: "exclusions", label: "排除项" },
    { key: "risks", label: "风险" },
    { key: "evidence_refs", label: "证据引用", kind: "multiselect" },
    { key: "capability_ids", label: "关联能力", kind: "multiselect" },
  ];
  return (
    <PaperPanel<CaseCard>
      title="案例卡"
      hint="效果数字必须有基线方法；授权不明只能是内部草稿，不能进客户版。"
      endpoint="/case-cards"
      query={`?enterprise_id=${enterpriseId}`}
      fields={fields}
      initial={{
        title: "",
        scenario: "",
        original_process: "",
        approach: "",
        human_kept_steps: "",
        effect_metric: "",
        baseline_value: "",
        baseline_source: "",
        after_value: "",
        number_source: "",
        authorization_status: "internal_only",
        authorization_basis: "",
        extrapolation: "",
        exclusions: "",
        risks: "",
        evidence_refs: [],
        capability_ids: [],
      }}
      refOptions={{
        evidence_refs: evidence.map((e) => ({ value: e.id, label: (e.conclusion || e.quote).slice(0, 40) })),
        capability_ids: capabilities.map((c) => ({ value: c.id, label: `${c.code || "—"} ${c.name}` })),
      }}
      rowTitle={(c) => c.title || "(未命名案例)"}
      rowExtra={(c) => (
        <div className="muted small">
          {c.scenario || "场景未填"} · 基线 {c.baseline_value || "—"} / 改造后 {c.after_value || "—"}
        </div>
      )}
      refCount={(c) => refLen(c.evidence_refs)}
      emptyText="还没有案例卡。运行 A7 生成草稿，或在上方手动新建。"
      formToPayload={(form) => ({ ...form, enterprise_id: enterpriseId })}
      onChanged={onChanged}
      canReview={canReview}
    />
  );
}

export function CapabilityPanel({
  onChanged,
  canReview,
}: {
  onChanged?: () => void;
  canReview: boolean;
}) {
  const fields: FieldDef[] = [
    { key: "code", label: "编号" },
    { key: "name", label: "能力名称", required: true },
    { key: "one_liner", label: "一句话说明", full: true },
    { key: "module", label: "模块" },
    {
      key: "maturity",
      label: "成熟度",
      kind: "select",
      options: [
        { value: "设想", label: "设想" },
        { value: "仅验证", label: "仅验证" },
        { value: "已交付", label: "已交付" },
      ],
    },
    { key: "validated_on", label: "验证于" },
    { key: "deployment", label: "部署方式" },
    { key: "industries", label: "适用行业" },
    { key: "preconditions", label: "前提条件" },
    { key: "boundaries", label: "能力边界" },
    { key: "exclusions", label: "排除项" },
    { key: "allowed_phrases", label: "允许措辞" },
    { key: "owner", label: "负责人" },
    { key: "version", label: "版本" },
  ];
  return (
    <PaperPanel<CapabilityItem>
      title="能力台账"
      hint="只写真实做过的能力；成熟度按 设想 / 仅验证 / 已交付 标注。"
      endpoint="/capability-items"
      fields={fields}
      initial={{
        code: "",
        name: "",
        one_liner: "",
        module: "",
        maturity: "设想",
        validated_on: "",
        deployment: "",
        industries: "",
        preconditions: "",
        boundaries: "",
        exclusions: "",
        allowed_phrases: "",
        owner: "",
        version: "0.1",
      }}
      rowTitle={(c) => `${c.code ? c.code + " · " : ""}${c.name}`}
      rowExtra={(c) => <div className="muted small">{c.one_liner || "—"} · 成熟度 {c.maturity}</div>}
      emptyText="能力台账为空。先把真实交付过的能力登记进来。"
      onChanged={onChanged}
      canReview={canReview}
    />
  );
}

export function WorksheetPanel({
  enterpriseId,
  onChanged,
  canReview,
}: {
  enterpriseId: string;
  onChanged?: () => void;
  canReview: boolean;
}) {
  const fields: FieldDef[] = [
    { key: "stage", label: "当前阶段" },
    { key: "blocker", label: "卡点" },
    { key: "next_step", label: "下一步" },
    { key: "decision_maker", label: "决策人（去标识）" },
    { key: "owner", label: "我方负责人" },
    { key: "recent_events", label: "近期事件", kind: "textarea", full: true },
    { key: "reach_level", label: "触达层级" },
    { key: "product_primary", label: "主推产品" },
    { key: "product_backup", label: "备选产品" },
    AUTH_FIELD,
    { key: "timeline", label: "时间线" },
    { key: "latest_output", label: "最近产出" },
    { key: "pain_hypotheses", label: "痛点假设（每行一条）", kind: "lines", full: true },
  ];
  return (
    <PaperPanel<Worksheet>
      title="企业底稿"
      hint="底稿只记录可核验事实与假设，假设要标注待验证。"
      endpoint="/enterprise-worksheets"
      query={`?enterprise_id=${enterpriseId}`}
      fields={fields}
      initial={{
        stage: "",
        blocker: "",
        next_step: "",
        decision_maker: "",
        owner: "",
        recent_events: "",
        reach_level: "",
        product_primary: "",
        product_backup: "",
        authorization_status: "internal_only",
        timeline: "",
        latest_output: "",
        pain_hypotheses: [],
      }}
      rowTitle={(w) => `${w.stage || "阶段未填"} · ${w.blocker || "无卡点记录"}`}
      rowExtra={(w) => <div className="muted small">下一步：{w.next_step || "—"}</div>}
      emptyText="还没有企业底稿。先建一份底稿，把企业情况、卡点和下一步记下来。"
      formToPayload={(form) => ({
        ...form,
        enterprise_id: enterpriseId,
        pain_hypotheses: (form.pain_hypotheses as string[]).map((text) => ({ text })),
      })}
      onChanged={onChanged}
      canReview={canReview}
    />
  );
}
