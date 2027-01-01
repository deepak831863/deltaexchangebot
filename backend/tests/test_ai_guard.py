"""Unit tests for AI Smart Parameters math guards & 30-min AI Auto-Guard stop gates."""

import pytest

from backend.ai_monitor import check_single_bot
from backend.ai_smart_params import _extract_json_object, _safe_enforce_grid_math


def test_extract_json_object_handles_fences():
    raw = '```json\n{"direction": "long", "grid_count": 16}\n```'
    assert _extract_json_object(raw) == {"direction": "long", "grid_count": 16}


def test_safe_enforce_grid_math_clamps_fees_and_liquidation():
    params, launch, budget = _safe_enforce_grid_math(
        params={
            "bot_type": "futures_grid",
            "direction": "long",
            "spacing_type": "arithmetic",
            "lower_price": 60000,
            "upper_price": 80000,
            "grid_count": 90,   # high grids
            "leverage": 20,     # liquidation would be inside [60k, 80k]!
            "stop_loss": 65000, # invalid SL above lower -> clamped below lower!
            "take_profit": 75000, # invalid TP below upper -> clamped above upper!
        },
        mark_price=70500,
        tick=1.0,
        cv=0.001,
        maker_fee=0.0005,
        max_lev=50,
        mm=0.5,
        investment=200.0,
        contracts_per_grid=1,
        extra_margin=0.0,
    )
    assert params["direction"] == "long"
    assert launch["min_pair_profit_pct"] > 0.05
    assert launch["liquidation_in_range"] is False
    assert params["leverage"] < 20
    assert params["stop_loss"] < params["lower_price"]
    assert params["take_profit"] > params["upper_price"]
    assert launch["instant_margin_pct"] > 0
    assert budget["min_investment_required"] > 0
    assert budget["per_level_margin"] > 0


def test_safe_enforce_supports_dca_and_adaptive_infinity_budget_fit():
    dca_p, _, dca_budget = _safe_enforce_grid_math(
        params={"bot_type": "futures_dca", "direction": "long", "leverage": 2, "lower_price": 90, "upper_price": 110},
        mark_price=100.0, tick=0.01, cv=1.0, maker_fee=0.0002, max_lev=20, mm=0.5,
        investment=100.0, contracts_per_grid=1, extra_margin=0.0, stats={"daily_atr_pct": 2.5},
    )
    assert dca_p["bot_type"] == "futures_dca"
    assert dca_p["dca"] is not None
    assert dca_p["dca"]["max_safety_orders"] >= 2
    assert dca_budget["min_investment_required"] > 0

    inf_p, _, inf_budget = _safe_enforce_grid_math(
        params={"bot_type": "adaptive_infinity_grid", "direction": "long", "leverage": 2},
        mark_price=100000.0, tick=0.5, cv=0.001, maker_fee=0.0002, max_lev=50, mm=0.5,
        investment=500.0, contracts_per_grid=1, extra_margin=0.0, stats={"daily_atr_pct": 2.0},
    )
    assert inf_p["bot_type"] == "adaptive_infinity_grid"
    assert inf_p["direction"] == "neutral"
    assert inf_p["open_initial_position"] is False
    assert inf_p["adaptive"] is not None
    assert inf_p["adaptive"]["min_grid_spacing_pct"] < inf_p["adaptive"]["max_grid_spacing_pct"]
    assert inf_budget["max_affordable_levels"] == 10  # $500 / ($100k*0.001/2 = $50) = 10 levels!


