import pytest

from backend.dual_grid_engine import (
    compute_funding_delta,
    compute_hedged_net_pnl,
    make_hedge_client_order_id,
)
from backend.grid_math import (
    calculate_full_range_cost,
    linspace_levels,
    validate_grid_config,
)


def test_geometric_vs_arithmetic_spacing():
    arith = linspace_levels(100.0, 200.0, 4, tick_size=0.01, spacing_type="arithmetic")
    geom = linspace_levels(100.0, 200.0, 4, tick_size=0.01, spacing_type="geometric")
    assert len(arith) == 5 and len(geom) == 5
    assert arith[2] == pytest.approx(150.0, abs=0.01)
    # Geometric midpoint of 100 and 200 is sqrt(20000) ~= 141.42
    assert geom[2] == pytest.approx(141.42, abs=0.05)


def test_hedged_margin_requires_both_sides():
    levels = [100.0, 110.0, 120.0]
    single = calculate_full_range_cost(levels, 1, 1.0, leverage=2, direction="long")
    hedged = calculate_full_range_cost(levels, 1, 1.0, leverage=2, direction="hedged")
    assert hedged["full_range_notional"] == pytest.approx(single["full_range_notional"] * 2.0, abs=1e-6)
    assert hedged["min_required_margin"] == pytest.approx(single["min_required_margin"] * 2.0, abs=1e-6)


def test_honest_net_pnl_subtracts_fees_slippage_and_funding():
    # Equal buy/sell with zero price movement must be NEGATIVE after fees, slippage & funding!
    net = compute_hedged_net_pnl(
        long_realized=0.0,
        short_realized=0.0,
        long_unrealized=0.0,
        short_unrealized=0.0,
        trading_fees=1.25,
        slippage_cost=0.50,
        funding_fees=0.30,
    )
    assert net == pytest.approx(-2.05, abs=1e-6)


def test_funding_fee_accrual():
    # Balanced Long == Short -> net funding 0
    assert compute_funding_delta(5, 5, 100.0, 1.0, funding_rate=0.0001, elapsed_seconds=28800) == 0.0
    # Net Long pays positive funding rate
    assert compute_funding_delta(10, 0, 100.0, 1.0, funding_rate=0.001, elapsed_seconds=28800) == pytest.approx(1.0, abs=1e-6)
    # Net Short receives positive funding rate (negative cost)
    assert compute_funding_delta(0, 10, 100.0, 1.0, funding_rate=0.001, elapsed_seconds=28800) == pytest.approx(-1.0, abs=1e-6)


def test_hedge_client_order_ids_tagged_by_leg():
    l_cid = make_hedge_client_order_id("abc12345", "L", 3, "buy")
    s_cid = make_hedge_client_order_id("abc12345", "S", 3, "sell")
    assert l_cid.startswith("gL") and len(l_cid) <= 32
    assert s_cid.startswith("gS") and len(s_cid) <= 32
    assert l_cid != s_cid


def test_insufficient_free_balance_blocks_or_queues():
    # Bot 2 needs 50, only 40 free (because Bot 1 locked 100 of 140)
    blocked = validate_grid_config(
        lower_price=49.0,
        upper_price=51.0,
        grid_count=2,
        contracts_per_grid=1,
        leverage=3,
        max_leverage=50,
        investment=50.0,
        available_balance=40.0,
        tick_size=0.01,
        contract_value=1.0,
        direction="long",
        allow_queue_insufficient=False,
    )
    assert not blocked["valid"]
    assert blocked["insufficient_funds"] is True
    assert blocked["shortfall"] == pytest.approx(10.0, abs=1e-6)

    queued = validate_grid_config(
        lower_price=49.0,
        upper_price=51.0,
        grid_count=2,
        contracts_per_grid=1,
        leverage=3,
        max_leverage=50,
        investment=50.0,
        available_balance=40.0,
        tick_size=0.01,
        contract_value=1.0,
        direction="long",
        allow_queue_insufficient=True,
    )
    assert queued["valid"] is True
    assert queued["insufficient_funds"] is True
    assert queued["shortfall"] == pytest.approx(10.0, abs=1e-6)
