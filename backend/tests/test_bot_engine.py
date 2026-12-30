import pytest

from backend.bot_engine import (
    apply_fill_to_position,
    check_stop_loss_take_profit,
    compute_unrealized_pnl,
    next_order_after_fill,
    plan_initial_orders,
)


def test_long_initial_orders_without_initial_position():
    levels = [49.0, 50.0, 51.0, 52.0, 53.0]
    orders, init_qty = plan_initial_orders(levels, mark_price=51.0, direction="long", contracts_per_grid=1, open_initial_position=False)
    assert init_qty == 0
    assert len(orders) == 2
    assert all(o.side == "buy" and not o.reduce_only and o.post_only for o in orders)
    assert {o.level_index for o in orders} == {0, 1}


def test_long_initial_orders_with_initial_position():
    levels = [49.0, 50.0, 51.0, 52.0, 53.0]
    orders, init_qty = plan_initial_orders(levels, mark_price=51.0, direction="long", contracts_per_grid=2, open_initial_position=True)
    # 2 levels above 51 (52, 53) * 2 contracts = +4 initial buy
    assert init_qty == 4
    sells = [o for o in orders if o.side == "sell"]
    assert len(sells) == 2
    assert all(o.reduce_only for o in sells)


def test_short_initial_orders_mirror():
    levels = [49.0, 50.0, 51.0, 52.0, 53.0]
    orders, init_qty = plan_initial_orders(levels, mark_price=51.0, direction="short", contracts_per_grid=1, open_initial_position=True)
    assert init_qty == -2
    buys = [o for o in orders if o.side == "buy"]
    sells = [o for o in orders if o.side == "sell"]
    assert len(buys) == 2 and all(o.reduce_only for o in buys)
    assert len(sells) == 2 and all(not o.reduce_only for o in sells)


def test_neutral_places_buys_below_and_sells_above():
    levels = [49.0, 50.0, 51.0, 52.0, 53.0]
    orders, init_qty = plan_initial_orders(levels, mark_price=51.0, direction="neutral", contracts_per_grid=1)
    assert init_qty == 0
    assert {o.level_index for o in orders if o.side == "buy"} == {0, 1}
    assert {o.level_index for o in orders if o.side == "sell"} == {3, 4}


def test_fill_to_next_order_and_duplicate_guard():
    levels = [49.0, 50.0, 51.0, 52.0]
    # Long: buy at L1 fills -> reduce-only sell at L2
    nxt = next_order_after_fill(levels, 1, "buy", "long", 1, occupied_levels={0})
    assert nxt is not None
    assert nxt.level_index == 2
    assert nxt.side == "sell"
    assert nxt.reduce_only is True

    # If L2 is already occupied, MUST return None (no two orders on same level)
    blocked = next_order_after_fill(levels, 1, "buy", "long", 1, occupied_levels={0, 2})
    assert blocked is None

    # Sell at L2 fills -> buy at L1 again
    back = next_order_after_fill(levels, 2, "sell", "long", 1, occupied_levels={0})
    assert back is not None
    assert back.level_index == 1
    assert back.side == "buy"
    assert back.reduce_only is False

    # Short: sell at L2 fills -> reduce-only buy at L1
    s_nxt = next_order_after_fill(levels, 2, "sell", "short", 1, occupied_levels={3})
    assert s_nxt is not None
    assert s_nxt.level_index == 1
    assert s_nxt.side == "buy"
    assert s_nxt.reduce_only is True


def test_position_accounting_and_realized_pnl():
    pos, entry, rpnl = apply_fill_to_position(0, 0.0, "buy", 50.0, 2, contract_value=0.1)
    assert (pos, entry, rpnl) == (2, 50.0, 0.0)

    pos, entry, rpnl = apply_fill_to_position(pos, entry, "sell", 52.0, 1, contract_value=0.1)
    assert pos == 1
    assert entry == 50.0
    assert rpnl == pytest.approx(0.2, abs=1e-6)

    upnl = compute_unrealized_pnl(pos, entry, 51.0, contract_value=0.1)
    assert upnl == pytest.approx(0.1, abs=1e-6)


