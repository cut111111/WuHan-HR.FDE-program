# 运行手册（PostgreSQL + Redis + RustFS + API + Web）

项目目录：`D:\dev\hr-fde-workbench`
所有端口只绑 `127.0.0.1`，不对公网暴露。

## 0. 前置

- Docker Desktop 4.101.0 已启动（`docker info` 能返回 Server 版本）
- 本地 `.env` 已存在（首次从 `.env.example` 复制，并改掉所有 `__CHANGE_ME__`）
- 不要提交 `.env`，不要把它贴到聊天、日志或工单

## 1. 启动

```powershell
cd D:\dev\hr-fde-workbench
docker compose config --quiet      # 校验语法与环境变量，无输出即通过
docker compose up -d               # 启动 postgres + redis + object-store
docker compose ps                  # 期望三个 healthy
```

首次启动后需要创建私有 bucket（只需一次）：

```powershell
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py put
```

## 1.1 应用层启动（API / Worker / Web）

### 推荐：一键启动

```powershell
cd D:\dev\hr-fde-workbench
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

脚本行为：检查 Docker → `docker compose up -d` → 等三个容器 healthy → 检查 8000/5173 占用
（**只报告，不杀进程**）→ 后台启动 API（8000）与 Worker → 把 PID 写入 `.run\{api,worker}.pid`，
日志写 `.run\api.log` / `.run\api.err.log` / `.run\worker.log` / `.run\worker.err.log`。

- 状态：`powershell -ExecutionPolicy Bypass -File scripts\status.ps1`
- 停止：`powershell -ExecutionPolicy Bypass -File scripts\stop.ps1`
  （只停 API/Worker；容器默认不动，要停容器加 `-IncludeContainers`）
- 端口冲突时脚本会报出占用 PID 并退出，需要人工确认后再处理。

### 手动启动（排障用）

```powershell
# 数据库迁移（首次或迁移文件有变化时）
cd D:\dev\hr-fde-workbench\apps\api
uv sync --python 3.12
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current        # 期望 7c1a4d2e9b30 (head)

# API：127.0.0.1:8000
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Worker：消费 Redis 队列 hrfde:agent_runs（另一个窗口）
.\.venv\Scripts\python.exe -m app.worker
# 单次处理一条后退出（调试用）：.\.venv\Scripts\python.exe -m app.worker --once
```

### 前端：二选一

| 方式 | 命令 | 入口 | 说明 |
|---|---|---|---|
| 生产构建（默认） | `cd apps\web; npm run build` | `http://127.0.0.1:8000/` | API 检测到 `apps/web/dist` 后同源托管 + SPA 回落；单端口、无跨域 |
| 开发热更新 | `npm run dev -- --host 127.0.0.1 --port 5173` | `http://127.0.0.1:5173` | 仅开发用，Vite 代理到 8000 |

验证：

```powershell
curl.exe -s http://127.0.0.1:8000/health
# status=ok，checks 含 postgres/redis/object_store/worker；queue_depth 为当前排队数
curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8000/      # 200（有 dist 时返回页面）
```

`/health` 里 `capabilities.llm` 为 `not_configured` 表示模型未配置（正常），
此时 `POST /agent-runs` 返回 `needs_configuration`，不产出内容。

### 模型配置位置

只写仓库根 `.env`：

```
LLM_BASE_URL=...   LLM_API_KEY=...   LLM_MODEL=...
```

三项齐全才会启用；改完重启 API 生效。**不要把密钥写进 RUNBOOK、日志、Git 或聊天。**

