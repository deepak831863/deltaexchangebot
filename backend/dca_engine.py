"""Futures DCA Bot Engine.

Enters an initial futures position (base order) and adds scaled "safety orders"
as price moves against you to lower (Long) or raise (Short) average entry,
exiting the full position on a single Take-Profit bounce.
"""

import uuid
from typing import Any

from backend.bot_engine import apply_fill_to_position, compute_unrealized_pnl
from backend.db import get_db, utcnow_iso
from backend.grid_math import (
    apply_slippage_price,
    calculate_slippage_cost,
    estimate_liquidation_price,
    make_client_order_id,
    snap_price,
)
from backend.logging_setup import errors_log, fills_log, orders_log, pnl_log
from backend.safety import record_event


def make_dca_client_order_id(bot_id: str, tag: str, side: str) -> str:
    """Unique client ID starting with 'gD' (max 32 chars) for DCA orders."""
    short = bot_id.replace("-", "")[:7]
    s = "b" if side.lower() == "buy" else "s"
    nonce = uuid.uuid4().hex[:6]
    return f"gD{short}{tag}{s}{nonce}"[:32]


def build_dca_ladder(
    entry_price: float,
    direction: str,
    base_order_size: int,
    safety_order_size: int,
    max_safety_orders: int,
    price_deviation_pct: float,
    step_scale: float,
    volume_scale: float,
    take_profit_pct: float,
    contract_value: float,
    leverage: int,
    tick_size: float = 0.01,
) -> dict[str, Any]:
    """Compute the complete scaled DCA safety order ladder & total margin required."""
    if entry_price <= 0:
        raise ValueError("entry_price must be > 0")
    d = direction.lower()
    if d not in ("long", "short"):
        raise ValueError("DCA direction must be 'long' or 'short'")
    cv = contract_value if contract_value > 0 else 1.0
    lev = max(1, int(leverage))

    orders: list[dict[str, Any]] = []
    cum_qty = max(1, int(base_order_size))
    cum_cost = entry_price * cum_qty
    prev_level_px = entry_price
    cur_step = max(0.1, float(price_deviation_pct))
    cur_vol = float(max(1, int(safety_order_size)))

    base_notional = entry_price * cum_qty * cv
    total_notional = base_notional

    for i in range(1, max(0, int(max_safety_orders)) + 1):
        # Spec §8: multiplicative step from previous level: prev * (1 - d) Long, prev * (1 + d) Short
        if d == "long":
            raw_px = max(tick_size, prev_level_px * (1.0 - cur_step / 100.0))
        else:
            raw_px = prev_level_px * (1.0 + cur_step / 100.0)
        trig_px = snap_price(raw_px, tick_size)
        prev_level_px = trig_px
        cum_dev_pct = abs(trig_px - entry_price) / entry_price * 100.0

        qty = max(1, int(round(cur_vol)))
        notional = trig_px * qty * cv
        total_notional += notional
        cum_qty += qty
        cum_cost += trig_px * qty
        new_avg = cum_cost / float(cum_qty)
        if d == "long":
            tp_px = snap_price(new_avg * (1.0 + take_profit_pct / 100.0), tick_size)
        else:
            tp_px = snap_price(max(tick_size, new_avg * (1.0 - take_profit_pct / 100.0)), tick_size)

        orders.append({
            "so_level": i,
            "deviation_pct": round(cum_dev_pct, 2),
            "trigger_price": trig_px,
            "size": qty,
            "notional": round(notional, 4),
            "cum_qty": cum_qty,
            "new_avg_entry": round(new_avg, 6),
            "tp_price": tp_px,
        })
        cur_step *= max(1.0, float(step_scale))
        cur_vol *= max(1.0, float(volume_scale))

    min_margin = total_notional / float(lev)
    base_tp = snap_price(
        entry_price * (1.0 + take_profit_pct / 100.0)
        if d == "long"
        else max(tick_size, entry_price * (1.0 - take_profit_pct / 100.0)),
        tick_size,
    )
    return {
        "base_order_size": int(base_order_size),
        "base_notional": round(base_notional, 4),
        "base_tp_price": base_tp,
        "safety_orders": orders,
        "total_contracts": cum_qty,
        "total_notional": round(total_notional, 4),
        "min_required_margin": round(min_margin, 4),
    }


