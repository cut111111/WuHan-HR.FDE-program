import { useEffect, useState } from "react";
import {
  BrowserRouter,
  Link,
  Navigate,
  Route,
  Routes,
  useNavigate,
} from "react-router-dom";
import { api, ApiError, clearToken, getToken, reasonText, setToken } from "./api";
import type { Enterprise, HealthReport, User } from "./types";
import { EnterpriseDetail } from "./EnterpriseDetail";
import { ExportsPage } from "./ExportsPage";
import { EvaluationsPage } from "./EvaluationsPage";
import "./styles.css";

function RequireAuth({ children }: { children: React.ReactNode }) {
  if (!getToken()) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const navigate = useNavigate();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const data = await api.post<{ access_token: string }>("/auth/login", { email, password });
      setToken(data.access_token);
      navigate("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "登录失败");
    }
  }

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <h1>HR FDE 企业需求工作台</h1>
        <p className="muted">本地单机版 · 仅脱敏样本</p>
        <label>
          邮箱
          <input value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" />
        </label>
        <label>
          密码
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
        </label>
        {error && <div className="alert error">{error}</div>}
        <button type="submit" className="primary">
          登录
        </button>
        <p className="muted small">账号由管理员在 .env 初始化，或由管理员创建。</p>
      </form>
    </div>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<User | null>(null);
  const navigate = useNavigate();

  useEffect(() => {
    api
      .get<User>("/auth/me")
      .then(setMe)
      .catch(() => {
        clearToken();
        navigate("/login");
      });
  }, [navigate]);

  return (
    <div className="app">
      <header className="topbar">
        <Link to="/" className="brand">
          优才 · HR FDE 工作台
        </Link>
        <nav>
          <Link to="/">企业</Link>
          <Link to="/evaluations">运行评测</Link>
          <Link to="/exports">导出历史</Link>
          <Link to="/health">系统健康</Link>
        </nav>
        <div className="who">
          {me ? `${me.name || me.email} · ${me.role}` : "…"}
          <button
            className="link"
            onClick={() => {
              clearToken();
              navigate("/login");
            }}
          >
            退出
          </button>
        </div>
      </header>
      <main className="content">{children}</main>
    </div>
  );
}

function EnterpriseList() {
  const [items, setItems] = useState<Enterprise[]>([]);
  const [name, setName] = useState("");
  const [industry, setIndustry] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  async function load() {
    setLoading(true);
    try {
      setItems(await api.get<Enterprise[]>("/enterprises"));
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setError("");
    try {
      await api.post("/enterprises", { name: name.trim(), industry, authorization_status: "unknown" });
      setName("");
      setIndustry("");
      await load();
    } catch (err) {
      setError(reasonText(err instanceof ApiError ? err.detail : err));
    }
  }

  return (
    <Shell>
      <div className="page-head">
        <h2>企业</h2>
        <span className="muted">共 {items.length} 家</span>
      </div>

      <form className="card inline-form" onSubmit={create}>
        <input placeholder="企业名称（脱敏）" value={name} onChange={(e) => setName(e.target.value)} />
        <input placeholder="行业" value={industry} onChange={(e) => setIndustry(e.target.value)} />
        <button className="primary" type="submit">
          新建企业
        </button>
      </form>

      {error && <div className="alert error">{error}</div>}

      {loading ? (
        <p className="muted">加载中…</p>
      ) : items.length === 0 ? (
        <div className="empty">还没有企业。先建一家脱敏企业，再上传资料。</div>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>名称</th>
              <th>行业</th>
              <th>阶段</th>
              <th>授权</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {items.map((it) => (
              <tr key={it.id}>
                <td>{it.name}</td>
                <td>{it.industry || "—"}</td>
                <td>{it.stage || "—"}</td>
                <td>
                  <span className={`badge auth-${it.authorization_status}`}>{it.authorization_status}</span>
                </td>
                <td>
                  <Link to={`/enterprises/${it.id}`}>打开</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Shell>
  );
}

function HealthPage() {
  const [data, setData] = useState<HealthReport | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .get<HealthReport>("/health")
      .then(setData)
      .catch((err) => setError(reasonText(err instanceof ApiError ? err.detail : err)));
  }, []);

  return (
    <Shell>
      <div className="page-head">
        <h2>系统健康</h2>
      </div>
      {error && <div className="alert error">{error}</div>}
      {!data ? (
        <p className="muted">检查中…</p>
      ) : (
        <>
          <div className={`alert ${data.status === "ok" ? "ok" : "warn"}`}>
            总体状态：{data.status === "ok" ? "全部接通" : `部分不可用：${data.unavailable.join("、")}`}
          </div>
          {typeof data.queue_depth === "number" && (
            <p className="muted small">Agent 队列积压：{data.queue_depth} 个任务（Worker 未启动时任务会停在排队中）</p>
          )}
          <table className="table">
            <thead>
              <tr>
                <th>组件</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(data.checks).map(([k, v]) => (
                <tr key={k}>
                  <td>{k}</td>
                  <td>
                    <span className={`badge ${v === "ok" ? "ok" : "warn"}`}>{v}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>能力接通情况</h3>
          <div className="chips">
            {Object.entries(data.capabilities).map(([k, v]) => (
              <span key={k} className={`chip ${v === "configured" ? "ok" : "muted-chip"}`}>
                {k}: {v === "not_connected" ? "未接通" : v === "not_configured" ? "未配置" : v}
              </span>
            ))}
          </div>
        </>
      )}
    </Shell>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route
          path="/"
          element={
            <RequireAuth>
              <EnterpriseList />
            </RequireAuth>
          }
        />
        <Route
          path="/enterprises/:id"
          element={
            <RequireAuth>
              <EnterpriseDetail />
            </RequireAuth>
          }
        />
        <Route
          path="/exports"
          element={
            <RequireAuth>
              <ExportsPage />
            </RequireAuth>
          }
        />
        <Route
          path="/health"
          element={
            <RequireAuth>
              <HealthPage />
            </RequireAuth>
          }
        />
        <Route
          path="/evaluations"
          element={
            <RequireAuth>
              <EvaluationsPage />
            </RequireAuth>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export { Shell };