### 模型参数（MiniMax，OpenAI 兼容协议）

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_REASONING_EFFORT_A1` | `low` | A1 证据抽取的思考强度 |
| `LLM_REASONING_EFFORT_A3` | `medium` | A3 需求摘要 |
| `LLM_REASONING_EFFORT_A7` | `medium` | A7 案例卡 |
| `LLM_MAX_COMPLETION_TOKENS_A1` | `8000` | 输出上限（含思考 token） |
| `LLM_MAX_COMPLETION_TOKENS_A3/A7` | `12000` | 同上 |
| `LLM_TRUNCATION_BUMP_CAP` | `24000` | 截断后自动放大一次的天花板 |
| `LLM_PARSE_RETRIES` | `2` | JSON 解析失败重试次数 |
| `LLM_TIMEOUT_SECONDS` | `120` | 单次请求超时 |
| `LLM_PRICE_INPUT_PER_MTOK` / `CACHED` / `OUTPUT` | `1.0` / `0.1` / `4.0` | 元/百万 token，用于成本估算 |

行为约定：

- 每次请求**显式**传 `reasoning_effort` 与 `max_completion_tokens`，不依赖服务端默认（默认是 max）。
- **不传** `temperature` / `top_p`（MiniMax 固定 1 / 0.95），也不传 `response_format`；
  可重复性靠 JSON 解析 + schema 校验 + 原文逐字核对 + 门禁。
- 只看 `message.content` 作为业务结果；`reasoning_content` 不写工件、不导出、不写业务日志
  （只记布尔 `reasoning_present`）。
- `finish_reason=length` → 上限翻倍重试一次（不超过 `LLM_TRUNCATION_BUMP_CAP`）；
  仍截断则标 `output_truncated` 失败，**空 content / 半截 JSON 不入库**。
- 指标落 `agent_runs`：model、reasoning_effort、max_completion_tokens、finish_reason、usage
  （输入/缓存读/输出）、duration_ms、quote_hit_rate、dropped_quote_count、pending_evidence_count、retry_count、cost。
- `cost` 是按公开价估算的金额，附 `estimated: true` 与「估算，以账单为准」；usage 缺失时为 `null`，不编造。

## 2. 停止

```powershell
# 推荐：只停本仓库的 API 与 Worker（按 .run 下 pid，兜底只清理命令行含 app.main:app / app.worker 的进程）
cd D:\dev\hr-fde-workbench
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1

# 手动：在运行 uvicorn / vite 的窗口按 Ctrl+C

# 需要停容器时（保留容器与数据）
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1 -IncludeContainers
docker compose stop                # 只停容器，保留容器与数据
docker compose down                # 移除容器，保留命名卷（数据不丢）
# 注意：不要加 -v，-v 会删除命名卷，等于清库
```

## 2.1 测试

```powershell
# 后端单元 + API 测试（SQLite 内存库 + 假对象存储，不写真实库/真实 bucket）
cd D:\dev\hr-fde-workbench\apps\api
.\.venv\Scripts\python.exe -m pytest -q

# 前端类型检查 + 构建
cd D:\dev\hr-fde-workbench\apps\web
npm run build

# 端到端最小闭环冒烟（需 API 与 Worker 均已在 8000 运行）
cd D:\dev\hr-fde-workbench
apps\api\.venv\Scripts\python.exe apps\api\scripts\smoke_minimal.py
```

冒烟脚本会新建一家脱敏测试企业与一份测试工件，只使用
`apps/api/tests/fixtures/desensitized_interview.txt`，不接触真实客户数据。
脚本退出码 0 表示全部断言通过；失败项逐条打印 `FAIL`。

异步化之后冒烟的行为：三个单元 `POST /agent-runs` 断言返回 `queued`，然后轮询
`GET /agent-runs/{id}` 到终态（最长 90 秒）。模型未配置时期望 `needs_configuration` 且零工件；
同时校验导出历史（放行/拦截都留痕、含工件版本与文件哈希）。

2026-12-19 实测：31 项断言全部 PASS（含登录限流之外的完整链路）。

## 3. 状态与日志

```powershell
powershell -ExecutionPolicy Bypass -File scripts\status.ps1   # 容器 + /health + 进程 + 端口 + dist

docker compose ps
docker compose logs --tail=100 postgres
docker compose logs --tail=100 redis
docker compose logs --tail=100 object-store
docker inspect --format '{{.Name}} {{.State.Health.Status}}' hrfde-postgres hrfde-redis hrfde-object-store