async def start_dca_paper_cycle(bot: dict[str, Any], mark_price: float) -> int:
    """Open base order immediately, place scaled safety orders, and set initial TP bounce exit."""
    db = get_db()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    d = bot["direction"].lower()
    entry_side = "buy" if d == "long" else "sell"
    exit_side = "sell" if d == "long" else "buy"
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    taker_fee = float(bot.get("taker_fee", 0.0005))
    slip_pct = float(bot.get("slippage_pct", 0.05))
    tick = float(bot.get("tick_size", 0.01))
    now_iso = utcnow_iso()

    ladder = build_dca_ladder(
        entry_price=mark_price,
        direction=d,
        base_order_size=int(bot.get("base_order_size", 1)),
        safety_order_size=int(bot.get("safety_order_size", 1)),
        max_safety_orders=int(bot.get("max_safety_orders", 5)),
        price_deviation_pct=float(bot.get("price_deviation_pct", 1.5)),
        step_scale=float(bot.get("step_scale", 1.2)),
        volume_scale=float(bot.get("volume_scale", 1.5)),
        take_profit_pct=float(bot.get("take_profit_pct", 1.2)),
        contract_value=cv,
        leverage=int(bot.get("leverage", 2)),
        tick_size=tick,
    )

    # Cancel any leftover open orders from a previous cycle
    await db.grid_orders.update_many(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}},
        {"$set": {"status": "cancelled", "updated_at": now_iso}},
    )

    # 1. Fill base order
    base_qty = int(ladder["base_order_size"])
    exec_px = apply_slippage_price(mark_price, entry_side, slip_pct, tick)
    sc = calculate_slippage_cost(mark_price, exec_px, entry_side, base_qty, cv)
    fee = exec_px * base_qty * cv * taker_fee
    pos_size = base_qty if d == "long" else -base_qty
    entry_price = exec_px
    base_cid = make_dca_client_order_id(bot_id, "B0", entry_side)

    await db.fills.insert_one({
        "id": uuid.uuid4().hex[:16],
        "bot_id": bot_id,
        "symbol": symbol,
        "client_order_id": base_cid,
        "side": entry_side,
        "expected_price": mark_price,
        "price": exec_px,
        "slippage_cost": round(sc, 6),
        "size": base_qty,
        "fee": round(fee, 6),
        "realized_pnl": 0.0,
        "level_index": 0,
        "note": "DCA Base Order",
        "timestamp": now_iso,
    })

    # 2. Place scaled safety orders
    so_count = 0
    for so in ladder["safety_orders"]:
        so_cid = make_dca_client_order_id(bot_id, f"S{so['so_level']}", entry_side)
        await db.grid_orders.insert_one({
            "client_order_id": so_cid,
            "exchange_order_id": f"paper-{so_cid}",
            "bot_id": bot_id,
            "symbol": symbol,
            "level_index": int(so["so_level"]),
            "price": float(so["trigger_price"]),
            "side": entry_side,
            "size": int(so["size"]),
            "filled_size": 0,
            "reduce_only": False,
            "post_only": True,
            "order_role": "safety_order",
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        })
        so_count += 1

    # 3. Place single Take-Profit exit order for current cumulative position
    tp_pct = float(bot.get("take_profit_pct", 1.2))
    tp_px = snap_price(
        entry_price * (1.0 + tp_pct / 100.0) if d == "long" else max(tick, entry_price * (1.0 - tp_pct / 100.0)),
        tick,
    )
    tp_cid = make_dca_client_order_id(bot_id, "TP", exit_side)
    await db.grid_orders.insert_one({
        "client_order_id": tp_cid,
        "exchange_order_id": f"paper-{tp_cid}",
        "bot_id": bot_id,
        "symbol": symbol,
        "level_index": 999,
        "price": tp_px,
        "side": exit_side,
        "size": abs(pos_size),
        "filled_size": 0,
        "reduce_only": True,
        "post_only": True,
        "order_role": "take_profit",
        "status": "open",
        "created_at": now_iso,
        "updated_at": now_iso,
    })

    liq = estimate_liquidation_price(entry_price, int(bot.get("leverage", 2)), d, float(bot.get("maintenance_margin", 0.5)))
    prev_fees = float(bot.get("trading_fees", 0.0)) + fee
    prev_slip = float(bot.get("total_slippage_cost", 0.0)) + sc
    prev_rpnl = float(bot.get("realized_pnl", 0.0)) - fee
    levels_display = sorted([float(so["trigger_price"]) for so in ladder["safety_orders"]] + [entry_price, tp_px])

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "levels": levels_display,
                "lower_price": levels_display[0],
                "upper_price": levels_display[-1],
                "position_size": pos_size,
                "entry_price": round(entry_price, 6),
                "liquidation_price": round(liq, 6) if liq else None,
                "dca_tp_price": tp_px,
                "safety_orders_filled": 0,
                "trading_fees": round(prev_fees, 6),
                "total_slippage_cost": round(prev_slip, 6),
                "realized_pnl": round(prev_rpnl, 6),
                "unrealized_pnl": 0.0,
                "total_pnl": round(prev_rpnl, 6),
                "fills_count": int(bot.get("fills_count", 0)) + 1,
                "mark_price": mark_price,
                "status": "running",
                "updated_at": now_iso,
            }
        },
    )
    orders_log.info("[DCA PAPER] Cycle started %s %s base=%d @ %s, %d SOs, TP=%s", symbol, d, base_qty, exec_px, so_count, tp_px)
    return so_count + 1


