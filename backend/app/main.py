"""FastAPI application entry point for DINGPAN."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.auth import AccessGateMiddleware, verify_ws_request
from app.collectors.stock_directory import ensure_stock_directory_seeded
from app.config import get_settings
from app.db.session import get_session_factory, init_db
from app.logging_config import configure_logging
from app.routers import ai_router
from app.routers import alerts as alerts_router
from app.routers import auction as auction_router
from app.routers import auth as auth_router
from app.routers import health as health_router
from app.routers import internal_cron as internal_cron_router
from app.routers import market as market_router
from app.routers import settings as settings_router
from app.routers import stats as stats_router
from app.routers import watchlist as watchlist_router
from app.runtime_state import runtime_state
from app.scheduler.jobs import start_scheduler, stop_scheduler
from app.timezone import enforce_shanghai_timezone, now_shanghai
from app.ws.manager import ws_manager

enforce_shanghai_timezone()
logger = logging.getLogger("dingpan.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    enforce_shanghai_timezone()
    init_db()
    with get_session_factory()() as db:
        ensure_stock_directory_seeded(db)
    ws_manager.bind_loop(asyncio.get_running_loop())
    start_scheduler()
    logger.info(
        "DINGPAN backend started (dialect=%s, data_mode=%s, scheduler=%s)",
        settings.db_dialect,
        settings.data_mode,
        settings.enable_scheduler,
    )
    yield
    stop_scheduler()
    logger.info("DINGPAN backend shutting down")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="DINGPAN A股实时分析与策略复盘平台",
        version="0.6.0",
        description="A股实时快讯、情绪周期、集合竞价监控、短线异动精灵、多策略LLM研判与胜率归因平台",
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(AccessGateMiddleware)

    app.include_router(health_router.router)
    app.include_router(auth_router.router)
    app.include_router(settings_router.router)
    app.include_router(market_router.router)
    app.include_router(auction_router.router)
    app.include_router(watchlist_router.router)
    app.include_router(ai_router.router)
    app.include_router(stats_router.router)
    app.include_router(alerts_router.router)
    app.include_router(internal_cron_router.router)

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket):
        if not verify_ws_request(websocket):
            await websocket.close(code=4401)
            return
        await ws_manager.connect(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "connected",
                    "timestamp": now_shanghai().isoformat(),
                    "data": {
                        "data_status": runtime_state.data_status,
                        "scheduler_running": runtime_state.scheduler_running,
                    },
                }
            )
            while True:
                raw = await websocket.receive_text()
                if raw.strip().lower() == "ping":
                    await websocket.send_json(
                        {
                            "type": "pong",
                            "timestamp": now_shanghai().isoformat(),
                            "data": {"data_status": runtime_state.data_status},
                        }
                    )
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception:
            ws_manager.disconnect(websocket)

    return app


app = create_app()
