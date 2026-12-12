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


def _restore_local_pxe() -> None:
    """按 settings 里的开关恢复本机 PXE 服务。

    上次运行中已启用（pxe_local.enabled=1）时，进程重启后应自动拉起，
    否则运维重启服务就得再去页面手动点一次「启动」，
    而这期间正在装机/引导的客户端会直接失败。
    后端可能是本机自包含（local）或 Go 引擎（go），由 settings 的
    ``pxe_local.backend`` 决定；远程 SSH 后端不在此恢复（需要时手工连）。
    恢复失败只记录到服务日志，不阻断控制台启动。
    """
    try:
        from ..pxe_local import backend as pxe_backend
        from ..pxe_local.service import get_config
        if not get_config().get("enabled"):
            return
        engine = pxe_backend.select_backend()
        if engine.running:
            return
        kind = engine.kind
        result = engine.start()
        mgr_log = getattr(engine, "_log", None)
        if callable(mgr_log):
            mgr_log(
                "info" if result.get("ok") else "error",
                f"应用启动时自动恢复 PXE 服务（{kind}）：{result.get('message', '')}",
            )
        else:
            import logging
            logging.getLogger("xibmc").info(
                "自动恢复 PXE 服务（%s）：%s", kind, result.get("message", "")
            )
    except Exception as exc:  # noqa: BLE001 - 恢复失败不应拖垮整个控制台
        import logging
        logging.getLogger("xibmc").warning("自动恢复本机 PXE 服务失败：%s", exc)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _restore_local_pxe()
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
        if request.method.upper() in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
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
