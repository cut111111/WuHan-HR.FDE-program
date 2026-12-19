# 镜像锁定记录（Phase 1）

Compose 里用的是**版本化标签**（不是 latest），本文件记录实际拉取到的 digest，用于复现与回滚。
需要严格锁定时，把 compose 里的 `image:` 换成 `image: <repo>@<digest>`。

| 服务 | Compose 中的 image | 实际 digest | 体积 | 拉取日期 |
|---|---|---|---|---|
| PostgreSQL | `postgres:16-alpine` | `postgres@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93` | 435 MB | 2026-12-19 |
| Redis | `redis:7-alpine` | `redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` | 58.5 MB | 2026-12-19 |
| 对象存储（RustFS） | `rustfs/rustfs:1.1.0` | `rustfs/rustfs@sha256:2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620` | 1.1 GB | 2026-12-19 |

## 为什么用 RustFS 而不是 MinIO

| 事实 | 证据（2026-12-19 复核） |
|---|---|
| `minio/minio` 在 Docker Hub 已不存在 | `docker pull minio/minio` → `pull access denied`；Docker Hub API 返回 404 |
| `quay.io/minio/minio` 匿名不可拉 | manifest 请求返回 `401 Unauthorized` |
| 社区版二进制不再分发 | 官方已转向订阅制 AIStor，社区版停止维护 |
| 旧版镜像即使能自建也无安全修复 | 无上游补丁来源 |

结论：新项目不把客户资料放在无维护的对象存储上。改用 RustFS。

## RustFS 选型核对

| 项 | 值 |
|---|---|
| 官方仓库 | https://github.com/rustfs/rustfs |
| 许可证 | Apache-2.0（GitHub API `license.spdx_id` 核对） |
| 仓库状态 | 未归档，37,388 stars |
| 官方文档 | https://docs.rustfs.com/en/installation/container/docker |
| 官方镜像 | `rustfs/rustfs`（Docker Hub 官方组织仓库） |
| 固定版本 | `1.1.0`（2026-12-18 发布的最新稳定版；`1.1.0-preview.*` 为预发布，未采用） |
| 容器用户 | 非 root，UID 10001 |
| 数据目录 | `/data`（命名卷 `hrfde_objectdata`） |
| 健康端点 | `GET /health` → `{"status":"ok","version":"1.1.0"}` |

## 升级纪律

- 升级任一镜像前先记录旧 digest，升级后重跑 `infra/RUNBOOK.md` 第 4 节验收命令。
- 不执行 `docker system prune`、`docker volume prune`：本机存在非本项目容器（`kmatrix-standalone`）与卷。
- 不使用 `latest` 标签；不用非官方镜像替代 MinIO 或 RustFS。
