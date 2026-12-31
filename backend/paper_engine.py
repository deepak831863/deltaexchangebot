import uuid
from typing import Any

from backend.bot_engine import (
    apply_fill_to_position,
    check_stop_loss_take_profit,
    compute_unrealized_pnl,
    next_order_after_fill,
    plan_initial_orders,
)
from backend.db import get_db, utcnow_iso
from backend.grid_math import (
    apply_slippage_price,
    calculate_slippage_cost,
    estimate_liquidation_price,
    make_client_order_id,
)
from backend.logging_setup import errors_log, fills_log, orders_log, pnl_log
from backend.safety import check_max_position, record_event


async def seed_bot_orders(bot: dict[str, Any], mark_price: float) -> list[dict[str, Any]]:
    """Place initial paper orders for a bot (and optional initial position)."""
    db = get_db()
    levels: list[float] = bot["levels"]
    bot_id = bot["id"]
    symbol = bot["symbol"]
    direction = bot["direction"]
    cpg = int(bot["contracts_per_grid"])
    open_init = bool(bot.get("open_initial_position", False))
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    slippage_pct = float(bot.get("slippage_pct", 0.0))
    tick_size = float(bot.get("tick_size", 0.01))
    total_slippage_cost = float(bot.get("total_slippage_cost", 0.0))

    pos_size = int(bot.get("position_size", 0))
    entry_price = float(bot.get("entry_price", 0.0))
    realized_pnl = float(bot.get("realized_pnl", 0.0))
    trading_fees = float(bot.get("trading_fees", 0.0))
    fills_count = int(bot.get("fills_count", 0))
    orders_per_side = int(bot.get("orders_per_side", 0) or 0)

    planned, init_signed_qty = plan_initial_orders(
        levels=levels,
        mark_price=mark_price,
        direction=direction,
        contracts_per_grid=cpg,
        open_initial_position=open_init,
        orders_per_side=orders_per_side,
    )

    # Avoid duplicating orders on restart
    existing_open = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}},
        {"level_index": 1},
    ).to_list(length=2000)
    occupied = {int(o["level_index"]) for o in existing_open}

    # Execute initial position fill only if starting fresh
    init_exec_price = 0.0
    init_fee_per_contract = 0.0
    if init_signed_qty != 0 and pos_size == 0 and not existing_open:
        init_side = "buy" if init_signed_qty > 0 else "sell"
        init_qty = abs(init_signed_qty)
        exec_price = apply_slippage_price(mark_price, init_side, slippage_pct, tick_size)
        slip_cost = calculate_slippage_cost(mark_price, exec_price, init_side, init_qty, cv)
        total_slippage_cost += slip_cost
        fee = exec_price * init_qty * cv * maker_fee
        init_exec_price = exec_price
        init_fee_per_contract = fee / float(max(1, init_qty))
        trading_fees += fee
        pos_size, entry_price, delta_rpnl = apply_fill_to_position(
            pos_size, entry_price, init_side, exec_price, init_qty, cv
        )
        realized_pnl += delta_rpnl - fee
        fills_count += 1
        cid = make_client_order_id(bot_id, 999, init_side)
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "exchange_fill_id": f"paper-{cid}",
            "bot_id": bot_id,
            "symbol": symbol,
            "client_order_id": cid,
            "side": init_side,
            "expected_price": mark_price,
            "price": exec_price,
            "slippage_cost": round(slip_cost, 6),
            "size": init_qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta_rpnl, 6),
            "level_index": -1,
            "timestamp": utcnow_iso(),
        })
        fills_log.info("[PAPER] INIT FILL %s %s %d @ %s (expected %s slip=%.6f) fee=%.6f", symbol, init_side, init_qty, exec_price, mark_price, slip_cost, fee)

    created_orders: list[dict[str, Any]] = []
    now_iso = utcnow_iso()
    for p in planned:
        if p.level_index in occupied:
            continue
        if not p.reduce_only and not check_max_position(pos_size, p.side, p.size, int(bot.get("max_position", 0))):
            continue
        cid = make_client_order_id(bot_id, p.level_index, p.side)
        doc = {
            "client_order_id": cid,
            "exchange_order_id": f"paper-{cid}",
            "bot_id": bot_id,
            "symbol": symbol,
            "level_index": p.level_index,
            "price": p.price,
            "side": p.side,
            "size": p.size,
            "filled_size": 0,
            "reduce_only": p.reduce_only,
            "post_only": p.post_only,
            "paired_entry_price": round(init_exec_price, 6) if (p.reduce_only and init_exec_price > 0) else None,
            "paired_entry_fee_unit": round(init_fee_per_contract, 8) if (p.reduce_only and init_exec_price > 0) else 0.0,
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        await db.grid_orders.insert_one(doc)
        occupied.add(p.level_index)
        created_orders.append(doc)
        orders_log.info("[PAPER] OPEN %s L%d %s %d @ %s cid=%s", symbol, p.level_index, p.side, p.size, p.price, cid)

    extra_m = float(bot.get("extra_margin", 0.0))
    lev = max(1, int(bot["leverage"]))
    pos_units = abs(pos_size) * cv
    margin_used = (abs(pos_size) * entry_price * cv / float(lev)) if pos_size != 0 and entry_price > 0 else 0.0
    liq = (
        estimate_liquidation_price(entry_price, lev, direction, float(bot.get("maintenance_margin", 0.5)), extra_margin=extra_m, position_notional_qty=pos_units)
        if pos_size != 0 and entry_price > 0
        else estimate_liquidation_price(mark_price, lev, direction, float(bot.get("maintenance_margin", 0.5)), extra_margin=extra_m)
    )
    upnl = compute_unrealized_pnl(pos_size, entry_price, mark_price, cv)
    total_pnl = realized_pnl + upnl

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": entry_price,
                "realized_pnl": round(realized_pnl, 6),
                "trading_fees": round(trading_fees, 6),
                "margin_used": round(margin_used, 6),
                "unrealized_pnl": round(upnl, 6),
                "total_pnl": round(total_pnl, 6),
                "total_slippage_cost": round(total_slippage_cost, 6),
                "fills_count": fills_count,
                "mark_price": mark_price,
                "liquidation_price": round(liq, 6) if liq else None,
                "status": "running",
                "updated_at": now_iso,
            }
        },
    )
    return created_orders


