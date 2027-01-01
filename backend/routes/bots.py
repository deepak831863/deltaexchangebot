import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.bot_catalog import BOT_TYPES, VALID_BOT_TYPES
from backend.db import get_db, utcnow_iso
from backend.adaptive_infinity_engine import (
    generate_synthetic_candles,
    reconcile_live_adaptive_shift,
    reset_adaptive_infinity_paper,
    run_adaptive_infinity_backtest,
    start_adaptive_infinity_paper,
    start_live_adaptive_infinity_orders,
    stop_adaptive_infinity_paper,
)
from backend.dca_engine import build_dca_ladder, start_dca_paper_cycle, stop_dca_paper_bot
from backend.delta_client import DeltaApiError
from backend.dual_grid_engine import seed_hedged_orders, stop_hedged_paper_bot
from backend.grid_math import (
    calculate_full_range_cost,
    calculate_required_margin,
    estimate_liquidation_price,
    estimate_pionex_grid_launch,
    linspace_levels,
    snap_price,
    validate_grid_config,
)
from backend.market_service import market_service
from backend.paper_engine import seed_bot_orders, stop_paper_bot
from backend.safety import get_available_balance, get_wallet_breakdown, is_trading_paused, record_event
from backend.security import get_current_user
from backend.worker import (
    bot_worker,
    start_live_bot_orders,
    start_live_dca_bot_orders,
    start_live_hedged_bot_orders,
    stop_live_bot,
    stop_live_hedged_bot,
)

router = APIRouter(prefix="/api", tags=["bots"], dependencies=[Depends(get_current_user)])


