# 武汉优才 HR FDE 企业需求工作台（MVP）

把"企业需求 → 证据卡 → 需求摘要 → 案例卡 → 人工签发 → 导出"这条链跑通的本地最小闭环。
当前阶段（Phase 1）只交付**基础设施 + 工程骨架**，业务代码（A1/A3/A7）尚未开始。

## 目录结构

```
hr-fde-workbench/
├─ apps/
│  ├─ web/        前端（端口 5173，本阶段仅有占位）
│  ├─ api/        业务 API（端口 8000，本阶段仅有占位）
│  └─ worker/     异步 Worker（消费 Redis 队列）
├─ semantic/      A1/A3/A7 语义定义；seeds/ 为已确认复制的 4 份底稿（只读参考）
├─ schemas/       四张纸的字段契约（CSV 结构样本）
├─ tests/         测试与回归（Promptfoo 后续接入）
├─ infra/         Compose 辅助（pg_hba）、验收脚本、镜像锁定、运行手册
├─ docker-compose.yml
├─ .env.example   变量模板（真实 .env 不入库）
├─ .gitignore
└─ AGENTS.md      产物与合规硬约束（先读这个）
```

## 端口（全部只绑 127.0.0.1）

| 服务 | 端口 | 说明 |
|---|---|---|
| PostgreSQL | 5432 | 企业底稿、证据卡、案例卡、能力台账、审批、版本 |
| Redis | 6379 | 异步任务队列 |
| RustFS S3 API | 9000 | 原始文件、转写、导出物 |
| RustFS Console | 9001 | 浏览器控制台 |
| API | 8000 | 待开发 |
| Web | 5173 | 待开发 |

## 快速开始

```powershell
cd D:\dev\hr-fde-workbench
# 1) 准备本地环境变量（首次）
Copy-Item .env.example .env
# 2) 把 .env 里的 __CHANGE_ME__ / __CHANGE_ME_*__ 改成随机强口令
# 3) 启动
docker compose config --quiet
docker compose up -d
docker compose ps
# 4) 首次创建私有 bucket
.\.venv\Scripts\python.exe infra\scripts\verify-object-store.py put
```

## 对象存储：RustFS（不是 MinIO）

MinIO 社区版已停止维护与公开分发（Docker Hub 404、Quay 401、社区二进制下线，
即使自建旧镜像也没有上游安全修复）。本项目改用 **RustFS 1.1.0**：

- 官方仓库：https://github.com/rustfs/rustfs
- 许可证：Apache-2.0
- 镜像：`rustfs/rustfs:1.1.0`（固定版本，digest 见 `infra/IMAGE-LOCK.md`）
- Bucket：`hr-fde-files`（私有，禁止匿名读写）
- 环境变量统一用 `S3_ENDPOINT` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` / `S3_BUCKET` / `S3_REGION`

## 本阶段明确"未接通"的组件

| 组件 | 状态 | 说明 |
|---|---|---|
| Langfuse | 未接通 | 内存 15.8GB < 16GB，本阶段不启动；trace/成本先用本地日志占位 |
| LiteLLM | 未接通 | 同上，模型路由先用直连占位 |
| RAGFlow | 未接通 | 第二批，验收后确认 |
| FunASR + 3D-Speaker | 未接通 | 第二批 |
| Docling + PaddleOCR | 未接通 | 第二批 |
| Presidio 脱敏 | 未接入代码 | 依赖未装，接口先留空 |
| n8n / Activepieces | 未接通 | 本阶段不接外部系统 |

## 数据与样本

- `schemas/*.csv` 是从桌面底稿复制的**结构样本**：保留表头结构，示例行仅用于说明字段，
  **导入生产数据前必须删除示例行**，不得把示例内容写进业务库或对外材料。
- `semantic/seeds/*.md` 为语义参考，不含真实客户事实。

## 运行手册

启动、停止、备份、恢复、故障排查见 `infra/RUNBOOK.md`。

## 约束

所有生成物的规则见 `AGENTS.md`：默认 draft、人签才可用、无证据不生成、未授权不进客户版、
个人信息不进日志与公有云、禁止自动触达。
