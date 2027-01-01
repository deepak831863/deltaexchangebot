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
    await db.fills.create_index("exchange_fill_id", unique=True, sparse=True)
    await db.grid_shifts.create_index([("bot_id", 1), ("timestamp", -1)])
    await db.volatility_readings.create_index([("bot_id", 1), ("timestamp", -1)])
    await db.pnl_snapshots.create_index([("timestamp", 1)])
    await db.events.create_index([("timestamp", -1)])
    await db.ai_alerts.create_index("dedupe_hash", unique=True)
    await db.ai_alerts.create_index([("created_at", -1)])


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

    # Seed the 4 canonical bot strategy presets
    builtin_presets = [
        {
            "id": "preset-futures-grid",
            "name": "Futures Grid Bot",
            "description": "Places automated buy-low, sell-high limit orders within a set price band in Long, Short, or Neutral mode.",
            "bot_type": "futures_grid",
            "symbol": "BTCUSD",
            "direction": "neutral",
            "lower_price": 46000.0,
            "upper_price": 52000.0,
            "step_size": 300.0,
            "grid_count": 20,
            "contracts_per_grid": 1,
            "leverage": 3,
            "margin_mode": "isolated",
            "spacing_type": "arithmetic",
            "open_initial_position": False,
            "slippage_pct": 0.05,
            "is_builtin": True,
        },
        {
            "id": "preset-cross-margin-grid",
            "name": "Cross Margin Futures Grids",
            "description": "Run multiple Long and Short grids simultaneously from one shared margin pool so unrealized gains on one side help buffer the other.",
            "bot_type": "cross_margin_grid",
            "symbol": "ETHUSD",
            "direction": "long",
            "lower_price": 1800.0,
            "upper_price": 2400.0,
            "step_size": 30.0,
            "grid_count": 20,
            "contracts_per_grid": 1,
            "leverage": 3,
            "margin_mode": "cross",
            "spacing_type": "arithmetic",
            "open_initial_position": True,
            "slippage_pct": 0.05,
            "is_builtin": True,
        },
        {
            "id": "preset-futures-dca",
            "name": "Futures DCA Bot",
            "description": "Enters an initial futures position and adds scaled safety orders as price moves against you to lower average entry, exiting on a single bounce.",
            "bot_type": "futures_dca",
            "symbol": "BTCUSD",
            "direction": "long",
            "lower_price": 44000.0,
            "upper_price": 50000.0,
            "step_size": 1000.0,
            "grid_count": 5,
            "contracts_per_grid": 1,
            "leverage": 3,
            "margin_mode": "isolated",
            "base_order_size": 1,
            "safety_order_size": 1,
            "max_safety_orders": 5,
            "price_deviation_pct": 1.5,
            "step_scale": 1.2,
            "volume_scale": 1.5,
            "take_profit_pct": 1.2,
            "repeat_cycles": True,
            "open_initial_position": True,
            "slippage_pct": 0.05,
            "is_builtin": True,
        },
        {
            "id": "preset-futures-moon",
            "name": "Futures Moon",
            "description": "Pre-configured, ultra-wide Long Futures Grid (-30% to +150%, geometric, 60 grids, 2x) designed to capture multi-week or multi-month macro uptrends.",
            "bot_type": "futures_moon",
            "symbol": "BTCUSD",
            "direction": "long",
            "lower_price": 34000.0,
            "upper_price": 120000.0,
            "step_size": 1433.33,
            "grid_count": 60,
            "contracts_per_grid": 1,
            "leverage": 2,
            "margin_mode": "isolated",
            "spacing_type": "geometric",
            "open_initial_position": True,
            "slippage_pct": 0.05,
            "is_builtin": True,
        },
    ]
    for bp in builtin_presets:
        if not await db.presets.find_one({"id": bp["id"]}):
            bp["created_at"] = utcnow_iso()
            await db.presets.insert_one(bp)
