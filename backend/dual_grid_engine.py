import time
import uuid
from typing import Any

from backend.bot_engine import apply_fill_to_position, compute_unrealized_pnl
from backend.db import get_db, utcnow_iso
from backend.grid_math import (
    apply_slippage_price,
    calculate_full_range_cost,
    calculate_slippage_cost,
    estimate_liquidation_price,
    linspace_levels,
    make_client_order_id,
    snap_price,
)
from backend.logging_setup import errors_log, fills_log, orders_log, pnl_log
from backend.safety import get_available_balance, record_event


def make_hedge_client_order_id(bot_id: str, leg: str, level_index: int, side: str) -> str:
    """Unique client ID starting with 'g', tagged with leg ('L'/'S')."""
    base = make_client_order_id(bot_id, level_index, side)
    lg = "L" if leg.upper() == "L" else "S"
    return f"g{lg}{base[1:]}"[:32]


def compute_hedged_net_pnl(
    long_realized: float,
    short_realized: float,
    long_unrealized: float,
    short_unrealized: float,
    trading_fees: float,
    slippage_cost: float,
    funding_fees: float,
) -> float:
    """Honest Net P&L after fees, slippage, and funding (never assumes guaranteed profit)."""
    return (
        long_realized
        + short_realized
        + long_unrealized
        + short_unrealized
        - trading_fees
        - slippage_cost
        - funding_fees
    )


def compute_funding_delta(
    long_size: int,
    short_size: int,
    mark_price: float,
    contract_value: float,
    funding_rate: float,
    elapsed_seconds: float,
) -> float:
    """Accrue funding cost over elapsed_seconds relative to Delta's 8-hour (28800s) cycle.

    Positive return = net cost paid by the bot; negative = net funding received.
    Long pays funding when funding_rate > 0; Short receives when funding_rate > 0.
    """
    if elapsed_seconds <= 0 or mark_price <= 0 or funding_rate == 0:
        return 0.0
    cv = contract_value if contract_value > 0 else 1.0
    net_notional = (long_size - short_size) * mark_price * cv
    return net_notional * funding_rate * (elapsed_seconds / 28800.0)


def _build_final_report(bot: dict[str, Any], exit_price: float, reason: str) -> dict[str, Any]:
    l_r = float(bot.get("long_realized_pnl", 0.0))
    s_r = float(bot.get("short_realized_pnl", 0.0))
    l_u = float(bot.get("long_unrealized_pnl", 0.0))
    s_u = float(bot.get("short_unrealized_pnl", 0.0))
    fees = float(bot.get("trading_fees", 0.0))
    slip = float(bot.get("total_slippage_cost", 0.0))
    fund = float(bot.get("funding_fees", 0.0))
    net = compute_hedged_net_pnl(l_r, s_r, l_u, s_u, fees, slip, fund)
    return {
        "closed_at": utcnow_iso(),
        "reason": reason,
        "exit_price": exit_price,
        "lower_price": float(bot.get("lower_price", 0.0)),
        "upper_price": float(bot.get("upper_price", 0.0)),
        "grid_count": int(bot.get("grid_count", 0)),
        "bot_mode": bot.get("bot_mode", "mode_c"),
        "long_realized_pnl": round(l_r, 6),
        "short_realized_pnl": round(s_r, 6),
        "total_realized_pnl": round(l_r + s_r, 6),
        "unrealized_pnl": round(l_u + s_u, 6),
        "trading_fees": round(fees, 6),
        "slippage_cost": round(slip, 6),
        "funding_fees": round(fund, 6),
        "net_pnl": round(net, 6),
        "completed_trades": int(bot.get("fills_count", 0)),
        "restart_count": int(bot.get("restart_count", 0)),
    }