def test_stop_loss_and_take_profit_triggers():
    assert check_stop_loss_take_profit("long", 48.0, stop_loss=48.5, take_profit=56.0) == "stop_loss"
    assert check_stop_loss_take_profit("long", 56.5, stop_loss=48.5, take_profit=56.0) == "take_profit"
    assert check_stop_loss_take_profit("short", 56.5, stop_loss=56.0, take_profit=48.0) == "stop_loss"
    assert check_stop_loss_take_profit("short", 47.5, stop_loss=56.0, take_profit=48.0) == "take_profit"
    assert check_stop_loss_take_profit("long", 51.0, stop_loss=48.5, take_profit=56.0) is None


def test_client_order_id_belongs_to_bot_all_formats():
    from backend.grid_math import client_order_id_belongs_to_bot, make_client_order_id
    from backend.dca_engine import make_dca_client_order_id
    from backend.dual_grid_engine import make_hedge_client_order_id

    bot_id = "99a845966508"
    other_id = "11b223344556"

    grid_cid = make_client_order_id(bot_id, 3, "buy")
    dca_cid = make_dca_client_order_id(bot_id, "S1", "buy")
    hedge_l_cid = make_hedge_client_order_id(bot_id, "L", 2, "buy")
    hedge_s_cid = make_hedge_client_order_id(bot_id, "S", 2, "sell")

    assert client_order_id_belongs_to_bot(grid_cid, bot_id) is True
    assert client_order_id_belongs_to_bot(dca_cid, bot_id) is True
    assert client_order_id_belongs_to_bot(hedge_l_cid, bot_id) is True
    assert client_order_id_belongs_to_bot(hedge_s_cid, bot_id) is True
    assert client_order_id_belongs_to_bot(hedge_l_cid, bot_id, leg="L") is True
    assert client_order_id_belongs_to_bot(hedge_l_cid, bot_id, leg="S") is False
    assert client_order_id_belongs_to_bot(hedge_s_cid, bot_id, leg="S") is True

    # Must NOT match other bots or manual orders
    assert client_order_id_belongs_to_bot(grid_cid, other_id) is False
    assert client_order_id_belongs_to_bot("manual_order_123", bot_id) is False
    assert client_order_id_belongs_to_bot(None, bot_id) is False


@pytest.mark.asyncio
async def test_cancel_bot_orders_sweeps_remote_and_protects_manual():
    from backend.grid_math import make_client_order_id
    from backend.worker import _cancel_bot_orders_on_exchange

    bot_id = "99a845966508"
    other_bot = "aa11bb22cc33"
    tracked_cid = make_client_order_id(bot_id, 1, "buy")
    untracked_cid = make_client_order_id(bot_id, 2, "sell")
    other_cid = make_client_order_id(other_bot, 1, "buy")

    class FakeDelta:
        def __init__(self):
            self.orders = [
                {"id": 101, "product_id": 27, "client_order_id": tracked_cid},
                {"id": 102, "product_id": 27, "client_order_id": untracked_cid},  # NOT in local DB!
                {"id": 103, "product_id": 27, "client_order_id": other_cid},      # different bot
                {"id": 104, "product_id": 27, "client_order_id": "manual-999"},   # manual order
            ]
            self.cancelled = []

        async def get_open_orders(self, product_id=None):
            return list(self.orders)

        async def cancel_order(self, order_id, product_id):
            self.cancelled.append((int(order_id), int(product_id)))
            self.orders = [o for o in self.orders if int(o["id"]) != int(order_id)]
            return {}

    cli = FakeDelta()
    bot = {"id": bot_id, "symbol": "BTCUSD", "product_id": 27}
    local_orders = [{"exchange_order_id": "101", "client_order_id": tracked_cid}]

    res = await _cancel_bot_orders_on_exchange(cli, bot, local_orders)
    assert res["cancelled_count"] == 2
    assert res["remaining_count"] == 0
    assert {oid for oid, _ in cli.cancelled} == {101, 102}
    # Other bot and manual orders untouched
    assert {int(o["id"]) for o in cli.orders} == {103, 104}