Get-Content .run\api.err.log -Tail 50      # API 错误
Get-Content .run\worker.err.log -Tail 50   # Worker 错误
```

`/health` 关键字段：

| 字段 | 含义 |
|---|---|
| `checks.postgres/redis/object_store` | 三个依赖是否可连 |
| `checks.worker` | Worker 心跳（Redis key `hrfde:worker:status`，TTL 30 秒）；Worker 停止后 30 秒内变 `stale` |
| `queue_depth` | 队列 `hrfde:agent_runs` 待处理条数 |
| `capabilities.llm` | `configured` / `not_configured`（只看三项是否非空，不返回密钥） |
| `capabilities.presidio/langfuse/litellm/...` | 恒为 `not_connected`，不伪造 |

## 3.1 Agent 异步与幂等

- `POST /agent-runs` 只入队，返回 `status=queued` 与 `run_id`、`trace_id`。
- Worker 领取后 `running`，结束写 `succeeded` / `needs_configuration` / `failed`，失败原因落 `error`。
- 前端详情页轮询 `GET /agent-runs/{id}` 直到终态。
- 幂等：请求头 `Idempotency-Key`（缺省用请求体哈希），重复提交返回同一个 run，不重复生成。
- 队列不可用时返回 503，并把该 run 标记 `failed`（`queue_unavailable`），不会假装已排队。

## 4. 验收（每次启动后建议跑一遍）

```powershell
cd D:\dev\hr-fde-workbench

# 4.1 健康状态与端口（应看到 127.0.0.1:5432 / 6379 / 9000 / 9001）
docker compose ps --format '{{.Name}} | {{.Status}} | {{.Ports}}'

# 4.2 PostgreSQL：不带密码必须失败，带密码必须成功
docker compose exec -T postgres sh -s < infra/scripts/verify-pg.sh

# 4.3 Redis：无密码必须被拒，带密码返回 PONG
docker compose exec -T redis redis-cli ping
docker compose exec -T redis sh -c 'redis-cli --no-auth-warning -a "$REDIS_PASSWORD" ping'

# 4.4 对象存储：健康端点
curl.exe -fsS http://127.0.0.1:9000/health

# 4.5 对象存储：建桶 + 上传 + 回读哈希一致
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py put

# 4.6 对象存储：匿名读写列必须全部 403
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py anon

# 4.7 对象存储：重启后对象仍在（哈希一致）
docker compose restart object-store
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py check
```

预期：4.5 输出 `roundtrip_sha256_match: true`；4.6 输出 `all_denied: true`；
4.7 输出 `match: true`。

## 5. 备份

### 5.1 PostgreSQL 逻辑备份（推荐）

> **不要用 `pg_dump ... > file.dump` 或 `Out-File`。** Windows PowerShell 重定向按文本处理
> （默认 UTF-16LE），会把二进制 dump 写坏，恢复时报 "input file does not appear to be a valid archive"。
> 正确做法：**容器内 `-f` 写文件 → `docker cp` 拷回主机**，全程二进制安全。

```powershell
cd D:\dev\hr-fde-workbench
New-Item -ItemType Directory -Force -Path .\backup | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$tmp   = "/tmp/hrfde-$stamp.dump"

# 1) 容器内生成自定义格式 dump（-Fc）
docker compose exec -T postgres pg_dump -U hrfde_app -d hrfde -Fc -f $tmp

# 2) 拷回主机（docker cp 二进制安全）
docker cp "hrfde-postgres:$tmp" ".\backup\hrfde-$stamp.dump"

# 3) 清理容器内临时文件
docker compose exec -T postgres rm -f $tmp

# 4) 校验：大小合理 + 能读出归档目录（--list 只读，不动数据）
Get-Item ".\backup\hrfde-$stamp.dump" | Select-Object Name, Length, LastWriteTime
docker cp ".\backup\hrfde-$stamp.dump" "hrfde-postgres:/tmp/verify-$stamp.dump"
docker compose exec -T postgres pg_restore --list "/tmp/verify-$stamp.dump" | Select-Object -First 20
docker compose exec -T postgres rm -f "/tmp/verify-$stamp.dump"
```

预期：`pg_restore --list` 能列出 `Table` / `Sequence` / `SCHEMA` 条目。
若报 "not a valid archive"，说明文件被文本重定向破坏，重做本步骤，**不要拿去恢复**。

### 5.2 对象存储备份（整卷打包）

```powershell
cd D:\dev\hr-fde-workbench
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
New-Item -ItemType Directory -Force -Path .\backup | Out-Null
docker compose stop object-store
docker run --rm -v hrfde_objectdata:/data:ro -v "D:\dev\hr-fde-workbench\backup:/backup" alpine `
  tar czf /backup/objectdata-$stamp.tar.gz -C /data .
docker compose start object-store
```

> 对象存储也可用 S3 客户端逐桶同步（后续业务层会接 boto3），但整卷打包最简单、可校验。