async def seed_hedged_orders(bot: dict[str, Any], mark_price: float) -> int:
    """Place BOTH Long (BUY) and Short (SELL) orders at every grid level."""
    db = get_db()
    levels: list[float] = bot["levels"]
    bot_id = bot["id"]
    symbol = bot["symbol"]
    cpg = int(bot["contracts_per_grid"])
    now_iso = utcnow_iso()

    existing_open = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}},
        {"leg": 1, "level_index": 1},
    ).to_list(length=4000)
    occupied = {(str(o.get("leg") or "L"), int(o["level_index"])) for o in existing_open}

    placed = 0
    for idx, lvl in enumerate(levels):
        # Long leg: BUY entry at each level
        if ("L", idx) not in occupied:
            cid_l = make_hedge_client_order_id(bot_id, "L", idx, "buy")
            await db.grid_orders.insert_one({
                "client_order_id": cid_l,
                "exchange_order_id": f"paper-{cid_l}",
                "bot_id": bot_id,
                "symbol": symbol,
                "leg": "L",
                "level_index": idx,
                "price": lvl,
                "side": "buy",
                "size": cpg,
                "filled_size": 0,
                "reduce_only": False,
                "post_only": True,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            occupied.add(("L", idx))
            placed += 1

        # Short leg: SELL entry at each level
        if ("S", idx) not in occupied:
            cid_s = make_hedge_client_order_id(bot_id, "S", idx, "sell")
            await db.grid_orders.insert_one({
                "client_order_id": cid_s,
                "exchange_order_id": f"paper-{cid_s}",
                "bot_id": bot_id,
                "symbol": symbol,
                "leg": "S",
                "level_index": idx,
                "price": lvl,
                "side": "sell",
                "size": cpg,
                "filled_size": 0,
                "reduce_only": False,
                "post_only": True,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            occupied.add(("S", idx))
            placed += 1

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "mark_price": mark_price,
                "last_funding_ts": time.time(),
                "status": "running",
                "updated_at": now_iso,
            }
        },
    )
    orders_log.info("[HEDGED PAPER] Seeded %d dual-side orders for %s @ %s", placed, symbol, mark_price)
    return placed


async def close_all_hedged_positions(
    bot: dict[str, Any],
    mark_price: float,
    reason: str,
) -> dict[str, Any]:
    """Cancel all pending orders and close ALL open Long and ALL open Short positions."""
    db = get_db()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    cv = float(bot.get("contract_value", 1.0))
    taker_fee = float(bot.get("taker_fee", 0.0005))
    slip_pct = float(bot.get("slippage_pct", 0.05))
    tick = float(bot.get("tick_size", 0.01))
    now_iso = utcnow_iso()

    # 1. Cancel all pending orders
    await db.grid_orders.update_many(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}},
        {"$set": {"status": "cancelled", "updated_at": now_iso}},
    )

    l_size = int(bot.get("long_size", 0))
    l_entry = float(bot.get("long_entry_price", 0.0))
    l_rpnl = float(bot.get("long_realized_pnl", 0.0))
    s_size = int(bot.get("short_size", 0))
    s_entry = float(bot.get("short_entry_price", 0.0))
    s_rpnl = float(bot.get("short_realized_pnl", 0.0))
    trading_fees = float(bot.get("trading_fees", 0.0))
    slip_total = float(bot.get("total_slippage_cost", 0.0))
    fills_count = int(bot.get("fills_count", 0))

    # 2. Close ALL Long positions (sell to close)
    if l_size > 0 and mark_price > 0:
        exec_px = apply_slippage_price(mark_price, "sell", slip_pct, tick)
        sc = calculate_slippage_cost(mark_price, exec_px, "sell", l_size, cv)
        _, _, delta = apply_fill_to_position(l_size, l_entry, "sell", exec_px, l_size, cv)
        fee = exec_px * l_size * cv * taker_fee
        l_rpnl += delta
        trading_fees += fee
        slip_total += sc
        fills_count += 1
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "leg": "L",
            "client_order_id": make_hedge_client_order_id(bot_id, "L", 998, "sell"),
            "side": "sell",
            "expected_price": mark_price,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": l_size,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "level_index": -2,
            "reason": reason,
            "timestamp": now_iso,
        })
        l_size = 0
        l_entry = 0.0

    # 3. Close ALL Short positions (buy to close)
    if s_size > 0 and mark_price > 0:
        exec_px = apply_slippage_price(mark_price, "buy", slip_pct, tick)
        sc = calculate_slippage_cost(mark_price, exec_px, "buy", s_size, cv)
        _, _, delta = apply_fill_to_position(-s_size, s_entry, "buy", exec_px, s_size, cv)
        fee = exec_px * s_size * cv * taker_fee
        s_rpnl += delta
        trading_fees += fee
        slip_total += sc
        fills_count += 1
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "leg": "S",
            "client_order_id": make_hedge_client_order_id(bot_id, "S", 998, "buy"),
            "side": "buy",
            "expected_price": mark_price,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": s_size,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "level_index": -2,
            "reason": reason,
            "timestamp": now_iso,
        })
        s_size = 0
        s_entry = 0.0

    funding_fees = float(bot.get("funding_fees", 0.0))
    net_pnl = compute_hedged_net_pnl(l_rpnl, s_rpnl, 0.0, 0.0, trading_fees, slip_total, funding_fees)

    patch = {
        "long_size": 0,
        "long_entry_price": 0.0,
        "long_realized_pnl": round(l_rpnl, 6),
        "long_unrealized_pnl": 0.0,
        "short_size": 0,
        "short_entry_price": 0.0,
        "short_realized_pnl": round(s_rpnl, 6),
        "short_unrealized_pnl": 0.0,
        "position_size": 0,
        "unrealized_pnl": 0.0,
        "realized_pnl": round(l_rpnl + s_rpnl, 6),
        "trading_fees": round(trading_fees, 6),
        "total_slippage_cost": round(slip_total, 6),
        "total_pnl": round(net_pnl, 6),
        "net_pnl": round(net_pnl, 6),
        "fills_count": fills_count,
        "mark_price": mark_price,
        "updated_at": now_iso,
    }
    await db.bots.update_one({"id": bot_id}, {"$set": patch})
    merged = dict(bot)
    merged.update(patch)
    return merged