async def stop_dca_paper_bot(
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

    pos_size = int(bot.get("position_size", 0))
    entry = float(bot.get("entry_price", 0.0))
    rpnl = float(bot.get("realized_pnl", 0.0))
    fees = float(bot.get("trading_fees", 0.0))
    slip = float(bot.get("total_slippage_cost", 0.0))
    fills_count = int(bot.get("fills_count", 0))

    if close_position and pos_size != 0 and mark_price > 0:
        side = "sell" if pos_size > 0 else "buy"
        qty = abs(pos_size)
        cv = float(bot.get("contract_value", 1.0))
        taker_fee = float(bot.get("taker_fee", 0.0005))
        slip_pct = float(bot.get("slippage_pct", 0.05))
        tick = float(bot.get("tick_size", 0.01))
        exec_px = apply_slippage_price(mark_price, side, slip_pct, tick)
        sc = calculate_slippage_cost(mark_price, exec_px, side, qty, cv)
        _, _, delta = apply_fill_to_position(pos_size, entry, side, exec_px, qty, cv)
        fee = exec_px * qty * cv * taker_fee
        rpnl += delta - fee
        fees += fee
        slip += sc
        fills_count += 1
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot["id"],
            "symbol": bot["symbol"],
            "client_order_id": make_dca_client_order_id(bot["id"], "CL", side),
            "side": side,
            "expected_price": mark_price,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "level_index": -2,
            "note": f"DCA Close ({reason})",
            "timestamp": now_iso,
        })
        pos_size = 0
        entry = 0.0

    if not bot.get("pnl_settled_to_wallet"):
        await db.paper_wallet.update_one(
            {"_id": "paper_usdt"},
            {"$inc": {"balance": rpnl}, "$set": {"updated_at": now_iso}},
        )

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": entry,
                "realized_pnl": round(rpnl, 6),
                "unrealized_pnl": 0.0,
                "total_pnl": round(rpnl, 6),
                "trading_fees": round(fees, 6),
                "total_slippage_cost": round(slip, 6),
                "fills_count": fills_count,
                "reserved_margin": 0.0,
                "status": "stopped",
                "status_reason": reason,
                "stopped_at": now_iso,
                "pnl_settled_to_wallet": True,
                "updated_at": now_iso,
            }
        },
    )
    await record_event("info", "dca_stopped", f"DCA bot {bot['symbol']} stopped ({reason}) P&L=${rpnl:.2f}", bot_id=bot["id"])


