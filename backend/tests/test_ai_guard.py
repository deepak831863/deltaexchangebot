"""Unit tests for AI Smart Parameters math guards & 30-min AI Auto-Guard stop gates."""

import pytest

from backend.ai_monitor import check_single_bot
from backend.ai_smart_params import _extract_json_object, _safe_enforce_grid_math


def test_extract_json_object_handles_fences():
    raw = '```json\n{"direction": "long", "grid_count": 16}\n```'
    assert _extract_json_object(raw) == {"direction": "long", "grid_count": 16}


def test_safe_enforce_grid_math_clamps_fees_and_liquidation():
    params, launch = _safe_enforce_grid_math(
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