async def stop_hedged_paper_bot(
    bot: dict[str, Any],
    mark_price: float,
    reason: str = "manual_stop",
    close_positions: bool = True,
) -> dict[str, Any]:
    db = get_db()
    now_iso = utcnow_iso()
    px = mark_price if mark_price > 0 else float(bot.get("mark_price") or 0.0)
    if close_positions:
        updated = await close_all_hedged_positions(bot, px, reason)
    else:
        await db.grid_orders.update_many(
            {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )
        updated = await db.bots.find_one({"id": bot["id"]}) or bot

    report = _build_final_report(updated, px, reason)
    # Settle net P&L back to paper wallet once
    if not bot.get("pnl_settled_to_wallet"):
        await db.paper_wallet.update_one(
            {"_id": "paper_usdt"},
            {"$inc": {"balance": float(report["net_pnl"])}, "$set": {"updated_at": now_iso}},
        )

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "status": "stopped",
                "status_reason": reason,
                "stopped_at": now_iso,
                "final_report": report,
                "pnl_settled_to_wallet": True,
                "updated_at": now_iso,
            }
        },
    )
    fills_log.info("[HEDGED PAPER] STOPPED %s reason=%s net_pnl=%.4f", bot["symbol"], reason, report["net_pnl"])
    await record_event(
        "info",
        "hedged_stopped",
        f"Hedged bot {bot['symbol']} stopped ({reason}) — Net P&L: ${report['net_pnl']:.2f}",
        bot_id=bot["id"],
        meta=report,
    )
    return report


