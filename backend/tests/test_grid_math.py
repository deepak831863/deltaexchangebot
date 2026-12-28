import pytest

from backend.grid_math import (
    apply_slippage_price,
    calculate_required_margin,
    calculate_slippage_cost,
    estimate_liquidation_price,
    is_bot_client_order_id,
    linspace_levels,
    make_client_order_id,
    profit_per_grid_pct,
    snap_price,
    validate_grid_config,
)


def test_linspace_levels_slvonusd_preset():
    # Preset: SLVONUSD, 49 to 55, step 0.50 (12 grids)
    levels = linspace_levels(49.0, 55.0, 12, tick_size=0.01)
    assert len(levels) == 13
    assert levels[0] == 49.0
    assert levels[-1] == 55.0
    for i in range(1, len(levels)):
        assert levels[i] - levels[i - 1] == pytest.approx(0.50, abs=1e-6)


def test_snap_price_respects_tick_size():
    assert snap_price(48234.3, 0.5) == 48234.5
    assert snap_price(48234.2, 0.5) == 48234.0
    assert snap_price(37.717, 0.01) == 37.72


def test_profit_per_grid_after_fees():
    # step=0.50, price=50.0 -> gross 1.0%, round-trip maker fee 2*0.0001 = 0.02% -> net 0.98%
    net = profit_per_grid_pct(step=0.50, ref_price=50.0, maker_fee=0.0001)
    assert net == pytest.approx(0.98, abs=1e-6)


def test_required_margin_and_liquidation():
    levels = [49.0, 50.0, 51.0]
    # contract_value = 0.1, 1 contract per grid, 2x leverage
    margin = calculate_required_margin(levels, contracts_per_grid=1, contract_value=0.1, leverage=2)
    assert margin == pytest.approx((15.0) / 2.0, abs=1e-6)

    liq_long = estimate_liquidation_price(50.0, leverage=2, direction="long", maintenance_margin_pct=0.5)
    liq_short = estimate_liquidation_price(50.0, leverage=2, direction="short", maintenance_margin_pct=0.5)
    assert liq_long < 50.0
    assert liq_short > 50.0


def test_client_order_id_starts_with_g_and_bounded():
    cid = make_client_order_id("abcdef123456", 12, "buy")
    assert cid.startswith("g")
    assert len(cid) <= 32
    assert is_bot_client_order_id(cid)
    assert not is_bot_client_order_id("manual-123")


def test_validate_grid_config_blocks_low_funds_and_bad_grids():
    res = validate_grid_config(
        lower_price=49.0,
        upper_price=55.0,
        grid_count=1,
        contracts_per_grid=1,
        leverage=2,
        max_leverage=50,
        investment=10.0,
        available_balance=5.0,
        tick_size=0.01,
        contract_value=0.1,
    )
    assert not res["valid"]
    assert len(res["errors"]) >= 2


def test_apply_slippage_and_cost():
    buy_px = apply_slippage_price(100.0, "buy", slippage_pct=0.5, tick_size=0.01)
    sell_px = apply_slippage_price(100.0, "sell", slippage_pct=0.5, tick_size=0.01)
    assert buy_px == pytest.approx(100.50, abs=1e-6)
    assert sell_px == pytest.approx(99.50, abs=1e-6)

    assert apply_slippage_price(100.0, "buy", slippage_pct=0.0, tick_size=0.01) == 100.0

    # Slippage cost for 2 contracts with contract_value=0.1
    assert calculate_slippage_cost(100.0, buy_px, "buy", 2, 0.1) == pytest.approx(0.10, abs=1e-6)
    assert calculate_slippage_cost(100.0, sell_px, "sell", 2, 0.1) == pytest.approx(0.10, abs=1e-6)