async def close_paper_position(bot: dict[str, Any], mark_price: float, reason: str) -> None:
    db = get_db()
    pos_size = int(bot.get("position_size", 0))
    if pos_size == 0 or mark_price <= 0:
        return
    cv = float(bot.get("contract_value", 1.0))
    taker_fee = float(bot.get("taker_fee", 0.0005))
    slippage_pct = float(bot.get("slippage_pct", 0.0))
    tick_size = float(bot.get("tick_size", 0.01))
    side = "sell" if pos_size > 0 else "buy"
    qty = abs(pos_size)
    exec_price = apply_slippage_price(mark_price, side, slippage_pct, tick_size)
    slip_cost = calculate_slippage_cost(mark_price, exec_price, side, qty, cv)
    entry = float(bot.get("entry_price", exec_price))
    _, _, rpnl = apply_fill_to_position(pos_size, entry, side, exec_price, qty, cv)
    fee = exec_price * qty * cv * taker_fee
    net_rpnl = rpnl - fee

    cid = make_client_order_id(bot["id"], 998, side)
    now_iso = utcnow_iso()
    await db.fills.insert_one({
        "id": uuid.uuid4().hex[:16],
        "bot_id": bot["id"],
        "symbol": bot["symbol"],
        "client_order_id": cid,
        "side": side,
        "expected_price": mark_price,
        "price": exec_price,
        "slippage_cost": round(slip_cost, 6),
        "size": qty,
        "fee": round(fee, 6),
        "realized_pnl": round(rpnl, 6),
        "level_index": -2,
        "reason": reason,
        "timestamp": now_iso,
    })

    new_realized = float(bot.get("realized_pnl", 0.0)) + net_rpnl
    new_fees = float(bot.get("trading_fees", 0.0)) + fee
    new_slip = float(bot.get("total_slippage_cost", 0.0)) + slip_cost
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "position_size": 0,
                "entry_price": 0.0,
                "margin_used": 0.0,
                "unrealized_pnl": 0.0,
                "realized_pnl": round(new_realized, 6),
                "trading_fees": round(new_fees, 6),
                "total_pnl": round(new_realized, 6),
                "total_slippage_cost": round(new_slip, 6),
                "fills_count": int(bot.get("fills_count", 0)) + 1,
                "updated_at": now_iso,
            }
        },
    )
    fills_log.info("[PAPER] CLOSE %s %s %d @ %s (expected %s slip=%.5f) reason=%s rpnl=%.4f", bot["symbol"], side, qty, exec_price, mark_price, slip_cost, reason, net_rpnl)