async def _restart_hedged_grid(bot: dict[str, Any], mark_price: float, reason: str) -> None:
    """Mode B: close all positions, log cycle report, recalculate boundaries, restart fresh."""
    db = get_db()
    closed = await close_all_hedged_positions(bot, mark_price, reason)
    cycle_report = _build_final_report(closed, mark_price, reason)
    cycle_report["cycle"] = int(bot.get("restart_count", 0)) + 1

    # Preserve original relative width around latest mark_price
    old_low = float(bot["lower_price"])
    old_high = float(bot["upper_price"])
    old_mid = (old_low + old_high) / 2.0
    half_pct = ((old_high - old_low) / 2.0) / old_mid if old_mid > 0 else 0.05
    tick = float(bot.get("tick_size", 0.01))
    spacing = str(bot.get("spacing_type", "arithmetic"))
    grids = int(bot["grid_count"])
    cpg = int(bot["contracts_per_grid"])
    lev = int(bot["leverage"])
    cv = float(bot.get("contract_value", 1.0))

    new_low = snap_price(max(tick, mark_price * (1.0 - half_pct)), tick)
    new_high = snap_price(mark_price * (1.0 + half_pct), tick)
    if new_high <= new_low:
        new_high = snap_price(new_low + tick * grids, tick)

    new_levels = linspace_levels(new_low, new_high, grids, tick, spacing_type=spacing)
    cost = calculate_full_range_cost(new_levels, cpg, cv, lev, direction="hedged")
    new_min_margin = cost["min_required_margin"]

    # Check free balance (excluding this bot's previous lock by releasing first if needed)
    other_free = await get_available_balance(bot["mode"]) + float(bot.get("reserved_margin", 0.0))
    now_iso = utcnow_iso()
    restarts = int(bot.get("restart_count", 0)) + 1

    if other_free < new_min_margin:
        # Transition safely to waiting_funds — do NOT place orders!
        await db.bots.update_one(
            {"id": bot["id"]},
            {
                "$set": {
                    "lower_price": new_low,
                    "upper_price": new_high,
                    "levels": new_levels,
                    "min_required_margin": round(new_min_margin, 6),
                    "full_range_notional": round(cost["full_range_notional"], 6),
                    "reserved_margin": 0.0,
                    "restart_count": restarts,
                    "status": "waiting_funds",
                    "status_reason": f"Restart #{restarts} paused — need ${new_min_margin:.2f}, free ${other_free:.2f}",
                    "updated_at": now_iso,
                },
                "$push": {"cycle_reports": cycle_report},
            },
        )
        await record_event("warning", "waiting_funds", f"{bot['symbol']} restart #{restarts} waiting for funds (shortfall ${new_min_margin - other_free:.2f})", bot_id=bot["id"])
        return

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "lower_price": new_low,
                "upper_price": new_high,
                "levels": new_levels,
                "min_required_margin": round(new_min_margin, 6),
                "full_range_notional": round(cost["full_range_notional"], 6),
                "restart_count": restarts,
                "status_reason": f"Auto-restarted grid #{restarts} at ${mark_price:.2f}",
                "updated_at": now_iso,
            },
            "$push": {"cycle_reports": cycle_report},
        },
    )
    fresh = await db.bots.find_one({"id": bot["id"]}) or bot
    await seed_hedged_orders(fresh, mark_price)
    await record_event(
        "info",
        "grid_restarted",
        f"Mode B: {bot['symbol']} auto-restarted #{restarts} [{new_low} – {new_high}]",
        bot_id=bot["id"],
        meta=cycle_report,
    )


