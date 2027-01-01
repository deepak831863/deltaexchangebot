"""Comprehensive unit, risk-guard, paper E2E, and 6-regime backtest tests for
the Hybrid Adaptive Infinity Grid Bot.
"""

import pytest

from backend.adaptive_infinity_engine import (
    adaptive_cid_belongs_to_bot,
    build_adaptive_levels,
    classify_volatility,
    compute_adaptive_spacing_pct,
    compute_atr_and_volatility,
    compute_order_diff,
    evaluate_risk_guards,
    generate_synthetic_candles,
    make_adaptive_client_order_id,
    run_adaptive_infinity_backtest,
    should_shift_grid,
)
from backend.grid_math import client_order_id_belongs_to_bot


def test_atr_volatility_classification_and_spacing_clamping():
    low_candles = generate_synthetic_candles("sideways", 100000.0, bars=30)
    vol = compute_atr_and_volatility(low_candles, 100000.0, atr_period=14)
    assert vol["atr"] > 0
    assert vol["regime"] in ("low", "normal", "high", "extreme")

    assert classify_volatility(0.4) == "low"
    assert classify_volatility(1.2) == "normal"
    assert classify_volatility(3.0) == "high"
    assert classify_volatility(6.0) == "extreme"

    # Clamped at min (and respects fee floor 2*0.02% + 0.05% = 0.09%)
    assert compute_adaptive_spacing_pct(0.1, volatility_multiplier=0.5, min_spacing_pct=0.3, max_spacing_pct=3.0) == 0.3
    # Scales with ATR * mult
    assert compute_adaptive_spacing_pct(2.0, volatility_multiplier=0.6, min_spacing_pct=0.3, max_spacing_pct=3.0) == 1.2
    # Clamped at max
    assert compute_adaptive_spacing_pct(10.0, volatility_multiplier=0.8, min_spacing_pct=0.3, max_spacing_pct=3.0) == 3.0


def test_build_adaptive_levels_respects_cap_and_symmetry():
    levels, low, high, empty_idx = build_adaptive_levels(
        center_price=100000.0, grid_count=40, spacing_pct=0.5, tick_size=0.5, max_active_grid_levels=20
    )
    assert len(levels) == 21  # 20 live orders + 1 empty center
    assert low < 100000.0 < high
    assert empty_idx == 10


def test_shift_threshold_and_cooldown():
    # Inside band -> no shift
    assert should_shift_grid(100000, 95000, 105000, shift_threshold_pct=1.0, last_shift_ts=0, cooldown_sec=300, now_ts=1000) is None
    # Slightly above upper (105500 < 106050) -> no shift
    assert should_shift_grid(105500, 95000, 105000, shift_threshold_pct=1.0, last_shift_ts=0, cooldown_sec=300, now_ts=1000) is None
    # Breached upper threshold -> shift UP
    assert should_shift_grid(106200, 95000, 105000, shift_threshold_pct=1.0, last_shift_ts=0, cooldown_sec=300, now_ts=1000) == "up"
    # Breached lower threshold -> shift DOWN
    assert should_shift_grid(93800, 95000, 105000, shift_threshold_pct=1.0, last_shift_ts=0, cooldown_sec=300, now_ts=1000) == "down"
    # Inside cooldown window -> blocked!
    assert should_shift_grid(106500, 95000, 105000, shift_threshold_pct=1.0, last_shift_ts=900, cooldown_sec=300, now_ts=1000) is None


def test_order_diff_preserves_valid_and_cancels_duplicates():
    existing = [
        {"id": "1", "side": "buy", "leg": "N", "price": 99000.0},
        {"id": "2", "side": "buy", "leg": "N", "price": 99000.0},  # duplicate!
        {"id": "3", "side": "buy", "leg": "N", "price": 94000.0},  # obsolete!
    ]
    desired = [
        {"side": "buy", "leg": "N", "price": 99000.0},
        {"side": "sell", "leg": "N", "price": 101000.0},
    ]
    to_cancel, to_place = compute_order_diff(existing, desired, tick_size=0.5)
    assert {c["id"] for c in to_cancel} == {"2", "3"}
    assert len(to_place) == 1 and to_place[0]["price"] == 101000.0


def test_adaptive_client_order_id_matches_both_helpers():
    bot_id = "ab12cd34ef56"
    cid_n = make_adaptive_client_order_id(bot_id, 4, "buy", "N")
    cid_l = make_adaptive_client_order_id(bot_id, 4, "buy", "L")
    cid_s = make_adaptive_client_order_id(bot_id, 4, "sell", "S")
    assert cid_n.startswith("gAN")
    assert adaptive_cid_belongs_to_bot(cid_n, bot_id) is True
    assert client_order_id_belongs_to_bot(cid_n, bot_id) is True
    assert client_order_id_belongs_to_bot(cid_l, bot_id, leg="L") is True
    assert client_order_id_belongs_to_bot(cid_s, bot_id, leg="S") is True
    assert client_order_id_belongs_to_bot(cid_n, "zz99yy88xx77") is False