async def stop_paper_bot(bot: dict[str, Any], close_position: bool, mark_price: float, reason: str = "manual_stop") -> None:
    db = get_db()
    now_iso = utcnow_iso()
    await db.grid_orders.update_many(
        {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
        {"$set": {"status": "cancelled", "updated_at": now_iso}},
    )
    if close_position and int(bot.get("position_size", 0)) != 0:
        px = mark_price if mark_price > 0 else float(bot.get("mark_price") or bot.get("entry_price") or 0)
        if px > 0:
            await close_paper_position(bot, px, reason)

    refreshed = await db.bots.find_one({"id": bot["id"]}) or bot
    # Return realized PnL delta to paper wallet
    final_rpnl = float(refreshed.get("realized_pnl", 0.0))
    if not bot.get("pnl_settled_to_wallet"):
        await db.paper_wallet.update_one(
            {"_id": "paper_usdt"},
            {"$inc": {"balance": final_rpnl}, "$set": {"updated_at": now_iso}},
        )
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "status": "stopped",
                "status_reason": reason,
                "stopped_at": now_iso,
                "pnl_settled_to_wallet": True,
                "updated_at": now_iso,
            }
        },
    )
    orders_log.info("[PAPER] STOPPED bot=%s symbol=%s reason=%s close_pos=%s", bot["id"], bot["symbol"], reason, close_position)
    await record_event("info", "bot_stopped", f"Paper bot {bot['symbol']} stopped ({reason})", bot_id=bot["id"])