@pytest.mark.asyncio
async def test_ai_monitor_ignores_minor_news_and_stops_on_high_conf_market_wide(monkeypatch):
    from backend import ai_monitor, market_service, safety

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
            self.ai_alerts = FakeCollection()
            self.events = FakeCollection()

    fake_db = FakeDB()
    stopped_calls = []

    async def fake_prices(syms):
        return {"BTCUSD": 68000.0}

    async def fake_stop_live(bot, close_position, reason):
        stopped_calls.append((bot["id"], close_position, reason))
        return {"ok": True}

    monkeypatch.setattr(ai_monitor, "get_db", lambda: fake_db)
    monkeypatch.setattr(safety, "get_db", lambda: fake_db)
    monkeypatch.setattr(market_service.market_service, "get_live_prices", fake_prices)
    monkeypatch.setattr(ai_monitor, "stop_live_bot", fake_stop_live)

    bot = {
        "id": "b123456789ab",
        "symbol": "BTCUSD",
        "mode": "live",
        "direction": "long",
        "status": "running",
        "ai_monitor_enabled": True,
        "lower_price": 60000,
        "upper_price": 80000,
        "actual_investment": 200,
        "total_pnl": -15,
    }

    # Case 1: minor headline even with STOP_CLOSE -> MUST NOT STOP!
    async def verdict_minor(b, mp, news):
        return {"action": "STOP_CLOSE", "confidence": 95, "impact_scope": "minor", "reason": "small headline", "key_signal": "minor", "engine": "gemini", "web_sources": []}

    monkeypatch.setattr(ai_monitor, "_evaluate_bot_with_ai", verdict_minor)
    e1 = await check_single_bot(bot, high_impact_news=[])
    assert e1["auto_stopped"] is False
    assert stopped_calls == []

    # Case 2: market_wide with low confidence (60%) -> MUST NOT STOP!
    async def verdict_low_conf(b, mp, news):
        return {"action": "STOP_CLOSE", "confidence": 60, "impact_scope": "market_wide", "reason": "rumor", "key_signal": "rumor", "engine": "gemini", "web_sources": []}

    monkeypatch.setattr(ai_monitor, "_evaluate_bot_with_ai", verdict_low_conf)
    e2 = await check_single_bot(bot, high_impact_news=[])
    assert e2["auto_stopped"] is False
    assert stopped_calls == []

    # Case 3: market_wide + STOP_CLOSE + 90% confidence -> MUST STOP & CLOSE!
    async def verdict_major(b, mp, news):
        return {"action": "STOP_CLOSE", "confidence": 90, "impact_scope": "market_wide", "reason": "Emergency rate hike shock", "key_signal": "fed_shock", "engine": "gemini_web_search", "web_sources": []}

    monkeypatch.setattr(ai_monitor, "_evaluate_bot_with_ai", verdict_major)
    e3 = await check_single_bot(bot, high_impact_news=[])
    assert e3["auto_stopped"] is True
    assert len(stopped_calls) == 1
    assert stopped_calls[0][1] is True  # close_position=True
    assert len(fake_db.ai_alerts.docs) == 1


def test_goal_based_plan_matches_budget_and_target_net_profit():
    from backend.ai_order_assistant import calculate_exact_goal_plan

    plan = calculate_exact_goal_plan(
        mark_price=100000.0,
        investment=500.0,
        target_profit_pct=0.8,
        leverage=2,
        max_leverage=50,
        contracts_per_grid=1,
        contract_value=0.001,
        tick_size=0.5,
        maker_fee=0.0002,
        direction="neutral",
        bot_type="futures_grid",
    )
    assert plan["lower_price"] < 100000.0 < plan["upper_price"]
    # Exact gross step = 0.8 + 2*0.02 = 0.84% -> net after fees ~0.8%
    assert plan["gross_step_pct"] == pytest.approx(0.84, abs=0.01)
    assert plan["actual_net_profit_pct"] == pytest.approx(0.80, abs=0.03)
    assert plan["per_level_margin"] == pytest.approx(50.0, abs=0.01)
    assert plan["max_affordable_levels"] == 10
    assert plan["grid_count"] <= 10


@pytest.mark.asyncio
async def test_ask_ai_about_order_fallback_without_key(monkeypatch):
    from backend import ai_order_assistant

    class FakeCursor:
        def sort(self, *a, **k):
            return self

        async def to_list(self, length=None):
            return []

    class FakeCol:
        def find(self, *a, **k):
            return FakeCursor()

    class FakeDB:
        ai_alerts = FakeCol()

    async def no_cfg():
        return {}

    monkeypatch.setattr(ai_order_assistant, "get_db", lambda: FakeDB())
    monkeypatch.setattr(ai_order_assistant, "_get_ai_cfg", no_cfg)

    res = await ai_order_assistant.ask_ai_about_order(
        question="Is this safe?",
        order_context={"symbol": "BTCUSD", "mark_price": 100000, "investment": 200, "min_required_margin": 150, "profit_net_pct": 0.45, "leverage": 2, "direction": "neutral"},
    )
    assert res["engine"] == "quant_fallback"
    assert "BTCUSD" in res["answer"]
    assert "positive edge" in res["answer"]