async def tick_dca_paper_bot(bot: dict[str, Any], mark_price: float) -> None:
    if mark_price <= 0 or bot.get("status") != "running":
        return
    db = get_db()
    bot_id = bot["id"]
    symbol = bot["symbol"]
    d = bot["direction"].lower()
    cv = float(bot.get("contract_value", 1.0))
    maker_fee = float(bot.get("maker_fee", 0.0002))
    slip_pct = float(bot.get("slippage_pct", 0.05))
    tick = float(bot.get("tick_size", 0.01))
    tp_pct = float(bot.get("take_profit_pct", 1.2))
    now_iso = utcnow_iso()

    pos_size = int(bot.get("position_size", 0))
    entry_price = float(bot.get("entry_price", 0.0))
    rpnl = float(bot.get("realized_pnl", 0.0))
    grid_profit = float(bot.get("grid_profit", 0.0))
    fees = float(bot.get("trading_fees", 0.0))
    slip = float(bot.get("total_slippage_cost", 0.0))
    fills_count = int(bot.get("fills_count", 0))
    so_filled = int(bot.get("safety_orders_filled", 0))

    # Stop-loss check (% drawdown from average entry)
    sl_pct = bot.get("stop_loss_pct")
    if sl_pct and float(sl_pct) > 0 and entry_price > 0 and pos_size != 0:
        hit_sl = (
            (d == "long" and mark_price <= entry_price * (1.0 - float(sl_pct) / 100.0))
            or (d == "short" and mark_price >= entry_price * (1.0 + float(sl_pct) / 100.0))
        )
        if hit_sl:
            await stop_dca_paper_bot(bot, mark_price, close_position=True, reason="dca_stop_loss")
            return

    open_orders = await db.grid_orders.find(
        {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}}
    ).to_list(length=200)

    # Check single Take-Profit bounce FIRST
    tp_orders = [o for o in open_orders if o.get("order_role") == "take_profit"]
    for tpo in tp_orders:
        tp_px = float(tpo["price"])
        hit_tp = (d == "long" and mark_price >= tp_px) or (d == "short" and mark_price <= tp_px)
        if hit_tp and pos_size != 0:
            side = tpo["side"]
            qty = abs(pos_size)
            exec_px = apply_slippage_price(tp_px, side, slip_pct, tick)
            sc = calculate_slippage_cost(tp_px, exec_px, side, qty, cv)
            _, _, delta = apply_fill_to_position(pos_size, entry_price, side, exec_px, qty, cv)
            fee = exec_px * qty * cv * maker_fee
            rpnl += delta - fee
            grid_profit += delta - fee
            fees += fee
            slip += sc
            fills_count += 1
            await db.grid_orders.update_many(
                {"bot_id": bot_id, "status": {"$in": ["open", "partial"]}},
                {"$set": {"status": "cancelled", "updated_at": now_iso}},
            )
            await db.grid_orders.update_one(
                {"client_order_id": tpo["client_order_id"]},
                {"$set": {"filled_size": qty, "status": "filled", "updated_at": now_iso}},
            )
            await db.fills.insert_one({
                "id": uuid.uuid4().hex[:16],
                "bot_id": bot_id,
                "symbol": symbol,
                "client_order_id": tpo["client_order_id"],
                "side": side,
                "expected_price": tp_px,
                "price": exec_px,
                "slippage_cost": round(sc, 6),
                "size": qty,
                "fee": round(fee, 6),
                "realized_pnl": round(delta, 6),
                "level_index": 999,
                "note": "DCA Take-Profit Exit",
                "timestamp": now_iso,
            })
            restarts = int(bot.get("restart_count", 0)) + 1
            await db.bots.update_one(
                {"id": bot_id},
                {
                    "$set": {
                        "position_size": 0,
                        "entry_price": 0.0,
                        "realized_pnl": round(rpnl, 6),
                        "grid_profit": round(grid_profit, 6),
                        "unrealized_pnl": 0.0,
                        "total_pnl": round(rpnl, 6),
                        "trading_fees": round(fees, 6),
                        "total_slippage_cost": round(slip, 6),
                        "fills_count": fills_count,
                        "restart_count": restarts,
                        "updated_at": now_iso,
                    }
                },
            )
            fills_log.info("[DCA PAPER] TP HIT %s cycle#%d qty=%d @ %s rpnl=%.4f", symbol, restarts, qty, exec_px, delta - fee)
            if bot.get("repeat_cycles", True):
                fresh = await db.bots.find_one({"id": bot_id}) or bot
                await start_dca_paper_cycle(fresh, mark_price)
            else:
                await stop_dca_paper_bot(await db.bots.find_one({"id": bot_id}) or bot, mark_price, close_position=False, reason="dca_take_profit_complete")
            return

    # Check Safety Orders
    so_orders = sorted(
        [o for o in open_orders if o.get("order_role") == "safety_order"],
        key=lambda x: int(x.get("level_index", 0)),
    )
    so_hit = False
    for so in so_orders:
        side = so["side"]
        px = float(so["price"])
        crossed = (side == "buy" and mark_price <= px) or (side == "sell" and mark_price >= px)
        if not crossed:
            continue
        qty = int(so["size"])
        exec_px = apply_slippage_price(px, side, slip_pct, tick)
        sc = calculate_slippage_cost(px, exec_px, side, qty, cv)
        fee = exec_px * qty * cv * maker_fee
        pos_size, entry_price, delta = apply_fill_to_position(pos_size, entry_price, side, exec_px, qty, cv)
        rpnl += delta - fee
        fees += fee
        slip += sc
        fills_count += 1
        so_filled += 1
        so_hit = True
        await db.grid_orders.update_one(
            {"client_order_id": so["client_order_id"]},
            {"$set": {"filled_size": qty, "status": "filled", "updated_at": now_iso}},
        )
        await db.fills.insert_one({
            "id": uuid.uuid4().hex[:16],
            "bot_id": bot_id,
            "symbol": symbol,
            "client_order_id": so["client_order_id"],
            "side": side,
            "expected_price": px,
            "price": exec_px,
            "slippage_cost": round(sc, 6),
            "size": qty,
            "fee": round(fee, 6),
            "realized_pnl": round(delta, 6),
            "level_index": int(so["level_index"]),
            "note": f"Safety Order #{so['level_index']}",
            "timestamp": now_iso,
        })
        fills_log.info("[DCA PAPER] SO#%d FILL %s %s %d @ %s -> new avg=%.4f", so["level_index"], symbol, side, qty, exec_px, entry_price)

    # If any Safety Order filled, replace single TP order at updated average entry!
    new_tp_px = bot.get("dca_tp_price")
    if so_hit and pos_size != 0 and entry_price > 0:
        exit_side = "sell" if d == "long" else "buy"
        new_tp_px = snap_price(
            entry_price * (1.0 + tp_pct / 100.0) if d == "long" else max(tick, entry_price * (1.0 - tp_pct / 100.0)),
            tick,
        )
        await db.grid_orders.update_many(
            {"bot_id": bot_id, "order_role": "take_profit", "status": "open"},
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )
        tp_cid = make_dca_client_order_id(bot_id, "TP", exit_side)
        await db.grid_orders.insert_one({
            "client_order_id": tp_cid,
            "exchange_order_id": f"paper-{tp_cid}",
            "bot_id": bot_id,
            "symbol": symbol,
            "level_index": 999,
            "price": new_tp_px,
            "side": exit_side,
            "size": abs(pos_size),
            "filled_size": 0,
            "reduce_only": True,
            "post_only": True,
            "order_role": "take_profit",
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    upnl = compute_unrealized_pnl(pos_size, entry_price, mark_price, cv)
    total_pnl = rpnl + upnl
    liq = estimate_liquidation_price(entry_price, int(bot.get("leverage", 2)), d, float(bot.get("maintenance_margin", 0.5))) if pos_size != 0 else None

    await db.bots.update_one(
        {"id": bot_id},
        {
            "$set": {
                "position_size": pos_size,
                "entry_price": round(entry_price, 6),
                "dca_tp_price": new_tp_px,
                "safety_orders_filled": so_filled,
                "liquidation_price": round(liq, 6) if liq else None,
                "realized_pnl": round(rpnl, 6),
                "grid_profit": round(grid_profit, 6),
                "unrealized_pnl": round(upnl, 6),
                "total_pnl": round(total_pnl, 6),
                "trading_fees": round(fees, 6),
                "total_slippage_cost": round(slip, 6),
                "fills_count": fills_count,
                "mark_price": mark_price,
                "updated_at": now_iso,
            }
        },
    )
    if so_hit:
        pnl_log.info("[DCA PAPER] %s avg=%.4f pos=%d new_tp=%s upnl=%.4f", symbol, entry_price, pos_size, new_tp_px, upnl)