async def tick_paper_bot(bot: dict[str, Any], mark_price: float) -> None:
    """Process one live price tick for a paper bot."""
    if mark_price <= 0:
        return
    db = get_db()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    status = bot.get("status")
    now_iso = utcnow_iso()

    # Handle trigger price waiting state
    if status == "waiting_trigger":
        trig = bot.get("trigger_price")
        if trig and trig > 0:
            d = bot.get("direction", "long")
            triggered = (d == "long" and mark_price <= trig) or (d == "short" and mark_price >= trig) or (d == "neutral" and abs(mark_price - trig) / trig < 0.005)
            if triggered:
                await seed_bot_orders(bot, mark_price)
                await record_event("info", "trigger_hit", f"{symbol} hit trigger {trig}, grid activated", bot_id=bot_id)
        return

    if status != "running":
        return

    # Check SL / TP
    hit = check_stop_loss_take_profit(
        bot["direction"],
        mark_price,
        bot.get("stop_loss"),
        bot.get("take_profit"),
    )
    if hit:
        await stop_paper_bot(bot, close_position=True, mark_price=mark_price, reason=hit)
        await record_event("warning", hit, f"{symbol} triggered {hit} at {mark_price}", bot_id=bot_id)
        return

    # Check open orders crossed by mark_price
    open_orders = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}}
    ).to_list(length=2000)

    levels: list[float] = bot["levels"]
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    slippage_pct = float(bot.get("slippage_pct", 0.0))
    tick_size = float(bot.get("tick_size", 0.01))
    total_slippage_cost = float(bot.get("total_slippage_cost", 0.0))
    pos_size = int(bot.get("position_size", 0))
    entry_price = float(bot.get("entry_price", 0.0))
    realized_pnl = float(bot.get("realized_pnl", 0.0))
    grid_profit = float(bot.get("grid_profit", 0.0))
    trading_fees = float(bot.get("trading_fees", 0.0))
    fills_count = int(bot.get("fills_count", 0))
    occupied = {int(o["level_index"]) for o in open_orders}

    any_fill = False
    for o in open_orders:
        side = o["side"]
        o_price = float(o["price"])
        crossed = (side == "buy" and mark_price <= o_price) or (side == "sell" and mark_price >= o_price)
        if not crossed:
            continue

        remaining = int(o["size"]) - int(o.get("filled_size", 0))
        if remaining <= 0:
            continue

        # Reduce-only guard: skip if no opposite position to reduce
        if o.get("reduce_only"):
            if (side == "sell" and pos_size <= 0) or (side == "buy" and pos_size >= 0):
                await db.grid_orders.update_one(
                    {"client_order_id": o["client_order_id"]},
                    {"$set": {"status": "cancelled", "updated_at": now_iso}},
                )
                occupied.discard(int(o["level_index"]))
                continue
            remaining = min(remaining, abs(pos_size))

        # Resting post-only maker limit orders fill at their exact limit price (never worse).
        # Slippage only applies to market orders (initial launch position & stop/close orders).
        if o.get("post_only", True):
            exec_price = o_price
            slip_cost = 0.0
        else:
            exec_price = apply_slippage_price(o_price, side, slippage_pct, tick_size)
            slip_cost = calculate_slippage_cost(o_price, exec_price, side, remaining, cv)
        total_slippage_cost += slip_cost
        fee = exec_price * remaining * cv * maker_fee
        trading_fees += fee
        pos_size, entry_price, delta_rpnl = apply_fill_to_position(
            pos_size, entry_price, side, exec_price, remaining, cv
        )
        realized_pnl += delta_rpnl - fee

        # True Pionex Grid Pair Profit: match directly against the paired parent order!
        paired_px = o.get("paired_entry_price")
        grid_profit_delta: float | None = None
        if paired_px is not None and float(paired_px) > 0:
            p_px = float(paired_px)
            p_fee = float(o.get("paired_entry_fee_unit") or 0.0) * remaining
            gross_pair = (exec_price - p_px) * remaining * cv if side == "sell" else (p_px - exec_price) * remaining * cv
            grid_profit_delta = gross_pair - fee - p_fee
            grid_profit += grid_profit_delta

        fills_count += 1
        any_fill = True

        # Mark order filled
        await db.grid_orders.update_one(
            {"client_order_id": o["client_order_id"]},
            {
                "$set": {
                    "filled_size": int(o["size"]),
                    "status": "filled",
                    "updated_at": now_iso,
                }
            },
        )
        occupied.discard(int(o["level_index"]))

        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "client_order_id": o["client_order_id"],
            "side": side,
            "expected_price": o_price,
            "price": exec_price,
            "slippage_cost": round(slip_cost, 6),
            "size": remaining,
            "fee": round(fee, 6),
            "realized_pnl": round(delta_rpnl, 6),
            "grid_profit_delta": round(grid_profit_delta, 6) if grid_profit_delta is not None else None,
            "paired_entry_price": round(float(paired_px), 6) if paired_px is not None else None,
            "level_index": int(o["level_index"]),
            "timestamp": now_iso,
        })
        fills_log.info(
            "[PAPER] FILL %s L%d %s %d @ %s (exp %s slip=%.5f) avg_rpnl=%.5f pair_pnl=%s fee=%.5f",
            symbol, o["level_index"], side, remaining, exec_price, o_price, slip_cost, delta_rpnl,
            f"{grid_profit_delta:.5f}" if grid_profit_delta is not None else "open", fee,
        )

        # Place paired replacement order (carry paired entry price/fee if this fill OPENED a new pair)
        is_closing_pair = paired_px is not None and float(paired_px) > 0
        nxt = next_order_after_fill(
            levels=levels,
            filled_level_index=int(o["level_index"]),
            filled_side=side,
            direction=bot["direction"],
            filled_size=remaining,
            occupied_levels=occupied,
        )
        if nxt and (nxt.reduce_only or check_max_position(pos_size, nxt.side, nxt.size, int(bot.get("max_position", 0)))):
            ncid = make_client_order_id(bot_id, nxt.level_index, nxt.side)
            try:
                await db.grid_orders.insert_one({
                    "client_order_id": ncid,
                    "exchange_order_id": f"paper-{ncid}",
                    "bot_id": bot_id,
                    "symbol": symbol,
                    "level_index": nxt.level_index,
                    "price": nxt.price,
                    "side": nxt.side,
                    "size": nxt.size,
                    "filled_size": 0,
                    "reduce_only": nxt.reduce_only,
                    "post_only": nxt.post_only,
                    "paired_entry_price": None if is_closing_pair else round(exec_price, 6),
                    "paired_entry_fee_unit": 0.0 if is_closing_pair else round(fee / float(max(1, remaining)), 8),
                    "status": "open",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                })
                occupied.add(nxt.level_index)
                orders_log.info("[PAPER] REPLACE %s L%d %s %d @ %s cid=%s", symbol, nxt.level_index, nxt.side, nxt.size, nxt.price, ncid)
            except Exception as exc:
                errors_log.warning("Failed inserting replacement order for %s L%d: %s", symbol, nxt.level_index, exc)

    upnl = compute_unrealized_pnl(pos_size, entry_price, mark_price, cv)
    total_pnl = realized_pnl + upnl
    lev = max(1, int(bot["leverage"]))
    extra_m = float(bot.get("extra_margin", 0.0))
    pos_units = abs(pos_size) * cv
    margin_used = (abs(pos_size) * entry_price * cv / float(lev)) if pos_size != 0 and entry_price > 0 else 0.0
    liq = (
        estimate_liquidation_price(entry_price, lev, bot["direction"], float(bot.get("maintenance_margin", 0.5)), extra_margin=extra_m, position_notional_qty=pos_units)
        if pos_size != 0 and entry_price > 0
        else estimate_liquidation_price(mark_price, lev, bot["direction"], float(bot.get("maintenance_margin", 0.5)), extra_margin=extra_m)
    )

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": round(entry_price, 6),
                "realized_pnl": round(realized_pnl, 6),
                "grid_profit": round(grid_profit, 6),
                "trading_fees": round(trading_fees, 6),
                "margin_used": round(margin_used, 6),
                "unrealized_pnl": round(upnl, 6),
                "total_pnl": round(total_pnl, 6),
                "total_slippage_cost": round(total_slippage_cost, 6),
                "fills_count": fills_count,
                "mark_price": mark_price,
                "liquidation_price": round(liq, 6) if liq else None,
                "updated_at": now_iso,
            }
        },
    )
    if any_fill:
        pnl_log.info("[PAPER] BOT %s grid_profit=%.4f upnl=%.4f total=%.4f pos=%d", symbol, grid_profit, upnl, total_pnl, pos_size)