### 5.3 物理备份（PostgreSQL 整卷）

```powershell
docker compose stop postgres
docker run --rm -v hrfde_pgdata:/data -v "D:\dev\hr-fde-workbench\backup:/backup" alpine `
  tar czf /backup/pgdata-$(Get-Date -Format "yyyyMMdd-HHmmss").tar.gz -C /data .
docker compose start postgres
```

## 6. 恢复

### 6.1 PostgreSQL 从逻辑备份

> **恢复会覆盖目标库现有对象（`--clean`），执行前必须先按 5.1 备份当前库。**
> 同样不要用 `< file` 把主机文件喂给容器命令——先 `docker cp` 进容器，再在容器内读文件。

```powershell
cd D:\dev\hr-fde-workbench
$dump = ".\backup\hrfde-YYYYMMDD-HHmmss.dump"

# 1) 拷进容器
docker cp $dump "hrfde-postgres:/tmp/restore.dump"

# 2) 只读校验：先确认归档可读、对象清单符合预期
docker compose exec -T postgres pg_restore --list /tmp/restore.dump | Select-Object -First 40

# 3) 确认无误后再执行恢复（--clean 会 DROP 目标库已有对象；--no-owner 避免角色不存在报错）
docker compose exec -T postgres pg_restore -U hrfde_app -d hrfde --clean --if-exists --no-owner -v /tmp/restore.dump

# 4) 清理
docker compose exec -T postgres rm -f /tmp/restore.dump
```

验证恢复结果（只读）：
```powershell
docker compose exec -T postgres psql -U hrfde_app -d hrfde -c "\dt"
docker compose exec -T postgres psql -U hrfde_app -d hrfde -c "select count(*) from alembic_version;"
```

### 6.2 对象存储从整卷包恢复（高风险，先确认）

```powershell
docker compose stop object-store
docker run --rm -v hrfde_objectdata:/data -v "D:\dev\hr-fde-workbench\backup:/backup" alpine `
  sh -c "rm -rf /data/* && tar xzf /backup/objectdata-YYYYMMDD-HHmmss.tar.gz -C /data"
docker compose start object-store
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py check
```

### 6.3 恢复演练（2026-12-19 实测，可复制执行）

目标：证明备份可恢复到临时库，**不动 `hrfde` 生产库**。

```powershell
cd D:\dev\hr-fde-workbench
$dump = "hrfde-restore-20261219-173504.dump"           # 换成最新 dump
docker cp ".\backup\$dump" "hrfde-postgres:/tmp/$dump"
docker exec hrfde-postgres psql -U hrfde_app -d postgres -c "DROP DATABASE IF EXISTS hrfde_restore_test;"
docker exec hrfde-postgres psql -U hrfde_app -d postgres -c "CREATE DATABASE hrfde_restore_test OWNER hrfde_app;"
docker exec hrfde-postgres pg_restore -U hrfde_app -d hrfde_restore_test --no-owner --no-privileges "/tmp/$dump"

# 核对：表数量 / 关键表行数 / alembic 版本（与生产库对比）
docker exec hrfde-postgres psql -U hrfde_app -d hrfde_restore_test -At -c "select count(*) from information_schema.tables where table_schema='public';"
docker exec hrfde-postgres psql -U hrfde_app -d hrfde_restore_test -At -c "select version_num from alembic_version;"

# 演练结束：删除临时库与容器内 dump（生产库不动）
docker exec hrfde-postgres psql -U hrfde_app -d postgres -c "DROP DATABASE hrfde_restore_test;"
docker exec hrfde-postgres rm -f "/tmp/$dump"
```

本次结果：

| 项目 | 生产库 `hrfde` | 临时库 `hrfde_restore_test` |
|---|---|---|
| public 表数量 | 16 | 16 |
| alembic 版本 | `7c1a4d2e9b30` | `7c1a4d2e9b30` |
| users | 2 | 2 |
| enterprises | 2 | 2 |
| agent_runs | 6 | 6 |
| artifacts | 8 | 8 |
| export_records | 6 | 6 |
| audit_logs | 54 | 54 |

- 备份文件：`backup\hrfde-restore-20261219-173504.dump`，50,752 B，SHA256 `2F1DE84C…F93C`
- 恢复耗时 < 5 秒，`pg_restore` 无错误输出
- 演练后 `pg_database` 中只剩 `hrfde`；生产库行数不变（2/2/6）

