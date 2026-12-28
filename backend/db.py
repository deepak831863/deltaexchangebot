from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from backend.config import settings

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    return utcnow().isoformat()


async def connect_db() -> AsyncIOMotorDatabase:
    global _client, _db
    if _db is not None:
        return _db
    _client = AsyncIOMotorClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    _db = _client[settings.mongodb_db]
    await _ensure_indexes(_db)
    await _seed_defaults(_db)
    return _db


async def close_db() -> None:
    global _client, _db
    if _client is not None:
        _client.close()
    _client = None
    _db = None


def get_db() -> AsyncIOMotorDatabase:
    if _db is None:
        raise RuntimeError("Database not initialized")
    return _db


async def _ensure_indexes(db: AsyncIOMotorDatabase) -> None:
    await db.users.create_index("username", unique=True)
    await db.favourites.create_index("symbol", unique=True)
    await db.presets.create_index("id", unique=True)
    await db.bots.create_index("id", unique=True)
    await db.bots.create_index("status")
    await db.bots.create_index("symbol")
    await db.grid_orders.create_index("client_order_id", unique=True)
    await db.grid_orders.create_index([("bot_id", 1), ("level_index", 1), ("status", 1)])
    await db.grid_orders.create_index("exchange_order_id")
    await db.fills.create_index([("bot_id", 1), ("timestamp", -1)])
    await db.pnl_snapshots.create_index([("timestamp", 1)])
    await db.events.create_index([("timestamp", -1)])


async def _seed_defaults(db: AsyncIOMotorDatabase) -> None:
    # Default app settings — always default to paper trading on first run
    existing = await db.settings.find_one({"_id": "app_settings"})
    if not existing:
        await db.settings.insert_one({
            "_id": "app_settings",
            "trading_mode": settings.default_trading_mode if settings.default_trading_mode in ("paper", "live") else "paper",
            "testnet": bool(settings.default_testnet),
            "region": settings.default_region if settings.default_region in ("india", "global") else "india",
            "api_key_enc": "",
            "api_secret_enc": "",
            "api_key_masked": "",
            "has_keys": False,
            "daily_max_loss": float(settings.default_daily_max_loss),
            "max_api_failures": int(settings.default_max_api_failures),
            "auto_paused": False,
            "auto_pause_reason": "",
            "consecutive_api_failures": 0,
            "updated_at": utcnow_iso(),
        })

    # Paper wallet
    pw = await db.paper_wallet.find_one({"_id": "paper_usdt"})
    if not pw:
        await db.paper_wallet.insert_one({
            "_id": "paper_usdt",
            "balance": float(settings.paper_initial_balance),
            "initial_balance": float(settings.paper_initial_balance),
            "updated_at": utcnow_iso(),
        })

    # Default preset: SLVONUSD, Long, 49 to 55, step 0.50 (12 grids), 1 contract, 2x
    preset = await db.presets.find_one({"id": "preset-slvonusd-long"})
    if not preset:
        await db.presets.insert_one({
            "id": "preset-slvonusd-long",
            "name": "SLVON Silver Long Grid",
            "description": "Long perpetual grid across 49–55 with 0.50 step size, 1 contract per grid, 2x isolated leverage.",
            "symbol": "SLVONUSD",
            "direction": "long",
            "lower_price": 49.0,
            "upper_price": 55.0,
            "step_size": 0.50,
            "grid_count": 12,
            "contracts_per_grid": 1,
            "leverage": 2,
            "margin_mode": "isolated",
            "open_initial_position": False,
            "slippage_pct": 0.05,
            "is_builtin": True,
            "created_at": utcnow_iso(),
        })
