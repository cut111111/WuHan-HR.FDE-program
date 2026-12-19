# 武汉优才 HR FDE 企业需求工作台

把企业访谈资料变成**有证据引用、经人工确认、可导出**的需求摘要 / 方案包 / 案例卡的本地工作台。
单机跑，数据不出本机；模型只接你自己的 API Key。

## 解决什么问题

企业需求材料散在访谈、表格、截图里，口头结论多、口径不一致，产出无法回溯到原文，
也没人敢把它直接给客户看。这个工作台只做三件事，并用三条原则约束自己：

- **无证据不生成**：任何结论必须挂到「逐字引用的原文 + 页码/位置」，没有证据的段落直接不写。
- **草稿人签后可用**：模型只产出 `draft`，必须人工确认成 `approved` 才能导出。
- **未授权不进客户版**：案例/证据未标授权（`client_approved`/`public`）时，客户版导出直接拦。

## 八单元流水线

| 单元 | 作用 | 输入 → 输出（一句话） |
|---|---|---|
| A1 证据卡 | 从原文抽可核对事实 | 上传的 txt/md/csv/PDF 文本层 → 带逐字引文与页码的 `draft` 证据卡 |
| A2 访谈提纲 | 补信息缺口 | 企业底稿 + 已确认证据卡 → 按缺口排序的访谈问题清单 |
| A3 需求摘要 | 汇总结论 | 已确认证据卡 → 有证据引用的需求摘要（无证据处标 `pending_evidence`） |
| A4 场景池 | 找可做的 AI 场景 | 证据卡 + 需求摘要 → 场景池（每场景挂证据，不硬造） |
| A5 排序取舍 | 排优先级 | 场景池 + 能力台账 + 权重 → 排序与取舍理由 |
| A6 方案包 | 组装对外方案 | 摘要 + 排序 + 案例卡 + 能力台账 → 内部版/客户版方案包（样本案例剔除） |
| A7 案例卡 | 沉淀可讲案例 | 证据卡 + 能力台账 → 案例卡（效果数字四项必须齐全，否则不写数） |
| A8 线索匹配 | 匹配跟进线索 | 脱敏线索 + 能力台账 + 已授权案例 → 人工跟进建议（禁止自动触达） |

## 业务流水线

```mermaid
flowchart LR
  U["上传脱敏资料<br/>txt / md / csv / PDF"] --> A1["A1 证据卡"]
  A1 --> H{"人工确认<br/>draft → approved"}
  H -->|通过| A2["A2 访谈提纲"]
  H -->|通过| A3["A3 需求摘要"]
  A2 --> A3
  A3 --> A4["A4 场景池"]
  A4 --> A5["A5 排序取舍"]
  A5 --> A6["A6 方案包"]
  A3 --> A7["A7 案例卡"]
  A6 --> A8["A8 线索匹配"]
  A7 --> A8
  A8 --> G{"导出门禁<br/>未确认 / 无证据 / 未授权 / 无源数字 / PII"}
  G -->|内部版| IN["内部材料"]
  G -->|客户版| CL["客户版导出"]
  G -.->|拦截 409 + 原因码| X["不导出，写审计日志"]
```

门禁码一共这些：`not_approved`、`no_evidence`、`evidence_missing`、`evidence_not_approved`、
`evidence_without_quote`、`unauthorized_case`、`unauthorized_evidence`、`number_without_source`、
`sample_case_in_referencable`、`pii_detected`、`no_basis`、`capability_missing`、`forbidden_phrase`、
`stale_upstream`、`auto_outreach_blocked`。

## 系统架构

```mermaid
flowchart TB
  B["浏览器<br/>http://127.0.0.1:8000"] --> API["FastAPI（API + 同源托管前端）"]
  API --> PG[("PostgreSQL 5432<br/>业务库 hrfde")]
  API --> RD[("Redis 6379<br/>队列 hrfde:agent_runs")]
  API --> S3[("RustFS 9000 / 9001<br/>原始文件与导出物")]
  W["Worker<br/>python -m app.worker"] --> RD
  W --> PG
  W --> S3
  W -->|"HTTPS + 你的 API Key"| MM["MiniMax OpenAI 兼容接口"]
  API -->|"POST /agent-runs 只入队"| RD
```

## 使用前提与配置

### 硬件与系统

| 项 | 建议值 | 口径 |
|---|---|---|
| 系统 | Windows 10/11（64 位） | 本项目脚本为 PowerShell |
| 内存 | 16 GB 起，8 GB 可跑但别同时开大应用 | 本机实测：3 个容器合计约 100 MB（pg 43 / redis 11 / 对象存储 45），其余是 Docker VM 与模型请求 |
| 磁盘 | 空闲 ≥ 20 GB | 镜像 + 卷 + venv + node_modules 实测本仓库约 220 MB，Docker 镜像另计 |
| Docker VM 内存 | 默认 7.65 GiB 足够 | 实测三容器远低于内存上限；不再加常驻重型组件 |

### 软件

| 组件 | 实际验证版本 | 说明 |
|---|---|---|
| Docker Desktop（WSL2 后端） | 引擎 29.10.1 | 跑 PostgreSQL 16 / Redis 7 / RustFS 1.1.0 |
| Git | 任意较新版本 | 克隆与提交 |
| Python | 3.12 | 后端 `apps/api`，虚拟环境在 `apps/api/.venv` |
| uv | 0.14.x | 依赖管理（`uv sync` / `uv add`），非 pip |
| Node.js | 22 LTS（实测 v22.23.2，npm 10.9.8） | 前端 `apps/web` 构建 |

### 模型配置

只写在仓库根 `.env`（模板 `.env.example`），三项齐全才启用；缺任一项，单元返回
`needs_configuration`，不产出任何内容。