def _strip_id(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    out.pop("_id", None)
    return out


class CreateBotBody(BaseModel):
    symbol: str
    bot_type: str = Field("futures_grid", pattern="^(futures_grid|cross_margin_grid|futures_dca|futures_moon|adaptive_infinity_grid)$")
    direction: str = Field("long", pattern="^(long|short|neutral|hedged)$")
    lower_price: float = Field(0.0, ge=0)
    upper_price: float = Field(0.0, ge=0)
    grid_count: int = Field(12, ge=2, le=1000)
    contracts_per_grid: int = Field(1, ge=1)
    investment: float = Field(..., gt=0)
    leverage: int = Field(2, ge=1)
    margin_mode: str = Field("isolated", pattern="^(isolated|cross)$")
    spacing_type: str = Field("arithmetic", pattern="^(arithmetic|geometric)$")
    bot_mode: str = Field("mode_c", pattern="^(mode_a|mode_b|mode_c)$")
    auto_reserve: bool = True
    open_initial_position: bool = False
    trigger_price: float | None = Field(None, gt=0)
    stop_loss: float | None = Field(None, gt=0)
    take_profit: float | None = Field(None, gt=0)
    max_position: int | None = Field(None, ge=1)
    max_loss_usd: float | None = Field(None, gt=0)
    slippage_pct: float = Field(0.05, ge=0.0, le=5.0)
    orders_per_side: int = Field(0, ge=0, le=200)
    ai_monitor_enabled: bool = False
    ai_thesis: str = ""
    queue_if_insufficient_funds: bool = False
    # Futures DCA specific fields
    base_order_size: int = Field(1, ge=1)
    safety_order_size: int = Field(1, ge=1)
    max_safety_orders: int = Field(5, ge=1, le=20)
    price_deviation_pct: float = Field(1.5, ge=0.1, le=25.0)
    step_scale: float = Field(1.2, ge=1.0, le=5.0)
    volume_scale: float = Field(1.5, ge=1.0, le=5.0)
    take_profit_pct: float = Field(1.2, ge=0.1, le=50.0)
    stop_loss_pct: float | None = Field(None, ge=0.5, le=95.0)
    repeat_cycles: bool = True
    # Hybrid Adaptive Infinity Grid specific fields
    atr_period: int = Field(14, ge=3, le=100)
    volatility_interval: str = Field("1h", pattern="^(5m|15m|1h|4h|1d)$")
    volatility_multiplier: float = Field(0.5, ge=0.05, le=5.0)
    min_grid_spacing_pct: float = Field(0.3, ge=0.05, le=10.0)
    max_grid_spacing_pct: float = Field(3.0, ge=0.1, le=20.0)
    max_active_grid_levels: int = Field(24, ge=4, le=100)
    shift_threshold_pct: float = Field(1.0, ge=0.1, le=20.0)
    shift_cooldown_sec: int = Field(300, ge=10, le=86400)
    max_position_exposure_usd: float = Field(0.0, ge=0.0)
    min_available_margin_usd: float = Field(0.0, ge=0.0)
    min_liq_distance_pct: float = Field(5.0, ge=1.0, le=50.0)
    max_drawdown_pct: float = Field(20.0, ge=1.0, le=95.0)
    pause_on_extreme_vol: bool = True


class DcaPreviewBody(BaseModel):
    symbol: str
    direction: str = Field("long", pattern="^(long|short)$")
    leverage: int = Field(3, ge=1)
    base_order_size: int = Field(1, ge=1)
    safety_order_size: int = Field(1, ge=1)
    max_safety_orders: int = Field(5, ge=1, le=20)
    price_deviation_pct: float = Field(1.5, ge=0.1, le=25.0)
    step_scale: float = Field(1.2, ge=1.0, le=5.0)
    volume_scale: float = Field(1.5, ge=1.0, le=5.0)
    take_profit_pct: float = Field(1.2, ge=0.1, le=50.0)


class AddWalletFundsBody(BaseModel):
    amount: float = Field(..., gt=0)


class BulkRwaBody(BaseModel):
    direction: str = Field("long", pattern="^(long|short|neutral)$")
    range_pct: float = Field(5.0, ge=0.5, le=50.0)
    grid_count: int = Field(10, ge=2, le=200)
    contracts_per_grid: int = Field(1, ge=1)
    leverage: int = Field(2, ge=1, le=50)
    margin_mode: str = Field("isolated", pattern="^(isolated|cross)$")
    open_initial_position: bool = False
    slippage_pct: float = Field(0.05, ge=0.0, le=5.0)


class StopBotBody(BaseModel):
    close_position: bool = True


class AddMarginBody(BaseModel):
    amount: float = Field(..., gt=0)


class SavePresetBody(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    description: str = ""
    symbol: str
    direction: str = Field("long", pattern="^(long|short|neutral|hedged)$")
    lower_price: float = Field(..., gt=0)
    upper_price: float = Field(..., gt=0)
    grid_count: int = Field(..., ge=2, le=1000)
    contracts_per_grid: int = Field(1, ge=1)
    leverage: int = Field(2, ge=1)
    margin_mode: str = Field("isolated", pattern="^(isolated|cross)$")
    open_initial_position: bool = False
    orders_per_side: int = Field(0, ge=0, le=200)
    slippage_pct: float = Field(0.05, ge=0.0, le=5.0)
    trigger_price: float | None = Field(None, gt=0)
    stop_loss: float | None = Field(None, gt=0)
    take_profit: float | None = Field(None, gt=0)


@router.get("/bot-types")
async def get_bot_types():
    return {"bot_types": BOT_TYPES}


class CheckParamsBody(BaseModel):
    symbol: str
    direction: str = Field("long", pattern="^(long|short|neutral|hedged)$")
    lower_price: float = Field(..., gt=0)
    upper_price: float = Field(..., gt=0)
    grid_count: int = Field(10, ge=2, le=1000)
    contracts_per_grid: int = Field(1, ge=1)
    investment: float = Field(..., gt=0)
    leverage: int = Field(2, ge=1)
    spacing_type: str = Field("arithmetic", pattern="^(arithmetic|geometric)$")
    extra_margin: float = Field(0.0, ge=0.0)


@router.post("/bots/check-params")
async def check_bot_params(body: CheckParamsBody):
    """Validate grid parameters and return exact Pionex-style launch estimates without creating a bot (Spec §3 & §10)."""
    market = await market_service.get_market(body.symbol)
    if not market:
        raise HTTPException(status_code=404, detail=f"Market '{body.symbol}' not found")
    mp = float(market["mark_price"] or 0.0)
    tick = float(market["tick_size"])
    cv = float(market["contract_value"])
    maker_fee = float(market["maker_fee"])
    mm = float(market.get("maintenance_margin", 0.5))
    available = await get_available_balance()

    est = estimate_pionex_grid_launch(
        lower_price=body.lower_price,
        upper_price=body.upper_price,
        grid_count=body.grid_count,
        mark_price=mp if mp > 0 else (body.lower_price + body.upper_price) / 2.0,
        investment=body.investment,
        leverage=body.leverage,
        direction=body.direction,
        spacing_type=body.spacing_type,
        contract_value=cv,
        contracts_per_grid=body.contracts_per_grid,
        tick_size=tick,
        maker_fee=maker_fee,
        maintenance_margin_pct=mm,
        extra_margin=body.extra_margin,
    )
    check = validate_grid_config(
        lower_price=body.lower_price,
        upper_price=body.upper_price,
        grid_count=body.grid_count,
        contracts_per_grid=body.contracts_per_grid,
        leverage=body.leverage,
        max_leverage=int(market["max_leverage"]),
        investment=body.investment,
        available_balance=available,
        tick_size=tick,
        contract_value=cv,
        min_size=int(market.get("min_size", 1)),
        direction=body.direction,
        spacing_type=body.spacing_type,
        allow_queue_insufficient=True,
        maker_fee=maker_fee,
        mark_price=mp,
        maintenance_margin_pct=mm,
        extra_margin=body.extra_margin,
        enforce_spec_guards=True,
    )
    est.pop("levels", None)
    return {
        "symbol": market["symbol"],
        "mark_price": mp,
        "maker_fee": maker_fee,
        "taker_fee": float(market["taker_fee"]),
        "contract_value": cv,
        "valid": check["valid"],
        "errors": check["errors"],
        "min_required_margin": check["min_margin"],
        "full_range_notional": check["full_range_notional"],
        "available_balance": available,
        "estimate": est,
    }


@router.get("/bots/cross-margin-pool")
async def get_cross_margin_pool():
    """Live shared margin pool summary across all active Cross Margin Futures Grids."""
    db = get_db()
    bots = await db.bots.find(
        {"bot_type": "cross_margin_grid", "status": {"$in": ["running", "waiting_trigger", "paused"]}},
        {"_id": 0, "id": 1, "symbol": 1, "direction": 1, "actual_investment": 1, "reserved_margin": 1, "unrealized_pnl": 1, "realized_pnl": 1, "position_size": 1},
    ).to_list(length=500)
    pool_total = sum(float(b.get("reserved_margin") or b.get("actual_investment") or 0.0) for b in bots)
    long_upnl = sum(float(b.get("unrealized_pnl", 0.0)) for b in bots if b.get("direction") == "long")
    short_upnl = sum(float(b.get("unrealized_pnl", 0.0)) for b in bots if b.get("direction") == "short")
    combined_upnl = sum(float(b.get("unrealized_pnl", 0.0)) for b in bots)
    effective_equity = pool_total + combined_upnl
    buffer_pct = (effective_equity / pool_total * 100.0) if pool_total > 0 else 100.0
    return {
        "active_count": len(bots),
        "long_count": sum(1 for b in bots if b.get("direction") == "long"),
        "short_count": sum(1 for b in bots if b.get("direction") == "short"),
        "neutral_count": sum(1 for b in bots if b.get("direction") == "neutral"),
        "pool_total": round(pool_total, 4),
        "long_upnl": round(long_upnl, 4),
        "short_upnl": round(short_upnl, 4),
        "combined_upnl": round(combined_upnl, 4),
        "effective_equity": round(effective_equity, 4),
        "buffer_pct": round(buffer_pct, 2),
        "bots": bots,
    }


@router.post("/bots/dca/preview")
async def preview_dca(body: DcaPreviewBody):
    market = await market_service.get_market(body.symbol)
    if not market:
        raise HTTPException(status_code=404, detail=f"Market '{body.symbol}' not found")
    mp = float(market["mark_price"] or 0.0)
    if mp <= 0:
        raise HTTPException(status_code=400, detail=f"No live price available for {body.symbol}")
    ladder = build_dca_ladder(
        entry_price=mp,
        direction=body.direction,
        base_order_size=body.base_order_size,
        safety_order_size=body.safety_order_size,
        max_safety_orders=body.max_safety_orders,
        price_deviation_pct=body.price_deviation_pct,
        step_scale=body.step_scale,
        volume_scale=body.volume_scale,
        take_profit_pct=body.take_profit_pct,
        contract_value=float(market["contract_value"]),
        leverage=min(body.leverage, int(market["max_leverage"])),
        tick_size=float(market["tick_size"]),
    )
    ladder["symbol"] = market["symbol"]
    ladder["mark_price"] = mp
    return ladder


@router.get("/presets")
async def list_presets():
    db = get_db()
    rows = await db.presets.find({}).sort("created_at", -1).to_list(length=100)
    return {"presets": [_strip_id(r) for r in rows]}


@router.post("/presets")
async def create_preset(body: SavePresetBody):
    if body.upper_price <= body.lower_price:
        raise HTTPException(status_code=400, detail="Upper price must be greater than lower price")
    db = get_db()
    step = (body.upper_price - body.lower_price) / body.grid_count
    doc = {
        "id": f"preset-{uuid.uuid4().hex[:10]}",
        "name": body.name.strip(),
        "description": body.description.strip(),
        "symbol": body.symbol.upper(),
        "direction": body.direction,
        "lower_price": body.lower_price,
        "upper_price": body.upper_price,
        "step_size": round(step, 6),
        "grid_count": body.grid_count,
        "contracts_per_grid": body.contracts_per_grid,
        "leverage": body.leverage,
        "margin_mode": body.margin_mode,
        "open_initial_position": body.open_initial_position,
        "orders_per_side": int(body.orders_per_side),
        "slippage_pct": float(body.slippage_pct),
        "trigger_price": body.trigger_price,
        "stop_loss": body.stop_loss,
        "take_profit": body.take_profit,
        "is_builtin": False,
        "created_at": utcnow_iso(),
        "updated_at": utcnow_iso(),
    }
    await db.presets.insert_one(doc)
    return _strip_id(doc)


@router.put("/presets/{preset_id}")
async def update_preset(preset_id: str, body: SavePresetBody):
    if body.upper_price <= body.lower_price:
        raise HTTPException(status_code=400, detail="Upper price must be greater than lower price")
    db = get_db()
    existing = await db.presets.find_one({"id": preset_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Strategy not found")
    step = (body.upper_price - body.lower_price) / body.grid_count
    patch = {
        "name": body.name.strip(),
        "description": body.description.strip(),
        "symbol": body.symbol.upper(),
        "direction": body.direction,
        "lower_price": body.lower_price,
        "upper_price": body.upper_price,
        "step_size": round(step, 6),
        "grid_count": body.grid_count,
        "contracts_per_grid": body.contracts_per_grid,
        "leverage": body.leverage,
        "margin_mode": body.margin_mode,
        "open_initial_position": body.open_initial_position,
        "orders_per_side": int(body.orders_per_side),
        "slippage_pct": float(body.slippage_pct),
        "trigger_price": body.trigger_price,
        "stop_loss": body.stop_loss,
        "take_profit": body.take_profit,
        "updated_at": utcnow_iso(),
    }
    await db.presets.update_one({"id": preset_id}, {"$set": patch})
    updated = await db.presets.find_one({"id": preset_id})
    return _strip_id(updated or existing)


@router.delete("/presets/{preset_id}")
async def delete_preset(preset_id: str):
    db = get_db()
    existing = await db.presets.find_one({"id": preset_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Strategy not found")
    if existing.get("is_builtin"):
        raise HTTPException(status_code=400, detail="Built-in preset cannot be deleted")
    await db.presets.delete_one({"id": preset_id})
    return {"ok": True, "id": preset_id}


@router.get("/bots/balance")
async def get_balance():
    return await get_wallet_breakdown()


@router.post("/bots/wallet/add")
async def add_paper_wallet_funds(body: AddWalletFundsBody):
    """Add funds to the paper wallet and immediately auto-start any waiting_funds bots that now qualify."""
    db = get_db()
    await db.paper_wallet.update_one(
        {"_id": "paper_usdt"},
        {"$inc": {"balance": float(body.amount)}, "$set": {"updated_at": utcnow_iso()}},
        upsert=True,
    )
    activated = await bot_worker.activate_waiting_funds_bots()
    wb = await get_wallet_breakdown("paper")
    await record_event(
        "info",
        "wallet_funded",
        f"Added ${body.amount:.2f} to paper wallet (free: ${wb['free_balance']:.2f}, auto-started: {activated})",
    )
    wb["activated_bots"] = activated
    return wb


@router.get("/bots")
async def list_bots():
    db = get_db()
    rows = await db.bots.find({}).sort("started_at", -1).to_list(length=500)
    return {
        "bots": [_strip_id(r) for r in rows],
        "ws_status": bot_worker.ws_status,
    }


@router.post("/bots")
async def create_bot(body: CreateBotBody):
    paused, reason = await is_trading_paused()
    if paused:
        raise HTTPException(status_code=400, detail=f"Trading paused: {reason}")

    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    mode = cfg.get("trading_mode", "paper")
    testnet = bool(cfg.get("testnet", True))
    region = cfg.get("region", "india")

    market = await market_service.get_market(body.symbol)
    if not market:
        raise HTTPException(status_code=404, detail=f"Market '{body.symbol}' not found")

    mark_price = float(market["mark_price"] or 0.0)
    tick = float(market["tick_size"])
    cv = float(market["contract_value"])
    bot_type = body.bot_type
    margin_mode = "cross" if bot_type == "cross_margin_grid" else body.margin_mode
    spacing_type = "geometric" if bot_type == "futures_moon" else body.spacing_type
    direction = "long" if bot_type == "futures_moon" else body.direction

    wb = await get_wallet_breakdown(mode)
    available = float(wb["free_balance"])
    bot_id = uuid.uuid4().hex[:12]
    now_iso = utcnow_iso()

    # === Futures DCA Bot path ===
    if bot_type == "futures_dca":
        if direction not in ("long", "short"):
            raise HTTPException(status_code=400, detail="Futures DCA Bot supports Long or Short direction.")
        if mark_price <= 0:
            raise HTTPException(status_code=400, detail=f"No live mark price available for {market['symbol']}")
        ladder = build_dca_ladder(
            entry_price=mark_price,
            direction=direction,
            base_order_size=body.base_order_size,
            safety_order_size=body.safety_order_size,
            max_safety_orders=body.max_safety_orders,
            price_deviation_pct=body.price_deviation_pct,
            step_scale=body.step_scale,
            volume_scale=body.volume_scale,
            take_profit_pct=body.take_profit_pct,
            contract_value=cv,
            leverage=min(body.leverage, int(market["max_leverage"])),
            tick_size=tick,
        )
        min_margin = float(ladder["min_required_margin"])
        full_notional = float(ladder["total_notional"])
        shortfall = max(0.0, max(min_margin, body.investment) - available)
        insufficient = max(min_margin, body.investment) > available

        if body.investment < min_margin:
            raise HTTPException(
                status_code=400,
                detail=f"Investment (${body.investment:.2f}) is below total DCA margin required (${min_margin:.2f}) for Base + {body.max_safety_orders} Safety Orders.",
            )
        if insufficient and not body.queue_if_insufficient_funds:
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient free balance (${available:.2f} free, need ${max(min_margin, body.investment):.2f}, shortfall ${shortfall:.2f}).",
            )

        initial_status = "waiting_funds" if (insufficient and body.queue_if_insufficient_funds) else "running"
        reserved_margin = 0.0 if initial_status == "waiting_funds" else round(body.investment, 6)
        levels_disp = sorted([float(so["trigger_price"]) for so in ladder["safety_orders"]] + [mark_price, float(ladder["base_tp_price"])])
        doc = {
            "id": bot_id,
            "bot_type": "futures_dca",
            "symbol": market["symbol"],
            "product_id": market["id"],
            "mode": mode,
            "testnet": testnet,
            "region": region,
            "direction": direction,
            "spacing_type": "dca",
            "bot_mode": "mode_c",
            "lower_price": levels_disp[0],
            "upper_price": levels_disp[-1],
            "levels": levels_disp,
            "grid_count": body.max_safety_orders,
            "step_size": body.price_deviation_pct,
            "contracts_per_grid": body.base_order_size,
            "base_order_size": body.base_order_size,
            "safety_order_size": body.safety_order_size,
            "max_safety_orders": body.max_safety_orders,
            "price_deviation_pct": body.price_deviation_pct,
            "step_scale": body.step_scale,
            "volume_scale": body.volume_scale,
            "take_profit_pct": body.take_profit_pct,
            "stop_loss_pct": body.stop_loss_pct,
            "repeat_cycles": body.repeat_cycles,
            "safety_orders_filled": 0,
            "dca_tp_price": ladder["base_tp_price"],
            "leverage": min(body.leverage, int(market["max_leverage"])),
            "margin_mode": margin_mode,
            "slippage_pct": float(body.slippage_pct),
            "total_slippage_cost": 0.0,
            "trading_fees": 0.0,
            "funding_fees": 0.0,
            "full_range_notional": round(full_notional, 6),
            "min_required_margin": round(min_margin, 6),
            "reserved_margin": reserved_margin,
            "allocated_margin": round(min_margin, 6),
            "extra_margin": round(max(0.0, body.investment - min_margin), 6),
            "actual_investment": round(body.investment, 6),
            "margin_used": 0.0,
            "grid_profit": 0.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "total_pnl": 0.0,
            "net_pnl": 0.0,
            "fills_count": 0,
            "restart_count": 0,
            "position_size": 0,
            "entry_price": 0.0,
            "liquidation_price": None,
            "mark_price": mark_price,
            "tick_size": tick,
            "contract_value": cv,
            "maker_fee": float(market["maker_fee"]),
            "taker_fee": float(market["taker_fee"]),
            "maintenance_margin": float(market.get("maintenance_margin", 0.5)),
            "status": initial_status,
            "status_reason": f"Waiting for funds (shortfall ${shortfall:.2f})" if initial_status == "waiting_funds" else "",
            "pnl_settled_to_wallet": False,
            "started_at": now_iso,
            "stopped_at": None,
            "updated_at": now_iso,
        }
        await db.bots.insert_one(doc)
        placement_info = None
        if initial_status == "running":
            if mode == "paper":
                cnt = await start_dca_paper_cycle(doc, mark_price)
                placement_info = {"placed": cnt, "failed": 0, "errors": [], "endpoint": "paper"}
            else:
                try:
                    placement_info = await start_live_dca_bot_orders(doc, mark_price)
                except DeltaApiError as exc:
                    await db.bots.update_one({"id": bot_id}, {"$set": {"status": "error", "status_reason": exc.message, "reserved_margin": 0.0}})
                    raise HTTPException(status_code=400, detail=f"Delta rejected DCA orders: {exc.message}")
                if placement_info["placed"] == 0:
                    err_txt = "; ".join(placement_info["errors"]) or "0 orders placed"
                    await db.bots.update_one({"id": bot_id}, {"$set": {"status": "error", "status_reason": err_txt, "reserved_margin": 0.0}})
                    raise HTTPException(status_code=400, detail=f"0 DCA orders placed on Delta: {err_txt}")
        await record_event("info", "bot_created", f"Created Futures DCA Bot on {market['symbol']} [{initial_status}]", bot_id=bot_id)
        fresh = await db.bots.find_one({"id": bot_id})
        out = _strip_id(fresh or doc)
        out["order_placement"] = placement_info
        return out

    # === Hybrid Adaptive Infinity Grid Bot path ===
    if bot_type == "adaptive_infinity_grid":
        if direction not in ("neutral", "hedged"):
            direction = "neutral"
        if mark_price <= 0:
            raise HTTPException(status_code=400, detail=f"No live mark price available for {market['symbol']}")
        lev = min(body.leverage, int(market["max_leverage"]))
        if body.investment > available and not body.queue_if_insufficient_funds:
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient free balance (${available:.2f} free, need ${body.investment:.2f}).",
            )
        initial_status = "waiting_funds" if (body.investment > available and body.queue_if_insufficient_funds) else "running"
        reserved_margin = 0.0 if initial_status == "waiting_funds" else round(body.investment, 6)
        max_pos = body.max_position or (body.max_active_grid_levels * body.contracts_per_grid)
        doc = {
            "id": bot_id,
            "bot_type": "adaptive_infinity_grid",
            "symbol": market["symbol"],
            "product_id": market["id"],
            "mode": mode,
            "testnet": testnet,
            "region": region,
            "direction": direction,
            "spacing_type": "adaptive",
            "bot_mode": "adaptive_infinity",
            "lower_price": mark_price,
            "upper_price": mark_price,
            "previous_lower_price": None,
            "previous_upper_price": None,
            "levels": [],
            "grid_count": min(body.grid_count, body.max_active_grid_levels),
            "max_active_grid_levels": body.max_active_grid_levels,
            "step_size": body.min_grid_spacing_pct,
            "contracts_per_grid": body.contracts_per_grid,
            "leverage": lev,
            "margin_mode": margin_mode,
            "slippage_pct": float(body.slippage_pct),
            "atr_period": body.atr_period,
            "volatility_interval": body.volatility_interval,
            "volatility_multiplier": body.volatility_multiplier,
            "min_grid_spacing_pct": body.min_grid_spacing_pct,
            "max_grid_spacing_pct": body.max_grid_spacing_pct,
            "shift_threshold_pct": body.shift_threshold_pct,
            "shift_cooldown_sec": body.shift_cooldown_sec,
            "max_position_exposure_usd": body.max_position_exposure_usd,
            "min_available_margin_usd": body.min_available_margin_usd,
            "min_liq_distance_pct": body.min_liq_distance_pct,
            "max_drawdown_pct": body.max_drawdown_pct,
            "pause_on_extreme_vol": body.pause_on_extreme_vol,
            "current_spacing_pct": body.min_grid_spacing_pct,
            "current_atr": 0.0,
            "current_atr_pct": 0.0,
            "rolling_vol_pct": 0.0,
            "volatility_regime": "normal",
            "shift_direction": "sideways",
            "shift_count": 0,
            "shift_history": [],
            "risk_events": [],
            "total_slippage_cost": 0.0,
            "trading_fees": 0.0,
            "funding_fees": 0.0,
            "full_range_notional": 0.0,
            "min_required_margin": round(body.investment, 6),
            "reserved_margin": reserved_margin,
            "allocated_margin": round(body.investment, 6),
            "extra_margin": 0.0,
            "actual_investment": round(body.investment, 6),
            "margin_used": 0.0,
            "grid_profit": 0.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "total_pnl": 0.0,
            "net_pnl": 0.0,
            "peak_equity": round(body.investment, 6),
            "fills_count": 0,
            "restart_count": 0,
            "position_size": 0,
            "entry_price": 0.0,
            "long_size": 0,
            "long_entry_price": 0.0,
            "long_realized_pnl": 0.0,
            "long_unrealized_pnl": 0.0,
            "short_size": 0,
            "short_entry_price": 0.0,
            "short_realized_pnl": 0.0,
            "short_unrealized_pnl": 0.0,
            "liquidation_price": None,
            "mark_price": mark_price,
            "max_position": max_pos,
            "max_loss_usd": body.max_loss_usd,
            "tick_size": tick,
            "contract_value": cv,
            "maker_fee": float(market["maker_fee"]),
            "taker_fee": float(market["taker_fee"]),
            "maintenance_margin": float(market.get("maintenance_margin", 0.5)),
            "ai_monitor_enabled": bool(body.ai_monitor_enabled),
            "ai_thesis": str(body.ai_thesis or "")[:600],
            "ai_last_check_at": None,
            "ai_last_verdict": None,
            "ai_monitor_history": [],
            "status": initial_status,
            "status_reason": "" if initial_status == "running" else "Waiting for funds",
            "pnl_settled_to_wallet": False,
            "started_at": now_iso,
            "stopped_at": None,
            "updated_at": now_iso,
        }
        await db.bots.insert_one(doc)
        placement_info = None
        if initial_status == "running":
            c_bars = await market_service.get_candles(market["symbol"], resolution=body.volatility_interval, lookback_hours=48)
            if mode == "paper":
                cnt = await start_adaptive_infinity_paper(doc, mark_price, candles=c_bars)
                placement_info = {"placed": cnt, "failed": 0, "errors": [], "endpoint": "paper"}
            else:
                try:
                    placement_info = await start_live_adaptive_infinity_orders(doc, mark_price, candles=c_bars)
                except DeltaApiError as exc:
                    await db.bots.update_one({"id": bot_id}, {"$set": {"status": "error", "status_reason": exc.message, "reserved_margin": 0.0}})
                    raise HTTPException(status_code=400, detail=f"Delta rejected Adaptive Infinity orders: {exc.message}")
                if placement_info["placed"] == 0:
                    err_txt = "; ".join(placement_info["errors"]) or "0 orders placed"
                    await db.bots.update_one({"id": bot_id}, {"$set": {"status": "error", "status_reason": err_txt, "reserved_margin": 0.0}})
                    raise HTTPException(status_code=400, detail=f"0 orders placed on Delta: {err_txt}")
        await record_event("info", "bot_created", f"Created Hybrid Adaptive Infinity Grid on {market['symbol']} [{initial_status}]", bot_id=bot_id)
        fresh = await db.bots.find_one({"id": bot_id})
        out = _strip_id(fresh or doc)
        out["order_placement"] = placement_info
        return out

    # === Grid Bot paths (Futures Grid, Cross Margin Grids, Futures Moon) ===
    lower_price = body.lower_price
    upper_price = body.upper_price
    grid_count = body.grid_count
    leverage = body.leverage
    if bot_type == "futures_moon" and (lower_price <= 0 or upper_price <= lower_price) and mark_price > 0:
        lower_price = snap_price(max(tick, mark_price * 0.70), tick)
        upper_price = snap_price(mark_price * 2.50, tick)
        grid_count = 60
        leverage = min(2, int(market["max_leverage"]))

    check = validate_grid_config(
        lower_price=lower_price,
        upper_price=upper_price,
        grid_count=grid_count,
        contracts_per_grid=body.contracts_per_grid,
        leverage=leverage,
        max_leverage=int(market["max_leverage"]),
        investment=body.investment,
        available_balance=available,
        tick_size=tick,
        contract_value=cv,
        min_size=int(market.get("min_size", 1)),
        direction=direction,
        spacing_type=spacing_type,
        allow_queue_insufficient=body.queue_if_insufficient_funds,
        maker_fee=float(market["maker_fee"]),
        mark_price=mark_price,
        maintenance_margin_pct=float(market.get("maintenance_margin", 0.5)),
        extra_margin=max(0.0, body.investment - calculate_required_margin(
            linspace_levels(lower_price, upper_price, grid_count, tick, spacing_type=spacing_type),
            body.contracts_per_grid, cv, max(1, leverage), direction=direction,
        )) if lower_price > 0 and upper_price > lower_price and 2 <= grid_count <= 1000 else 0.0,
        enforce_spec_guards=True,
    )
    if not check["valid"]:
        raise HTTPException(status_code=400, detail=" ".join(check["errors"]))

    levels = check["levels"]
    min_margin = check["min_margin"]
    full_notional = check["full_range_notional"]
    shortfall = check["shortfall"]
    insufficient = bool(check["insufficient_funds"])
    extra_margin = max(0.0, body.investment - min_margin)
    max_pos = body.max_position or (grid_count * body.contracts_per_grid * 2)

    if insufficient and body.queue_if_insufficient_funds:
        initial_status = "waiting_funds"
        reserved_margin = 0.0
        status_reason = f"Waiting for funds: need ${max(min_margin, body.investment):.2f}, free ${available:.2f} (shortfall ${shortfall:.2f})"
    else:
        initial_status = "waiting_trigger" if body.trigger_price else "running"
        reserved_margin = round(body.investment, 6)
        status_reason = ""

    liq = estimate_liquidation_price(
        mark_price or ((lower_price + upper_price) / 2),
        leverage,
        "long" if direction == "hedged" else direction,
        float(market.get("maintenance_margin", 0.5)),
    )

    doc: dict[str, Any] = {
        "id": bot_id,
        "bot_type": bot_type,
        "symbol": market["symbol"],
        "product_id": market["id"],
        "mode": mode,
        "testnet": testnet,
        "region": region,
        "direction": direction,
        "spacing_type": spacing_type,
        "bot_mode": body.bot_mode,
        "lower_price": lower_price,
        "upper_price": upper_price,
        "levels": levels,
        "grid_count": grid_count,
        "step_size": check["step_size"],
        "contracts_per_grid": body.contracts_per_grid,
        "leverage": leverage,
        "margin_mode": margin_mode,
        "auto_reserve": body.auto_reserve,
        "open_initial_position": body.open_initial_position,
        "orders_per_side": int(body.orders_per_side),
        "ai_monitor_enabled": bool(body.ai_monitor_enabled),
        "ai_thesis": str(body.ai_thesis or "")[:600],
        "ai_last_check_at": None,
        "ai_last_verdict": None,
        "ai_monitor_history": [],
        "slippage_pct": float(body.slippage_pct),
        "total_slippage_cost": 0.0,
        "trading_fees": 0.0,
        "funding_fees": 0.0,
        "full_range_notional": round(full_notional, 6),
        "min_required_margin": round(min_margin, 6),
        "reserved_margin": reserved_margin,
        "allocated_margin": round(min_margin, 6),
        "extra_margin": round(extra_margin, 6),
        "actual_investment": round(body.investment, 6),
        "margin_used": 0.0,
        "grid_profit": 0.0,
        "realized_pnl": 0.0,
        "unrealized_pnl": 0.0,
        "total_pnl": 0.0,
        "net_pnl": 0.0,
        "fills_count": 0,
        "restart_count": 0,
        "position_size": 0,
        "entry_price": 0.0,
        "liquidation_price": round(liq, 6) if liq else None,
        # Independent Long & Short tracking for Hedged Mode
        "long_size": 0,
        "long_entry_price": 0.0,
        "long_realized_pnl": 0.0,
        "long_unrealized_pnl": 0.0,
        "long_liq_price": None,
        "short_size": 0,
        "short_entry_price": 0.0,
        "short_realized_pnl": 0.0,
        "short_unrealized_pnl": 0.0,
        "short_liq_price": None,
        "mark_price": mark_price,
        "trigger_price": body.trigger_price,
        "stop_loss": body.stop_loss,
        "take_profit": body.take_profit,
        "max_position": max_pos,
        "max_loss_usd": body.max_loss_usd,
        "tick_size": float(market["tick_size"]),
        "contract_value": float(market["contract_value"]),
        "maker_fee": float(market["maker_fee"]),
        "taker_fee": float(market["taker_fee"]),
        "maintenance_margin": float(market.get("maintenance_margin", 0.5)),
        "status": initial_status,
        "status_reason": status_reason,
        "final_report": None,
        "cycle_reports": [],
        "pnl_settled_to_wallet": False,
        "started_at": now_iso,
        "stopped_at": None,
        "updated_at": now_iso,
    }
    await db.bots.insert_one(doc)

    placement_info: dict[str, Any] | None = None
    if initial_status == "running" and mark_price > 0:
        if mode == "paper":
            if body.direction == "hedged":
                cnt = await seed_hedged_orders(doc, mark_price)
                placement_info = {"placed": cnt, "failed": 0, "errors": [], "endpoint": "paper"}
            else:
                orders_created = await seed_bot_orders(doc, mark_price)
                placement_info = {"placed": len(orders_created), "failed": 0, "errors": [], "endpoint": "paper"}
        else:
            try:
                if body.direction == "hedged":
                    placement_info = await start_live_hedged_bot_orders(doc, mark_price)
                else:
                    placement_info = await start_live_bot_orders(doc, mark_price)
            except DeltaApiError as exc:
                await db.bots.update_one(
                    {"id": bot_id},
                    {"$set": {"status": "error", "status_reason": exc.message, "reserved_margin": 0.0, "updated_at": utcnow_iso()}},
                )
                raise HTTPException(status_code=400, detail=f"Delta rejected bot orders: {exc.message}")

            if placement_info["placed"] == 0:
                err_txt = "; ".join(placement_info["errors"]) or "No orders were accepted by Delta Exchange (check price range, balance, or post-only distance)."
                await db.bots.update_one(
                    {"id": bot_id},
                    {"$set": {"status": "error", "status_reason": err_txt, "reserved_margin": 0.0, "updated_at": utcnow_iso()}},
                )
                raise HTTPException(status_code=400, detail=f"0 orders placed on Delta: {err_txt}")

    await record_event(
        "info",
        "bot_created",
        f"Created {mode} {body.direction} ({body.bot_mode}) grid bot on {market['symbol']} [{initial_status}] placed={(placement_info or {}).get('placed', 0)}",
        bot_id=bot_id,
    )
    fresh = await db.bots.find_one({"id": bot_id})
    out = _strip_id(fresh or doc)
    out["order_placement"] = placement_info
    return out


async def _build_bulk_rwa_plan(body: BulkRwaBody) -> dict[str, Any]:
    data = await market_service.get_markets(force_refresh=False)
    rwa_markets = [m for m in data["markets"] if m["is_rwa"]]
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    mode = cfg.get("trading_mode", "paper")
    available = await get_available_balance(mode)

    bots: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    total_margin = 0.0

    for m in rwa_markets:
        sym = m["symbol"]
        mp = float(m["mark_price"] or 0.0)
        if mp <= 0:
            skipped.append({"symbol": sym, "reason": "No live mark price available"})
            continue
        if m.get("trading_status") != "operational":
            skipped.append({"symbol": sym, "reason": f"Market status is {m.get('trading_status')}"})
            continue
        lev = min(body.leverage, int(m["max_leverage"]))
        tick = float(m["tick_size"] or 0.01)
        low = snap_price(max(tick, mp * (1 - body.range_pct / 100.0)), tick)
        high = snap_price(mp * (1 + body.range_pct / 100.0), tick)
        if high <= low:
            skipped.append({"symbol": sym, "reason": "Range too narrow for market tick size"})
            continue
        levels = linspace_levels(low, high, body.grid_count, tick)
        margin_needed = calculate_required_margin(
            levels, body.contracts_per_grid, float(m["contract_value"]), lev
        )
        total_margin += margin_needed
        bots.append({
            "symbol": sym,
            "name": m["name"],
            "mark_price": mp,
            "lower_price": low,
            "upper_price": high,
            "grid_count": body.grid_count,
            "leverage": lev,
            "contracts_per_grid": body.contracts_per_grid,
            "margin_needed": round(margin_needed, 4),
        })

    return {
        "bots": bots,
        "skipped": skipped,
        "total_margin_needed": round(total_margin, 4),
        "available_balance": round(available, 4),
        "can_proceed": len(bots) > 0 and total_margin <= available,
    }


@router.post("/bots/bulk-rwa/preview")
async def bulk_rwa_preview(body: BulkRwaBody):
    return await _build_bulk_rwa_plan(body)


@router.post("/bots/bulk-rwa/create")
async def bulk_rwa_create(body: BulkRwaBody):
    plan = await _build_bulk_rwa_plan(body)
    if not plan["can_proceed"]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot proceed: need ${plan['total_margin_needed']:.2f} margin, have ${plan['available_balance']:.2f}.",
        )

    created = []
    skipped = list(plan["skipped"])
    for item in plan["bots"]:
        try:
            bot = await create_bot(
                CreateBotBody(
                    symbol=item["symbol"],
                    direction=body.direction,
                    lower_price=item["lower_price"],
                    upper_price=item["upper_price"],
                    grid_count=item["grid_count"],
                    contracts_per_grid=body.contracts_per_grid,
                    investment=max(item["margin_needed"] * 1.01, item["margin_needed"] + 0.01),
                    leverage=item["leverage"],
                    margin_mode=body.margin_mode,
                    auto_reserve=False,
                    open_initial_position=body.open_initial_position,
                    slippage_pct=body.slippage_pct,
                )
            )
            created.append(bot["id"])
        except Exception as exc:
            skipped.append({"symbol": item["symbol"], "reason": str(exc)})

    return {
        "created_count": len(created),
        "created_ids": created,
        "skipped_count": len(skipped),
        "skipped": skipped,
    }


@router.get("/bots/{bot_id}")
async def get_bot_detail(bot_id: str):
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    open_orders = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}}
    ).sort("price", -1).to_list(length=2000)
    fills = await db.fills.find({"bot_id": bot_id}).sort("timestamp", -1).to_list(length=500)
    return {
        "bot": _strip_id(bot),
        "levels": bot.get("levels", []),
        "open_orders": [_strip_id(o) for o in open_orders],
        "fills": [_strip_id(f) for f in fills],
    }


