# 武汉优才 HR FDE 企业需求工作台（MVP）

把"企业底稿 → 上传脱敏资料 → A1 证据卡 → A3 需求摘要 → A7 案例卡 → 人工确认 → 导出 Markdown"
这条链跑通的本地最小闭环。

当前阶段：**第十阶段（PDF 文本层接入 + 真实样本接入清单可执行化）**。八单元 A1–A8 已闭环
（异步队列 + draft + 人工确认 + 证据引用 + 授权门禁 + 导出历史）；模型未配置时单元在 Worker 里停下并返回
`needs_configuration`，不产出任何内容。文件上传支持 `txt / md / csv / PDF（文本层）`。

## 红线与硬约束（先读 `AGENTS.md`）

生成物默认 `draft`，人签后才可用；无证据不生成；未授权案例和数字不进客户版；
个人信息不进提案、营销标签、日志和公有云；禁止自动外呼、群发、加好友、招聘平台自动打招呼；
开发只用脱敏样本和沙箱账号；公有云只跑脱敏样本，合成/结构样本必须标 `synthetic_desensitized`，
不把合成样本当真实案例；任何模型切换都要人工决定，系统不自动切。

## 目录结构

```
hr-fde-workbench/
├─ apps/
│  ├─ web/          前端 React + TS + Vite（构建产物由 API 同源托管）
│  └─ api/          FastAPI + SQLAlchemy + Alembic；Worker 同仓（python -m app.worker）
├─ semantic/        A1/A3/A7 语义定义；seeds/ 为已确认复制的 4 份底稿（只读参考）
├─ schemas/         四张纸字段契约（CSV 结构样本，示例行不是真实客户事实）
├─ scripts/         start.ps1 / stop.ps1 / status.ps1（PowerShell 一键启停与体检）
├─ infra/           RUNBOOK、镜像锁定 IMAGE-LOCK.md、pg_hba、验收脚本
├─ backup/          pg_dump 与对象卷 tar（gitignored，不含密钥）
├─ .run/            API/Worker 的 pid 与日志（gitignored）
├─ docker-compose.yml
├─ .env.example     变量模板（真实 .env 不入库）
└─ AGENTS.md        产物与合规硬约束
```

## 端口（全部只绑 127.0.0.1）

| 服务 | 端口 | 说明 |
|---|---|---|
| PostgreSQL | 5432 | 业务库 `hrfde`（17 张表，Alembic head `8a1c3d5e7f90`） |
| Redis | 6379 | Agent 任务队列 `hrfde:agent_runs` + Worker 心跳 |
| RustFS S3 API | 9000 | 原始文件（bucket `hr-fde-files`，私有） |
| RustFS Console | 9001 | 浏览器控制台 |
| API + 前端 | 8000 | FastAPI，同源托管 `apps/web/dist` |
| Web dev | 5173 | 仅开发热更新时使用（可选） |

## 快速开始

```powershell
cd D:\dev\hr-fde-workbench

# 一键：启容器 → 等 healthy → 起 API(8000) + Worker
powershell -ExecutionPolicy Bypass -File scripts\start.ps1

# 体检 / 停止
powershell -ExecutionPolicy Bypass -File scripts\status.ps1
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
```

浏览器打开 `http://127.0.0.1:8000/`，用 `.env` 里的 `ADMIN_EMAIL` / `ADMIN_PASSWORD` 登录。
**初始管理员只从 `.env` 读取，代码里没有默认密码，也不会把密码写进日志。**

手动启动、迁移、前端二选一（生产构建 vs dev server）见 `infra/RUNBOOK.md` 第 1 节。

## 登录与权限

- 角色：`admin` / `consultant` / `reviewer` / `viewer`；当前只有一个管理员账号，但已提供
  `GET/POST /users`、`PATCH /users/{id}`（改角色、停用、改密）的 API，便于后续扩充。
- 密码哈希存储（PBKDF2），JWT 会话（`JWT_EXPIRES_MINUTES`，默认 720 分钟）。
- 登录失败限流：连续失败达阈值后临时锁定，返回 429 并带 `Retry-After`；成功登录重置计数。
- 失败、锁定、角色变更、停用均写 `audit_logs`；日志里不出现密码、token 或哈希。
- 未登录访问业务 API 一律 401。

## Agent 运行（异步）

`POST /agent-runs` 只入队，返回 `status=queued` + `run_id` + `trace_id`；Redis 队列由
`python -m app.worker` 消费，状态流转 `queued → running → succeeded | needs_configuration | failed`。
前端详情页轮询 `GET /agent-runs/{id}` 到终态。

- 幂等：`Idempotency-Key` 头（缺省用请求体哈希），重复提交返回同一个 run。
- 队列不可用：返回 503，该 run 标 `failed(queue_unavailable)`，不假装已排队。
- 指标落库：model、reasoning_effort、max_completion_tokens、finish_reason、usage、duration_ms、
  quote_hit_rate、dropped_quote_count、pending_evidence_count、retry_count、cost（估算）。

## 界面（中文）

登录、企业列表、企业详情（8 个页签：概览/企业底稿/项目/文件/证据卡/案例卡/能力台账/工件与运行）、
四张纸的新建·编辑·提交·确认·驳回·软删除、人工新建草稿入口、文件上传与受控下载、
A1–A8 运行按钮与实时状态、草稿查看与证据引用、确认/驳回、Markdown 导出、导出历史、系统健康、
资料接入清单（五项资料脱敏与授权登记，未脱敏/未授权上传直接拦截）。

空状态就是空状态，不用假数据填充；`draft` / 待确认 / 未授权 / 未接通均显式标注。