async def tick_hedged_paper_bot(
    bot: dict[str, Any],
    mark_price: float,
    funding_rate: float = 0.0,
) -> None:
    """Process one live price tick for a Dual-Side Hedged Grid paper bot."""
    if mark_price <= 0 or bot.get("status") != "running":
        return

    db = get_db()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    now_iso = utcnow_iso()
    now_ts = time.time()

    low = float(bot["lower_price"])
    high = float(bot["upper_price"])
    bot_mode = str(bot.get("bot_mode") or "mode_c").lower()

    # Check boundary hit for Mode A and Mode B
    hit_boundary = mark_price <= low or mark_price >= high
    if hit_boundary and bot_mode == "mode_a":
        reason = "upper_boundary" if mark_price >= high else "lower_boundary"
        await stop_hedged_paper_bot(bot, mark_price, reason=f"mode_a_{reason}", close_positions=True)
        return
    if hit_boundary and bot_mode == "mode_b":
        reason = "upper_boundary" if mark_price >= high else "lower_boundary"
        await _restart_hedged_grid(bot, mark_price, reason=f"mode_b_{reason}")
        return

    # Check optional Stop-Loss / Take-Profit
    sl = bot.get("stop_loss")
    tp = bot.get("take_profit")
    if sl and sl > 0 and mark_price <= float(sl):
        await stop_hedged_paper_bot(bot, mark_price, reason="stop_loss", close_positions=True)
        return
    if tp and tp > 0 and mark_price >= float(tp):
        await stop_hedged_paper_bot(bot, mark_price, reason="take_profit", close_positions=True)
        return

    # Accrue funding fees based on real live funding_rate
    last_f_ts = float(bot.get("last_funding_ts") or now_ts)
    elapsed = max(0.0, now_ts - last_f_ts)
    l_size = int(bot.get("long_size", 0))
    l_entry = float(bot.get("long_entry_price", 0.0))
    l_rpnl = float(bot.get("long_realized_pnl", 0.0))
    s_size = int(bot.get("short_size", 0))
    s_entry = float(bot.get("short_entry_price", 0.0))
    s_rpnl = float(bot.get("short_realized_pnl", 0.0))
    trading_fees = float(bot.get("trading_fees", 0.0))
    slip_total = float(bot.get("total_slippage_cost", 0.0))
    funding_fees = float(bot.get("funding_fees", 0.0))
    grid_profit = float(bot.get("grid_profit", 0.0))
    fills_count = int(bot.get("fills_count", 0))
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    slip_pct = float(bot.get("slippage_pct", 0.05))
    tick = float(bot.get("tick_size", 0.01))
    levels: list[float] = bot["levels"]

    if elapsed >= 5.0 and funding_rate != 0.0 and (l_size > 0 or s_size > 0):
        f_delta = compute_funding_delta(l_size, s_size, mark_price, cv, funding_rate, elapsed)
        funding_fees += f_delta
        last_f_ts = now_ts

    # Process open orders independently for Long (L) and Short (S)
    open_orders = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}}
    ).to_list(length=4000)
    occupied = {(str(o.get("leg") or "L"), int(o["level_index"])) for o in open_orders}

    any_fill = False
    for o in open_orders:
        leg = str(o.get("leg") or "L").upper()
        side = o["side"]
        o_price = float(o["price"])
        idx = int(o["level_index"])
        crossed = (side == "buy" and mark_price <= o_price) or (side == "sell" and mark_price >= o_price)
        if not crossed:
            continue

        qty = int(o["size"]) - int(o.get("filled_size", 0))
        if qty <= 0:
            continue

        # Reduce-only safety check
        if o.get("reduce_only"):
            if leg == "L" and l_size <= 0:
                await db.grid_orders.update_one({"client_order_id": o["client_order_id"]}, {"$set": {"status": "cancelled", "updated_at": now_iso}})
                occupied.discard((leg, idx))
                continue
            if leg == "S" and s_size <= 0:
                await db.grid_orders.update_one({"client_order_id": o["client_order_id"]}, {"$set": {"status": "cancelled", "updated_at": now_iso}})
                occupied.discard((leg, idx))
                continue
            qty = min(qty, l_size if leg == "L" else s_size)

        exec_px = apply_slippage_price(o_price, side, slip_pct, tick)
        sc = calculate_slippage_cost(o_price, exec_px, side, qty, cv)
        fee = exec_px * qty * cv * maker_fee
        trading_fees += fee
        slip_total += sc
        fills_count += 1
        any_fill = True

        delta_rpnl = 0.0
        if leg == "L":
            l_size, l_entry, delta_rpnl = apply_fill_to_position(l_size, l_entry, side, exec_px, qty, cv)
            l_rpnl += delta_rpnl
        else:
            s_neg, s_entry, delta_rpnl = apply_fill_to_position(-s_size, s_entry, side, exec_px, qty, cv)
            s_size = abs(s_neg)
            s_rpnl += delta_rpnl

        if delta_rpnl > 0:
            grid_profit += delta_rpnl - fee

        await db.grid_orders.update_one(
            {"client_order_id": o["client_order_id"]},
            {"$set": {"filled_size": int(o["size"]), "status": "filled", "updated_at": now_iso}},
        )
        occupied.discard((leg, idx))

        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "leg": leg,
            "client_order_id": o["client_order_id"],
            "side": side,
            "expected_price": o_price,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta_rpnl, 6),
            "level_index": idx,
            "timestamp": now_iso,
        })

        # Paired replacement order within the SAME leg (prevents duplicates!)
        if leg == "L":
            target_idx = idx + 1 if side == "buy" else idx - 1
            target_side = "sell" if side == "buy" else "buy"
            target_ro = (target_side == "sell")
        else:
            target_idx = idx - 1 if side == "sell" else idx + 1
            target_side = "buy" if side == "sell" else "sell"
            target_ro = (target_side == "buy")

        if 0 <= target_idx < len(levels) and (leg, target_idx) not in occupied:
            ncid = make_hedge_client_order_id(bot_id, leg, target_idx, target_side)
            await db.grid_orders.insert_one({
                "client_order_id": ncid,
                "exchange_order_id": f"paper-{ncid}",
                "bot_id": bot_id,
                "symbol": symbol,
                "leg": leg,
                "level_index": target_idx,
                "price": levels[target_idx],
                "side": target_side,
                "size": qty,
                "filled_size": 0,
                "reduce_only": target_ro,
                "post_only": True,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            occupied.add((leg, target_idx))

    l_upnl = compute_unrealized_pnl(l_size, l_entry, mark_price, cv) if l_size > 0 else 0.0
    s_upnl = compute_unrealized_pnl(-s_size, s_entry, mark_price, cv) if s_size > 0 else 0.0
    net_pnl = compute_hedged_net_pnl(l_rpnl, s_rpnl, l_upnl, s_upnl, trading_fees, slip_total, funding_fees)

    lev = int(bot["leverage"])
    mm = float(bot.get("maintenance_margin", 0.5))
    l_liq = estimate_liquidation_price(l_entry, lev, "long", mm) if l_size > 0 and l_entry > 0 else None
    s_liq = estimate_liquidation_price(s_entry, lev, "short", mm) if s_size > 0 and s_entry > 0 else None
    margin_used = ((l_size * l_entry + s_size * s_entry) * cv) / float(max(1, lev))

    patch = {
        "long_size": l_size,
        "long_entry_price": round(l_entry, 6),
        "long_realized_pnl": round(l_rpnl, 6),
        "long_unrealized_pnl": round(l_upnl, 6),
        "long_liq_price": round(l_liq, 6) if l_liq else None,
        "short_size": s_size,
        "short_entry_price": round(s_entry, 6),
        "short_realized_pnl": round(s_rpnl, 6),
        "short_unrealized_pnl": round(s_upnl, 6),
        "short_liq_price": round(s_liq, 6) if s_liq else None,
        "position_size": l_size - s_size,
        "realized_pnl": round(l_rpnl + s_rpnl, 6),
        "unrealized_pnl": round(l_upnl + s_upnl, 6),
        "grid_profit": round(grid_profit, 6),
        "trading_fees": round(trading_fees, 6),
        "funding_fees": round(funding_fees, 6),
        "total_slippage_cost": round(slip_total, 6),
        "total_pnl": round(net_pnl, 6),
        "net_pnl": round(net_pnl, 6),
        "margin_used": round(margin_used, 6),
        "fills_count": fills_count,
        "mark_price": mark_price,
        "last_funding_ts": last_f_ts,
        "updated_at": now_iso,
    }
    await db.bots.update_one({"id": bot_id}, {"$set": patch})

    # Per-bot Max Loss Limit check
    max_loss = bot.get("max_loss_usd")
    if max_loss and float(max_loss) > 0 and net_pnl <= -float(max_loss):
        merged = dict(bot)
        merged.update(patch)
        await stop_hedged_paper_bot(merged, mark_price, reason="max_loss_limit", close_positions=True)
        return

    if any_fill:
        pnl_log.info(
            "[HEDGED PAPER] %s L=%d(%.3f) S=%d(%.3f) fees=%.4f fund=%.4f net=%.4f",
            symbol, l_size, l_rpnl, s_size, s_rpnl, trading_fees, funding_fees, net_pnl,
        )
