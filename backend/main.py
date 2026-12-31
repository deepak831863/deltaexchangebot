from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.ai_monitor import ai_trade_monitor
from backend.ai_observer import ai_observer
from backend.auth_routes import ensure_admin_seeded, router as auth_router
from backend.config import ROOT_DIR, settings
from backend.db import close_db, connect_db, get_db
from backend.live_prices import live_price_hub
from backend.logging_setup import conn_log, setup_logging
from backend.routes.ai import router as ai_router
from backend.routes.bots import router as bots_router
from backend.routes.delta_account import router as delta_account_router
from backend.routes.markets import router as markets_router
from backend.routes.portfolio import router as portfolio_router
from backend.routes.settings import router as settings_router
from backend.worker import bot_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    await connect_db()
    await ensure_admin_seeded()
    cfg = await get_db().settings.find_one({"_id": "app_settings"}) or {}
    live_price_hub.start(region=cfg.get("region", "india"))
    bot_worker.start()
    ai_observer.start()
    ai_trade_monitor.start()
    conn_log.info("Delta GridBot backend started")
    yield
    await ai_trade_monitor.stop()
    await ai_observer.stop()
    await bot_worker.shutdown()
    await live_price_hub.stop()
    conn_log.info("Delta GridBot backend shutting down (exchange orders left live)")
    await close_db()


app = FastAPI(
    title="Delta GridBot API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(markets_router)
app.include_router(settings_router)
app.include_router(delta_account_router)
app.include_router(bots_router)
app.include_router(portfolio_router)
app.include_router(ai_router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "delta-gridbot"}


# Serve built frontend in production if dist exists
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return {"detail": "Not found"}
        target = FRONTEND_DIST / full_path
        if target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