@router.post("/bots/{bot_id}/stop")
async def stop_bot(bot_id: str, body: StopBotBody):
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("status") == "stopped":
        return {"ok": True, "already_stopped": True}

    prices = await market_service.get_live_prices([bot["symbol"]])
    mp = prices.get(bot["symbol"], float(bot.get("mark_price") or 0))
    if bot.get("mode") == "paper":
        if bot.get("bot_type") == "adaptive_infinity_grid":
            await stop_adaptive_infinity_paper(bot, mark_price=mp, close_position=body.close_position, reason="manual_stop")
        elif bot.get("bot_type") == "futures_dca":
            await stop_dca_paper_bot(bot, mark_price=mp, close_position=body.close_position, reason="manual_stop")
        elif bot.get("direction") == "hedged":
            await stop_hedged_paper_bot(bot, mark_price=mp, reason="manual_stop", close_positions=body.close_position)
        else:
            await stop_paper_bot(bot, close_position=body.close_position, mark_price=mp, reason="manual_stop")
        return {"ok": True}
    else:
        if bot.get("direction") == "hedged":
            return await stop_live_hedged_bot(bot, close_position=body.close_position, reason="manual_stop")
        else:
            return await stop_live_bot(bot, close_position=body.close_position, reason="manual_stop")


class AiMonitorToggleBody(BaseModel):
    enabled: bool


