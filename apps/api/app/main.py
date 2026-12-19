"""应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal
from .models import CaseCard, CapabilityItem, EnterpriseWorksheet, EvidenceCard, User
from .routers import (
    artifacts,
    auth,
    enterprises,
    evaluations,
    files,
    health,
    papers,
    ranking,
    intake,
    runs,
    users,
)
from .schemas import (
    CapabilityCreate,
    CapabilityOut,
    CapabilityUpdate,
    CaseCardCreate,
    CaseCardOut,
    CaseCardUpdate,
    EvidenceCardCreate,
    EvidenceCardOut,
    EvidenceCardUpdate,
    WorksheetCreate,
    WorksheetOut,
    WorksheetUpdate,
)
from .security import hash_password

logger = logging.getLogger("hrfde")


def seed_admin() -> None:
    """初始管理员只从 .env 读取；未配置则跳过，绝不使用默认密码。"""
    settings = get_settings()
    if not settings.admin_seed_configured:
        logger.warning("ADMIN_EMAIL / ADMIN_PASSWORD 未配置，跳过管理员初始化")
        return
    email = settings.admin_email.strip().lower()
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.email == email))
        if existing:
            return
        db.add(
            User(
                email=email,
                name="管理员",
                role="admin",
                password_hash=hash_password(settings.admin_password),
            )
        )
        db.commit()
    logger.info("已创建初始管理员账号（密码不落日志）")


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_admin()
    yield


app = FastAPI(title="HR FDE Workbench API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(enterprises.router)
app.include_router(files.router)
app.include_router(runs.router)
app.include_router(artifacts.router)
app.include_router(evaluations.router)
app.include_router(ranking.router)
app.include_router(intake.router)

app.include_router(
    papers.build_paper_router(
        prefix="/evidence-cards",
        tag="evidence-cards",
        model=EvidenceCard,
        create_schema=EvidenceCardCreate,
        update_schema=EvidenceCardUpdate,
        out_schema=EvidenceCardOut,
        entity_name="证据卡",
        has_enterprise=True,
        has_refs=True,
    )
)
app.include_router(
    papers.build_paper_router(
        prefix="/case-cards",
        tag="case-cards",
        model=CaseCard,
        create_schema=CaseCardCreate,
        update_schema=CaseCardUpdate,
        out_schema=CaseCardOut,
        entity_name="案例卡",
        has_enterprise=True,
        has_refs=True,
    )
)
app.include_router(
    papers.build_paper_router(
        prefix="/capability-items",
        tag="capability-items",
        model=CapabilityItem,
        create_schema=CapabilityCreate,
        update_schema=CapabilityUpdate,
        out_schema=CapabilityOut,
        entity_name="能力台账",
        has_enterprise=False,
        has_refs=False,
    )
)
app.include_router(
    papers.build_paper_router(
        prefix="/enterprise-worksheets",
        tag="enterprise-worksheets",
        model=EnterpriseWorksheet,
        create_schema=WorksheetCreate,
        update_schema=WorksheetUpdate,
        out_schema=WorksheetOut,
        entity_name="企业底稿",
        has_enterprise=True,
        has_refs=False,
    )
)

# ---- 前端静态托管（可选）：apps/web 构建出 dist 后，由 API 在本机 127.0.0.1:8000 提供 ----
_WEB_DIST = Path(__file__).resolve().parents[3] / "apps" / "web" / "dist"
if _WEB_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=_WEB_DIST / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(_WEB_DIST / "index.html")

    @app.get("/{path:path}", include_in_schema=False)
    def serve_spa(path: str) -> FileResponse:
        # 后端路由已先注册，未命中的路径回落到 SPA 入口
        target = _WEB_DIST / path
        if target.is_file():
            return FileResponse(target)
        return FileResponse(_WEB_DIST / "index.html")
