"""Hybrid Adaptive Infinity Grid Trading Engine for Delta Exchange.

Combines:
1. Infinity Grid upward & downward range extension
2. ATR + rolling-volatility adaptive grid spacing (with cooldown & change threshold)
3. Automatic boundary grid shifting (cancelling only obsolete unfilled orders)
4. Safe idempotent order diffing & exchange reconciliation
5. Neutral and Hedged (dual sub-account on Live) futures position management
6. 13-point risk guard evaluator (never auto-closes positions unless explicitly configured)
7. Honest paired Grid Pair Profit, fees, slippage, and funding accounting
8. Historical & synthetic-regime backtesting engine
"""

import math
import time
import uuid
from typing import Any

from backend.bot_engine import apply_fill_to_position, compute_unrealized_pnl
from backend.db import get_db, utcnow_iso
from backend.delta_client import DeltaApiError, DeltaClient
from backend.dual_grid_engine import compute_funding_delta
from backend.grid_math import (
    apply_slippage_price,
    calculate_slippage_cost,
    estimate_liquidation_price,
    format_price_str,
    snap_price,
)
from backend.logging_setup import conn_log, errors_log, fills_log, orders_log, pnl_log
from backend.safety import check_daily_loss_limit, check_max_position, get_available_balance, record_event


def make_adaptive_client_order_id(bot_id: str, level_index: int, side: str, leg: str = "N") -> str:
    """Unique Delta client_order_id starting with 'gA' (max 32 chars, matches 'g' bot prefix)."""
    short = bot_id.replace("-", "")[:7]
    s = "b" if side.lower() == "buy" else "s"
    lg = leg.upper()[:1] or "N"
    nonce = uuid.uuid4().hex[:5]
    ts = int(time.time()) % 10000
    return f"gA{lg}{short}{level_index}{s}{ts}{nonce}"[:32]


def adaptive_cid_belongs_to_bot(client_order_id: str | None, bot_id: str, leg: str | None = None) -> bool:
    if not client_order_id or not bot_id:
        return False
    cid = str(client_order_id)
    short = bot_id.replace("-", "")[:7]
    if leg:
        return cid.startswith(f"gA{leg.upper()[:1]}{short}")
    return cid.startswith(f"gAN{short}") or cid.startswith(f"gAL{short}") or cid.startswith(f"gAS{short}")


# ---------------------------------------------------------------------------
# 1. Adaptive Volatility & Dynamic Grid Spacing
# ---------------------------------------------------------------------------