@router.post("/bots/{bot_id}/reset-grid")
async def reset_bot_grid(bot_id: str):
    """Re-center and re-space an Adaptive Infinity Grid around current live market price."""
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("bot_type") != "adaptive_infinity_grid":
        raise HTTPException(status_code=400, detail="Reset Grid is supported for Hybrid Adaptive Infinity Grid bots")
    if bot.get("status") not in ("running", "paused"):
        raise HTTPException(status_code=400, detail="Bot must be running or paused to reset grid")
    prices = await market_service.get_live_prices([bot["symbol"]])
    mp = prices.get(bot["symbol"], float(bot.get("mark_price") or 0))
    c_bars = await market_service.get_candles(bot["symbol"], resolution=bot.get("volatility_interval", "1h"), lookback_hours=48)
    if bot.get("mode") == "paper":
        res = await reset_adaptive_infinity_paper(bot, mp, candles=c_bars)
    else:
        res = await reconcile_live_adaptive_shift(bot, mp, candles=c_bars, force_reset=True)
    fresh = await db.bots.find_one({"id": bot_id})
    return {"ok": True, "result": res, "bot": _strip_id(fresh or bot)}


@router.get("/bots/{bot_id}/adaptive-telemetry")
async def get_adaptive_telemetry(bot_id: str):
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    shifts = await db.grid_shifts.find({"bot_id": bot_id}, {"_id": 0}).sort("timestamp", -1).to_list(length=50)
    vols = await db.volatility_readings.find({"bot_id": bot_id}, {"_id": 0}).sort("timestamp", -1).to_list(length=60)
    return {"shifts": shifts, "volatility": vols, "risk_events": bot.get("risk_events", [])}


