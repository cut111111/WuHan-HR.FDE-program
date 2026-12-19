# 武汉优才 HR FDE 企业需求工作台（MVP）

把"企业底稿 → 上传脱敏资料 → A1 证据卡 → A3 需求摘要 → A7 案例卡 → 人工确认 → 导出 Markdown"
这条链跑通的本地最小闭环。

当前阶段：**本地开发阶段（A1/A3/A7 最小闭环）**。模型未配置时，三个单元停在
`needs_configuration`，不产出任何内容；其余链路（上传、四张纸 CRUD、门禁、已确认工件导出）独立可用。

## 硬约束（先读 `AGENTS.md`）

生成物默认 `draft`，人签后才可用；无证据不生成；未授权案例和数字不进客户版；
个人信息不进提案、营销标签、日志和公有云；禁止自动外呼、群发、加好友、招聘平台自动打招呼；
开发只用脱敏样本和沙箱账号。

## 目录结构

```
hr-fde-workbench/
├─ apps/
│  ├─ web/          前端 React + TS + Vite（127.0.0.1:5173）
│  ├─ api/          FastAPI + SQLAlchemy + Alembic（127.0.0.1:8000）
│  └─ worker/       异步 Worker（占位，本阶段未启用）
├─ semantic/        A1/A3/A7 语义定义；seeds/ 为已确认复制的 4 份底稿（只读参考）
├─ schemas/         四张纸字段契约（CSV 结构样本，示例行不是真实客户事实）
├─ tests/           跨模块测试与回归
├─ infra/           RUNBOOK、镜像锁定 IMAGE-LOCK.md、pg_hba、验收脚本
├─ docker-compose.yml
├─ .env.example     变量模板（真实 .env 不入库）
└─ AGENTS.md        产物与合规硬约束
```

## 端口（全部只绑 127.0.0.1）

| 服务 | 端口 | 说明 |
|---|---|---|
| PostgreSQL | 5432 | 业务库 `hrfde`（13 张表，Alembic 管理） |
| Redis | 6379 | 队列（本阶段只做健康检查） |
| RustFS S3 API | 9000 | 原始文件（bucket `hr-fde-files`，私有） |
| RustFS Console | 9001 | 浏览器控制台 |
| API | 8000 | FastAPI |
| Web | 5173 | Vite dev server |

## 快速开始

```powershell
cd D:\dev\hr-fde-workbench

# 1) 基础设施（三个容器）
docker compose config --quiet
docker compose up -d
docker compose ps                     # 期望 3 个 healthy

# 2) 后端依赖与迁移
cd apps\api
uv sync --python 3.12
.\.venv\Scripts\python.exe -m alembic upgrade head

# 3) 启动 API（另开一个 PowerShell 窗口，保持前台）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4) 启动前端（再开一个窗口）
cd D:\dev\hr-fde-workbench\apps\web
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

浏览器打开 `http://127.0.0.1:5173`，用 `.env` 里的 `ADMIN_EMAIL` / `ADMIN_PASSWORD` 登录。
**初始管理员只从 `.env` 读取，代码里没有默认密码，也不会把密码写进日志。**

## 测试

```powershell
# 后端单元 + API 测试（SQLite 内存库 + 假存储，不碰真实数据）
cd D:\dev\hr-fde-workbench\apps\api
.\.venv\Scripts\python.exe -m pytest -q

# 前端类型检查 + 生产构建
cd D:\dev\hr-fde-workbench\apps\web
npm run build

# 端到端最小闭环冒烟（需要 API 已在 8000 运行）
cd D:\dev\hr-fde-workbench
apps\api\.venv\Scripts\python.exe apps\api\scripts\smoke_minimal.py
```

冒烟脚本只使用 `apps/api/tests/fixtures/desensitized_interview.txt`（脱敏结构样本），
覆盖：未登录 401 → 登录 → 建企业/项目 → 上传 → A1/A3/A7（未配置模型时断言 `needs_configuration`
且零工件）→ 人工证据卡提交/确认 → 人工草稿工件 → 门禁拦截 → 确认 → 导出 → 下载哈希一致。

## 模型配置位置

只写在仓库根 `.env`（模板见 `.env.example`）：

```
LLM_BASE_URL=https://<你的 OpenAI 兼容网关>/v1
LLM_API_KEY=<本地填写，不入 Git、不进日志>
LLM_MODEL=<模型名>
```

三项齐全才启用；缺任意一项，`POST /agent-runs` 返回 `status=needs_configuration`，
`flags` 里写明缺什么，**不产出任何工件，不用规则拼接或示例文本冒充模型输出**。
`cost` 恒为 `null`（未接计费口径，未知不编造）。

## 门禁（导出前硬校验）

| code | 触发条件 |
|---|---|
| `not_approved` | 工件未人工确认 |
| `no_evidence` | 工件版本没有 `evidence_refs` |
| `evidence_missing` | 引用的证据卡不存在 |
| `evidence_not_approved` | 引用的证据卡未 approved |
| `evidence_without_quote` | 证据卡缺原文依据 |
| `unauthorized_case` / `unauthorized_evidence` | 客户版导出时授权状态不在 `client_approved` / `public` |
| `pii_detected` | 导出内容命中手机号/身份证/邮箱/银行卡规则（规则拦截，Presidio 未接通） |

拦截返回 409，`detail.reasons` 给出逐条原因；后台 `audit_logs` 记 `export_blocked`。

## 对象存储：RustFS（不是 MinIO）

MinIO 社区版已停止维护与公开分发，即使自建旧镜像也没有上游安全修复。本项目改用
**RustFS 1.1.0**（Apache-2.0，`github.com/rustfs/rustfs`），digest 见 `infra/IMAGE-LOCK.md`；
bucket `hr-fde-files` 私有、禁止匿名读写；变量统一 `S3_ENDPOINT` / `S3_ACCESS_KEY` /
`S3_SECRET_KEY` / `S3_BUCKET` / `S3_REGION`。

## 本阶段明确"未接通"

| 组件 | 状态 | 说明 |
|---|---|---|
| 模型（LLM） | 未配置 | `LLM_*` 为空时 A1/A3/A7 返回 `needs_configuration` |
| Presidio | 未接通 | 先用轻量正则拦截手机号/身份证/邮箱/银行卡，UI 与文档均标注"未接通" |
| Langfuse | 未接通 | trace 先落本地 `agent_runs.trace_id` + `audit_logs` |
| LiteLLM | 未接通 | 直连 OpenAI 兼容接口 |
| RAGFlow | 未接入 | 第二批 |
| FunASR + 3D-Speaker | 未接入 | 音频上传返回 `unsupported` |
| Docling + PaddleOCR | 未接入 | PDF 上传返回 `unsupported` |
| n8n / Activepieces | 未接通 | 本阶段不接外部系统 |
| Worker 异步执行 | 未启用 | Agent 运行为同步执行 |

## 已知边界

- 只解析 `txt` / `md` / `csv`；PDF、Office、音频**明确返回 `unsupported`**，不假装已解析。
- 案例卡效果数字必须带基线来源，四个数字字段不全时清空并记 `missing_baseline_source`。
- A1 抽出的原文引用必须在源文件中逐字出现，否则丢弃并记 `dropped_quote_not_found`。
- 删除为软删除（`deleted_at`），关键写操作写 `audit_logs`。

## 运行手册

启动、停止、迁移、备份、恢复、故障排查见 `infra/RUNBOOK.md`。