对象卷备份与清单校验（同一轮）：

```powershell
$tar = "objectdata-restore-20261219-173535.tar.gz"
docker run --rm -v hrfde_objectdata:/data:ro -v "D:\dev\hr-fde-workbench\backup:/backup" alpine tar czf "/backup/$tar" -C /data .
docker run --rm -v "D:\dev\hr-fde-workbench\backup:/backup:ro" alpine tar tzf "/backup/$tar"
```

- 文件 8,399,854 B，SHA256 `C69E9D9E…C25C`，清单 61 条
- 含 `./hr-fde-files/<enterprise_id>/<file_id>.txt/...` 与 `.rustfs.sys/` 元数据
- 卷以 `:ro` 只读挂载打包，**未覆盖现有卷**

> 对象卷恢复仍是高风险操作（见 6.2），执行前先停容器并确认目标卷。

## 7. 故障排查

| 现象 | 先查什么 | 处理 |
|---|---|---|
| `up` 报端口被占用 | `Get-NetTCPConnection -LocalPort 5432,6379,9000,9001 -State Listen` | 找出占用进程；不要擅自结束进程 |
| 容器 `unhealthy` | `docker compose logs <svc>` | 看第一条真实错误，不要急着重启 |
| `fe_sendauth: no password supplied` | 正常现象 | 说明密码认证生效，连接需带密码 |
| `password authentication failed` | `.env` 与卷内旧密码是否一致 | 改过 `.env` 但没重建卷会不一致；重置卷**会丢数据** |
| 对象存储 403 / SignatureDoesNotMatch | `.env` 的 `S3_ACCESS_KEY`/`S3_SECRET_KEY` 是否与容器一致 | 改过密钥需 `docker compose up -d object-store` 重建容器 |
| 匿名 200（本应 403） | `verify-object-store.py anon` | 立即停容器，检查 bucket 策略，禁止匿名读写 |
| 对象存储 `/data` 权限报错 | 命名卷属主是否为 UID 10001 | 用命名卷；若改 bind mount，需 `chown 10001:10001` |
| Docker Desktop 起不来 | `wsl -l -v`、`Get-Service com.docker.service` | 先看 WSL，再重启 Docker Desktop |
| 磁盘吃紧 | `docker system df` | 只清理本项目可回收对象；**禁止** `docker system prune -a` |

## 8. 禁止操作

- `docker compose down -v`（删卷 = 清库 + 清对象）
- `docker system prune -a` / `docker volume prune`（会影响本机其他项目，含 `kmatrix-standalone`）
- 把 `.env` 内容贴进聊天、日志、issue
- 把任何端口改成 `0.0.0.0`
- 给 bucket 开匿名读写、public policy

## 9. 本阶段未接通

| 组件 | 状态 | 表现 |
|---|---|---|
| 模型（LLM） | 未配置 | `/health` 显示 `llm: not_configured`；`POST /agent-runs` 返回 `needs_configuration`，零工件 |
| Presidio 脱敏 | 未接入 | 只用 `app/pii.py` 正则拦截（手机号/身份证/邮箱/银行卡），UI 与导出报错均标注"Presidio 未接通" |
| Langfuse | 未接通 | trace 落本地 `agent_runs.trace_id` + `audit_logs`，不伪造 Langfuse 结果 |
| LiteLLM | 未接通 | 直连 OpenAI 兼容接口 |
| RAGFlow / FunASR / Docling+PaddleOCR | 未接入 | PDF、Office、音频上传返回 `parse_status=unsupported` |

> Worker 已启用（Redis 队列 `hrfde:agent_runs`），不再是同步执行；`/health` 的 `checks.worker` 反映心跳。

接口层返回 `not_connected` / `not_configured`，**不得返回伪造结果**。

## 10. 对象存储说明

- 组件：RustFS 1.1.0（Apache-2.0，`github.com/rustfs/rustfs`）
- S3 API：`http://127.0.0.1:9000`；Console：`http://127.0.0.1:9001`
- Bucket：`hr-fde-files`（私有，禁止匿名读写）
- 凭据：只存在于本地 `.env` 的 `S3_ACCESS_KEY` / `S3_SECRET_KEY`
- 换掉 MinIO 的原因见 `infra/IMAGE-LOCK.md`