class BacktestBody(BaseModel):
    symbol: str = "BTCUSD"
    scenario: str = Field("historical", pattern="^(historical|uptrend|downtrend|sideways|high_volatility|crash|spike)$")
    lookback_hours: int = Field(24 * 14, ge=24, le=24 * 90)
    resolution: str = Field("1h", pattern="^(5m|15m|1h|4h|1d)$")
    investment: float = Field(1000.0, gt=0)
    leverage: int = Field(2, ge=1, le=50)
    grid_count: int = Field(20, ge=4, le=100)
    max_active_grid_levels: int = Field(24, ge=4, le=100)
    contracts_per_grid: int = Field(1, ge=1)
    atr_period: int = Field(14, ge=3, le=100)
    volatility_multiplier: float = Field(0.5, ge=0.05, le=5.0)
    min_grid_spacing_pct: float = Field(0.3, ge=0.05, le=10.0)
    max_grid_spacing_pct: float = Field(3.0, ge=0.1, le=20.0)
    shift_threshold_pct: float = Field(1.0, ge=0.1, le=20.0)


@router.post("/bots/adaptive-infinity/backtest")
async def backtest_adaptive_infinity(body: BacktestBody):
    market = await market_service.get_market(body.symbol)
    mp = float((market or {}).get("mark_price") or 100000.0)
    cv = float((market or {}).get("contract_value") or 0.001)
    tick = float((market or {}).get("tick_size") or 0.5)
    maker_fee = float((market or {}).get("maker_fee") or 0.0002)
    f_rate = float((market or {}).get("funding_rate") or 0.01)

    if body.scenario == "historical":
        candles = await market_service.get_candles(body.symbol, resolution=body.resolution, lookback_hours=body.lookback_hours)
        if len(candles) < 12:
            raise HTTPException(status_code=400, detail=f"Not enough historical candles for {body.symbol}")
    else:
        candles = generate_synthetic_candles(body.scenario, start_price=mp if mp > 0 else 100000.0, bars=240)

    return run_adaptive_infinity_backtest(
        candles=candles,
        investment=body.investment,
        leverage=body.leverage,
        grid_count=body.grid_count,
        max_active_grid_levels=body.max_active_grid_levels,
        contracts_per_grid=body.contracts_per_grid,
        contract_value=cv,
        tick_size=tick,
        maker_fee=maker_fee,
        funding_rate_8h_pct=f_rate,
        atr_period=body.atr_period,
        volatility_multiplier=body.volatility_multiplier,
        min_grid_spacing_pct=body.min_grid_spacing_pct,
        max_grid_spacing_pct=body.max_grid_spacing_pct,
        shift_threshold_pct=body.shift_threshold_pct,
        scenario_label=body.scenario,
    )


