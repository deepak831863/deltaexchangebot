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
