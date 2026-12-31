"""Spec-exact unit tests matching the attached PDF & Excel Calculator worked examples."""

import pytest

from backend.bot_engine import (
    apply_fill_to_position,
    compute_unrealized_pnl,
    next_order_after_fill,
    plan_initial_orders,
)
from backend.dca_engine import build_dca_ladder
from backend.grid_math import (
    estimate_liquidation_price,
    estimate_pionex_grid_launch,
    linspace_levels,
    validate_grid_config,
)


def test_excel_calculator_worked_example_exact_values():
    """Matches Calculator sheet: L=60000, U=80000, N=10, P=70500, inv=100, lev=2x."""
    long_est = estimate_pionex_grid_launch(
        lower_price=60000, upper_price=80000, grid_count=10,
        mark_price=70500, investment=100, leverage=2, direction="long",
        contract_value=0.001, maker_fee=0.0002,
    )
    assert long_est["price_gap"] == 2000
    assert long_est["buys_below"] == 5
    assert long_est["sells_above"] == 5
    assert long_est["empty_level"] == 70000
    assert long_est["sum_buy_prices"] == 320000
    assert long_est["sum_sell_prices"] == 380000
    assert long_est["estimate_margin_used"] == pytest.approx(52.42, abs=0.01)
    assert long_est["estimate_position_notional"] == pytest.approx(104.83, abs=0.01)
    assert long_est["estimate_coin_qty"] == pytest.approx(0.001487, abs=1e-6)

    short_est = estimate_pionex_grid_launch(
        lower_price=60000, upper_price=80000, grid_count=10,
        mark_price=70500, investment=100, leverage=2, direction="short",
        contract_value=0.001, maker_fee=0.0002,
    )
    assert short_est["estimate_margin_used"] == pytest.approx(48.12, abs=0.01)
    assert short_est["estimate_position_notional"] == pytest.approx(96.25, abs=0.01)
    assert short_est["estimate_coin_qty"] == pytest.approx(0.001365, abs=1e-6)

    neutral_est = estimate_pionex_grid_launch(
        lower_price=60000, upper_price=80000, grid_count=10,
        mark_price=70500, investment=100, leverage=2, direction="neutral",
        contract_value=0.001, maker_fee=0.0002,
    )
    assert neutral_est["estimate_margin_used"] == 0.0
    assert neutral_est["estimate_position_notional"] == 0.0

    # Excel rows 24–26: different current prices
    p645 = estimate_pionex_grid_launch(60000, 80000, 10, 64500, 100, 2, "long")
    p645_s = estimate_pionex_grid_launch(60000, 80000, 10, 64500, 100, 2, "short")
    assert p645["buys_below"] == 2
    assert p645["estimate_margin_used"] == pytest.approx(80.88, abs=0.01)
    assert p645_s["estimate_margin_used"] == pytest.approx(18.09, abs=0.01)

    p765 = estimate_pionex_grid_launch(60000, 80000, 10, 76500, 100, 2, "long")
    p765_s = estimate_pionex_grid_launch(60000, 80000, 10, 76500, 100, 2, "short")
    assert p765["buys_below"] == 8
    assert p765["estimate_margin_used"] == pytest.approx(22.21, abs=0.01)
    assert p765_s["estimate_margin_used"] == pytest.approx(79.48, abs=0.01)