@router.post("/bots/{bot_id}/ai-monitor")
async def toggle_bot_ai_monitor(bot_id: str, body: AiMonitorToggleBody):
    """Enable/disable autonomous 30-minute AI Auto-Guard monitoring for a bot."""
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    await db.bots.update_one(
        {"id": bot_id},
        {"$set": {"ai_monitor_enabled": bool(body.enabled), "updated_at": utcnow_iso()}},
    )
    await record_event(
        "info",
        "ai_monitor_toggle",
        f"AI Auto-Guard (30m) {'ENABLED' if body.enabled else 'DISABLED'} on {bot['symbol']}",
        bot_id=bot_id,
    )
    fresh = await db.bots.find_one({"id": bot_id})
    return _strip_id(fresh or bot)


@router.post("/bots/{bot_id}/ai-check")
async def run_bot_ai_check_now(bot_id: str):
    """Run an immediate AI Auto-Guard check on a single active bot."""
    from backend.ai_monitor import check_single_bot

    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("status") not in ("running", "waiting_trigger"):
        raise HTTPException(status_code=400, detail="Bot is not active")
    verdict = await check_single_bot(bot)
    fresh = await db.bots.find_one({"id": bot_id})
    return {"verdict": verdict, "bot": _strip_id(fresh or bot)}