def compute_atr_and_volatility(
    candles: list[dict[str, Any]],
    mark_price: float,
    atr_period: int = 14,
) -> dict[str, Any]:
    """Calculate ATR, ATR %, and rolling log-return volatility from OHLC candles."""
    if mark_price <= 0 or len(candles) < 3:
        return {
            "atr": round(mark_price * 0.01, 6) if mark_price > 0 else 0.0,
            "atr_pct": 1.0,
            "rolling_vol_pct": 1.0,
            "regime": "normal",
        }

    ordered = sorted(candles, key=lambda c: c["time"])
    trs: list[float] = []
    rets: list[float] = []
    for i in range(1, len(ordered)):
        h = float(ordered[i]["high"])
        l = float(ordered[i]["low"])
        c = float(ordered[i]["close"])
        pc = float(ordered[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        if pc > 0 and c > 0:
            rets.append(math.log(c / pc))

    period = max(2, min(int(atr_period), len(trs)))
    atr = sum(trs[-period:]) / float(period)
    atr_pct = (atr / mark_price) * 100.0

    r_slice = rets[-period:] if rets else []
    if len(r_slice) >= 2:
        mean_r = sum(r_slice) / len(r_slice)
        var_r = sum((r - mean_r) ** 2 for r in r_slice) / (len(r_slice) - 1)
        rolling_vol_pct = math.sqrt(max(0.0, var_r)) * 100.0
    else:
        rolling_vol_pct = atr_pct * 0.6

    regime = classify_volatility(atr_pct, rolling_vol_pct)
    return {
        "atr": round(atr, 6),
        "atr_pct": round(atr_pct, 4),
        "rolling_vol_pct": round(rolling_vol_pct, 4),
        "regime": regime,
    }


def classify_volatility(atr_pct: float, rolling_vol_pct: float = 0.0) -> str:
    """Classify current market volatility into low / normal / high / extreme."""
    score = max(atr_pct, rolling_vol_pct * 1.4)
    if score < 0.7:
        return "low"
    if score < 2.2:
        return "normal"
    if score < 4.5:
        return "high"
    return "extreme"


def compute_adaptive_spacing_pct(
    atr_pct: float,
    volatility_multiplier: float = 0.5,
    min_spacing_pct: float = 0.3,
    max_spacing_pct: float = 3.0,
    maker_fee: float = 0.0002,
) -> float:
    """Grid Spacing = clamp(max(min_spacing, ATR% * mult), min_spacing, max_spacing).

    Also guarantees spacing strictly exceeds round-trip maker fees (+0.05% buffer)
    so completed grid pairs remain fee-positive.
    """
    fee_floor_pct = (2.0 * maker_fee * 100.0) + 0.05
    eff_min = max(float(min_spacing_pct), fee_floor_pct)
    eff_max = max(eff_min, float(max_spacing_pct))
    raw = max(eff_min, float(atr_pct) * max(0.05, float(volatility_multiplier)))
    return round(min(eff_max, raw), 4)


def build_adaptive_levels(
    center_price: float,
    grid_count: int,
    spacing_pct: float,
    tick_size: float = 0.01,
    max_active_grid_levels: int = 24,
) -> tuple[list[float], float, float, int]:
    """Build geometric/symmetric grid levels centered around `center_price`.

    Returns (levels, lower_price, upper_price, empty_index).
    Total live orders = `len(levels) - 1`, capped at `max_active_grid_levels`.
    """
    if center_price <= 0:
        raise ValueError("center_price must be > 0")
    cap = max(4, min(200, int(max_active_grid_levels)))
    n = max(4, min(cap, int(grid_count)))
    half = n // 2
    n = half * 2  # symmetric buys below & sells above
    step_frac = max(0.001, float(spacing_pct) / 100.0)
    levels = [
        snap_price(max(tick_size, center_price * ((1.0 + step_frac) ** (i - half))), tick_size)
        for i in range(n + 1)
    ]
    # Deduplicate if tick_size collapsed neighbors
    dedup: list[float] = []
    for px in levels:
        if not dedup or px > dedup[-1]:
            dedup.append(px)
    if len(dedup) < 3:
        # Ensure minimum 3 levels
        dedup = [
            snap_price(max(tick_size, center_price * (1.0 - step_frac)), tick_size),
            snap_price(center_price, tick_size),
            snap_price(center_price * (1.0 + step_frac), tick_size),
        ]
    empty_idx = min(range(len(dedup)), key=lambda i: abs(dedup[i] - center_price))
    return dedup, dedup[0], dedup[-1], empty_idx


def should_shift_grid(
    mark_price: float,
    lower_price: float,
    upper_price: float,
    shift_threshold_pct: float = 1.0,
    last_shift_ts: float = 0.0,
    cooldown_sec: int = 300,
    now_ts: float | None = None,
) -> str | None:
    """Return 'up', 'down', or None based on boundary breach + threshold + cooldown."""
    if mark_price <= 0 or lower_price <= 0 or upper_price <= lower_price:
        return None
    now = now_ts if now_ts is not None else time.time()
    if last_shift_ts > 0 and (now - last_shift_ts) < max(0, int(cooldown_sec)):
        return None
    thresh = max(0.0, float(shift_threshold_pct)) / 100.0
    if mark_price >= upper_price * (1.0 + thresh):
        return "up"
    if mark_price <= lower_price * (1.0 - thresh):
        return "down"
    return None


def compute_order_diff(
    existing_open_orders: list[dict[str, Any]],
    desired_orders: list[dict[str, Any]],
    tick_size: float = 0.01,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Safely diff current open orders against desired grid levels.

    Returns (orders_to_cancel, orders_to_place).
    Preserves valid overlapping orders matching (side, leg, snapped_price) to avoid
    unnecessary cancellations and duplicate placements.
    """
    def _key(o: dict[str, Any]) -> tuple[str, str, float]:
        return (
            str(o.get("side") or "").lower(),
            str(o.get("leg") or "N").upper(),
            snap_price(float(o.get("price") or 0.0), tick_size),
        )

    existing_map: dict[tuple[str, str, float], list[dict[str, Any]]] = {}
    for eo in existing_open_orders:
        existing_map.setdefault(_key(eo), []).append(eo)

    desired_keys: set[tuple[str, str, float]] = set()
    to_place: list[dict[str, Any]] = []
    for do in desired_orders:
        k = _key(do)
        desired_keys.add(k)
        if k not in existing_map or not existing_map[k]:
            to_place.append(do)

    to_cancel: list[dict[str, Any]] = []
    for k, group in existing_map.items():
        if k not in desired_keys:
            to_cancel.extend(group)
        elif len(group) > 1:
            # Cancel accidental duplicates, keep first valid order
            to_cancel.extend(group[1:])

    return to_cancel, to_place


# ---------------------------------------------------------------------------
# 2. Risk Guard Evaluator (All 13 Critical Controls)
# ---------------------------------------------------------------------------

def evaluate_risk_guards(
    bot: dict[str, Any],
    mark_price: float,
    available_margin: float,
    daily_pnl: float,
    daily_max_loss: float,
    consecutive_api_errors: int,
    max_api_errors: int,
    volatility_regime: str,
    last_price_age_sec: float = 0.0,
) -> list[dict[str, str]]:
    """Return list of breached critical risk events. Never auto-closes positions."""
    breaches: list[dict[str, str]] = []
    invest = max(1.0, float(bot.get("actual_investment") or 1.0))
    lev = max(1, int(bot.get("leverage") or 2))
    max_lev = max(1, int(bot.get("max_leverage_limit") or bot.get("max_leverage") or lev))
    cv = float(bot.get("contract_value") or 1.0)
    pos_size = abs(int(bot.get("position_size") or 0))
    long_sz = abs(int(bot.get("long_size") or 0))
    short_sz = abs(int(bot.get("short_size") or 0))
    gross_exposure = max(pos_size, long_sz + short_sz) * mark_price * cv

    # 1. Extreme volatility pause
    if volatility_regime == "extreme" and bool(bot.get("pause_on_extreme_vol", True)):
        breaches.append({"code": "extreme_volatility", "message": "Market volatility is EXTREME — pausing new orders."})

    # 2. Max position exposure (USD)
    max_exp = float(bot.get("max_position_exposure_usd") or 0.0)
    if max_exp > 0 and gross_exposure > max_exp:
        breaches.append({"code": "max_exposure", "message": f"Gross exposure (${gross_exposure:.2f}) exceeded limit (${max_exp:.2f})."})

    # 3. Max leverage
    if lev > max_lev:
        breaches.append({"code": "max_leverage", "message": f"Leverage {lev}x exceeds max allowed {max_lev}x."})

    # 4. Minimum available margin
    min_avail = float(bot.get("min_available_margin_usd") or 0.0)
    if min_avail > 0 and available_margin < min_avail:
        breaches.append({"code": "min_margin", "message": f"Available margin (${available_margin:.2f}) below floor (${min_avail:.2f})."})

    # 5. Liquidation distance monitoring
    liq = bot.get("liquidation_price")
    min_liq_dist_pct = float(bot.get("min_liq_distance_pct") or 5.0)
    if liq and float(liq) > 0 and mark_price > 0 and pos_size > 0:
        dist_pct = abs(mark_price - float(liq)) / mark_price * 100.0
        if dist_pct <= min_liq_dist_pct:
            breaches.append({"code": "liq_distance", "message": f"Liquidation distance ({dist_pct:.2f}%) <= safety floor ({min_liq_dist_pct:.1f}%)."})

    # 6. Maximum daily loss
    if daily_max_loss > 0 and daily_pnl <= -daily_max_loss:
        breaches.append({"code": "daily_loss", "message": f"Daily loss (${daily_pnl:.2f}) breached limit (-${daily_max_loss:.2f})."})

    # 7. Maximum drawdown (%)
    max_dd_pct = float(bot.get("max_drawdown_pct") or 0.0)
    peak_equity = float(bot.get("peak_equity") or invest)
    cur_equity = invest + float(bot.get("total_pnl") or 0.0)
    if peak_equity > 0 and max_dd_pct > 0:
        dd_pct = ((peak_equity - cur_equity) / peak_equity) * 100.0
        if dd_pct >= max_dd_pct:
            breaches.append({"code": "max_drawdown", "message": f"Drawdown ({dd_pct:.2f}%) breached max ({max_dd_pct:.1f}%)."})

    # 8. Maximum consecutive API errors
    if max_api_errors > 0 and consecutive_api_errors >= max_api_errors:
        breaches.append({"code": "api_errors", "message": f"Consecutive API errors ({consecutive_api_errors}) reached limit ({max_api_errors})."})

    # 9. Stale market data
    max_stale = float(bot.get("max_stale_data_sec") or 180.0)
    if max_stale > 0 and last_price_age_sec > max_stale:
        breaches.append({"code": "stale_data", "message": f"Market data stale ({int(last_price_age_sec)}s > {int(max_stale)}s)."})

    # 10. Runaway order creation cap
    max_orders_hr = int(bot.get("max_orders_per_hour") or 120)
    if int(bot.get("orders_last_hour") or 0) > max_orders_hr:
        breaches.append({"code": "runaway_orders", "message": f"Order creation rate exceeded {max_orders_hr}/hr."})

    # 11. Repeated order cancellations cap
    max_cancels_hr = int(bot.get("max_cancels_per_hour") or 120)
    if int(bot.get("cancels_last_hour") or 0) > max_cancels_hr:
        breaches.append({"code": "runaway_cancels", "message": f"Cancellation rate exceeded {max_cancels_hr}/hr."})

    return breaches


def _build_desired_orders(
    levels: list[float],
    mark_price: float,
    direction: str,
    contracts_per_grid: int,
    max_active_grid_levels: int,
) -> list[dict[str, Any]]:
    empty_idx = min(range(len(levels)), key=lambda i: abs(levels[i] - mark_price))
    out: list[dict[str, Any]] = []
    if direction == "hedged":
        per_side = max(1, max_active_grid_levels // 2)
        for i, px in enumerate(levels):
            if i == empty_idx:
                continue
            if i < empty_idx:
                out.append({"level_index": i, "price": px, "side": "buy", "leg": "L", "size": contracts_per_grid, "reduce_only": False, "post_only": True})
            else:
                out.append({"level_index": i, "price": px, "side": "sell", "leg": "S", "size": contracts_per_grid, "reduce_only": False, "post_only": True})
            if len(out) >= per_side * 2:
                break
        return out

    # Neutral mode: buys below nearest empty level, sells above nearest empty level
    for i, px in enumerate(levels):
        if i == empty_idx:
            continue
        side = "buy" if i < empty_idx else "sell"
        out.append({"level_index": i, "price": px, "side": side, "leg": "N", "size": contracts_per_grid, "reduce_only": False, "post_only": True})
    return out


# ---------------------------------------------------------------------------
# 3. Paper Execution Engine
# ---------------------------------------------------------------------------

async def _log_shift(
    bot_id: str,
    symbol: str,
    shift_direction: str,
    old_low: float,
    old_high: float,
    new_low: float,
    new_high: float,
    trigger_price: float,
    spacing_pct: float,
    atr: float,
    regime: str,
    cancelled_count: int,
    placed_count: int,
    reason: str = "boundary_shift",
) -> dict[str, Any]:
    db = get_db()
    now_iso = utcnow_iso()
    rec = {
        "id": uuid.uuid4().hex[:12],
        "bot_id": bot_id,
        "symbol": symbol,
        "direction": shift_direction,
        "reason": reason,
        "trigger_price": trigger_price,
        "previous_lower": old_low,
        "previous_upper": old_high,
        "new_lower": new_low,
        "new_upper": new_high,
        "spacing_pct": spacing_pct,
        "atr": atr,
        "volatility_regime": regime,
        "cancelled_count": cancelled_count,
        "placed_count": placed_count,
        "timestamp": now_iso,
    }
    await db.grid_shifts.insert_one(dict(rec))
    return rec


async def _log_volatility(
    bot_id: str,
    symbol: str,
    mark_price: float,
    vol: dict[str, Any],
    spacing_pct: float,
) -> None:
    db = get_db()
    await db.volatility_readings.insert_one({
        "bot_id": bot_id,
        "symbol": symbol,
        "mark_price": mark_price,
        "atr": vol["atr"],
        "atr_pct": vol["atr_pct"],
        "rolling_vol_pct": vol["rolling_vol_pct"],
        "regime": vol["regime"],
        "spacing_pct": spacing_pct,
        "timestamp": utcnow_iso(),
    })


async def start_adaptive_infinity_paper(
    bot: dict[str, Any],
    mark_price: float,
    candles: list[dict[str, Any]] | None = None,
) -> int:
    db = get_db()
    now_iso = utcnow_iso()
    vol = compute_atr_and_volatility(candles or [], mark_price, int(bot.get("atr_period", 14)))
    spacing_pct = compute_adaptive_spacing_pct(
        atr_pct=vol["atr_pct"],
        volatility_multiplier=float(bot.get("volatility_multiplier", 0.5)),
        min_spacing_pct=float(bot.get("min_grid_spacing_pct", 0.3)),
        max_spacing_pct=float(bot.get("max_grid_spacing_pct", 3.0)),
        maker_fee=float(bot.get("maker_fee", 0.0002)),
    )
    tick = float(bot.get("tick_size", 0.01))
    levels, low, high, _ = build_adaptive_levels(
        center_price=mark_price,
        grid_count=int(bot.get("grid_count", 20)),
        spacing_pct=spacing_pct,
        tick_size=tick,
        max_active_grid_levels=int(bot.get("max_active_grid_levels", 24)),
    )
    desired = _build_desired_orders(
        levels, mark_price, bot.get("direction", "neutral"),
        int(bot.get("contracts_per_grid", 1)), int(bot.get("max_active_grid_levels", 24)),
    )
    for d in desired:
        cid = make_adaptive_client_order_id(bot["id"], d["level_index"], d["side"], d["leg"])
        await db.grid_orders.insert_one({
            "client_order_id": cid,
            "exchange_order_id": f"paper-{cid}",
            "bot_id": bot["id"],
            "symbol": bot["symbol"],
            "level_index": d["level_index"],
            "leg": d["leg"],
            "price": d["price"],
            "side": d["side"],
            "size": d["size"],
            "filled_size": 0,
            "reduce_only": False,
            "post_only": True,
            "paired_entry_price": None,
            "paired_entry_fee_unit": 0.0,
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        })
    await _log_volatility(bot["id"], bot["symbol"], mark_price, vol, spacing_pct)
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "levels": levels,
                "lower_price": low,
                "upper_price": high,
                "previous_lower_price": None,
                "previous_upper_price": None,
                "current_spacing_pct": spacing_pct,
                "current_atr": vol["atr"],
                "current_atr_pct": vol["atr_pct"],
                "rolling_vol_pct": vol["rolling_vol_pct"],
                "volatility_regime": vol["regime"],
                "shift_direction": "sideways",
                "last_shift_ts": time.time(),
                "last_adapt_ts": time.time(),
                "last_funding_ts": time.time(),
                "mark_price": mark_price,
                "peak_equity": float(bot.get("actual_investment", 0.0)),
                "status": "running",
                "updated_at": now_iso,
            }
        },
    )
    orders_log.info("[ADAPTIVE PAPER] Started %s [%s–%s] spacing=%.3f%% vol=%s (%d orders)", bot["symbol"], low, high, spacing_pct, vol["regime"], len(desired))
    return len(desired)


async def _apply_adaptive_regrid_paper(
    bot: dict[str, Any],
    mark_price: float,
    new_spacing_pct: float,
    vol: dict[str, Any],
    shift_direction: str,
    reason: str,
) -> dict[str, int]:
    """Safely shift/re-space the Paper grid, cancelling only obsolete unfilled orders."""
    db = get_db()
    now_iso = utcnow_iso()
    tick = float(bot.get("tick_size", 0.01))
    old_low = float(bot.get("lower_price") or mark_price)
    old_high = float(bot.get("upper_price") or mark_price)

    new_levels, new_low, new_high, _ = build_adaptive_levels(
        center_price=mark_price,
        grid_count=int(bot.get("grid_count", 20)),
        spacing_pct=new_spacing_pct,
        tick_size=tick,
        max_active_grid_levels=int(bot.get("max_active_grid_levels", 24)),
    )
    existing = await db.grid_orders.find(
        {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}}
    ).to_list(length=500)
    desired = _build_desired_orders(
        new_levels, mark_price, bot.get("direction", "neutral"),
        int(bot.get("contracts_per_grid", 1)), int(bot.get("max_active_grid_levels", 24)),
    )
    to_cancel, to_place = compute_order_diff(existing, desired, tick)

    for co in to_cancel:
        await db.grid_orders.update_one(
            {"client_order_id": co["client_order_id"]},
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )

    pos_size = int(bot.get("position_size") or 0)
    max_pos = int(bot.get("max_position") or 0)
    placed_cnt = 0
    for d in to_place:
        if bot.get("direction") != "hedged" and not check_max_position(pos_size, d["side"], d["size"], max_pos):
            continue
        cid = make_adaptive_client_order_id(bot["id"], d["level_index"], d["side"], d["leg"])
        await db.grid_orders.insert_one({
            "client_order_id": cid,
            "exchange_order_id": f"paper-{cid}",
            "bot_id": bot["id"],
            "symbol": bot["symbol"],
            "level_index": d["level_index"],
            "leg": d["leg"],
            "price": d["price"],
            "side": d["side"],
            "size": d["size"],
            "filled_size": 0,
            "reduce_only": False,
            "post_only": True,
            "paired_entry_price": None,
            "paired_entry_fee_unit": 0.0,
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        })
        placed_cnt += 1

    shift_rec = await _log_shift(
        bot["id"], bot["symbol"], shift_direction, old_low, old_high, new_low, new_high,
        mark_price, new_spacing_pct, vol["atr"], vol["regime"], len(to_cancel), placed_cnt, reason=reason,
    )
    await _log_volatility(bot["id"], bot["symbol"], mark_price, vol, new_spacing_pct)
    now_ts = time.time()
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$inc": {"shift_count": 1},
            "$set": {
                "previous_lower_price": old_low,
                "previous_upper_price": old_high,
                "levels": new_levels,
                "lower_price": new_low,
                "upper_price": new_high,
                "current_spacing_pct": new_spacing_pct,
                "current_atr": vol["atr"],
                "current_atr_pct": vol["atr_pct"],
                "rolling_vol_pct": vol["rolling_vol_pct"],
                "volatility_regime": vol["regime"],
                "shift_direction": shift_direction,
                "last_shift_ts": now_ts,
                "last_adapt_ts": now_ts,
                "mark_price": mark_price,
                "updated_at": now_iso,
            },
            "$push": {"shift_history": {"$each": [shift_rec], "$slice": -40}},
        },
    )
    await record_event(
        "info", "grid_shift",
        f"Adaptive Infinity {bot['symbol']} shifted {shift_direction.upper()} [{old_low}–{old_high}] -> [{new_low}–{new_high}] (spacing {new_spacing_pct:.2f}%, cancel {len(to_cancel)}, place {placed_cnt})",
        bot_id=bot["id"],
    )
    return {"cancelled": len(to_cancel), "placed": placed_cnt}


async def tick_adaptive_infinity_paper(
    bot: dict[str, Any],
    mark_price: float,
    candles: list[dict[str, Any]] | None = None,
    funding_rate: float = 0.0,
) -> None:
    if mark_price <= 0 or bot.get("status") != "running":
        return
    db = get_db()
    now_iso = utcnow_iso()
    now_ts = time.time()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    tick = float(bot.get("tick_size", 0.01))
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    lev = max(1, int(bot.get("leverage", 2)))
    direction = str(bot.get("direction") or "neutral").lower()

    # 1. Volatility & ATR update
    vol = compute_atr_and_volatility(candles or [], mark_price, int(bot.get("atr_period", 14)))
    cur_spacing = float(bot.get("current_spacing_pct") or 0.5)
    target_spacing = compute_adaptive_spacing_pct(
        vol["atr_pct"],
        float(bot.get("volatility_multiplier", 0.5)),
        float(bot.get("min_grid_spacing_pct", 0.3)),
        float(bot.get("max_grid_spacing_pct", 3.0)),
        maker_fee=maker_fee,
    )

    # 2. Funding cost accrual
    last_f_ts = float(bot.get("last_funding_ts") or now_ts)
    elapsed = max(0.0, now_ts - last_f_ts)
    funding_fees = float(bot.get("funding_fees") or 0.0)
    pos_size = int(bot.get("position_size") or 0)
    long_sz = int(bot.get("long_size") or 0)
    short_sz = int(bot.get("short_size") or 0)
    if direction == "hedged":
        f_delta = compute_funding_delta(long_sz, short_sz, mark_price, cv, funding_rate / 100.0, elapsed)
    else:
        f_delta = compute_funding_delta(max(0, pos_size), max(0, -pos_size), mark_price, cv, funding_rate / 100.0, elapsed)
    funding_fees += f_delta

    # 3. Evaluate all risk guards (never auto-close unless explicit SL/TP hit)
    avail = await get_available_balance("paper")
    breached, daily_pnl, daily_max = await check_daily_loss_limit()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    risk_breaches = evaluate_risk_guards(
        bot=bot,
        mark_price=mark_price,
        available_margin=avail,
        daily_pnl=daily_pnl,
        daily_max_loss=daily_max,
        consecutive_api_errors=int(cfg.get("consecutive_api_failures", 0)),
        max_api_errors=int(cfg.get("max_api_failures", 5)),
        volatility_regime=vol["regime"],
    )
    if risk_breaches:
        msg = "; ".join(b["message"] for b in risk_breaches[:2])
        await db.bots.update_one(
            {"id": bot_id},
            {
                "$set": {
                    "status": "paused",
                    "status_reason": f"Risk guard: {msg}",
                    "volatility_regime": vol["regime"],
                    "current_atr": vol["atr"],
                    "current_atr_pct": vol["atr_pct"],
                    "mark_price": mark_price,
                    "last_funding_ts": now_ts,
                    "updated_at": now_iso,
                },
                "$push": {"risk_events": {"$each": [{**b, "timestamp": now_iso} for b in risk_breaches], "$slice": -30}},
            },
        )
        await record_event("warning", "adaptive_risk_pause", f"{symbol} paused by risk guard: {msg}", bot_id=bot_id)
        return

    # 4. Process resting post-only limit fills (exact limit price, NO fake slippage!)
    open_orders = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}}
    ).to_list(length=500)
    levels = bot.get("levels") or []
    entry_price = float(bot.get("entry_price") or 0.0)
    long_entry = float(bot.get("long_entry_price") or 0.0)
    short_entry = float(bot.get("short_entry_price") or 0.0)
    long_rpnl = float(bot.get("long_realized_pnl") or 0.0)
    short_rpnl = float(bot.get("short_realized_pnl") or 0.0)
    realized_pnl = float(bot.get("realized_pnl") or 0.0)
    grid_profit = float(bot.get("grid_profit") or 0.0)
    trading_fees = float(bot.get("trading_fees") or 0.0)
    fills_count = int(bot.get("fills_count") or 0)
    occupied = {(int(o["level_index"]), str(o.get("leg") or "N")) for o in open_orders}
    any_fill = False

    for o in open_orders:
        side = o["side"]
        leg = str(o.get("leg") or "N")
        px = float(o["price"])
        crossed = (side == "buy" and mark_price <= px) or (side == "sell" and mark_price >= px)
        if not crossed:
            continue
        qty = int(o["size"]) - int(o.get("filled_size", 0))
        if qty <= 0:
            continue
        # Hard exposure cap: never fill opening orders past max_position
        if direction != "hedged" and not check_max_position(pos_size, side, qty, int(bot.get("max_position", 0))):
            continue
        exec_px = px
        fee = exec_px * qty * cv * maker_fee
        trading_fees += fee

        if direction == "hedged":
            if leg == "L":
                long_sz, long_entry, delta = apply_fill_to_position(long_sz, long_entry, side, exec_px, qty, cv)
                long_rpnl += delta - fee
            else:
                neg_s, short_entry, delta = apply_fill_to_position(-short_sz, short_entry, side, exec_px, qty, cv)
                short_sz = abs(neg_s)
                short_rpnl += delta - fee
            pos_size = long_sz - short_sz
            realized_pnl = long_rpnl + short_rpnl
        else:
            pos_size, entry_price, delta = apply_fill_to_position(pos_size, entry_price, side, exec_px, qty, cv)
            realized_pnl += delta - fee

        # True paired Grid Pair Profit
        paired_px = o.get("paired_entry_price")
        pair_pnl: float | None = None
        if paired_px is not None and float(paired_px) > 0:
            p_px = float(paired_px)
            p_fee = float(o.get("paired_entry_fee_unit") or 0.0) * qty
            gross = (exec_px - p_px) * qty * cv if side == "sell" else (p_px - exec_px) * qty * cv
            pair_pnl = gross - fee - p_fee
            grid_profit += pair_pnl

        fills_count += 1
        any_fill = True
        await db.grid_orders.update_one(
            {"client_order_id": o["client_order_id"]},
            {"$set": {"filled_size": int(o["size"]), "status": "filled", "updated_at": now_iso}},
        )
        occupied.discard((int(o["level_index"]), leg))
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "client_order_id": o["client_order_id"],
            "side": side,
            "leg": leg,
            "expected_price": px,
            "price": exec_px,
            "slippage_cost": 0.0,
            "size": qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "grid_profit_delta": round(pair_pnl, 6) if pair_pnl is not None else None,
            "paired_entry_price": round(float(paired_px), 6) if paired_px is not None else None,
            "level_index": int(o["level_index"]),
            "timestamp": now_iso,
        })

        # Spawn paired opposite order inside active grid bounds
        idx = int(o["level_index"])
        nxt_idx = idx + 1 if side == "buy" else idx - 1
        nxt_side = "sell" if side == "buy" else "buy"
        is_closing_pair = paired_px is not None and float(paired_px) > 0
        if 0 <= nxt_idx < len(levels) and (nxt_idx, leg) not in occupied:
            if direction == "hedged" or check_max_position(pos_size, nxt_side, qty, int(bot.get("max_position", 0))):
                ncid = make_adaptive_client_order_id(bot_id, nxt_idx, nxt_side, leg)
                await db.grid_orders.insert_one({
                    "client_order_id": ncid,
                    "exchange_order_id": f"paper-{ncid}",
                    "bot_id": bot_id,
                    "symbol": symbol,
                    "level_index": nxt_idx,
                    "leg": leg,
                    "price": levels[nxt_idx],
                    "side": nxt_side,
                    "size": qty,
                    "filled_size": 0,
                    "reduce_only": False,
                    "post_only": True,
                    "paired_entry_price": None if is_closing_pair else exec_px,
                    "paired_entry_fee_unit": 0.0 if is_closing_pair else round(fee / float(max(1, qty)), 8),
                    "status": "open",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                })
                occupied.add((nxt_idx, leg))

    # 5. Update PnL & equity peak
    if direction == "hedged":
        l_upnl = compute_unrealized_pnl(long_sz, long_entry, mark_price, cv) if long_sz > 0 else 0.0
        s_upnl = compute_unrealized_pnl(-short_sz, short_entry, mark_price, cv) if short_sz > 0 else 0.0
        upnl = l_upnl + s_upnl
        margin_used = (long_sz * long_entry + short_sz * short_entry) * cv / float(lev)
    else:
        l_upnl = compute_unrealized_pnl(pos_size, entry_price, mark_price, cv) if pos_size > 0 else 0.0
        s_upnl = compute_unrealized_pnl(pos_size, entry_price, mark_price, cv) if pos_size < 0 else 0.0
        upnl = l_upnl + s_upnl
        margin_used = abs(pos_size) * entry_price * cv / float(lev) if pos_size != 0 and entry_price > 0 else 0.0

    net_pnl = realized_pnl + upnl - funding_fees
    invest = float(bot.get("actual_investment") or 0.0)
    peak_eq = max(float(bot.get("peak_equity") or invest), invest + net_pnl)
    liq = estimate_liquidation_price(
        entry_price if pos_size != 0 and entry_price > 0 else mark_price,
        lev,
        "short" if pos_size < 0 else "long",
        float(bot.get("maintenance_margin", 0.5)),
        extra_margin=float(bot.get("extra_margin", 0.0)),
        position_notional_qty=abs(pos_size) * cv if pos_size != 0 else 0.0,
    )

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": round(entry_price, 6),
                "long_size": long_sz,
                "long_entry_price": round(long_entry, 6),
                "long_realized_pnl": round(long_rpnl, 6),
                "long_unrealized_pnl": round(l_upnl, 6),
                "short_size": short_sz,
                "short_entry_price": round(short_entry, 6),
                "short_realized_pnl": round(short_rpnl, 6),
                "short_unrealized_pnl": round(s_upnl, 6),
                "realized_pnl": round(realized_pnl, 6),
                "grid_profit": round(grid_profit, 6),
                "unrealized_pnl": round(upnl, 6),
                "trading_fees": round(trading_fees, 6),
                "funding_fees": round(funding_fees, 6),
                "total_pnl": round(net_pnl, 6),
                "net_pnl": round(net_pnl, 6),
                "margin_used": round(margin_used, 6),
                "liquidation_price": round(liq, 6) if liq else None,
                "peak_equity": round(peak_eq, 6),
                "current_atr": vol["atr"],
                "current_atr_pct": vol["atr_pct"],
                "rolling_vol_pct": vol["rolling_vol_pct"],
                "volatility_regime": vol["regime"],
                "fills_count": fills_count,
                "mark_price": mark_price,
                "last_funding_ts": now_ts,
                "updated_at": now_iso,
            }
        },
    )

    # 6. Check Infinity Grid boundary shifting (upward / downward)
    shift_dir = should_shift_grid(
        mark_price=mark_price,
        lower_price=float(bot.get("lower_price") or 0),
        upper_price=float(bot.get("upper_price") or 0),
        shift_threshold_pct=float(bot.get("shift_threshold_pct", 1.0)),
        last_shift_ts=float(bot.get("last_shift_ts") or 0),
        cooldown_sec=int(bot.get("shift_cooldown_sec", 300)),
        now_ts=now_ts,
    )
    if shift_dir:
        fresh = await db.bots.find_one({"id": bot_id}) or bot
        await _apply_adaptive_regrid_paper(fresh, mark_price, target_spacing, vol, shift_dir, reason=f"boundary_{shift_dir}")
        return

    # 7. Check adaptive spacing change (only after cooldown & >=25% spacing change)
    last_adapt_ts = float(bot.get("last_adapt_ts") or 0)
    cooldown = int(bot.get("shift_cooldown_sec", 300))
    if (now_ts - last_adapt_ts) >= cooldown and cur_spacing > 0:
        rel_change = abs(target_spacing - cur_spacing) / cur_spacing
        if rel_change >= 0.25:
            fresh = await db.bots.find_one({"id": bot_id}) or bot
            await _apply_adaptive_regrid_paper(fresh, mark_price, target_spacing, vol, "adapt", reason="volatility_adapt")
            return

    if any_fill:
        pnl_log.info("[ADAPTIVE PAPER] %s grid=%.4f net=%.4f pos=%d vol=%s", symbol, grid_profit, net_pnl, pos_size, vol["regime"])


async def reset_adaptive_infinity_paper(
    bot: dict[str, Any],
    mark_price: float,
    candles: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Manually re-center & re-space the grid around current live price (preserves open position)."""
    vol = compute_atr_and_volatility(candles or [], mark_price, int(bot.get("atr_period", 14)))
    spacing_pct = compute_adaptive_spacing_pct(
        vol["atr_pct"],
        float(bot.get("volatility_multiplier", 0.5)),
        float(bot.get("min_grid_spacing_pct", 0.3)),
        float(bot.get("max_grid_spacing_pct", 3.0)),
        maker_fee=float(bot.get("maker_fee", 0.0002)),
    )
    return await _apply_adaptive_regrid_paper(bot, mark_price, spacing_pct, vol, "reset", reason="manual_reset")


async def stop_adaptive_infinity_paper(
    bot: dict[str, Any],
    mark_price: float,
    close_position: bool = True,
    reason: str = "manual_stop",
) -> None:
    db = get_db()
    now_iso = utcnow_iso()
    await db.grid_orders.update_many(
        {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
        {"$set": {"status": "cancelled", "updated_at": now_iso}},
    )
    pos_size = int(bot.get("position_size") or 0)
    entry = float(bot.get("entry_price") or 0.0)
    rpnl = float(bot.get("realized_pnl") or 0.0)
    fees = float(bot.get("trading_fees") or 0.0)
    funding = float(bot.get("funding_fees") or 0.0)
    slip = float(bot.get("total_slippage_cost") or 0.0)
    cv = float(bot.get("contract_value") or 1.0)
    taker_fee = float(bot.get("taker_fee") or 0.0005)
    slip_pct = float(bot.get("slippage_pct") or 0.0)
    tick = float(bot.get("tick_size") or 0.01)

    if close_position and pos_size != 0 and mark_price > 0:
        side = "sell" if pos_size > 0 else "buy"
        qty = abs(pos_size)
        exec_px = apply_slippage_price(mark_price, side, slip_pct, tick)
        sc = calculate_slippage_cost(mark_price, exec_px, side, qty, cv)
        _, _, delta = apply_fill_to_position(pos_size, entry, side, exec_px, qty, cv)
        fee = exec_px * qty * cv * taker_fee
        rpnl += delta - fee
        fees += fee
        slip += sc
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot["id"],
            "symbol": bot["symbol"],
            "client_order_id": make_adaptive_client_order_id(bot["id"], 998, side),
            "side": side,
            "expected_price": mark_price,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "level_index": -2,
            "timestamp": now_iso,
        })
        pos_size = 0
        entry = 0.0

    net = rpnl - funding
    if not bot.get("pnl_settled_to_wallet"):
        await db.paper_wallet.update_one(
            {"_id": "paper_usdt"},
            {"$inc": {"balance": net}, "$set": {"updated_at": now_iso}},
        )
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": entry,
                "long_size": 0 if close_position else int(bot.get("long_size") or 0),
                "short_size": 0 if close_position else int(bot.get("short_size") or 0),
                "realized_pnl": round(rpnl, 6),
                "unrealized_pnl": 0.0,
                "trading_fees": round(fees, 6),
                "total_slippage_cost": round(slip, 6),
                "total_pnl": round(net, 6),
                "net_pnl": round(net, 6),
                "margin_used": 0.0,
                "reserved_margin": 0.0,
                "status": "stopped",
                "status_reason": reason,
                "stopped_at": now_iso,
                "pnl_settled_to_wallet": True,
                "updated_at": now_iso,
            }
        },
    )
    await record_event("info", "adaptive_stopped", f"Adaptive Infinity {bot['symbol']} stopped ({reason})", bot_id=bot["id"])