def test_pdf_section5_worked_example_all_three_modes():
    """PDF §5: L=60000, U=80000, N=10, P=70500, q=0.001 BTC (1 contract)."""
    levels = linspace_levels(60000, 80000, 10, tick_size=1.0)
    assert len(levels) == 11

    # LONG: buys 5 contracts at 70500, 5 buys (60k..68k), 5 sells (72k..80k), 70k empty!
    l_orders, l_init = plan_initial_orders(levels, 70500, "long", 1, open_initial_position=True)
    assert len(l_orders) == 10  # ALWAYS exactly N live orders!
    assert l_init == 5
    assert [o.price for o in l_orders if o.side == "buy"] == [60000, 62000, 64000, 66000, 68000]
    assert [o.price for o in l_orders if o.side == "sell"] == [72000, 74000, 76000, 78000, 80000]
    assert 70000 not in [o.price for o in l_orders]

    # Simulate fall to 60000: all 5 buys fill -> Long 0.010 BTC, unrealized loss -72.50 USDT
    pos, entry, _ = apply_fill_to_position(0, 0.0, "buy", 70500, l_init, 0.001)
    for px in [68000, 66000, 64000, 62000, 60000]:
        pos, entry, _ = apply_fill_to_position(pos, entry, "buy", px, 1, 0.001)
    assert pos == 10
    assert compute_unrealized_pnl(pos, entry, 60000, 0.001) == pytest.approx(-72.50, abs=0.01)

    # Simulate rise to 80000 from start: all 5 sells fill -> Position 0
    pos_up, entry_up, _ = apply_fill_to_position(0, 0.0, "buy", 70500, l_init, 0.001)
    for px in [72000, 74000, 76000, 78000, 80000]:
        pos_up, entry_up, _ = apply_fill_to_position(pos_up, entry_up, "sell", px, 1, 0.001)
    assert pos_up == 0

    # SHORT: sells 5 contracts at 70500, rises to 80000 -> Short 0.010, loss -67.50 USDT
    s_orders, s_init = plan_initial_orders(levels, 70500, "short", 1, open_initial_position=True)
    assert len(s_orders) == 10
    assert s_init == -5
    pos_s, entry_s, _ = apply_fill_to_position(0, 0.0, "sell", 70500, abs(s_init), 0.001)
    for px in [72000, 74000, 76000, 78000, 80000]:
        pos_s, entry_s, _ = apply_fill_to_position(pos_s, entry_s, "sell", px, 1, 0.001)
    assert pos_s == -10
    assert compute_unrealized_pnl(pos_s, entry_s, 80000, 0.001) == pytest.approx(-67.50, abs=0.01)

    # NEUTRAL: 0 initial position, falls to 60k -> loss -20 USDT; rises to 80k -> loss -20 USDT
    n_orders, n_init = plan_initial_orders(levels, 70500, "neutral", 1, open_initial_position=True)
    assert n_init == 0
    assert len(n_orders) == 10
    pos_n, entry_n = 0, 0.0
    for px in [68000, 66000, 64000, 62000, 60000]:
        pos_n, entry_n, _ = apply_fill_to_position(pos_n, entry_n, "buy", px, 1, 0.001)
    assert pos_n == 5
    assert compute_unrealized_pnl(pos_n, entry_n, 60000, 0.001) == pytest.approx(-20.00, abs=0.01)

    # Completed pair 70,000 -> 72,000 at 0.02% maker fee = net ~1.9716 USDT
    gross = (72000 - 70000) * 0.001
    both_fees = (70000 + 72000) * 0.001 * 0.0002
    assert both_fees == pytest.approx(0.0284, abs=1e-4)
    assert (gross - both_fees) == pytest.approx(1.9716, abs=1e-4)


def test_orders_per_side_cap():
    levels = linspace_levels(60000, 80000, 10, tick_size=1.0)
    orders, init_qty = plan_initial_orders(levels, 70500, "long", 1, open_initial_position=True, orders_per_side=2)
    assert init_qty == 5
    assert [o.price for o in orders if o.side == "buy"] == [66000, 68000]
    assert [o.price for o in orders if o.side == "sell"] == [72000, 74000]


def test_dca_multiplicative_worked_example_pdf_section8():
    """PDF §8: entry 100, d=2%, v=2, 3 safety orders, tp=1.5%, total 8 shares."""
    ladder = build_dca_ladder(
        entry_price=100.0,
        direction="long",
        base_order_size=1,
        safety_order_size=1,
        max_safety_orders=3,
        price_deviation_pct=2.0,
        step_scale=1.0,
        volume_scale=2.0,
        take_profit_pct=1.5,
        contract_value=1.0,
        leverage=2,
        tick_size=0.01,
    )
    assert ladder["total_contracts"] == 8
    assert ladder["base_tp_price"] == pytest.approx(101.50, abs=0.01)
    sos = ladder["safety_orders"]
    assert [so["trigger_price"] for so in sos] == [98.00, 96.04, 94.12]
    assert [so["size"] for so in sos] == [1, 2, 4]
    assert [so["cum_qty"] for so in sos] == [2, 4, 8]
    # Exact weighted average from rounded triggers
    assert sos[0]["new_avg_entry"] == pytest.approx(99.00, abs=0.02)
    assert sos[1]["new_avg_entry"] == pytest.approx(97.52, abs=0.05)
    assert sos[2]["new_avg_entry"] == pytest.approx(95.82, abs=0.05)


