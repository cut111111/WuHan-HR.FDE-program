# 运行手册（Phase 1：PostgreSQL + Redis + RustFS）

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

## 2. 停止

```powershell
cd D:\dev\hr-fde-workbench
docker compose stop                # 只停容器，保留容器与数据
docker compose down                # 移除容器，保留命名卷（数据不丢）
# 注意：不要加 -v，-v 会删除命名卷，等于清库
```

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

Langfuse、LiteLLM、RAGFlow、FunASR、Docling/PaddleOCR、n8n/Activepieces 均未启动、未接入，
接口层返回 `not_connected`，不得返回伪造结果。

## 10. 对象存储说明

- 组件：RustFS 1.1.0（Apache-2.0，`github.com/rustfs/rustfs`）
- S3 API：`http://127.0.0.1:9000`；Console：`http://127.0.0.1:9001`
- Bucket：`hr-fde-files`（私有，禁止匿名读写）
- 凭据：只存在于本地 `.env` 的 `S3_ACCESS_KEY` / `S3_SECRET_KEY`
- 换掉 MinIO 的原因见 `infra/IMAGE-LOCK.md`
