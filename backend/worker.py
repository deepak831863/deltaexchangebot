import asyncio
import time
import uuid
from typing import Any

from backend.bot_engine import (
    apply_fill_to_position,
    check_stop_loss_take_profit,
    compute_unrealized_pnl,
    next_order_after_fill,
    plan_initial_orders,
)
from backend.config import env_profile_key, resolve_delta_endpoints
from backend.db import get_db, utcnow_iso
from backend.delta_client import DeltaApiError, DeltaClient
from backend.delta_ws import DeltaWebSocketClient
from backend.grid_math import (
    apply_slippage_price,
    client_order_id_belongs_to_bot,
    estimate_liquidation_price,
    format_price_str,
    is_bot_client_order_id,
    make_client_order_id,
)
from backend.logging_setup import conn_log, errors_log, fills_log, orders_log, pnl_log
from backend.adaptive_infinity_engine import (
    reconcile_live_adaptive_shift,
    start_adaptive_infinity_paper,
    start_live_adaptive_infinity_orders,
    stop_adaptive_infinity_paper,
    tick_adaptive_infinity_paper,
)
from backend.dca_engine import (
    build_dca_ladder,
    make_dca_client_order_id,
    start_dca_paper_cycle,
    stop_dca_paper_bot,
    tick_dca_paper_bot,
)
from backend.dual_grid_engine import (
    compute_hedged_net_pnl,
    make_hedge_client_order_id,
    seed_hedged_orders,
    stop_hedged_paper_bot,
    tick_hedged_paper_bot,
    _build_final_report,
)
from backend.live_prices import live_price_hub
from backend.market_service import market_service
from backend.paper_engine import seed_bot_orders, stop_paper_bot, tick_paper_bot
from backend.safety import check_daily_loss_limit, check_max_position, get_available_balance, is_trading_paused, record_event
from backend.security import decrypt_secret