def test_risk_guards_detect_all_critical_conditions():
    bot = {
        "actual_investment": 1000.0,
        "leverage": 10,
        "max_leverage_limit": 5,
        "contract_value": 0.001,
        "position_size": 100,
        "liquidation_price": 98000.0,
        "min_liq_distance_pct": 5.0,
        "max_position_exposure_usd": 5000.0,
        "min_available_margin_usd": 200.0,
        "max_drawdown_pct": 15.0,
        "peak_equity": 1000.0,
        "total_pnl": -200.0,
        "max_stale_data_sec": 120.0,
        "max_orders_per_hour": 100,
        "orders_last_hour": 150,
        "max_cancels_per_hour": 100,
        "cancels_last_hour": 130,
        "pause_on_extreme_vol": True,
    }
    breaches = evaluate_risk_guards(
        bot=bot,
        mark_price=100000.0,
        available_margin=50.0,
        daily_pnl=-600.0,
        daily_max_loss=500.0,
        consecutive_api_errors=5,
        max_api_errors=5,
        volatility_regime="extreme",
        last_price_age_sec=300.0,
    )
    codes = {b["code"] for b in breaches}
    expected = {
        "extreme_volatility", "max_exposure", "max_leverage", "min_margin",
        "liq_distance", "daily_loss", "max_drawdown", "api_errors",
        "stale_data", "runaway_orders", "runaway_cancels",
    }
    assert expected.issubset(codes)


@pytest.mark.parametrize("scenario", ["uptrend", "downtrend", "sideways", "high_volatility", "crash", "spike"])
def test_backtest_all_six_required_regimes(scenario):
    candles = generate_synthetic_candles(scenario, start_price=100000.0, bars=240)
    res = run_adaptive_infinity_backtest(
        candles=candles,
        investment=1000.0,
        leverage=2,
        grid_count=20,
        max_active_grid_levels=24,
        contracts_per_grid=1,
        contract_value=0.001,
        tick_size=0.5,
        maker_fee=0.0002,
        funding_rate_8h_pct=0.01,
        max_position=20,
        scenario_label=scenario,
    )
    assert res["scenario"] == scenario
    assert res["bars"] == 240
    assert res["trading_fees"] >= 0
    assert res["max_drawdown"] >= 0
    assert 0.0 <= res["win_rate"] <= 100.0
    assert 0.0 <= res["capital_utilization_pct"] <= 100.0
    assert abs(res["final_position"]) <= 20
    assert len(res["equity_curve"]) >= 2
    if scenario in ("uptrend", "downtrend", "crash", "spike"):
        assert res["shift_count"] >= 1


@pytest.mark.asyncio
async def test_paper_adaptive_infinity_start_fill_and_shift(monkeypatch):
    from backend import adaptive_infinity_engine as eng, safety

    class FakeCursor:
        def __init__(self, items):
            self._items = items

        async def to_list(self, length=None):
            return list(self._items)

    class FakeCollection:
        def __init__(self, docs=None):
            self.docs = list(docs or [])

        def find(self, filt, proj=None):
            out = []
            for d in self.docs:
                ok = True
                for k, v in filt.items():
                    if isinstance(v, dict) and "$in" in v:
                        if d.get(k) not in v["$in"]:
                            ok = False
                    elif d.get(k) != v:
                        ok = False
                if ok:
                    out.append(dict(d))
            return FakeCursor(out)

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
                    for k, v in (upd.get("$inc") or {}).items():
                        d[k] = d.get(k, 0) + v
                    for k, v in (upd.get("$push") or {}).items():
                        arr = d.setdefault(k, [])
                        if isinstance(v, dict) and "$each" in v:
                            arr.extend(v["$each"])
                        else:
                            arr.append(v)
                    return

    class FakeDB:
        def __init__(self):
            self.bots = FakeCollection()
            self.grid_orders = FakeCollection()
            self.fills = FakeCollection()
            self.grid_shifts = FakeCollection()
            self.volatility_readings = FakeCollection()
            self.events = FakeCollection()
            self.settings = FakeCollection([{"_id": "app_settings", "consecutive_api_failures": 0, "max_api_failures": 5}])

    fake_db = FakeDB()
    monkeypatch.setattr(eng, "get_db", lambda: fake_db)
    monkeypatch.setattr(safety, "get_db", lambda: fake_db)

    async def fake_avail(mode=None):
        return 1000.0

    async def fake_daily():
        return False, 0.0, 500.0

    monkeypatch.setattr(eng, "get_available_balance", fake_avail)
    monkeypatch.setattr(eng, "check_daily_loss_limit", fake_daily)

    bot = {
        "id": "infbot123456",
        "symbol": "BTCUSD",
        "direction": "neutral",
        "mode": "paper",
        "grid_count": 10,
        "max_active_grid_levels": 12,
        "contracts_per_grid": 1,
        "contract_value": 0.001,
        "tick_size": 0.5,
        "maker_fee": 0.0002,
        "leverage": 2,
        "actual_investment": 500.0,
        "max_position": 20,
        "atr_period": 14,
        "volatility_multiplier": 0.5,
        "min_grid_spacing_pct": 0.5,
        "max_grid_spacing_pct": 3.0,
        "shift_threshold_pct": 1.0,
        "shift_cooldown_sec": 0,
        "pause_on_extreme_vol": False,
        "status": "running",
    }
    fake_db.bots.docs.append(bot)
    candles = generate_synthetic_candles("sideways", 100000.0, bars=30)
    placed = await eng.start_adaptive_infinity_paper(bot, 100000.0, candles=candles)
    assert placed == 10
    assert bot["lower_price"] < 100000.0 < bot["upper_price"]

    # Force upward breakout well past upper boundary -> triggers upward shift!
    breakout_px = bot["upper_price"] * 1.05
    await eng.tick_adaptive_infinity_paper(bot, breakout_px, candles=candles)
    assert bot["shift_count"] >= 1
    assert bot["shift_direction"] == "up"
    assert bot["previous_upper_price"] is not None
    assert bot["upper_price"] > bot["previous_upper_price"]
    assert len(fake_db.grid_shifts.docs) >= 1
