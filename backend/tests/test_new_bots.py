import pytest

from backend.bot_catalog import BOT_TYPE_MAP, BOT_TYPES
from backend.dca_engine import build_dca_ladder, make_dca_client_order_id


def test_bot_catalog_has_exact_four_bots():
    ids = [b["id"] for b in BOT_TYPES]
    assert ids == ["futures_grid", "cross_margin_grid", "futures_dca", "futures_moon", "adaptive_infinity_grid"]
    assert BOT_TYPE_MAP["futures_moon"]["defaults"]["spacing_type"] == "geometric"
    assert BOT_TYPE_MAP["futures_moon"]["defaults"]["direction"] == "long"
    assert BOT_TYPE_MAP["futures_moon"]["defaults"]["lower_pct_offset"] == -30.0
    assert BOT_TYPE_MAP["futures_moon"]["defaults"]["upper_pct_offset"] == 150.0


def test_dca_ladder_lowers_avg_entry_and_scales_orders():
    ladder = build_dca_ladder(
        entry_price=100.0,
        direction="long",
        base_order_size=1,
        safety_order_size=1,
        max_safety_orders=4,
        price_deviation_pct=2.0,
        step_scale=1.5,
        volume_scale=2.0,
        take_profit_pct=1.5,
        contract_value=1.0,
        leverage=2,
        tick_size=0.01,
    )
    sos = ladder["safety_orders"]
    assert len(sos) == 4
    # First SO triggers at 98.0 (2% below 100), volume scaled 1 -> 2 -> 4 -> 8
    assert sos[0]["trigger_price"] == pytest.approx(98.0, abs=0.01)
    assert [s["size"] for s in sos] == [1, 2, 4, 8]
    # Average entry must strictly decrease on every safety order for Long
    avgs = [100.0] + [s["new_avg_entry"] for s in sos]
    assert all(avgs[i] < avgs[i - 1] for i in range(1, len(avgs)))
    # TP price sits above final average entry
    assert sos[-1]["tp_price"] > sos[-1]["new_avg_entry"]
    assert ladder["total_contracts"] == 1 + 1 + 2 + 4 + 8
    assert ladder["min_required_margin"] == pytest.approx(ladder["total_notional"] / 2.0, abs=1e-4)


def test_dca_client_order_id_prefix():
    cid = make_dca_client_order_id("bot123456", "S1", "buy")
    assert cid.startswith("gD")
    assert len(cid) <= 32