class BotWorker:
    """24/7 background worker driving Paper bots and Live/Testnet bots."""

    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._ws: DeltaWebSocketClient | None = None
        self._ws_key: str = ""
        self._last_reconcile = 0.0
        self._last_snapshot = 0.0
        self._did_restart_repair = False
        self.ws_status = "Live stream idle (no live bots)"

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._main_loop())
        conn_log.info("BotWorker started")

    async def shutdown(self) -> None:
        """Stop background tasks cleanly. NEVER cancel live exchange orders on Ctrl+C."""
        self._stop.set()
        if self._ws:
            await self._ws.stop()
            self._ws = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        conn_log.info("BotWorker stopped cleanly; live exchange orders left active")

    async def _ensure_ws(self, live_bots: list[dict[str, Any]]) -> None:
        if not live_bots:
            if self._ws:
                await self._ws.stop()
                self._ws = None
                self._ws_key = ""
            self.ws_status = "Live stream idle (no live bots)"
            return

        db = get_db()
        cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
        region = cfg.get("region", "india")
        testnet = bool(cfg.get("testnet", True))
        profile = env_profile_key(region, testnet)
        prof_data = (cfg.get("key_profiles") or {}).get(profile) or {}
        key_enc = prof_data.get("api_key_enc") or ""
        sec_enc = prof_data.get("api_secret_enc") or ""
        masked = prof_data.get("api_key_masked") or ""
        if (not key_enc or not sec_enc) and not prof_data and cfg.get("api_key_enc") and cfg.get("api_secret_enc"):
            if cfg.get("legacy_key_profile", "india_live") == profile:
                key_enc = cfg["api_key_enc"]
                sec_enc = cfg["api_secret_enc"]
                masked = cfg.get("api_key_masked", "")
        if not key_enc or not sec_enc:
            self.ws_status = "Live stream idle (no API keys)"
            return

        ep = resolve_delta_endpoints(region, testnet)
        ws_key = f"{ep['ws']}|{masked}"
        if self._ws and self._ws_key == ws_key:
            self.ws_status = self._ws.status_text
            return

        if self._ws:
            await self._ws.stop()

        api_key = decrypt_secret(key_enc)
        api_secret = decrypt_secret(sec_enc)
        self._ws = DeltaWebSocketClient(
            ws_url=ep["ws"],
            api_key=api_key,
            api_secret=api_secret,
            on_event=self._handle_ws_event,
        )
        self._ws_key = ws_key
        self._ws.start()
        self.ws_status = self._ws.status_text

    async def _handle_ws_event(self, msg: dict[str, Any]) -> None:
        msg_type = str(msg.get("type") or "")
        if msg_type == "orders":
            order = msg.get("order") or msg
            cid = str(order.get("client_order_id") or "")
            if is_bot_client_order_id(cid):
                await self._sync_live_order_state(order)
        elif msg_type == "v2/user_trades":
            trade = msg.get("trade") or msg
            cid = str(trade.get("client_order_id") or "")
            if is_bot_client_order_id(cid):
                await self._handle_live_fill(trade)

    async def _sync_live_order_state(self, order: dict[str, Any]) -> None:
        db = get_db()
        cid = str(order.get("client_order_id") or "")
        state = str(order.get("state") or "").lower()
        local = await db.grid_orders.find_one({"client_order_id": cid})
        if not local:
            return
        if state in ("cancelled", "rejected"):
            await db.grid_orders.update_one(
                {"client_order_id": cid},
                {
                    "$set": {
                        "status": state,
                        "reject_reason": str(order.get("cancellation_reason") or ""),
                        "updated_at": utcnow_iso(),
                    }
                },
            )
        elif state in ("closed", "filled"):
            await self._handle_live_fill({
                "client_order_id": cid,
                "price": order.get("average_fill_price") or order.get("limit_price") or local["price"],
                "size": order.get("size") or local["size"],
                "side": order.get("side") or local["side"],
                "commission": 0.0,
            })

    async def _handle_live_fill(self, trade: dict[str, Any]) -> None:
        db = get_db()
        cid = str(trade.get("client_order_id") or "")
        local = await db.grid_orders.find_one({"client_order_id": cid})
        if not local or local.get("status") == "filled":
            return
        bot = await db.bots.find_one({"id": local["bot_id"]})
        if not bot or bot.get("status") not in ("running", "paused"):
            return

        now_iso = utcnow_iso()
        fill_price = float(trade.get("price") or local["price"])
        fill_size = int(float(trade.get("size") or local["size"]))
        fee = float(trade.get("commission") or 0.0)
        side = str(trade.get("side") or local["side"]).lower()
        cv = float(bot.get("contract_value", 1.0))
        if fill_size <= 0:
            return

        # Spec §10: Handle each fill ONLY ONCE (both WS and 15s REST reconcile can report it)
        raw_fid = trade.get("id") or trade.get("fill_id") or trade.get("trade_id")
        if raw_fid:
            exchange_fill_id = f"delta-{raw_fid}"
            if await db.fills.find_one({"exchange_fill_id": exchange_fill_id}, {"_id": 1}):
                return
        else:
            exchange_fill_id = f"fallback-{cid}-{int(local.get('filled_size', 0)) + fill_size}-{round(fill_price, 6)}"
            if await db.fills.find_one({"exchange_fill_id": exchange_fill_id}, {"_id": 1}):
                return

        # Partial fill delta guard: only count the newly filled quantity
        prev_filled = int(local.get("filled_size", 0))
        order_total = int(local["size"])
        if prev_filled >= order_total:
            return
        delta_qty = min(fill_size, order_total - prev_filled)
        if delta_qty <= 0:
            return
        new_filled = prev_filled + delta_qty
        is_complete = new_filled >= order_total

        await db.grid_orders.update_one(
            {"client_order_id": cid},
            {
                "$set": {
                    "filled_size": new_filled,
                    "status": "filled" if is_complete else "partial",
                    "updated_at": now_iso,
                }
            },
        )

        prev_entry = float(bot.get("entry_price", 0.0))
        maker_fee = float(bot.get("maker_fee", 0.0002))
        pos_size, entry_price, delta_rpnl = apply_fill_to_position(
            int(bot.get("position_size", 0)),
            prev_entry,
            side,
            fill_price,
            delta_qty,
            cv,
        )
        trading_fees = float(bot.get("trading_fees", 0.0)) + fee
        realized_pnl = float(bot.get("realized_pnl", 0.0)) + delta_rpnl - fee
        grid_profit = float(bot.get("grid_profit", 0.0))

        # True Pionex Grid Pair Profit: match directly against the paired parent order!
        paired_px = local.get("paired_entry_price")
        grid_profit_delta: float | None = None
        if paired_px is not None and float(paired_px) > 0:
            p_px = float(paired_px)
            p_fee = float(local.get("paired_entry_fee_unit") or 0.0) * delta_qty
            gross_pair = (fill_price - p_px) * delta_qty * cv if side == "sell" else (p_px - fill_price) * delta_qty * cv
            grid_profit_delta = gross_pair - fee - p_fee
            grid_profit += grid_profit_delta
        elif delta_rpnl > 0:
            # Backward-compatible fallback for older orders opened before paired tracking
            entry_fee_est = prev_entry * delta_qty * cv * maker_fee if prev_entry > 0 else fee
            grid_profit_delta = delta_rpnl - fee - entry_fee_est
            grid_profit += grid_profit_delta

        try:
            await db.fills.insert_one({
                "id": uuid.uuid4().hex[:16],
                "exchange_fill_id": exchange_fill_id,
                "bot_id": bot["id"],
                "symbol": bot["symbol"],
                "client_order_id": cid,
                "side": side,
                "price": fill_price,
                "size": delta_qty,
                "fee": round(fee, 6),
                "realized_pnl": round(delta_rpnl, 6),
                "grid_profit_delta": round(grid_profit_delta, 6) if grid_profit_delta is not None else None,
                "paired_entry_price": round(float(paired_px), 6) if paired_px is not None else None,
                "level_index": int(local["level_index"]),
                "timestamp": now_iso,
            })
        except Exception:
            # Duplicate key race between WS and 15s REST reconcile — ignore cleanly!
            return

        await db.bots.update_one(
            {"id": bot["id"]},
            {
                "$set": {
                    "position_size": pos_size,
                    "entry_price": round(entry_price, 6),
                    "realized_pnl": round(realized_pnl, 6),
                    "grid_profit": round(grid_profit, 6),
                    "trading_fees": round(trading_fees, 6),
                    "fills_count": int(bot.get("fills_count", 0)) + 1,
                    "updated_at": now_iso,
                }
            },
        )
        fills_log.info("[LIVE] FILL %s L%d %s %d/%d @ %s rpnl=%.5f fid=%s", bot["symbol"], local["level_index"], side, delta_qty, order_total, fill_price, delta_rpnl, exchange_fill_id)

        # Do not place new orders while bot is paused
        if bot.get("status") != "running":
            return

        # Spec §8: Live DCA Safety Order / Take-Profit handling
        if bot.get("bot_type") == "futures_dca":
            await self._handle_live_dca_order_fill(bot, local, pos_size, entry_price)
            return

        # Spec §10: For partial fills, place the opposite order ONLY for the filled delta quantity
        is_closing_pair = paired_px is not None and float(paired_px) > 0
        await self._place_live_replacement(
            bot,
            int(local["level_index"]),
            side,
            delta_qty,
            paired_entry_price=None if is_closing_pair else round(fill_price, 6),
            paired_entry_fee_unit=0.0 if is_closing_pair else round(fee / float(max(1, delta_qty)), 8),
        )

    async def _handle_live_dca_order_fill(
        self,
        bot: dict[str, Any],
        local: dict[str, Any],
        pos_size: int,
        entry_price: float,
    ) -> None:
        db = get_db()
        role = str(local.get("order_role") or "")
        pid = int(bot["product_id"])
        tick = float(bot.get("tick_size", 0.01))
        d = bot["direction"].lower()
        tp_pct = float(bot.get("take_profit_pct", 1.2))
        now_iso = utcnow_iso()
        try:
            client = await DeltaClient.from_settings(require_keys=True, role="primary")
        except DeltaApiError as exc:
            errors_log.warning("[LIVE DCA] Client error: %s", exc.message)
            return

        if role == "safety_order" and pos_size != 0 and entry_price > 0:
            # Recalculate TP from updated average entry, cancel old TP, place new reduce-only TP
            old_tps = await db.grid_orders.find(
                {"bot_id": bot["id"], "order_role": "take_profit", "status": {"$in": ["open", "partial"]}}
            ).to_list(length=50)
            for ot in old_tps:
                if ot.get("exchange_order_id"):
                    try:
                        await client.cancel_order(ot["exchange_order_id"], pid)
                    except DeltaApiError:
                        pass
            await db.grid_orders.update_many(
                {"bot_id": bot["id"], "order_role": "take_profit", "status": {"$in": ["open", "partial"]}},
                {"$set": {"status": "cancelled", "updated_at": now_iso}},
            )
            exit_side = "sell" if d == "long" else "buy"
            new_tp_px = round(
                entry_price * (1.0 + tp_pct / 100.0) if d == "long" else max(tick, entry_price * (1.0 - tp_pct / 100.0)),
                6,
            )
            tp_cid = make_dca_client_order_id(bot["id"], "TP", exit_side)
            try:
                res_tp = await client.place_order(
                    product_id=pid,
                    size=abs(pos_size),
                    side=exit_side,
                    order_type="limit_order",
                    limit_price=format_price_str(new_tp_px, tick),
                    post_only=True,
                    reduce_only=True,
                    client_order_id=tp_cid,
                )
                await db.grid_orders.insert_one({
                    "client_order_id": tp_cid,
                    "exchange_order_id": str(res_tp.get("id") or ""),
                    "bot_id": bot["id"],
                    "symbol": bot.get("exchange_symbol") or bot["symbol"],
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
                await db.bots.update_one(
                    {"id": bot["id"]},
                    {"$inc": {"safety_orders_filled": 1}, "$set": {"dca_tp_price": new_tp_px, "updated_at": now_iso}},
                )
                orders_log.info("[LIVE DCA] Re-centered TP %s -> %.4f qty=%d", bot["symbol"], new_tp_px, abs(pos_size))
            except DeltaApiError as exc:
                errors_log.warning("[LIVE DCA] Failed placing new TP on %s: %s", bot["symbol"], exc.message)

        elif role == "take_profit":
            # Cancel remaining safety orders and start a new round if repeat_cycles is True
            left_so = await db.grid_orders.find(
                {"bot_id": bot["id"], "order_role": "safety_order", "status": {"$in": ["open", "partial"]}}
            ).to_list(length=100)
            for so in left_so:
                if so.get("exchange_order_id"):
                    try:
                        await client.cancel_order(so["exchange_order_id"], pid)
                    except DeltaApiError:
                        pass
            await db.grid_orders.update_many(
                {"bot_id": bot["id"], "order_role": "safety_order", "status": {"$in": ["open", "partial"]}},
                {"$set": {"status": "cancelled", "updated_at": now_iso}},
            )
            await db.bots.update_one(
                {"id": bot["id"]},
                {"$inc": {"restart_count": 1}, "$set": {"position_size": 0, "entry_price": 0.0, "updated_at": now_iso}},
            )
            if bot.get("repeat_cycles", True):
                fresh = await db.bots.find_one({"id": bot["id"]}) or bot
                px = float(fresh.get("mark_price") or entry_price or 0.0)
                if px > 0:
                    await start_live_dca_bot_orders(fresh, px)
            else:
                await stop_live_bot(bot, close_position=False, reason="dca_take_profit_complete")

    async def _place_live_replacement(
        self,
        bot: dict[str, Any],
        filled_idx: int,
        filled_side: str,
        filled_size: int,
        paired_entry_price: float | None = None,
        paired_entry_fee_unit: float = 0.0,
    ) -> None:
        paused, _ = await is_trading_paused()
        if paused:
            return
        db = get_db()
        open_orders = await db.grid_orders.find(
            {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
            {"level_index": 1},
        ).to_list(length=2000)
        occupied = {int(o["level_index"]) for o in open_orders}

        nxt = next_order_after_fill(
            bot["levels"], filled_idx, filled_side, bot["direction"], filled_size, occupied
        )
        if not nxt:
            return
        if not nxt.reduce_only:
            if not check_max_position(int(bot.get("position_size", 0)), nxt.side, nxt.size, int(bot.get("max_position", 0))):
                return
            bal = await get_available_balance("live")
            needed = (nxt.price * nxt.size * float(bot.get("contract_value", 1.0))) / max(1, int(bot["leverage"]))
            if bal < needed:
                errors_log.warning("[LIVE] Insufficient balance for replacement order on %s (need %.2f, have %.2f)", bot["symbol"], needed, bal)
                return

        try:
            client = await DeltaClient.from_settings(require_keys=True)
            cid = make_client_order_id(bot["id"], nxt.level_index, nxt.side)
            res = await client.place_order(
                product_id=int(bot["product_id"]),
                size=nxt.size,
                side=nxt.side,
                order_type="limit_order",
                limit_price=format_price_str(nxt.price, float(bot["tick_size"])),
                post_only=True,
                reduce_only=nxt.reduce_only,
                client_order_id=cid,
            )
            now_iso = utcnow_iso()
            await db.grid_orders.insert_one({
                "client_order_id": cid,
                "exchange_order_id": str(res.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": bot["symbol"],
                "level_index": nxt.level_index,
                "price": nxt.price,
                "side": nxt.side,
                "size": nxt.size,
                "filled_size": 0,
                "reduce_only": nxt.reduce_only,
                "post_only": True,
                "paired_entry_price": paired_entry_price,
                "paired_entry_fee_unit": paired_entry_fee_unit,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            orders_log.info("[LIVE] REPLACE %s L%d %s %d @ %s cid=%s exid=%s", bot["symbol"], nxt.level_index, nxt.side, nxt.size, nxt.price, cid, res.get("id"))
        except DeltaApiError as exc:
            errors_log.warning("[LIVE] Replacement order rejected on %s L%d: %s", bot["symbol"], nxt.level_index, exc.message)

    async def reconcile_live_bots(self, live_bots: list[dict[str, Any]], prices: dict[str, float]) -> None:
        """15s REST reconciliation safety net & restart recovery without duplicates."""
        if not live_bots:
            return
        db = get_db()
        try:
            client = await DeltaClient.from_settings(require_keys=True, role="primary")
            remote_orders = await client.get_open_orders()
            remote_positions = await client.get_positions()
            remote_fills = await client.get_fills(page_size=100)
        except DeltaApiError as exc:
            errors_log.warning("Reconcile skipped: %s", exc.message)
            return

        # If any active live bot is hedged (dual sub-account), also fetch Short sub-account state
        has_hedged = any(b.get("direction") == "hedged" for b in live_bots)
        short_positions_by_pid: dict[int, dict[str, Any]] = {}
        short_orders_by_cid: dict[str, dict[str, Any]] = {}
        if has_hedged:
            try:
                short_client = await DeltaClient.from_settings(require_keys=True, role="hedge_short")
                s_orders = await short_client.get_open_orders()
                s_pos = await short_client.get_positions()
                short_orders_by_cid = {str(o.get("client_order_id")): o for o in s_orders if is_bot_client_order_id(o.get("client_order_id"))}
                short_positions_by_pid = {int(p.get("product_id")): p for p in s_pos if p.get("product_id") is not None}
            except DeltaApiError as exc:
                errors_log.warning("Short sub-account reconcile skipped: %s", exc.message)

        remote_by_cid = {
            str(o.get("client_order_id")): o
            for o in remote_orders
            if is_bot_client_order_id(o.get("client_order_id"))
        }
        fills_by_cid: dict[str, list[dict[str, Any]]] = {}
        for f in remote_fills:
            cid = str(f.get("client_order_id") or "")
            if is_bot_client_order_id(cid):
                fills_by_cid.setdefault(cid, []).append(f)
        pos_by_pid = {int(p.get("product_id")): p for p in remote_positions if p.get("product_id") is not None}

        for bot in live_bots:
            sym = bot["symbol"]
            px = prices.get(sym, float(bot.get("mark_price") or 0))
            if bot.get("bot_type") == "adaptive_infinity_grid" and px > 0:
                try:
                    c_res = bot.get("volatility_interval", "1h")
                    c_bars = await market_service.get_candles(sym, resolution=c_res, lookback_hours=48)
                    await reconcile_live_adaptive_shift(bot, px, candles=c_bars)
                except Exception as exc:
                    errors_log.warning("Adaptive live shift check skipped for %s: %s", sym, exc)
            if bot.get("direction") == "hedged":
                low = float(bot.get("lower_price") or 0)
                high = float(bot.get("upper_price") or 0)
                bmode = str(bot.get("bot_mode") or "mode_c").lower()
                if px > 0 and (px <= low or px >= high) and bmode == "mode_a":
                    reason = "mode_a_upper_boundary" if px >= high else "mode_a_lower_boundary"
                    await stop_live_hedged_bot(bot, close_position=True, reason=reason)
                    continue
                if px > 0 and (px <= low or px >= high) and bmode == "mode_b":
                    reason = "mode_b_upper_boundary" if px >= high else "mode_b_lower_boundary"
                    await stop_live_hedged_bot(bot, close_position=True, reason=reason, keep_for_restart=True)
                    await start_live_hedged_bot_orders(await db.bots.find_one({"id": bot["id"]}) or bot, px)
                    continue

                pid = int(bot.get("product_id") or -1)
                cv = float(bot.get("contract_value", 1.0))
                lpos = pos_by_pid.get(pid)
                spos = short_positions_by_pid.get(pid)
                l_size = int(float((lpos or {}).get("size") or 0))
                l_entry = float((lpos or {}).get("entry_price") or 0.0)
                l_liq = float((lpos or {}).get("liquidation_price") or 0.0) or None
                s_size = abs(int(float((spos or {}).get("size") or 0)))
                s_entry = float((spos or {}).get("entry_price") or 0.0)
                s_liq = float((spos or {}).get("liquidation_price") or 0.0) or None
                l_upnl = compute_unrealized_pnl(l_size, l_entry, px, cv) if l_size > 0 and px > 0 else 0.0
                s_upnl = compute_unrealized_pnl(-s_size, s_entry, px, cv) if s_size > 0 and px > 0 else 0.0
                net_pnl = compute_hedged_net_pnl(
                    float(bot.get("long_realized_pnl", 0.0)),
                    float(bot.get("short_realized_pnl", 0.0)),
                    l_upnl,
                    s_upnl,
                    float(bot.get("trading_fees", 0.0)),
                    float(bot.get("total_slippage_cost", 0.0)),
                    float(bot.get("funding_fees", 0.0)),
                )
                await db.bots.update_one(
                    {"id": bot["id"]},
                    {
                        "$set": {
                            "long_size": l_size,
                            "long_entry_price": l_entry,
                            "long_liq_price": l_liq,
                            "long_unrealized_pnl": round(l_upnl, 6),
                            "short_size": s_size,
                            "short_entry_price": s_entry,
                            "short_liq_price": s_liq,
                            "short_unrealized_pnl": round(s_upnl, 6),
                            "position_size": l_size - s_size,
                            "unrealized_pnl": round(l_upnl + s_upnl, 6),
                            "total_pnl": round(net_pnl, 6),
                            "net_pnl": round(net_pnl, 6),
                            "mark_price": px,
                            "updated_at": utcnow_iso(),
                        }
                    },
                )
                continue

            if px > 0:
                hit = check_stop_loss_take_profit(bot["direction"], px, bot.get("stop_loss"), bot.get("take_profit"))
                if hit:
                    await stop_live_bot(bot, close_position=True, reason=hit)
                    continue

            local_open = await db.grid_orders.find(
                {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}}
            ).to_list(length=2000)
            for lo in local_open:
                cid = lo["client_order_id"]
                if cid in remote_by_cid:
                    # Sync partial fill progress if any
                    ro = remote_by_cid[cid]
                    unfilled = int(float(ro.get("unfilled_size") or ro.get("size") or lo["size"]))
                    filled = max(0, int(lo["size"]) - unfilled)
                    if filled != int(lo.get("filled_size", 0)):
                        await db.grid_orders.update_one(
                            {"client_order_id": cid},
                            {
                                "$set": {
                                    "filled_size": filled,
                                    "status": "partial" if 0 < filled < int(lo["size"]) else "open",
                                    "updated_at": utcnow_iso(),
                                }
                            },
                        )
                elif cid in fills_by_cid:
                    # Order filled while WS was down or during restart — replay each unique fill once!
                    for mf in fills_by_cid[cid]:
                        await self._handle_live_fill({
                            "id": mf.get("id"),
                            "client_order_id": cid,
                            "price": float(mf.get("price") or lo["price"]),
                            "size": int(float(mf.get("size") or lo["size"])),
                            "side": lo["side"],
                            "commission": float(mf.get("commission") or 0.0),
                        })
                else:
                    await db.grid_orders.update_one(
                        {"client_order_id": cid},
                        {"$set": {"status": "cancelled", "updated_at": utcnow_iso()}},
                    )

            pid = int(bot.get("product_id") or -1)
            rpos = pos_by_pid.get(pid)
            rpnl = float(bot.get("realized_pnl", 0.0))
            if rpos:
                psize = int(float(rpos.get("size") or 0))
                ep = float(rpos.get("entry_price") or 0.0)
                liq = float(rpos.get("liquidation_price") or 0.0) or None
                cv = float(bot.get("contract_value", 1.0))
                upnl = compute_unrealized_pnl(psize, ep, px, cv) if px > 0 and psize != 0 else 0.0
                await db.bots.update_one(
                    {"id": bot["id"]},
                    {
                        "$set": {
                            "position_size": psize,
                            "entry_price": ep,
                            "liquidation_price": liq,
                            "unrealized_pnl": round(upnl, 6),
                            "total_pnl": round(rpnl + upnl, 6),
                            "mark_price": px,
                            "updated_at": utcnow_iso(),
                        }
                    },
                )
            else:
                await db.bots.update_one(
                    {"id": bot["id"]},
                    {
                        "$set": {
                            "position_size": 0,
                            "entry_price": 0.0,
                            "unrealized_pnl": 0.0,
                            "total_pnl": round(rpnl, 6),
                            "mark_price": px,
                            "updated_at": utcnow_iso(),
                        }
                    },
                )

    async def _record_portfolio_snapshot(self) -> None:
        db = get_db()
        all_bots = await db.bots.find({}, {"grid_profit": 1, "total_pnl": 1, "status": 1}).to_list(length=1000)
        if not all_bots:
            return
        grid_profit = sum(float(b.get("grid_profit", 0.0)) for b in all_bots)
        total_pnl = sum(float(b.get("total_pnl", 0.0)) for b in all_bots)
        running_count = sum(1 for b in all_bots if b.get("status") in ("running", "waiting_trigger"))
        now_ts = int(time.time())
        await db.pnl_snapshots.insert_one({
            "timestamp": utcnow_iso(),
            "time": now_ts,
            "grid_profit": round(grid_profit, 6),
            "total_pnl": round(total_pnl, 6),
            "running_count": running_count,
        })
        pnl_log.debug("Snapshot grid=%.4f total=%.4f running=%d", grid_profit, total_pnl, running_count)

    async def activate_waiting_funds_bots(self) -> int:
        """Auto-start queued 'waiting_funds' bots as soon as FREE balance covers their minimum margin."""
        db = get_db()
        waiting = await db.bots.find({"status": "waiting_funds"}).sort("started_at", 1).to_list(length=200)
        if not waiting:
            return 0
        activated = 0
        for b in waiting:
            free = await get_available_balance(b["mode"])
            needed = float(b.get("min_required_margin") or b.get("actual_investment") or 0.0)
            if free >= needed and needed > 0:
                reserve = max(needed, float(b.get("actual_investment") or needed))
                # Don't reserve more than free balance
                reserve = min(reserve, free)
                prices = await market_service.get_live_prices([b["symbol"]])
                px = prices.get(b["symbol"], float(b.get("mark_price") or 0.0))
                if px <= 0:
                    continue
                await db.bots.update_one(
                    {"id": b["id"]},
                    {
                        "$set": {
                            "reserved_margin": round(reserve, 6),
                            "status": "running",
                            "status_reason": f"Funds available (${free:.2f} >= ${needed:.2f}) — activated!",
                            "updated_at": utcnow_iso(),
                        }
                    },
                )
                fresh = await db.bots.find_one({"id": b["id"]}) or b
                if b["mode"] == "paper":
                    if b.get("bot_type") == "adaptive_infinity_grid":
                        c_res = b.get("volatility_interval", "1h")
                        c_bars = await market_service.get_candles(b["symbol"], resolution=c_res, lookback_hours=48)
                        await start_adaptive_infinity_paper(fresh, px, candles=c_bars)
                    elif b.get("bot_type") == "futures_dca":
                        await start_dca_paper_cycle(fresh, px)
                    elif b.get("direction") == "hedged":
                        await seed_hedged_orders(fresh, px)
                    else:
                        await seed_bot_orders(fresh, px)
                else:
                    if b.get("bot_type") == "adaptive_infinity_grid":
                        c_res = b.get("volatility_interval", "1h")
                        c_bars = await market_service.get_candles(b["symbol"], resolution=c_res, lookback_hours=48)
                        await start_live_adaptive_infinity_orders(fresh, px, candles=c_bars)
                    elif b.get("bot_type") == "futures_dca":
                        await start_live_dca_bot_orders(fresh, px)
                    else:
                        await start_live_bot_orders(fresh, px)
                await record_event(
                    "info",
                    "bot_activated",
                    f"{b['symbol']} left waiting_funds and started (locked ${reserve:.2f})",
                    bot_id=b["id"],
                )
                activated += 1
        return activated

    async def repair_missing_levels_on_restart(self, live_bots: list[dict[str, Any]], prices: dict[str, float]) -> int:
        """Spec §10: On restart, read open orders & position from Delta FIRST, then repair
        missing levels ONLY. Never blindly re-place the whole grid again!
        """
        repaired = 0
        db = get_db()
        await self.reconcile_live_bots(live_bots, prices)
        for bot in live_bots:
            if bot.get("status") != "running":
                continue
            if bot.get("bot_type") in ("futures_dca", "adaptive_infinity_grid") or bot.get("direction") == "hedged":
                continue
            levels = bot.get("levels") or []
            if not levels:
                continue
            px = prices.get(bot["symbol"], float(bot.get("mark_price") or 0.0))
            if px <= 0:
                continue
            open_local = await db.grid_orders.find(
                {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
                {"level_index": 1},
            ).to_list(length=2000)
            occupied = {int(o["level_index"]) for o in open_local}
            planned, _ = plan_initial_orders(
                levels=levels,
                mark_price=px,
                direction=bot["direction"],
                contracts_per_grid=int(bot["contracts_per_grid"]),
                open_initial_position=bool(bot.get("open_initial_position", False)),
                orders_per_side=int(bot.get("orders_per_side", 0) or 0),
            )
            missing = [p for p in planned if p.level_index not in occupied]
            if not missing:
                continue
            try:
                client = await DeltaClient.from_settings(require_keys=True, role="primary")
            except DeltaApiError as exc:
                errors_log.warning("Restart repair skipped for %s: %s", bot["symbol"], exc.message)
                continue
            pos_size = int(bot.get("position_size", 0))
            pid = int(bot["product_id"])
            tick = float(bot.get("tick_size", 0.01))
            now_iso = utcnow_iso()
            for p in missing:
                if p.reduce_only and ((p.side == "sell" and pos_size <= 0) or (p.side == "buy" and pos_size >= 0)):
                    continue
                if not p.reduce_only and not check_max_position(pos_size, p.side, p.size, int(bot.get("max_position", 0))):
                    continue
                cid = make_client_order_id(bot["id"], p.level_index, p.side)
                try:
                    res = await client.place_order(
                        product_id=pid,
                        size=p.size,
                        side=p.side,
                        order_type="limit_order",
                        limit_price=format_price_str(p.price, tick),
                        post_only=True,
                        reduce_only=p.reduce_only,
                        client_order_id=cid,
                    )
                    await db.grid_orders.insert_one({
                        "client_order_id": cid,
                        "exchange_order_id": str(res.get("id") or ""),
                        "bot_id": bot["id"],
                        "symbol": bot.get("exchange_symbol") or bot["symbol"],
                        "level_index": p.level_index,
                        "price": p.price,
                        "side": p.side,
                        "size": p.size,
                        "filled_size": 0,
                        "reduce_only": p.reduce_only,
                        "post_only": True,
                        "status": "open",
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    })
                    occupied.add(p.level_index)
                    repaired += 1
                    orders_log.info("[RESTART REPAIR] %s L%d %s %d @ %s cid=%s", bot["symbol"], p.level_index, p.side, p.size, p.price, cid)
                except DeltaApiError as exc:
                    errors_log.warning("[RESTART REPAIR] %s L%d rejected: %s", bot["symbol"], p.level_index, exc.message)
        if repaired:
            await record_event("info", "restart_repair", f"Restart recovery repaired {repaired} missing grid order(s)")
        return repaired

    async def _main_loop(self) -> None:
        while not self._stop.is_set():
            try:
                db = get_db()
                paused, _ = await is_trading_paused()
                if not paused:
                    await self.activate_waiting_funds_bots()

                active_bots = await db.bots.find(
                    {"status": {"$in": ["running", "waiting_trigger"]}}
                ).to_list(length=500)

                paper_bots = [b for b in active_bots if b.get("mode") == "paper"]
                live_bots = [b for b in active_bots if b.get("mode") == "live"]

                await self._ensure_ws(live_bots)

                if active_bots and not paused:
                    breached, dpnl, dmax = await check_daily_loss_limit()
                    if breached:
                        await db.settings.update_one(
                            {"_id": "app_settings"},
                            {
                                "$set": {
                                    "auto_paused": True,
                                    "auto_pause_reason": f"Daily max loss breached ({dpnl:.2f} <= -{dmax:.2f} USDT)",
                                    "updated_at": utcnow_iso(),
                                }
                            },
                        )
                        await record_event("critical", "daily_loss", f"Auto-paused: daily loss {dpnl:.2f} breached -{dmax:.2f}")
                    else:
                        symbols = list({b["symbol"] for b in active_bots})
                        prices = await market_service.get_live_prices(symbols)
                        for b in paper_bots:
                            px = prices.get(b["symbol"], 0.0)
                            if px <= 0:
                                continue
                            if b.get("bot_type") == "adaptive_infinity_grid":
                                tick_info = live_price_hub.tickers.get(b["symbol"].upper()) or {}
                                f_rate = float(tick_info.get("funding_rate") or 0.0)
                                c_res = b.get("volatility_interval", "1h")
                                c_bars = await market_service.get_candles(b["symbol"], resolution=c_res, lookback_hours=48)
                                await tick_adaptive_infinity_paper(b, px, candles=c_bars, funding_rate=f_rate)
                            elif b.get("bot_type") == "futures_dca":
                                await tick_dca_paper_bot(b, px)
                            elif b.get("direction") == "hedged":
                                tick_info = live_price_hub.tickers.get(b["symbol"].upper()) or {}
                                f_rate = float(tick_info.get("funding_rate") or 0.0)
                                await tick_hedged_paper_bot(b, px, funding_rate=f_rate)
                            else:
                                await tick_paper_bot(b, px)

                        now = time.monotonic()
                        if live_bots and not self._did_restart_repair:
                            self._did_restart_repair = True
                            await self.repair_missing_levels_on_restart(live_bots, prices)
                        elif live_bots and (now - self._last_reconcile) >= 15.0:
                            self._last_reconcile = now
                            await self.reconcile_live_bots(live_bots, prices)

                now = time.monotonic()
                if (now - self._last_snapshot) >= 30.0:
                    self._last_snapshot = now
                    await self._record_portfolio_snapshot()

            except asyncio.CancelledError:
                break
            except Exception as exc:
                errors_log.error("BotWorker loop error: %s", exc)

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                pass


async def _resolve_exchange_product(client: DeltaClient, symbol: str) -> dict[str, Any] | None:
    """Resolve exact product_id, symbol, tick_size, and contract_value from the ACTIVE Delta endpoint.

    Handles symbol differences between India Live (BTCUSD) and Delta Demo (BTCUSDT).
    """
    products = await client.get_products()
    sym = symbol.upper()
    candidates = [sym]
    if sym.endswith("USD") and not sym.endswith("USDT"):
        candidates.append(sym + "T")
    elif sym.endswith("USDT"):
        candidates.append(sym[:-1])

    for cand in candidates:
        for p in products:
            if p.get("contract_type") in ("perpetual_futures", "futures", "spot") and str(p.get("symbol") or "").upper() == cand:
                return p
    return None


async def start_live_bot_orders(bot: dict[str, Any], mark_price: float) -> dict[str, Any]:
    """Place real signed orders DIRECTLY on the active Delta Exchange endpoint.

    Returns placement summary: {placed, failed, errors, resolved_symbol, product_id}.
    """
    db = get_db()
    client = await DeltaClient.from_settings(require_keys=True)

    # Always resolve the true product_id on the active execution endpoint (Demo vs Testnet vs Live)
    exchange_prod = await _resolve_exchange_product(client, bot["symbol"])
    if not exchange_prod:
        msg = f"Symbol '{bot['symbol']}' is not available on {client.base_url}. On Delta Demo use BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, PAXGUSDT, or GOOGLXUSDT."
        errors_log.error("[LIVE] %s", msg)
        raise DeltaApiError(400, msg)

    product_id = int(exchange_prod["id"])
    resolved_symbol = str(exchange_prod["symbol"])
    tick_size = float(exchange_prod.get("tick_size") or bot["tick_size"] or 0.01)
    leverage = int(bot["leverage"])

    # Fetch fresh mark price directly from the active execution endpoint (Demo/Testnet/Live!)
    live_ref_px = mark_price
    try:
        ticker = await client.get_ticker(resolved_symbol)
        t_mark = float(ticker.get("mark_price") or ticker.get("close") or 0.0)
        if t_mark > 0:
            live_ref_px = t_mark
    except DeltaApiError as exc:
        errors_log.warning("get_ticker(%s) fallback to cached mark_price %.4f: %s", resolved_symbol, mark_price, exc.message)

    # Update bot document if exchange symbol / product_id / tick_size / mark_price differed
    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "product_id": product_id,
                "exchange_symbol": resolved_symbol,
                "tick_size": tick_size,
                "mark_price": live_ref_px,
                "updated_at": utcnow_iso(),
            }
        },
    )

    try:
        await client.set_leverage(product_id, leverage)
    except DeltaApiError as exc:
        errors_log.warning("set_leverage(%s, %d) note: %s", resolved_symbol, leverage, exc.message)

    planned, init_signed_qty = plan_initial_orders(
        levels=bot["levels"],
        mark_price=live_ref_px,
        direction=bot["direction"],
        contracts_per_grid=int(bot["contracts_per_grid"]),
        open_initial_position=bool(bot.get("open_initial_position", False)),
        orders_per_side=int(bot.get("orders_per_side", 0) or 0),
    )

    placed = 0
    failed = 0
    errs: list[str] = []
    now_iso = utcnow_iso()
    init_actual_size = 0
    init_entry_px = 0.0

    if init_signed_qty != 0:
        await db.bots.update_one({"id": bot["id"]}, {"$set": {"status": "opening_position", "updated_at": now_iso}})
        init_side = "buy" if init_signed_qty > 0 else "sell"
        init_qty = abs(init_signed_qty)
        cid = make_client_order_id(bot["id"], 999, init_side)
        try:
            # Use market_order so Pionex-style initial buy/sell executes immediately instead of
            # being silently cancelled by a tight IOC limit cap against a stale mark price.
            init_res = await client.place_order(
                product_id=product_id,
                size=init_qty,
                side=init_side,
                order_type="market_order",
                post_only=False,
                reduce_only=False,
                client_order_id=cid,
            )
            await asyncio.sleep(0.5)
            # Verify actual filled position on Delta before placing reduce-only profit orders
            try:
                for rp in await client.get_positions():
                    if int(rp.get("product_id") or -1) == product_id:
                        init_actual_size = int(float(rp.get("size") or 0))
                        init_entry_px = float(rp.get("entry_price") or live_ref_px)
                        break
            except DeltaApiError as exc:
                errors_log.warning("[LIVE] Could not verify init position on %s: %s", resolved_symbol, exc.message)
                init_actual_size = init_signed_qty
                init_entry_px = float(init_res.get("average_fill_price") or live_ref_px)

            fill_px = float(init_res.get("average_fill_price") or init_entry_px or live_ref_px)
            if init_actual_size != 0:
                placed += 1
                await db.fills.insert_one({
                    "id": uuid.uuid4().hex[:16],
                    "bot_id": bot["id"],
                    "symbol": resolved_symbol,
                    "client_order_id": cid,
                    "side": init_side,
                    "expected_price": live_ref_px,
                    "price": fill_px,
                    "size": abs(init_actual_size),
                    "fee": 0.0,
                    "realized_pnl": 0.0,
                    "level_index": -1,
                    "timestamp": now_iso,
                })
                await db.bots.update_one(
                    {"id": bot["id"]},
                    {
                        "$set": {
                            "position_size": init_actual_size,
                            "entry_price": init_entry_px or fill_px,
                            "fills_count": 1,
                            "updated_at": now_iso,
                        }
                    },
                )
                orders_log.info("[LIVE] INIT FILLED %s %s %d (verified pos=%d @ %.4f) cid=%s", resolved_symbol, init_side, init_qty, init_actual_size, fill_px, cid)
            else:
                failed += 1
                errs.append(f"Initial {init_side} {init_qty} did not open a position on Delta (skipped reduce-only profit orders).")
                errors_log.warning("[LIVE] Init order returned 0 position on %s cid=%s", resolved_symbol, cid)
        except DeltaApiError as exc:
            failed += 1
            errs.append(f"Initial position: {exc.message}")
            errors_log.warning("[LIVE] Init order rejected on %s: %s", resolved_symbol, exc.message)

    await db.bots.update_one({"id": bot["id"]}, {"$set": {"status": "placing_grid", "updated_at": utcnow_iso()}})
    remaining_reduce_qty = abs(init_actual_size) if (init_signed_qty > 0 and init_actual_size > 0) or (init_signed_qty < 0 and init_actual_size < 0) else 0
    for p in planned:
        if p.reduce_only and init_signed_qty != 0:
            if remaining_reduce_qty < p.size:
                if len(errs) < 4:
                    errs.append(f"Skipped reduce-only L{p.level_index} ({p.side} @ {p.price}): insufficient filled initial position.")
                continue
        cid = make_client_order_id(bot["id"], p.level_index, p.side)
        try:
            res = await client.place_order(
                product_id=product_id,
                size=p.size,
                side=p.side,
                order_type="limit_order",
                limit_price=format_price_str(p.price, tick_size),
                post_only=True,
                reduce_only=p.reduce_only,
                client_order_id=cid,
            )
            await db.grid_orders.insert_one({
                "client_order_id": cid,
                "exchange_order_id": str(res.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": resolved_symbol,
                "level_index": p.level_index,
                "price": p.price,
                "side": p.side,
                "size": p.size,
                "filled_size": 0,
                "reduce_only": p.reduce_only,
                "post_only": True,
                "paired_entry_price": round(init_entry_px, 6) if (p.reduce_only and init_entry_px > 0) else None,
                "paired_entry_fee_unit": 0.0,
                "status": "open",
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            if p.reduce_only and init_signed_qty != 0:
                remaining_reduce_qty -= p.size
            placed += 1
            orders_log.info("[LIVE] OPEN %s L%d %s %d @ %s cid=%s exid=%s", resolved_symbol, p.level_index, p.side, p.size, p.price, cid, res.get("id"))
        except DeltaApiError as exc:
            failed += 1
            if len(errs) < 3:
                errs.append(f"L{p.level_index} ({p.side} @ {p.price}): {exc.message}")
            errors_log.warning("[LIVE] Order rejected %s L%d: %s", resolved_symbol, p.level_index, exc.message)

    await db.bots.update_one({"id": bot["id"]}, {"$set": {"status": "running", "updated_at": utcnow_iso()}})
    return {
        "placed": placed,
        "failed": failed,
        "errors": errs,
        "resolved_symbol": resolved_symbol,
        "product_id": product_id,
        "endpoint": client.base_url,
    }


async def start_live_dca_bot_orders(bot: dict[str, Any], mark_price: float) -> dict[str, Any]:
    """Place real Futures DCA orders directly on Delta Exchange.

    1. Base order (slippage-protected IOC limit or market)
    2. Scaled post-only Safety Orders
    3. Single reduce-only Take-Profit exit bounce order
    """
    db = get_db()
    client = await DeltaClient.from_settings(require_keys=True, role="primary")
    exchange_prod = await _resolve_exchange_product(client, bot["symbol"])
    if not exchange_prod:
        raise DeltaApiError(400, f"Symbol '{bot['symbol']}' is not available on {client.base_url}.")

    product_id = int(exchange_prod["id"])
    resolved_symbol = str(exchange_prod["symbol"])
    tick_size = float(exchange_prod.get("tick_size") or bot["tick_size"] or 0.01)
    cv = float(exchange_prod.get("contract_value") or bot.get("contract_value") or 1.0)
    leverage = int(bot["leverage"])
    d = bot["direction"].lower()
    entry_side = "buy" if d == "long" else "sell"
    exit_side = "sell" if d == "long" else "buy"
    slip_pct = float(bot.get("slippage_pct", 0.05))

    await db.bots.update_one(
        {"id": bot["id"]},
        {"$set": {"product_id": product_id, "exchange_symbol": resolved_symbol, "tick_size": tick_size, "updated_at": utcnow_iso()}},
    )
    try:
        await client.set_leverage(product_id, leverage)
    except DeltaApiError:
        pass

    # Fetch fresh ticker on active execution endpoint for DCA base order
    try:
        ticker = await client.get_ticker(resolved_symbol)
        t_mark = float(ticker.get("mark_price") or ticker.get("close") or 0.0)
        if t_mark > 0:
            mark_price = t_mark
    except DeltaApiError:
        pass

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
        leverage=leverage,
        tick_size=tick_size,
    )

    placed = 0
    failed = 0
    errs: list[str] = []
    now_iso = utcnow_iso()

    # 1. Base order (market_order so it executes immediately per Spec §8!)
    base_qty = int(ladder["base_order_size"])
    base_cid = make_dca_client_order_id(bot["id"], "B0", entry_side)
    try:
        await client.place_order(
            product_id=product_id,
            size=base_qty,
            side=entry_side,
            order_type="market_order",
            post_only=False,
            reduce_only=False,
            client_order_id=base_cid,
        )
        placed += 1
        orders_log.info("[LIVE DCA] BASE %s %s %d cid=%s", resolved_symbol, entry_side, base_qty, base_cid)
    except DeltaApiError as exc:
        failed += 1
        errs.append(f"Base order: {exc.message}")

    # 2. Scaled Safety Orders
    for so in ladder["safety_orders"]:
        so_cid = make_dca_client_order_id(bot["id"], f"S{so['so_level']}", entry_side)
        px_str = format_price_str(float(so["trigger_price"]), tick_size)
        try:
            res = await client.place_order(
                product_id=product_id,
                size=int(so["size"]),
                side=entry_side,
                order_type="limit_order",
                limit_price=px_str,
                post_only=True,
                reduce_only=False,
                client_order_id=so_cid,
            )
            await db.grid_orders.insert_one({
                "client_order_id": so_cid,
                "exchange_order_id": str(res.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": resolved_symbol,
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
            placed += 1
        except DeltaApiError as exc:
            failed += 1
            if len(errs) < 4:
                errs.append(f"SO#{so['so_level']} @ {px_str}: {exc.message}")

    # 3. Single Reduce-Only TP Order
    tp_px = float(ladder["base_tp_price"])
    tp_cid = make_dca_client_order_id(bot["id"], "TP", exit_side)
    try:
        res_tp = await client.place_order(
            product_id=product_id,
            size=base_qty,
            side=exit_side,
            order_type="limit_order",
            limit_price=format_price_str(tp_px, tick_size),
            post_only=True,
            reduce_only=True,
            client_order_id=tp_cid,
        )
        await db.grid_orders.insert_one({
            "client_order_id": tp_cid,
            "exchange_order_id": str(res_tp.get("id") or ""),
            "bot_id": bot["id"],
            "symbol": resolved_symbol,
            "level_index": 999,
            "price": tp_px,
            "side": exit_side,
            "size": base_qty,
            "filled_size": 0,
            "reduce_only": True,
            "post_only": True,
            "order_role": "take_profit",
            "status": "open",
            "created_at": now_iso,
            "updated_at": now_iso,
        })
        placed += 1
    except DeltaApiError as exc:
        failed += 1
        if len(errs) < 4:
            errs.append(f"TP @ {tp_px}: {exc.message}")

    return {
        "placed": placed,
        "failed": failed,
        "errors": errs,
        "resolved_symbol": resolved_symbol,
        "product_id": product_id,
        "endpoint": client.base_url,
    }


def _is_already_gone_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(
        tok in low
        for tok in ("order_not_found", "not found", "already cancelled", "already canceled", "already filled", "closed", "cancelled")
    )


async def _cancel_bot_orders_on_exchange(
    client: DeltaClient,
    bot: dict[str, Any],
    local_orders: list[dict[str, Any]],
    leg_code: str | None = None,
) -> dict[str, Any]:
    """Cancel ALL open orders on Delta belonging to this bot (remote sweep + local DB fallback).

    Never cancels manual orders or orders belonging to other bots.
    """
    bot_id = bot["id"]
    pid = int(bot["product_id"])
    relevant_local = [
        o for o in local_orders
        if not leg_code or str(o.get("leg") or "L").upper() == leg_code.upper()
    ]
    known_exids = {str(o["exchange_order_id"]) for o in relevant_local if o.get("exchange_order_id")}
    targets: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    def _collect_remote(remote_list: list[dict[str, Any]]) -> None:
        for ro in remote_list:
            oid = str(ro.get("id") or "")
            if not oid:
                continue
            cid = str(ro.get("client_order_id") or "")
            if client_order_id_belongs_to_bot(cid, bot_id, leg=leg_code) or oid in known_exids:
                targets[oid] = {
                    "id": oid,
                    "product_id": int(ro.get("product_id") or pid),
                    "client_order_id": cid,
                }

    # 1. Fetch live open orders directly from Delta (catches orders missing from MongoDB!)
    try:
        remote_orders = await client.get_open_orders(product_id=pid)
        _collect_remote(remote_orders)
    except DeltaApiError as exc:
        errors.append(f"Fetch open orders (product {pid}): {exc.message}")
        errors_log.warning("stop fetch open orders(%d) failed for bot %s: %s", pid, bot_id, exc.message)

    # Also check unfiltered open orders in case an order exists on a different resolved product_id
    try:
        all_remote = await client.get_open_orders(product_id=None)
        _collect_remote(all_remote)
    except DeltaApiError:
        pass

    # 2. Include any local DB orders with exchange_order_id not yet in targets
    for o in relevant_local:
        exid = str(o.get("exchange_order_id") or "")
        if exid and exid not in targets and not exid.startswith("paper-"):
            targets[exid] = {
                "id": exid,
                "product_id": pid,
                "client_order_id": str(o.get("client_order_id") or ""),
            }

    cancelled_ids: set[str] = set()
    for oid, info in list(targets.items()):
        try:
            await client.cancel_order(oid, info["product_id"])
            cancelled_ids.add(oid)
            orders_log.info("[LIVE STOP] CANCELLED %s oid=%s cid=%s", bot["symbol"], oid, info["client_order_id"])
        except DeltaApiError as exc:
            if _is_already_gone_error(exc.message):
                cancelled_ids.add(oid)
            else:
                errors.append(f"Cancel order {oid}: {exc.message}")
                errors_log.warning("Cancel order %s failed: %s", oid, exc.message)

    # 3. Verify directly against Delta that ZERO orders for this bot remain open (retry once if needed)
    remaining: dict[str, dict[str, Any]] = {}
    for attempt in range(2):
        if targets:
            await asyncio.sleep(0.4)
        try:
            verify_orders = await client.get_open_orders(product_id=pid)
        except DeltaApiError as exc:
            if attempt == 0:
                errors.append(f"Verify open orders failed: {exc.message}")
            break
        remaining = {}
        for ro in verify_orders:
            oid = str(ro.get("id") or "")
            cid = str(ro.get("client_order_id") or "")
            if oid and (client_order_id_belongs_to_bot(cid, bot_id, leg=leg_code) or oid in known_exids):
                remaining[oid] = {
                    "id": oid,
                    "product_id": int(ro.get("product_id") or pid),
                    "client_order_id": cid,
                }
        if not remaining:
            break
        if attempt == 0:
            for oid, info in list(remaining.items()):
                try:
                    await client.cancel_order(oid, info["product_id"])
                    cancelled_ids.add(oid)
                except DeltaApiError as exc:
                    if not _is_already_gone_error(exc.message):
                        errors.append(f"Retry cancel {oid}: {exc.message}")

    return {
        "cancelled_count": len(cancelled_ids),
        "remaining_ids": list(remaining.keys()),
        "remaining_count": len(remaining),
        "errors": errors,
    }


async def _close_verified_position_on_exchange(
    client: DeltaClient,
    bot: dict[str, Any],
    cid: str,
) -> dict[str, Any]:
    """Close actual exchange position using reduce-only market order and verify flat."""
    pid = int(bot["product_id"])
    errors: list[str] = []
    actual_size = 0
    try:
        remote_positions = await client.get_positions()
        for rp in remote_positions:
            if int(rp.get("product_id") or -1) == pid:
                actual_size = int(float(rp.get("size") or 0))
                break
    except DeltaApiError as exc:
        msg = f"Could not verify exchange position before close: {exc.message}"
        errors_log.error("[LIVE STOP] %s (%s)", msg, bot["symbol"])
        return {"closed": False, "remaining_position": None, "errors": [msg]}

    if actual_size == 0:
        return {"closed": True, "remaining_position": 0, "errors": []}

    close_side = "sell" if actual_size > 0 else "buy"
    try:
        await client.place_order(
            product_id=pid,
            size=abs(actual_size),
            side=close_side,
            order_type="market_order",
            post_only=False,
            reduce_only=True,
            client_order_id=cid,
        )
        orders_log.info("[LIVE STOP] CLOSE %s %s %d (reduce-only market) cid=%s", bot["symbol"], close_side, abs(actual_size), cid)
    except DeltaApiError as exc:
        msg = f"Close position ({close_side} {abs(actual_size)}): {exc.message}"
        errors.append(msg)
        errors_log.error("[LIVE STOP] %s (%s)", msg, bot["symbol"])
        return {"closed": False, "remaining_position": actual_size, "errors": errors}

    # Verify exchange position is actually flat
    await asyncio.sleep(0.5)
    remaining_pos = 0
    try:
        verify_positions = await client.get_positions()
        for rp in verify_positions:
            if int(rp.get("product_id") or -1) == pid:
                remaining_pos = int(float(rp.get("size") or 0))
                break
    except DeltaApiError as exc:
        errors.append(f"Verify position after close failed: {exc.message}")
        return {"closed": False, "remaining_position": None, "errors": errors}

    if remaining_pos != 0:
        errors.append(f"Position still open on Delta: {remaining_pos} contracts remaining")
    return {"closed": remaining_pos == 0, "remaining_position": remaining_pos, "errors": errors}


async def stop_live_bot(bot: dict[str, Any], close_position: bool, reason: str = "manual_stop") -> dict[str, Any]:
    db = get_db()
    now_iso = utcnow_iso()
    cancelled_count = 0
    remaining_ids: list[str] = []
    position_closed = not close_position
    remaining_position: int | None = 0 if not close_position else None
    all_errors: list[str] = []
    await db.bots.update_one({"id": bot["id"]}, {"$set": {"status": "closing", "updated_at": now_iso}})

    try:
        client = await DeltaClient.from_settings(require_keys=True)
        open_orders = await db.grid_orders.find(
            {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}}
        ).to_list(length=4000)

        cancel_res = await _cancel_bot_orders_on_exchange(client, bot, open_orders)
        cancelled_count = cancel_res["cancelled_count"]
        remaining_ids = cancel_res["remaining_ids"]
        all_errors.extend(cancel_res["errors"])

        if close_position:
            cid = make_client_order_id(bot["id"], 998, "sell")
            close_res = await _close_verified_position_on_exchange(client, bot, cid)
            position_closed = close_res["closed"]
            remaining_position = close_res["remaining_position"]
            all_errors.extend(close_res["errors"])
    except DeltaApiError as exc:
        msg = f"Error stopping live bot {bot['symbol']}: {exc.message}"
        all_errors.append(msg)
        errors_log.error(msg)

    # Only mark orders cancelled in MongoDB if they are NOT confirmed still open on Delta
    if remaining_ids:
        await db.grid_orders.update_many(
            {
                "bot_id": bot["id"],
                "status": {"$in": ["open", "partial"]},
                "exchange_order_id": {"$nin": remaining_ids},
            },
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )
    else:
        await db.grid_orders.update_many(
            {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )

    status_reason = reason
    if remaining_ids or (close_position and not position_closed) or all_errors:
        parts = [reason]
        if remaining_ids:
            parts.append(f"{len(remaining_ids)} order(s) still open")
        if close_position and not position_closed:
            parts.append(f"position still open ({remaining_position})")
        if all_errors:
            parts.append(all_errors[0][:120])
        status_reason = " | ".join(parts)

    bot_update: dict[str, Any] = {
        "status": "stopped",
        "status_reason": status_reason,
        "stopped_at": now_iso,
        "reserved_margin": 0.0,
        "updated_at": now_iso,
    }
    if close_position and position_closed and remaining_position == 0:
        bot_update["position_size"] = 0
        bot_update["entry_price"] = 0.0
        bot_update["unrealized_pnl"] = 0.0
    elif remaining_position is not None:
        bot_update["position_size"] = remaining_position

    await db.bots.update_one({"id": bot["id"]}, {"$set": bot_update})
    await record_event(
        "warning" if (remaining_ids or (close_position and not position_closed) or all_errors) else "info",
        "bot_stopped",
        f"Live bot {bot['symbol']} stopped: cancelled={cancelled_count}, remaining_orders={len(remaining_ids)}, pos_closed={position_closed} ({reason})",
        bot_id=bot["id"],
    )
    return {
        "ok": len(remaining_ids) == 0 and (not close_position or position_closed),
        "cancelled_count": cancelled_count,
        "remaining_orders": len(remaining_ids),
        "position_closed": position_closed,
        "remaining_position": remaining_position,
        "errors": all_errors,
    }


async def start_live_hedged_bot_orders(bot: dict[str, Any], mark_price: float) -> dict[str, Any]:
    """Place REAL dual-side Hedged (L+S) orders across TWO Delta sub-accounts.

    - Long (BUY) leg -> primary API key (role='primary')
    - Short (SELL) leg -> Short Sub-Account API key (role='hedge_short')
    Because Delta Exchange isolates positions per sub-account, Long & Short NEVER net out.
    """
    db = get_db()
    long_client = await DeltaClient.from_settings(require_keys=True, role="primary")
    short_client = await DeltaClient.from_settings(require_keys=True, role="hedge_short")

    exchange_prod = await _resolve_exchange_product(long_client, bot["symbol"])
    if not exchange_prod:
        msg = f"Symbol '{bot['symbol']}' is not available on {long_client.base_url}."
        raise DeltaApiError(400, msg)

    product_id = int(exchange_prod["id"])
    resolved_symbol = str(exchange_prod["symbol"])
    tick_size = float(exchange_prod.get("tick_size") or bot["tick_size"] or 0.01)
    leverage = int(bot["leverage"])
    cpg = int(bot["contracts_per_grid"])

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$set": {
                "product_id": product_id,
                "exchange_symbol": resolved_symbol,
                "tick_size": tick_size,
                "status": "running",
                "updated_at": utcnow_iso(),
            }
        },
    )

    for role_name, cli in (("primary/L", long_client), ("short/S", short_client)):
        try:
            await cli.set_leverage(product_id, leverage)
        except DeltaApiError as exc:
            errors_log.warning("set_leverage(%s, %s, %d) note: %s", role_name, resolved_symbol, leverage, exc.message)

    long_placed = 0
    short_placed = 0
    failed = 0
    errs: list[str] = []
    now_iso = utcnow_iso()

    for idx, lvl in enumerate(bot["levels"]):
        price_str = format_price_str(lvl, tick_size)

        # Long BUY leg on primary account
        cid_l = make_hedge_client_order_id(bot["id"], "L", idx, "buy")
        try:
            res_l = await long_client.place_order(
                product_id=product_id,
                size=cpg,
                side="buy",
                order_type="limit_order",
                limit_price=price_str,
                post_only=True,
                reduce_only=False,
                client_order_id=cid_l,
            )
            await db.grid_orders.insert_one({
                "client_order_id": cid_l,
                "exchange_order_id": str(res_l.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": resolved_symbol,
                "leg": "L",
                "account_role": "primary",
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
            long_placed += 1
            orders_log.info("[LIVE HEDGE L] %s L%d BUY %d @ %s cid=%s", resolved_symbol, idx, cpg, price_str, cid_l)
        except DeltaApiError as exc:
            failed += 1
            if len(errs) < 4:
                errs.append(f"L{idx} BUY (primary): {exc.message}")
            errors_log.warning("[LIVE HEDGE L] Rejected %s L%d: %s", resolved_symbol, idx, exc.message)

        # Short SELL leg on Short sub-account
        cid_s = make_hedge_client_order_id(bot["id"], "S", idx, "sell")
        try:
            res_s = await short_client.place_order(
                product_id=product_id,
                size=cpg,
                side="sell",
                order_type="limit_order",
                limit_price=price_str,
                post_only=True,
                reduce_only=False,
                client_order_id=cid_s,
            )
            await db.grid_orders.insert_one({
                "client_order_id": cid_s,
                "exchange_order_id": str(res_s.get("id") or ""),
                "bot_id": bot["id"],
                "symbol": resolved_symbol,
                "leg": "S",
                "account_role": "hedge_short",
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
            short_placed += 1
            orders_log.info("[LIVE HEDGE S] %s L%d SELL %d @ %s cid=%s", resolved_symbol, idx, cpg, price_str, cid_s)
        except DeltaApiError as exc:
            failed += 1
            if len(errs) < 4:
                errs.append(f"L{idx} SELL (short sub-account): {exc.message}")
            errors_log.warning("[LIVE HEDGE S] Rejected %s L%d: %s", resolved_symbol, idx, exc.message)

    return {
        "placed": long_placed + short_placed,
        "long_placed": long_placed,
        "short_placed": short_placed,
        "failed": failed,
        "errors": errs,
        "resolved_symbol": resolved_symbol,
        "product_id": product_id,
        "endpoint": long_client.base_url,
    }


async def stop_live_hedged_bot(
    bot: dict[str, Any],
    close_position: bool,
    reason: str = "manual_stop",
    keep_for_restart: bool = False,
) -> dict[str, Any]:
    """Cancel all Long+Short orders across both sub-accounts and close verified positions."""
    db = get_db()
    now_iso = utcnow_iso()
    ref_px = float(bot.get("mark_price") or 0.0)
    cancelled_total = 0
    remaining_ids: list[str] = []
    all_errors: list[str] = []
    pos_closed_all = True
    remaining_pos_total = 0

    open_orders = await db.grid_orders.find(
        {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}}
    ).to_list(length=4000)

    for role_name, leg_code, close_side in (("primary", "L", "sell"), ("hedge_short", "S", "buy")):
        try:
            cli = await DeltaClient.from_settings(require_keys=True, role=role_name)
            cancel_res = await _cancel_bot_orders_on_exchange(cli, bot, open_orders, leg_code=leg_code)
            cancelled_total += cancel_res["cancelled_count"]
            remaining_ids.extend(cancel_res["remaining_ids"])
            all_errors.extend([f"[{leg_code}] {e}" for e in cancel_res["errors"]])

            if close_position:
                cid = make_hedge_client_order_id(bot["id"], leg_code, 998, close_side)
                close_res = await _close_verified_position_on_exchange(cli, bot, cid)
                if not close_res["closed"]:
                    pos_closed_all = False
                if close_res["remaining_position"]:
                    remaining_pos_total += abs(int(close_res["remaining_position"]))
                all_errors.extend([f"[{leg_code}] {e}" for e in close_res["errors"]])
        except DeltaApiError as exc:
            msg = f"[{leg_code}] Error stopping live hedged leg on {bot['symbol']}: {exc.message}"
            all_errors.append(msg)
            pos_closed_all = False
            errors_log.error(msg)

    if remaining_ids:
        await db.grid_orders.update_many(
            {
                "bot_id": bot["id"],
                "status": {"$in": ["open", "partial"]},
                "exchange_order_id": {"$nin": remaining_ids},
            },
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )
    else:
        await db.grid_orders.update_many(
            {"bot_id": bot["id"], "status": {"$in": ["open", "partial"]}},
            {"$set": {"status": "cancelled", "updated_at": now_iso}},
        )

    report = _build_final_report(bot, ref_px, reason)
    if keep_for_restart:
        await db.bots.update_one(
            {"id": bot["id"]},
            {"$inc": {"restart_count": 1}, "$push": {"cycle_reports": report}, "$set": {"updated_at": now_iso}},
        )
    else:
        status_reason = reason
        if remaining_ids or (close_position and not pos_closed_all) or all_errors:
            parts = [reason]
            if remaining_ids:
                parts.append(f"{len(remaining_ids)} order(s) still open")
            if close_position and not pos_closed_all:
                parts.append(f"position still open ({remaining_pos_total})")
            if all_errors:
                parts.append(all_errors[0][:120])
            status_reason = " | ".join(parts)
        await db.bots.update_one(
            {"id": bot["id"]},
            {
                "$set": {
                    "status": "stopped",
                    "status_reason": status_reason,
                    "stopped_at": now_iso,
                    "final_report": report,
                    "reserved_margin": 0.0,
                    "updated_at": now_iso,
                }
            },
        )
        await record_event(
            "warning" if (remaining_ids or (close_position and not pos_closed_all) or all_errors) else "info",
            "hedged_live_stopped",
            f"Live Hedged bot {bot['symbol']} stopped: cancelled={cancelled_total}, remaining={len(remaining_ids)}, pos_closed={pos_closed_all} ({reason})",
            bot_id=bot["id"],
        )
    return {
        "ok": len(remaining_ids) == 0 and (not close_position or pos_closed_all),
        "cancelled_count": cancelled_total,
        "remaining_orders": len(remaining_ids),
        "position_closed": pos_closed_all if close_position else True,
        "remaining_position": remaining_pos_total if close_position else 0,
        "errors": all_errors,
    }


bot_worker = BotWorker()
