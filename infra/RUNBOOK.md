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

## 1.1 应用层启动（API / Web）

```powershell
# 数据库迁移（首次或迁移文件有变化时）
cd D:\dev\hr-fde-workbench\apps\api
uv sync --python 3.12
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current        # 期望输出 5ea6f1f7fa4c (head)

# API：127.0.0.1:8000（前台运行，Ctrl+C 停止）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Web：127.0.0.1:5173（另一个窗口）
cd D:\dev\hr-fde-workbench\apps\web
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

验证：

```powershell
curl.exe -s http://127.0.0.1:8000/health      # status=ok，checks 三项 ok
curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:5173/   # 200
```

`/health` 里 `capabilities.llm` 为 `not_configured` 表示模型未配置（正常），
此时 `POST /agent-runs` 返回 `needs_configuration`，不产出内容。

### 模型配置位置

只写仓库根 `.env`：

```
LLM_BASE_URL=...   LLM_API_KEY=...   LLM_MODEL=...
```

三项齐全才会启用；改完重启 API 生效。**不要把密钥写进 RUNBOOK、日志、Git 或聊天。**

## 2. 停止

```powershell
# 应用层：在运行 uvicorn / vite 的窗口按 Ctrl+C
# 若在后台启动过，按端口找进程再停（只停端口监听者，不动其他进程）
Get-NetTCPConnection -LocalPort 8000,5173 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess }

cd D:\dev\hr-fde-workbench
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

# 端到端最小闭环冒烟（需 API 已在 8000 运行）
cd D:\dev\hr-fde-workbench
apps\api\.venv\Scripts\python.exe apps\api\scripts\smoke_minimal.py
```

冒烟脚本会新建一家脱敏测试企业与一份测试工件，只使用
`apps/api/tests/fixtures/desensitized_interview.txt`，不接触真实客户数据。
脚本退出码 0 表示全部断言通过；失败项逐条打印 `FAIL`。

## 3. 状态与日志

```powershell
docker compose ps
docker compose logs --tail=100 postgres
docker compose logs --tail=100 redis
docker compose logs --tail=100 object-store
docker inspect --format '{{.Name}} {{.State.Health.Status}}' hrfde-postgres hrfde-redis hrfde-object-store
```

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
| Worker 异步执行 | 未启用 | Agent 运行为同步执行 |

接口层返回 `not_connected` / `not_configured`，**不得返回伪造结果**。

## 10. 对象存储说明

- 组件：RustFS 1.1.0（Apache-2.0，`github.com/rustfs/rustfs`）
- S3 API：`http://127.0.0.1:9000`；Console：`http://127.0.0.1:9001`
- Bucket：`hr-fde-files`（私有，禁止匿名读写）
- 凭据：只存在于本地 `.env` 的 `S3_ACCESS_KEY` / `S3_SECRET_KEY`
- 换掉 MinIO 的原因见 `infra/IMAGE-LOCK.md`