```ini
LLM_BASE_URL=            # 国内站 https://api.minimax.cn/v1 ；国际站 https://api.minimax.io/v1
LLM_API_KEY=             # 你自己的 Key，只放本地 .env
LLM_MODEL=               # 例如 MiniMax-M3.1-Flash
```

- 国内站与国际站**账号与 Key 不通用**，Base URL 必须与申请站点一致；以你控制台当前文档为准。
- `LLM_API_KEY` 绝不进 Git、不进日志、不进汇报；`.env` 已在 `.gitignore` 中。
- 推理强度按单元显式发送（默认 A1=low、A3/A7=medium），不依赖供应商默认值。
- 成本按 `LLM_PRICE_*` 单价估算，界面与报告都标注「估算，以账单为准」。

### 端口（全部只绑 127.0.0.1）

| 端口 | 服务 |
|---|---|
| 8000 | API + 前端（同源） |
| 5432 | PostgreSQL |
| 6379 | Redis |
| 9000 / 9001 | RustFS S3 API / 控制台 |
| 5173 | 前端热更新（可选，仅开发用） |

## 快速开始

```powershell
git clone https://github.com/cut111111/WuHan-HR.FDE-program.git
cd WuHan-HR.FDE-program

# 1. 配置：复制模板，填数据库/Redis/对象存储口令、JWT、管理员账号、LLM 三项
Copy-Item .env.example .env
notepad .env

# 2. 起容器（PostgreSQL / Redis / RustFS）→ 等 healthy → 起 API 与 Worker
powershell -ExecutionPolicy Bypass -File scripts\start.ps1

# 3. 打开工作台
Start-Process http://127.0.0.1:8000
```

首次启动前如未装后端依赖：`cd apps/api; uv sync`；前端构建：`cd apps/web; npm ci; npm run build`
（API 直接托管 `apps/web/dist`，所以要先构建一次）。

10 分钟走一遍：

1. 用 `.env` 里的 `ADMIN_EMAIL` / `ADMIN_PASSWORD` 登录。
2. 新建企业 → 新建项目 → 「文件」页上传一份脱敏访谈 txt（或带文本层的 PDF）。
3. 「资料接入」页把该项标为已提供 + 已脱敏 + 授权范围 + 确认人；上传时选这个清单项，
   未脱敏或未授权会被 422 直接拦下。
4. 跑 A1 → 逐条确认证据卡 → 跑 A3 → 跑 A7（可选 A2/A4/A5/A6/A8）。
5. 确认工件 → 导出内部版；想看拦截效果，把授权改成未授权再导客户版。

停用与体检：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
powershell -ExecutionPolicy Bypass -File scripts\status.ps1
```

## 数据与红线

- 公有云模型**只跑脱敏资料**；真实客户机密、个人信息、未授权案例不上传。
- 合成/结构样本必须标 `synthetic_desensitized`，**不是真实案例**，不得进「可引用案例」（生成层过滤 + 导出门禁双拦）。
- 不自动触达客户或候选人：A8 只出人工跟进建议，出现自动动作即 `auto_outreach_blocked`。
- N16/N17 相关结论一律人工核查，系统只给材料。
- 加密/损坏/超 50 页 PDF 不硬解析，直接报原因；扫描件报 `needs_ocr`，不假装解析成功。

## 项目结构与开发

```
apps/api/        FastAPI + SQLAlchemy + Alembic；Worker 同仓（python -m app.worker）
apps/web/        React + TypeScript + Vite，构建产物由 API 同源托管
apps/api/tests/  后端测试（SQLite 内存库 + 假存储 + 假 LLM，不碰真实数据）
semantic/        A1–A8 语义定义
schemas/         四张纸字段契约（示例行不是真实客户事实）
scripts/         start.ps1 / stop.ps1 / status.ps1
infra/           RUNBOOK、镜像锁定、pg_hba
docs/            阶段报告与接入清单
backup/ .run/ reports/   本地数据与评测记录，已 gitignore，不入库
```

```powershell
# 后端测试（当前 67 项，含 PDF 解析、门禁、A6 空案例措辞）
cd apps\api; .\.venv\Scripts\python.exe -m pytest -q

# 前端构建
cd apps\web; npm run build

# 端到端冒烟（需 API + Worker 在跑，只用脱敏样本，当前 31 项）
cd D:\dev\hr-fde-workbench
apps\api\.venv\Scripts\python.exe apps\api\scripts\smoke_minimal.py
```

## 当前状态与路线图

已完成（本地 MVP，可演示）：

- 八单元 A1–A8 闭环：异步队列、`draft → approved` 人工确认、证据引用、授权门禁、导出历史。
- PDF 文本层接入（pdfplumber + pypdf），按页保留页码；实测 1/5/20 页 = 64 / 370 / 1651 ms（合成样本，非客户文件）。
- 资料接入清单（五项资料：脱敏、授权、确认人），未脱敏/未授权上传直接 422 拦截。
- 模型 A/B 只做影子评估：M4 同输入慢 3.47 倍、估算成本 9.6 倍，且多触发无源数字与样本案例两处门禁，
  **默认模型仍为 MiniMax-M3.1-Flash，不自动切换**。

尚未完成（不粉饰）：

- 真实客户五项资料试点还没跑；现有 3 条完整链路用的是**合成/脱敏样本**，人工抽样结论由人勾选后才算数。
- OCR（扫描件）、语音转写、PII 识别（Presidio）、向量检索（pgvector）、观测（OpenTelemetry）均未安装。
- 表格结构化、多用户并发压测、公有云部署未做；本地单机单管理员为主。

## 许可证

私有仓库，未授权不得复制、分发或用于商业交付（仓库内暂无 LICENSE 文件）。需要授权请联系仓库所有者。