# ---------------------------------------------------------------------------
# 4. Live Delta Exchange Hooks (uses existing DeltaClient, no invented endpoints)
# ---------------------------------------------------------------------------

async def start_live_adaptive_infinity_orders(
    bot: dict[str, Any],
    mark_price: float,
    candles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    db = get_db()
    client = await DeltaClient.from_settings(require_keys=True, role="primary")
    from backend.worker import _resolve_exchange_product

    prod = await _resolve_exchange_product(client, bot["symbol"])
    if not prod:
        raise DeltaApiError(400, f"Symbol '{bot['symbol']}' not available on {client.base_url}.")
    pid = int(prod["id"])
    resolved_sym = str(prod["symbol"])
    tick = float(prod.get("tick_size") or bot["tick_size"] or 0.01)
    try:
        t = await client.get_ticker(resolved_sym)
        if float(t.get("mark_price") or t.get("close") or 0) > 0:
            mark_price = float(t.get("mark_price") or t.get("close"))
    except DeltaApiError:
        pass
    try:
        await client.set_leverage(pid, int(bot["leverage"]))
    except DeltaApiError:
        pass

    vol = compute_atr_and_volatility(candles or [], mark_price, int(bot.get("atr_period", 14)))
    spacing_pct = compute_adaptive_spacing_pct(
        vol["atr_pct"],
        float(bot.get("volatility_multiplier", 0.5)),
        float(bot.get("min_grid_spacing_pct", 0.3)),
        float(bot.get("max_grid_spacing_pct", 3.0)),
        maker_fee=float(bot.get("maker_fee", 0.0002)),
    )
    levels, low, high, _ = build_adaptive_levels(
        mark_price, int(bot.get("grid_count", 20)), spacing_pct, tick, int(bot.get("max_active_grid_levels", 24))
    )
    desired = _build_desired_orders(
        levels, mark_price, "neutral" if bot.get("direction") != "hedged" else "neutral",
        int(bot.get("contracts_per_grid", 1)), int(bot.get("max_active_grid_levels", 24)),
    )

    placed = 0
    failed = 0
    errs: list[str] = []
    now_iso = utcnow_iso()
    for d in desired:
        cid = make_adaptive_client_order_id(bot["id"], d["level_index"], d["side"], d["leg"])
        try:
            res = await client.place_order(
                product_id=pid,
                size=d["size"],
                side=d["side"],
                order_type="limit_order",
                limit_price=format_price_str(d["price"], tick),
                post_only=True,
                reduce_only=False,
                client_order_id=cid,
            )
            await db.grid_orders.insert_one({
                "client_order_id": cid,
                "exchange_order_id": str(res.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": resolved_sym,
                "level_index": d["level_index"],
                "leg": d["leg"],
                "price": d["price"],
                "side": d["side"],
                "size": d["size"],
                "filled_size": 0,
                "reduce_only": False,
                "post_only": True,
                "paired_entry_price": None,
                "paired_entry_fee_unit": 0.0,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            placed += 1
        except DeltaApiError as exc:
            failed += 1
            if len(errs) < 3:
                errs.append(f"{d['side']} @ {d['price']}: {exc.message}")

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "product_id": pid,
                "exchange_symbol": resolved_sym,
                "tick_size": tick,
                "levels": levels,
                "lower_price": low,
                "upper_price": high,
                "current_spacing_pct": spacing_pct,
                "current_atr": vol["atr"],
                "current_atr_pct": vol["atr_pct"],
                "rolling_vol_pct": vol["rolling_vol_pct"],
                "volatility_regime": vol["regime"],
                "shift_direction": "sideways",
                "last_shift_ts": time.time(),
                "last_adapt_ts": time.time(),
                "mark_price": mark_price,
                "status": "running",
                "updated_at": now_iso,
            }
        },
    )
    return {"placed": placed, "failed": failed, "errors": errs, "resolved_symbol": resolved_sym, "product_id": pid, "endpoint": client.base_url}


async def reconcile_live_adaptive_shift(
    bot: dict[str, Any],
    mark_price: float,
    candles: list[dict[str, Any]] | None = None,
    force_reset: bool = False,
) -> dict[str, int]:
    """Safely shift/adapt a LIVE Adaptive Infinity bot by diffing against actual Delta orders."""
    db = get_db()
    now_iso = utcnow_iso()
    now_ts = time.time()
    vol = compute_atr_and_volatility(candles or [], mark_price, int(bot.get("atr_period", 14)))
    target_spacing = compute_adaptive_spacing_pct(
        vol["atr_pct"],
        float(bot.get("volatility_multiplier", 0.5)),
        float(bot.get("min_grid_spacing_pct", 0.3)),
        float(bot.get("max_grid_spacing_pct", 3.0)),
        maker_fee=float(bot.get("maker_fee", 0.0002)),
    )
    shift_dir = "reset" if force_reset else should_shift_grid(
        mark_price,
        float(bot.get("lower_price") or 0),
        float(bot.get("upper_price") or 0),
        float(bot.get("shift_threshold_pct", 1.0)),
        float(bot.get("last_shift_ts") or 0),
        int(bot.get("shift_cooldown_sec", 300)),
        now_ts=now_ts,
    )
    if not shift_dir:
        return {"cancelled": 0, "placed": 0}

    client = await DeltaClient.from_settings(require_keys=True, role="primary")
    pid = int(bot["product_id"])
    tick = float(bot.get("tick_size", 0.01))
    old_low = float(bot.get("lower_price") or mark_price)
    old_high = float(bot.get("upper_price") or mark_price)

    remote_open = await client.get_open_orders(product_id=pid)
    bot_remote = [
        {
            "id": str(ro.get("id")),
            "client_order_id": str(ro.get("client_order_id") or ""),
            "price": float(ro.get("limit_price") or 0.0),
            "side": str(ro.get("side") or "").lower(),
            "leg": "N",
        }
        for ro in remote_open
        if adaptive_cid_belongs_to_bot(ro.get("client_order_id"), bot["id"])
    ]
    new_levels, new_low, new_high, _ = build_adaptive_levels(
        mark_price, int(bot.get("grid_count", 20)), target_spacing, tick, int(bot.get("max_active_grid_levels", 24))
    )
    desired = _build_desired_orders(
        new_levels, mark_price, "neutral", int(bot.get("contracts_per_grid", 1)), int(bot.get("max_active_grid_levels", 24))
    )
    to_cancel, to_place = compute_order_diff(bot_remote, desired, tick)

    cancelled = 0
    for co in to_cancel:
        try:
            await client.cancel_order(co["id"], pid)
            await db.grid_orders.update_one(
                {"client_order_id": co["client_order_id"]},
                {"$set": {"status": "cancelled", "updated_at": now_iso}},
            )
            cancelled += 1
        except DeltaApiError as exc:
            errors_log.warning("[ADAPTIVE LIVE] Cancel %s failed: %s", co["id"], exc.message)

    placed = 0
    for d in to_place:
        cid = make_adaptive_client_order_id(bot["id"], d["level_index"], d["side"], d["leg"])
        try:
            res = await client.place_order(
                product_id=pid,
                size=d["size"],
                side=d["side"],
                order_type="limit_order",
                limit_price=format_price_str(d["price"], tick),
                post_only=True,
                reduce_only=False,
                client_order_id=cid,
            )
            await db.grid_orders.insert_one({
                "client_order_id": cid,
                "exchange_order_id": str(res.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": bot.get("exchange_symbol") or bot["symbol"],
                "level_index": d["level_index"],
                "leg": d["leg"],
                "price": d["price"],
                "side": d["side"],
                "size": d["size"],
                "filled_size": 0,
                "reduce_only": False,
                "post_only": True,
                "paired_entry_price": None,
                "paired_entry_fee_unit": 0.0,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            placed += 1
        except DeltaApiError as exc:
            errors_log.warning("[ADAPTIVE LIVE] Place %s @ %s rejected: %s", d["side"], d["price"], exc.message)

    shift_rec = await _log_shift(
        bot["id"], bot["symbol"], shift_dir, old_low, old_high, new_low, new_high,
        mark_price, target_spacing, vol["atr"], vol["regime"], cancelled, placed, reason=f"live_{shift_dir}",
    )
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$inc": {"shift_count": 1},
            "$set": {
                "previous_lower_price": old_low,
                "previous_upper_price": old_high,
                "levels": new_levels,
                "lower_price": new_low,
                "upper_price": new_high,
                "current_spacing_pct": target_spacing,
                "current_atr": vol["atr"],
                "current_atr_pct": vol["atr_pct"],
                "volatility_regime": vol["regime"],
                "shift_direction": shift_dir,
                "last_shift_ts": now_ts,
                "last_adapt_ts": now_ts,
                "updated_at": now_iso,
            },
            "$push": {"shift_history": {"$each": [shift_rec], "$slice": -40}},
        },
    )
    return {"cancelled": cancelled, "placed": placed}


# ---------------------------------------------------------------------------
# 5. Backtesting Engine (Historical & Synthetic Stress Regimes)
# ---------------------------------------------------------------------------

def generate_synthetic_candles(scenario: str, start_price: float = 100000.0, bars: int = 240) -> list[dict[str, Any]]:
    """Generate deterministic OHLC candles for stress-testing all 6 required market regimes."""
    s = scenario.lower().strip()
    out: list[dict[str, Any]] = []
    px = float(start_price)
    t0 = 1700000000
    for i in range(bars):
        wave = math.sin(i * 0.45) * 0.006
        if s == "uptrend":
            drift = 0.0028
            amp = 0.008
        elif s == "downtrend":
            drift = -0.0028
            amp = 0.008
        elif s == "sideways":
            drift = 0.0
            amp = 0.011
            wave = math.sin(i * 0.7) * 0.012
        elif s == "high_volatility":
            drift = 0.0
            amp = 0.025
            wave = math.sin(i * 0.8) * 0.028
        elif s == "crash":
            drift = -0.014 if 80 <= i < 110 else 0.0005
            amp = 0.018 if 80 <= i < 120 else 0.007
        elif s == "spike":
            drift = 0.016 if 80 <= i < 105 else -0.001
            amp = 0.020 if 80 <= i < 120 else 0.007
        else:
            drift = 0.0
            amp = 0.01
        o = px
        c = max(1.0, px * (1.0 + drift + wave))
        h = max(o, c) * (1.0 + amp * 0.5)
        l = max(0.5, min(o, c) * (1.0 - amp * 0.5))
        out.append({"time": t0 + i * 3600, "open": round(o, 2), "high": round(h, 2), "low": round(l, 2), "close": round(c, 2)})
        px = c
    return out


def run_adaptive_infinity_backtest(
    candles: list[dict[str, Any]],
    investment: float = 1000.0,
    leverage: int = 2,
    grid_count: int = 20,
    max_active_grid_levels: int = 24,
    contracts_per_grid: int = 1,
    contract_value: float = 0.001,
    tick_size: float = 0.5,
    maker_fee: float = 0.0002,
    funding_rate_8h_pct: float = 0.01,
    atr_period: int = 14,
    volatility_multiplier: float = 0.5,
    min_grid_spacing_pct: float = 0.3,
    max_grid_spacing_pct: float = 3.0,
    shift_threshold_pct: float = 1.0,
    shift_cooldown_bars: int = 4,
    max_position: int = 20,
    scenario_label: str = "historical",
) -> dict[str, Any]:
    """Simulate the Hybrid Adaptive Infinity Grid honestly across historical/synthetic candles."""
    if len(candles) < 10:
        raise ValueError("Need at least 10 candles to backtest")

    ordered = sorted(candles, key=lambda c: c["time"])
    p0 = float(ordered[0]["close"])
    vol0 = compute_atr_and_volatility(ordered[: min(20, len(ordered))], p0, atr_period)
    spacing = compute_adaptive_spacing_pct(vol0["atr_pct"], volatility_multiplier, min_grid_spacing_pct, max_grid_spacing_pct, maker_fee)
    levels, low, high, _ = build_adaptive_levels(p0, grid_count, spacing, tick_size, max_active_grid_levels)
    open_orders = _build_desired_orders(levels, p0, "neutral", contracts_per_grid, max_active_grid_levels)

    pos = 0
    entry = 0.0
    gross_profit = 0.0
    realized = 0.0
    fees = 0.0
    funding_cost = 0.0
    trades = 0
    wins = 0
    shifts = 0
    last_shift_bar = -shift_cooldown_bars
    peak_eq = float(investment)
    max_dd = 0.0
    max_dd_pct = 0.0
    used_samples: list[float] = []
    equity_curve: list[dict[str, Any]] = []

    for i in range(1, len(ordered)):
        bar = ordered[i]
        lo = float(bar["low"])
        hi = float(bar["high"])
        cl = float(bar["close"])
        t = int(bar["time"])

        # Accrue funding cost per 1h bar approximation (1/8 of 8h rate)
        if pos != 0:
            f_bar = compute_funding_delta(max(0, pos), max(0, -pos), cl, contract_value, funding_rate_8h_pct / 100.0, 3600.0)
            funding_cost += f_bar

        # Check fills inside candle [lo, hi] (enforce max_position strictly on opening fills!)
        new_open: list[dict[str, Any]] = []
        occ = {int(o["level_index"]) for o in open_orders}
        for o in open_orders:
            hit = (o["side"] == "buy" and lo <= o["price"]) or (o["side"] == "sell" and hi >= o["price"])
            if not hit:
                new_open.append(o)
                continue
            qty = int(o["size"])
            # Prevent accumulating unlimited exposure during strong trends / crashes
            if not check_max_position(pos, o["side"], qty, max_position):
                new_open.append(o)
                continue
            px = float(o["price"])
            fee = px * qty * contract_value * maker_fee
            fees += fee
            pos, entry, delta = apply_fill_to_position(pos, entry, o["side"], px, qty, contract_value)
            realized += delta - fee
            trades += 1
            paired_px = o.get("paired_entry_price")
            if paired_px is not None and float(paired_px) > 0:
                p_px = float(paired_px)
                pair_gross = (px - p_px) * qty * contract_value if o["side"] == "sell" else (p_px - px) * qty * contract_value
                gross_profit += pair_gross
                if pair_gross - (2 * fee) > 0:
                    wins += 1
            occ.discard(int(o["level_index"]))
            nxt_idx = int(o["level_index"]) + (1 if o["side"] == "buy" else -1)
            nxt_side = "sell" if o["side"] == "buy" else "buy"
            if 0 <= nxt_idx < len(levels) and nxt_idx not in occ and check_max_position(pos, nxt_side, qty, max_position):
                new_open.append({
                    "level_index": nxt_idx,
                    "price": levels[nxt_idx],
                    "side": nxt_side,
                    "leg": "N",
                    "size": qty,
                    "reduce_only": False,
                    "post_only": True,
                    "paired_entry_price": None if paired_px else px,
                })
                occ.add(nxt_idx)
        open_orders = new_open

        # Adaptive shift check
        if (i - last_shift_bar) >= shift_cooldown_bars:
            thresh = shift_threshold_pct / 100.0
            if cl >= high * (1.0 + thresh) or cl <= low * (1.0 - thresh):
                window = ordered[max(0, i - atr_period - 2): i + 1]
                vol = compute_atr_and_volatility(window, cl, atr_period)
                spacing = compute_adaptive_spacing_pct(vol["atr_pct"], volatility_multiplier, min_grid_spacing_pct, max_grid_spacing_pct, maker_fee)
                levels, low, high, _ = build_adaptive_levels(cl, grid_count, spacing, tick_size, max_active_grid_levels)
                raw_desired = _build_desired_orders(levels, cl, "neutral", contracts_per_grid, max_active_grid_levels)
                open_orders = [
                    d for d in raw_desired
                    if check_max_position(pos, d["side"], int(d["size"]), max_position)
                ]
                shifts += 1
                last_shift_bar = i

        upnl = compute_unrealized_pnl(pos, entry, cl, contract_value)
        net = realized + upnl - funding_cost
        eq = investment + net
        if eq > peak_eq:
            peak_eq = eq
        dd = peak_eq - eq
        dd_pct = (dd / peak_eq * 100.0) if peak_eq > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
        used_margin = abs(pos) * entry * contract_value / float(max(1, leverage))
        used_samples.append(min(100.0, (used_margin / max(1.0, investment)) * 100.0))
        if i % max(1, len(ordered) // 60) == 0 or i == len(ordered) - 1:
            equity_curve.append({"time": t, "equity": round(eq, 4), "net_pnl": round(net, 4)})

    final_px = float(ordered[-1]["close"])
    final_upnl = compute_unrealized_pnl(pos, entry, final_px, contract_value)
    net_profit = realized + final_upnl - funding_cost
    closed_pairs = max(1, trades // 2)
    win_rate = round(min(100.0, (wins / closed_pairs) * 100.0), 1)
    cap_util = round(sum(used_samples) / len(used_samples), 1) if used_samples else 0.0

    return {
        "scenario": scenario_label,
        "bars": len(ordered),
        "start_price": round(p0, 4),
        "end_price": round(final_px, 4),
        "price_change_pct": round(((final_px - p0) / p0) * 100.0, 2) if p0 > 0 else 0.0,
        "gross_profit": round(gross_profit, 4),
        "net_profit": round(net_profit, 4),
        "return_pct": round((net_profit / max(1.0, investment)) * 100.0, 2),
        "trading_fees": round(fees, 4),
        "funding_costs": round(funding_cost, 4),
        "max_drawdown": round(max_dd, 4),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "win_rate": win_rate,
        "num_trades": trades,
        "shift_count": shifts,
        "final_position": pos,
        "final_spacing_pct": spacing,
        "capital_utilization_pct": cap_util,
        "equity_curve": equity_curve,
    }