def test_spec_validation_rejects_negative_profit_and_liq_in_range():
    # Reject grid where profit per pair after fees <= 0
    bad_fee = validate_grid_config(
        lower_price=100.0, upper_price=100.5, grid_count=50,
        contracts_per_grid=1, leverage=2, max_leverage=50,
        investment=5000.0, available_balance=10000.0,
        tick_size=0.01, contract_value=1.0, direction="long",
        maker_fee=0.0005, mark_price=100.25, enforce_spec_guards=True,
    )
    assert bad_fee["valid"] is False
    assert any("after fees" in e for e in bad_fee["errors"])

    # Reject setup where estimated liquidation price is inside [L, U]
    bad_liq = validate_grid_config(
        lower_price=60000.0, upper_price=80000.0, grid_count=10,
        contracts_per_grid=1, leverage=20, max_leverage=50,
        investment=1000.0, available_balance=10000.0,
        tick_size=1.0, contract_value=0.001, direction="long",
        maker_fee=0.0002, mark_price=70500.0, enforce_spec_guards=True,
    )
    assert bad_liq["valid"] is False
    assert bad_liq["liquidation_in_range"] is True
    assert any("liquidation price" in e.lower() for e in bad_liq["errors"])

    # Extra margin pushes liquidation price further away (spec §6)
    liq_no_extra = estimate_liquidation_price(70000, 10, "long", 0.5, extra_margin=0.0, position_notional_qty=0.01)
    liq_with_extra = estimate_liquidation_price(70000, 10, "long", 0.5, extra_margin=200.0, position_notional_qty=0.01)
    assert liq_with_extra < liq_no_extra


@pytest.mark.asyncio
async def test_duplicate_fill_and_partial_fill_handling(monkeypatch):
    """Spec §10: WS and 15s REST reconcile report same fill -> handle ONLY ONCE;
    partial fill places opposite order ONLY for filled delta quantity.
    """
    from backend import safety, worker

    class FakeCollection:
        def __init__(self, docs=None):
            self.docs = list(docs or [])

        async def find_one(self, filt, proj=None):
            for d in self.docs:
                if all(d.get(k) == v for k, v in filt.items()):
                    return dict(d)
            return None

        async def insert_one(self, doc):
            self.docs.append(dict(doc))

        async def update_one(self, filt, upd):
            for d in self.docs:
                if all(d.get(k) == v for k, v in filt.items()):
                    for k, v in (upd.get("$set") or {}).items():
                        d[k] = v
                    return

    class FakeDB:
        def __init__(self):
            self.grid_orders = FakeCollection([{
                "client_order_id": "gabc123451b0000",
                "bot_id": "abc123456789",
                "symbol": "BTCUSD",
                "level_index": 1,
                "price": 62000.0,
                "side": "buy",
                "size": 4,
                "filled_size": 0,
                "status": "open",
            }])
            self.bots = FakeCollection([{
                "id": "abc123456789",
                "symbol": "BTCUSD",
                "status": "running",
                "direction": "long",
                "levels": [60000.0, 62000.0, 64000.0],
                "contract_value": 0.001,
                "maker_fee": 0.0002,
                "position_size": 0,
                "entry_price": 0.0,
                "realized_pnl": 0.0,
                "grid_profit": 0.0,
                "trading_fees": 0.0,
                "fills_count": 0,
            }])
            self.fills = FakeCollection()

    fake_db = FakeDB()
    replacements = []

    async def fake_replace(bot, idx, side, qty, **kwargs):
        replacements.append((idx, side, qty))

    bw = worker.BotWorker()
    monkeypatch.setattr(worker, "get_db", lambda: fake_db)
    monkeypatch.setattr(safety, "get_db", lambda: fake_db)
    monkeypatch.setattr(bw, "_place_live_replacement", fake_replace)

    # First partial fill (2 of 4) reported by WS
    fill_event = {"id": "fill-1", "client_order_id": "gabc123451b0000", "price": 62000.0, "size": 2, "side": "buy", "commission": 0.0248}
    await bw._handle_live_fill(fill_event)
    # EXACT same fill reported again by 15s REST reconcile -> MUST BE IGNORED!
    await bw._handle_live_fill(fill_event)

    assert len(fake_db.fills.docs) == 1
    assert fake_db.bots.docs[0]["position_size"] == 2
    assert fake_db.bots.docs[0]["trading_fees"] == pytest.approx(0.0248, abs=1e-6)
    assert fake_db.grid_orders.docs[0]["status"] == "partial"
    assert fake_db.grid_orders.docs[0]["filled_size"] == 2
    # Opposite order placed ONLY for the filled delta (2), NOT full size (4)!
    assert replacements == [(1, "buy", 2)]


