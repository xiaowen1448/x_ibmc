"""FastAPI 应用装配。"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from .. import config, operation_logs, storage
from .routes import media_router, router

# 前端静态资源（页面/样式/脚本）禁用缓存：本项目迭代频繁，
# 若浏览器缓存旧 CSS/JS，改动后不强制刷新就看不到新界面。
# 仅对根路径与 .html/.css/.js 生效，不影响 /media/iso 的大文件分发。
_NO_CACHE_SUFFIXES = (".html", ".css", ".js")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # 日志拉取执行器：进程重启时把中断的任务复位为失败，避免前端永远转圈
    try:
        from ..logpull import start as start_logpull
        start_logpull()
    except Exception as exc:  # noqa: BLE001 - 执行器起不来不该拖垮控制台
        import logging
        logging.getLogger("xibmc").warning("日志拉取执行器启动失败：%s", exc)
    yield


def create_app() -> FastAPI:
    storage.init_db()
    from ..stress_runtime import manager as stress_manager
    stress_manager.restore()
    from ..stress_runtime import install_manager
    install_manager.restore()
    from ..gpu_profiles import manager as gpu_manager
    gpu_manager.restore()
    app = FastAPI(
        title="x_ibmc",
        version="0.1.0",
        description="批量带外服务器编排系统（BMC / RAID / 装机 / 驱动）",
        lifespan=_lifespan,
    )

    @app.middleware("http")
    async def no_cache_static(request: Request, call_next) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        if request.method.upper() in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/") and request.url.path != "/api/stress/operation-logs":
            operation_logs.record(
                request.method.upper(), request.url.path, response.status_code,
                (time.perf_counter() - started) * 1000,
            )
        path = request.url.path
        if path == "/" or path.endswith(_NO_CACHE_SUFFIXES):
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    app.include_router(router, prefix="/api")
    app.include_router(media_router)
    if config.WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=str(config.WEB_DIST), html=True), name="web")
    return app