## 测试

```powershell
# 后端单元 + API 测试（SQLite 内存库 + 假存储，不碰真实数据）
cd D:\dev\hr-fde-workbench\apps\api
.\.venv\Scripts\python.exe -m pytest -q          # 72 passed

# 前端类型检查 + 生产构建
cd D:\dev\hr-fde-workbench\apps\web
npm run build

# 端到端冒烟（需 API + Worker 在跑；只使用脱敏样本）
cd D:\dev\hr-fde-workbench
apps\api\.venv\Scripts\python.exe apps\api\scripts\smoke_minimal.py   # 31 项全 PASS
```

冒烟覆盖：未登录 401 → 登录 → 建企业/项目 → 上传（SHA256 一致）→ A1/A3/A7 入队 →
轮询终态（未配置模型时 `needs_configuration` 且零工件）→ 人工证据卡提交/确认 →
人工草稿工件 → 门禁拦截（未确认 / 无证据 / 证据未确认 / 个人信息 / 未授权）→ 确认 → 导出 →
导出历史（放行与拦截都留痕、含版本与哈希）→ 受控下载哈希一致。

## 模型配置位置

只写在仓库根 `.env`（模板见 `.env.example`）：

```
LLM_BASE_URL=https://<MiniMax OpenAI 兼容地址>/v1
LLM_API_KEY=<本地填写，不入 Git、不进日志>
LLM_MODEL=<模型名>
```

三项齐全才启用；缺任意一项，`POST /agent-runs` 经 Worker 后为 `status=needs_configuration`，
`flags` 写明缺什么，**不产出任何工件，不用规则拼接或示例文本冒充模型输出**。

MiniMax 兼容细节：显式 `reasoning_effort`（A1=low、A3/A7=medium）与 `max_completion_tokens`
（8000/12000，均可按单元配置）；不传 `temperature`/`top_p`/`response_format`；
只读 `content`，`reasoning_content` 不入工件；`finish_reason=length` 放大上限重试一次，
仍截断标 `output_truncated` 失败；成本按国内站公开价估算并标注「估算，以账单为准」。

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

拦截返回 409，`detail.reasons` 给出逐条原因；后台 `audit_logs` 记 `export_blocked`，
`export_records` 记 `blocked`；放行的导出记 `ok` + 文件 SHA256。

## 备份与恢复

- PostgreSQL：容器内 `pg_dump -Fc -f` → `docker cp` 回主机；**禁止用 PowerShell `>` 重定向写 dump**。
- 恢复演练在临时库 `hrfde_restore_test` 做，核对表数量/行数/alembic 版本后删除，不动 `hrfde`。
- 对象存储：整卷 `tar czf`（只读挂载），`tar tzf` 校验清单。
- 2026-12-19 实测结果见 `infra/RUNBOOK.md` 6.3。

## 对象存储：RustFS（不是 MinIO）

MinIO 社区版已停止维护与公开分发，即使自建旧镜像也没有上游安全修复。本项目改用
**RustFS 1.1.0**（Apache-2.0，`github.com/rustfs/rustfs`），digest 见 `infra/IMAGE-LOCK.md`；
bucket `hr-fde-files` 私有、禁止匿名读写；变量统一 `S3_ENDPOINT` / `S3_ACCESS_KEY` /
`S3_SECRET_KEY` / `S3_BUCKET` / `S3_REGION`。

## 本阶段明确"未接通"

| 组件 | 状态 | 说明 |
|---|---|---|
| 模型（LLM） | 未配置 | `LLM_*` 为空时 A1/A3/A7 停在 `needs_configuration` |
| Presidio | 未接通 | 先用轻量正则拦截手机号/身份证/邮箱/银行卡，UI 与文档均标注"未接通" |
| Langfuse | 未接通 | trace 落本地 `agent_runs.trace_id` + `audit_logs` |
| LiteLLM | 未接通 | 直连 OpenAI 兼容接口 |
| RAGFlow | 未接入 | 第二批 |
| FunASR + 3D-Speaker | 未接入 | 音频上传返回 `unsupported` |
| OCR（RapidOCR） | 未接入 | 扫描件 PDF 标 `needs_ocr`，不假装解析成功 |
| Docling | 未接入 | 表格结构化先不做，PDF 只取文本层 |
| n8n / Activepieces | 未接通 | 本阶段不接外部系统 |

## 已知边界

- 支持 `txt` / `md` / `csv` / `PDF 文本层`；音频、Office 明确返回 `unsupported`，不假装已解析。
- PDF 按页保留页码（`文件名（第 N 页）`，证据卡 `quote_locator` 为空时回填「第 N 页」）；
  单文件页数上限 `MAX_PDF_PAGES`（默认 50），超限提示拆分后上传；加密提示先解密、损坏提示文件异常；
  扫描件（无文本层）标 `needs_ocr`。
- A6 客户版无「可引用案例」时用中性表述（「相关案例可在授权确认后补充提供」），
  真实原因与门禁码只写在内部备注块，客户版导出时剔除。
- 案例卡效果数字必须带基线来源，四个数字字段不全时清空并记 `missing_baseline_source`。
- A1 抽出的原文引用必须在源文件中逐字出现，否则丢弃并记 `dropped_quote_not_found`（计入命中率）。
- A3 无证据内容标 `pending_evidence`，不补写客户事实和数字。
- A7 未授权或授权不明只能 `internal draft`，禁止客户版导出。
- 删除为软删除（`deleted_at`），关键写操作写 `audit_logs`。

## 运行手册

启动、停止、迁移、备份、恢复演练、故障排查见 `infra/RUNBOOK.md`。