@pytest.mark.asyncio
async def test_restart_recovery_repairs_only_missing_levels(monkeypatch):
    """Spec §10: On restart, read open orders & position from Delta FIRST, then repair
    missing levels ONLY without duplicating existing open orders.
    """
    from backend import safety, worker

    class FakeCursor:
        def __init__(self, items):
            self._items = items

        async def to_list(self, length=None):
            return list(self._items)

    class FakeCollection:
        def __init__(self, docs=None):
            self.docs = list(docs or [])

        def find(self, filt, proj=None):
            res = []
            for d in self.docs:
                ok = True
                for k, v in filt.items():
                    if isinstance(v, dict) and "$in" in v:
                        if d.get(k) not in v["$in"]:
                            ok = False
                    elif d.get(k) != v:
                        ok = False
                if ok:
                    res.append(dict(d))
            return FakeCursor(res)

        async def insert_one(self, doc):
            self.docs.append(dict(doc))

        async def update_one(self, filt, upd):
            return None

    class FakeDB:
        def __init__(self):
            # L0 (buy 60k) and L3 (sell 66k) are ALREADY open -> MUST NOT be duplicated!
            self.grid_orders = FakeCollection([
                {"bot_id": "bot1", "level_index": 0, "status": "open", "client_order_id": "gbot10b", "side": "buy", "price": 60000.0, "size": 1},
                {"bot_id": "bot1", "level_index": 3, "status": "open", "client_order_id": "gbot13s", "side": "sell", "price": 66000.0, "size": 1},
            ])
            self.events = FakeCollection()

    fake_db = FakeDB()
    placed = []

    class FakeDelta:
        async def place_order(self, **kwargs):
            placed.append(kwargs)
            return {"id": 900 + len(placed)}

    bw = worker.BotWorker()

    async def fake_reconcile(bots, prices):
        return None

    async def fake_client(**kw):
        return FakeDelta()

    monkeypatch.setattr(worker, "get_db", lambda: fake_db)
    monkeypatch.setattr(safety, "get_db", lambda: fake_db)
    monkeypatch.setattr(bw, "reconcile_live_bots", fake_reconcile)
    monkeypatch.setattr(worker.DeltaClient, "from_settings", classmethod(lambda cls, **kw: fake_client(**kw)))

    bot = {
        "id": "bot1",
        "symbol": "BTCUSD",
        "product_id": 27,
        "status": "running",
        "direction": "neutral",
        "levels": [60000.0, 62000.0, 64000.0, 66000.0, 68000.0],  # P=64k -> L2 empty, L0/L1 buys, L3/L4 sells
        "contracts_per_grid": 1,
        "tick_size": 1.0,
        "position_size": 0,
        "max_position": 10,
    }
    repaired = await bw.repair_missing_levels_on_restart([bot], {"BTCUSD": 64000.0})
    # Only L1 (62000 buy) and L4 (68000 sell) should be placed; L0 and L3 left untouched!
    assert repaired == 2
    assert {(o["side"], o["limit_price"]) for o in placed} == {("buy", "62000"), ("sell", "68000")}


