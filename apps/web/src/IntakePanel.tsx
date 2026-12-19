import { useCallback, useEffect, useState } from "react";
import { api, ApiError, reasonText } from "./api";
import type { IntakeItem } from "./types";

const LABELS: Record<string, string> = {
  delivery_project: "交付项目脱敏资料",
  product_manual: "产品手册与能力边界",
  case_cards: "合格案例卡",
  event_data: "活动报名与转化数据",
  pricing_roles: "价格档位与内部角色名",
};

/**
 * 真实样本接入清单：逐项登记是否已提供 / 已脱敏 / 授权范围 / 确认人。
 * 未脱敏或未授权时，上传按钮禁用并给出明确提示。
 */
export function IntakePanel({
  enterpriseId,
  onUploaded,
}: {
  enterpriseId: string;
  onUploaded: () => void;
}) {
  const [items, setItems] = useState<IntakeItem[] | null>(null);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");
  const [busyKey, setBusyKey] = useState("");

  const load = useCallback(async () => {
    try {
      setItems(await api.get<IntakeItem[]>(`/enterprises/${enterpriseId}/intake-items`));
      setErr("");
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    }
  }, [enterpriseId]);

  useEffect(() => {
    void load();
  }, [load]);

  function patch(key: string, next: Partial<IntakeItem>) {
    setItems((prev) => (prev ? prev.map((i) => (i.item_key === key ? { ...i, ...next } : i)) : prev));
  }

  async function save(item: IntakeItem) {
    setBusyKey(item.item_key);
    setErr("");
    setNotice("");
    try {
      await api.put<IntakeItem>(`/enterprises/${enterpriseId}/intake-items/${item.item_key}`, {
        status: item.status,
        desensitized: item.desensitized,
        authorization_scope: item.authorization_scope,
        confirmed_by: item.confirmed_by,
        note: item.note,
      });
      setNotice(`已保存：${LABELS[item.item_key] ?? item.item_key}`);
      await load();
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    } finally {
      setBusyKey("");
    }
  }

  async function upload(item: IntakeItem, file: File) {
    setBusyKey(item.item_key);
    setErr("");
    setNotice("");
    try {
      const form = new FormData();
      form.append("enterprise_id", enterpriseId);
      form.append("intake_item_key", item.item_key);
      form.append("upload", file);
      await api.upload("/files", form);
      setNotice(`已上传：${LABELS[item.item_key] ?? item.item_key}`);
      onUploaded();
    } catch (e) {
      setErr(reasonText(e instanceof ApiError ? e.detail : e));
    } finally {
      setBusyKey("");
    }
  }

  if (!items) {
    return (
      <section className="card">
        {err ? <div className="alert error">{err}</div> : <p className="muted">加载中…</p>}
      </section>
    );
  }

  const provided = items.filter((i) => i.status === "provided").length;

  return (
    <section className="card">
      <h3>真实样本接入清单</h3>
      <p className="muted small">
        已提供 {provided}/{items.length} 项。未完成脱敏确认或未登记授权的资料禁止上传运行，接口会直接拒绝；
        客户真实资料必须先脱敏、再登记确认人。合成样本请标注 synthetic_desensitized，不要当真实案例。
      </p>
      {err && <div className="alert error">{err}</div>}
      {notice && <div className="alert info">{notice}</div>}
      <table className="table">
        <thead>
          <tr>
            <th>资料项</th>
            <th>提供状态</th>
            <th>脱敏确认</th>
            <th>授权范围</th>
            <th>确认人</th>
            <th>备注</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const blocked = !item.desensitized || item.authorization_scope === "none";
            return (
              <tr key={item.id}>
                <td>
                  <b>{LABELS[item.item_key] ?? item.item_key}</b>
                </td>
                <td>
                  <select
                    value={item.status}
                    onChange={(e) => patch(item.item_key, { status: e.target.value })}
                  >
                    <option value="missing">缺失</option>
                    <option value="provided">已提供</option>
                  </select>
                </td>
                <td>
                  <label className="small">
                    <input
                      type="checkbox"
                      checked={item.desensitized}
                      onChange={(e) => patch(item.item_key, { desensitized: e.target.checked })}
                    />{" "}
                    已脱敏
                  </label>
                </td>
                <td>
                  <select
                    value={item.authorization_scope}
                    onChange={(e) => patch(item.item_key, { authorization_scope: e.target.value })}
                  >
                    <option value="none">未授权</option>
                    <option value="internal">仅内部</option>
                    <option value="client">可用于客户版</option>
                  </select>
                </td>
                <td>
                  <input
                    className="small"
                    placeholder="姓名"
                    value={item.confirmed_by}
                    onChange={(e) => patch(item.item_key, { confirmed_by: e.target.value })}
                  />
                </td>
                <td>
                  <input
                    className="small"
                    placeholder="可选"
                    value={item.note}
                    onChange={(e) => patch(item.item_key, { note: e.target.value })}
                  />
                </td>
                <td>
                  <div className="row">
                    <button className="ghost" disabled={busyKey === item.item_key} onClick={() => void save(item)}>
                      保存
                    </button>
                    {blocked ? (
                      <span className="badge warn" title="未脱敏或未授权，禁止上传">
                        禁止上传
                      </span>
                    ) : (
                      <label className="link">
                        上传
                        <input
                          type="file"
                          hidden
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) void upload(item, f);
                            e.target.value = "";
                          }}
                        />
                      </label>
                    )}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="muted small">
        缺失项会一直显示“缺失”，不会用假数据填充；授权范围决定该资料能否进入客户版方案包，客户版仍会过门禁。
      </p>
    </section>
  );
}