@pytest.mark.asyncio
async def test_close_verified_position_uses_reduce_only_market_order():
    from backend.worker import _close_verified_position_on_exchange

    class FakeDelta:
        def __init__(self):
            self.pos = 10
            self.placed = []

        async def get_positions(self):
            return [{"product_id": 27, "size": self.pos}] if self.pos else []

        async def place_order(self, **kwargs):
            self.placed.append(kwargs)
            assert kwargs["order_type"] == "market_order"
            assert kwargs["reduce_only"] is True
            assert kwargs["side"] == "sell"
            assert kwargs["size"] == 10
            self.pos = 0
            return {"id": 555}

    cli = FakeDelta()
    res = await _close_verified_position_on_exchange(
        cli, {"id": "99a845966508", "symbol": "BTCUSD", "product_id": 27}, "g99a84596998s"
    )
    assert res["closed"] is True
    assert res["remaining_position"] == 0
    assert len(cli.placed) == 1


@pytest.mark.asyncio
async def test_start_live_bot_uses_fresh_ticker_and_market_init(monkeypatch):
    from backend import worker

    class FakeCollection:
        def __init__(self):
            self.docs = []

        async def insert_one(self, doc):
            self.docs.append(dict(doc))

        async def update_one(self, filt, upd):
            return None

    class FakeDB:
        def __init__(self):
            self.bots = FakeCollection()
            self.grid_orders = FakeCollection()
            self.fills = FakeCollection()

    class FakeDelta:
        base_url = "https://api.india.delta.exchange"

        def __init__(self):
            self.placed = []
            self.pos = 0

        async def get_products(self):
            return [{"id": 27, "symbol": "BTCUSD", "contract_type": "perpetual_futures", "tick_size": "0.5"}]

        async def get_ticker(self, symbol):
            return {"mark_price": "50000.0"}

        async def set_leverage(self, pid, lev):
            return {}

        async def get_positions(self):
            return [{"product_id": 27, "size": self.pos, "entry_price": "50000.0"}] if self.pos else []

        async def place_order(self, **kwargs):
            self.placed.append(kwargs)
            if kwargs["order_type"] == "market_order":
                self.pos = kwargs["size"] if kwargs["side"] == "buy" else -kwargs["size"]
                return {"id": 1, "average_fill_price": "50005.0"}
            return {"id": len(self.placed) + 1}

    fake_db = FakeDB()
    fake_cli = FakeDelta()

    monkeypatch.setattr(worker, "get_db", lambda: fake_db)
    monkeypatch.setattr(worker.DeltaClient, "from_settings", classmethod(lambda cls, **kw: _async_val(fake_cli)))

    async def _async_val(v):
        return v

    bot = {
        "id": "abc123456789",
        "symbol": "BTCUSD",
        "product_id": 27,
        "direction": "long",
        "levels": [48000.0, 49000.0, 50000.0, 51000.0, 52000.0],
        "contracts_per_grid": 1,
        "leverage": 5,
        "tick_size": 0.5,
        "slippage_pct": 0.01,
        "open_initial_position": True,
    }
    res = await worker.start_live_bot_orders(bot, mark_price=49000.0)  # stale caller price!

    # Fresh ticker (50000) used: 2 below (48k, 49k) buys + 2 above (51k, 52k) reduce-only sells + 1 init market buy of 2
    assert res["placed"] == 5
    assert res["failed"] == 0
    init_order = fake_cli.placed[0]
    assert init_order["order_type"] == "market_order"
    assert init_order["side"] == "buy"
    assert init_order["size"] == 2
    buys = [o for o in fake_cli.placed[1:] if o["side"] == "buy"]
    sells = [o for o in fake_cli.placed[1:] if o["side"] == "sell"]
    assert len(buys) == 2 and all(not o["reduce_only"] for o in buys)
    assert len(sells) == 2 and all(o["reduce_only"] for o in sells)