@router.post("/bots/{bot_id}/pause")
async def pause_bot(bot_id: str):
    """Pause order refills while keeping existing position & open orders (Spec §9 & §10)."""
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("status") != "running":
        raise HTTPException(status_code=400, detail=f"Only running bots can be paused (current: {bot.get('status')})")
    now_iso = utcnow_iso()
    await db.bots.update_one(
        {"id": bot_id},
        {"$set": {"status": "paused", "status_reason": "Paused by user", "updated_at": now_iso}},
    )
    await record_event("info", "bot_paused", f"Bot {bot['symbol']} paused", bot_id=bot_id)
    fresh = await db.bots.find_one({"id": bot_id})
    return _strip_id(fresh or bot)


@router.post("/bots/{bot_id}/resume")
async def resume_bot(bot_id: str):
    """Resume a paused bot (Spec §9 & §10)."""
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("status") != "paused":
        raise HTTPException(status_code=400, detail=f"Only paused bots can be resumed (current: {bot.get('status')})")
    now_iso = utcnow_iso()
    await db.bots.update_one(
        {"id": bot_id},
        {"$set": {"status": "running", "status_reason": "", "updated_at": now_iso}},
    )
    await record_event("info", "bot_resumed", f"Bot {bot['symbol']} resumed", bot_id=bot_id)
    fresh = await db.bots.find_one({"id": bot_id})
    return _strip_id(fresh or bot)


