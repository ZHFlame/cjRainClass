from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api.router import api_router
from app.config import get_settings
from app.core.crypto import get_cipher
from app.core.logging import configure_logging
from app.db.session import init_db
from app.services.classroom_rooms import ClassroomManager
from app.services.inspector import CookieInspector
from app.services.plans import PlanScheduler
from app.services.qr_login import QrLoginManager
from app.services.readback import ReadbackScheduler

log = logging.getLogger("rainclass.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    app.state.inspector = CookieInspector()
    app.state.inspector.start()
    app.state.classroom_manager = ClassroomManager(app.state.settings)
    await app.state.classroom_manager.start()
    app.state.plan_scheduler = PlanScheduler()
    app.state.plan_scheduler.start()
    app.state.readback_scheduler = ReadbackScheduler()
    app.state.readback_scheduler.start()
    log.info("应用启动，数据目录=%s", app.state.settings.data_dir)
    yield
    app.state.inspector.stop()
    app.state.plan_scheduler.stop()
    app.state.readback_scheduler.stop()
    await app.state.classroom_manager.stop()
    app.state.qr_manager.shutdown()
    log.info("应用停止")


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    if not dist.is_dir():
        @app.get("/", include_in_schema=False)
        def root() -> dict[str, str]:
            return {
                "message": "RainClass 后端已启动；前端尚未构建。",
                "docs": "/docs",
                "health": "/api/health",
            }

        return

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="接口不存在")
        candidate = (dist / full_path).resolve()
        if candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.cipher = get_cipher()
    app.state.qr_manager = QrLoginManager(settings, app.state.cipher)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="ykt_session",
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=settings.cookie_secure,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)
    _mount_frontend(app, settings.frontend_dist_path)
    return app


app = create_app()