@pytest.mark.asyncio
async def test_paired_grid_profit_positive_even_when_avg_entry_pnl_negative(monkeypatch):
    """Reproduces the exact OILUSD screenshot scenario:
    4 sells open Short 4 at 134.55, 135.17, 135.79, 136.41 (avg=135.48).
    Paired BUY for the top 136.41 sell fills at 135.79:
      - Avg-Entry Realized PnL is negative (-0.031)
      - TRUE Pionex Grid Pair Profit MUST BE POSITIVE (+$0.0566 after both fees!)
      - Resting post-only limit BUY MUST fill at 135.79 (NO artificial slippage worse than limit!)
    """
    from backend import paper_engine

    class FakeCursor:
        def __init__(self, items):
            self._items = items

        async def to_list(self, length=None):
            return list(self._items)

    class FakeCollection:
        def __init__(self, docs=None):
            self.docs = list(docs or [])

        def find(self, filt, proj=None):
            res = []
            for d in self.docs:
                ok = True
                for k, v in filt.items():
                    if isinstance(v, dict) and "$in" in v:
                        if d.get(k) not in v["$in"]:
                            ok = False
                    elif d.get(k) != v:
                        ok = False
                if ok:
                    res.append(dict(d))
            return FakeCursor(res)

        async def insert_one(self, doc):
            self.docs.append(dict(doc))

        async def update_one(self, filt, upd):
            for d in self.docs:
                if all(d.get(k) == v for k, v in filt.items()):
                    for k, v in (upd.get("$set") or {}).items():
                        d[k] = v
                    return

    class FakeDB:
        def __init__(self):
            self.grid_orders = FakeCollection([{
                "client_order_id": "goil1",
                "bot_id": "oilbot",
                "symbol": "OILUSD",
                "level_index": 3,
                "price": 135.79,
                "side": "buy",
                "size": 1,
                "filled_size": 0,
                "reduce_only": False,
                "post_only": True,
                "paired_entry_price": 136.41,
                "paired_entry_fee_unit": 136.41 * 0.1 * 0.0002,
                "status": "open",
            }])
            self.bots = FakeCollection([{
                "id": "oilbot",
                "symbol": "OILUSD",
                "status": "running",
                "direction": "neutral",
                "levels": [133.93, 134.55, 135.17, 135.79, 136.41, 137.03],
                "contract_value": 0.1,
                "maker_fee": 0.0002,
                "slippage_pct": 0.10,  # would have shifted limit buy UP to 135.93 before fix!
                "tick_size": 0.01,
                "leverage": 3,
                "maintenance_margin": 0.5,
                "position_size": -4,
                "entry_price": 135.48,  # avg of 134.55, 135.17, 135.79, 136.41
                "realized_pnl": 0.0,
                "grid_profit": 0.0,
                "trading_fees": 0.0,
                "total_slippage_cost": 0.0,
                "fills_count": 4,
                "max_position": 20,
            }])
            self.fills = FakeCollection()

    fake_db = FakeDB()
    monkeypatch.setattr(paper_engine, "get_db", lambda: fake_db)

    await paper_engine.tick_paper_bot(fake_db.bots.docs[0], mark_price=135.75)

    fill = fake_db.fills.docs[0]
    bot = fake_db.bots.docs[0]
    # 1. Resting post-only limit BUY filled at exact limit price 135.79 (NO artificial slippage!)
    assert fill["price"] == 135.79
    assert fill["slippage_cost"] == 0.0
    # 2. Avg-entry realized PnL looks negative (-0.031) due to weighted average accounting
    assert fill["realized_pnl"] == pytest.approx(-0.031, abs=0.001)
    # 3. TRUE Pionex Grid Pair Profit is POSITIVE (+0.0566 after BOTH fees!)
    assert fill["grid_profit_delta"] > 0.05
    assert bot["grid_profit"] == pytest.approx((136.41 - 135.79) * 0.1 - (136.41 + 135.79) * 0.1 * 0.0002, abs=1e-4)
    # 4. Replacement opening SELL at L4 (136.41) has paired_entry_price=None (fresh cycle!)
    new_orders = [o for o in fake_db.grid_orders.docs if o["status"] == "open"]
    assert len(new_orders) == 1
    assert new_orders[0]["side"] == "sell"
    assert new_orders[0]["price"] == 136.41
    assert new_orders[0]["paired_entry_price"] is None