@router.post("/bots/{bot_id}/add-margin")
async def add_margin(bot_id: str, body: AddMarginBody):
    db = get_db()
    bot = await db.bots.find_one({"id": bot_id})
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot.get("status") not in ("running", "waiting_trigger", "paused"):
        raise HTTPException(status_code=400, detail="Can only add margin to an active bot")

    available = await get_available_balance(bot["mode"])
    if body.amount > available:
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient balance (${available:.2f} available, requested ${body.amount:.2f})",
        )

    new_extra = float(bot.get("extra_margin", 0.0)) + body.amount
    pos_size = int(bot.get("position_size", 0))
    cv = float(bot.get("contract_value", 1.0))
    ref_px = float(bot.get("entry_price") or bot.get("mark_price") or 0.0)
    new_liq = estimate_liquidation_price(
        ref_px,
        int(bot.get("leverage", 2)),
        "long" if bot.get("direction") == "hedged" else bot.get("direction", "long"),
        float(bot.get("maintenance_margin", 0.5)),
        extra_margin=new_extra,
        position_notional_qty=abs(pos_size) * cv if pos_size != 0 else 0.0,
    )
    patch: dict[str, Any] = {"updated_at": utcnow_iso()}
    if new_liq is not None:
        patch["liquidation_price"] = round(new_liq, 6)

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$inc": {
                "extra_margin": body.amount,
                "actual_investment": body.amount,
                "reserved_margin": body.amount,
            },
            "$set": patch,
        },
    )
    await record_event("info", "margin_added", f"Added ${body.amount:.2f} margin to {bot['symbol']}", bot_id=bot_id)
    fresh = await db.bots.find_one({"id": bot_id})
    return _strip_id(fresh or bot)


@router.post("/bots/stop-all")
async def stop_all_bots(body: StopBotBody):
    db = get_db()
    active = await db.bots.find(
        {"status": {"$in": ["running", "waiting_trigger", "waiting_funds", "paused"]}}
    ).to_list(length=500)
    prices = await market_service.get_live_prices([b["symbol"] for b in active]) if active else {}
    stopped = 0
    all_errors: list[str] = []
    remaining_orders_total = 0
    remaining_positions_total = 0
    for b in active:
        mp = prices.get(b["symbol"], float(b.get("mark_price") or 0))
        if b.get("status") == "waiting_funds":
            await db.bots.update_one(
                {"id": b["id"]},
                {"$set": {"status": "stopped", "status_reason": "emergency_stop_all", "stopped_at": utcnow_iso()}},
            )
        elif b.get("mode") == "paper":
            if b.get("bot_type") == "adaptive_infinity_grid":
                await stop_adaptive_infinity_paper(b, mark_price=mp, close_position=body.close_position, reason="emergency_stop_all")
            elif b.get("bot_type") == "futures_dca":
                await stop_dca_paper_bot(b, mark_price=mp, close_position=body.close_position, reason="emergency_stop_all")
            elif b.get("direction") == "hedged":
                await stop_hedged_paper_bot(b, mark_price=mp, reason="emergency_stop_all", close_positions=body.close_position)
            else:
                await stop_paper_bot(b, close_position=body.close_position, mark_price=mp, reason="emergency_stop_all")
        else:
            if b.get("direction") == "hedged":
                res = await stop_live_hedged_bot(b, close_position=body.close_position, reason="emergency_stop_all")
            else:
                res = await stop_live_bot(b, close_position=body.close_position, reason="emergency_stop_all")
            remaining_orders_total += int(res.get("remaining_orders") or 0)
            if res.get("remaining_position"):
                remaining_positions_total += abs(int(res.get("remaining_position") or 0))
            if res.get("errors"):
                all_errors.extend([f"{b['symbol']}: {e}" for e in res["errors"]])
        stopped += 1
    await record_event("critical", "stop_all", f"Emergency Stop All halted {stopped} bot(s) (remaining_orders={remaining_orders_total}, errors={len(all_errors)})")
    return {
        "ok": remaining_orders_total == 0 and remaining_positions_total == 0 and len(all_errors) == 0,
        "stopped_count": stopped,
        "remaining_orders": remaining_orders_total,
        "remaining_positions": remaining_positions_total,
        "errors": all_errors,
    }
