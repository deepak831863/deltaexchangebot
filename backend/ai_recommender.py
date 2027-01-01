"""Quantitative + AI Trade Opportunity Recommender (1-Week to 1-Month Horizon).

Evaluates top liquid Crypto, Metal/Commodity, and RWA Stock perpetuals on
Delta Exchange India using real 30-day daily & 7-day 4h candles, Kaufman
Efficiency Ratio (ranging vs trending), ATR volatility, liquidity/volume,
maker fees, live funding rates, and recent AI News alerts.

Transparent, honest scoring (0-100) — never claims guaranteed profit.
"""

import asyncio
import json
import math
import time
from typing import Any

import httpx

from backend.ai_observer import DEFAULT_MODEL, GEMINI_API_BASE, _get_ai_cfg
from backend.db import get_db, utcnow_iso
from backend.grid_math import snap_price
from backend.logging_setup import conn_log, errors_log
from backend.market_service import market_service
from backend.security import decrypt_secret

CANDIDATE_UNIVERSE = [
    "XAUTUSD", "SLVONUSD", "PAXGUSD", "OILUSD",
    "BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD",
    "QQQBUSD", "SPYBUSD", "NVDABUSD", "AAPLBUSD", "TSLABUSD", "GOOGLBUSD", "MSFTBUSD",
]


def _kaufman_er(closes: list[float]) -> float:
    """Kaufman Efficiency Ratio in [0, 1]. Low (<0.30) = choppy/ranging; High (>0.55) = strong trend."""
    if len(closes) < 5:
        return 0.35
    net_change = abs(closes[-1] - closes[0])
    sum_abs = sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
    if sum_abs <= 0:
        return 0.0
    return max(0.0, min(1.0, net_change / sum_abs))


def _atr_pct(candles: list[dict[str, Any]], ref_price: float) -> float:
    if len(candles) < 6 or ref_price <= 0:
        return 2.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        pc = float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    period = min(14, len(trs))
    return (sum(trs[-period:]) / period) / ref_price * 100.0


def _score_and_plan_market(
    m: dict[str, Any],
    candles_1d: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    default_slip_pct: float = 0.05,
) -> dict[str, Any] | None:
    sym = m["symbol"]
    mp = float(m.get("mark_price") or 0.0)
    if mp <= 0 or len(candles_1d) < 7:
        return None

    candles = sorted(candles_1d, key=lambda c: c["time"])
    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]

    hi30 = max(highs)
    lo30 = min(lows)
    open0 = float(candles[0]["open"]) or closes[0]
    chg30 = ((mp - open0) / open0 * 100.0) if open0 > 0 else 0.0
    swing30 = ((hi30 - lo30) / mp * 100.0) if mp > 0 else 0.0
    pos_in_range = ((mp - lo30) / (hi30 - lo30) * 100.0) if hi30 > lo30 else 50.0
    er = _kaufman_er(closes)
    daily_atr = _atr_pct(candles, mp)

    vol_m = float(m.get("volume_24h") or 0.0) / 1e6
    maker_pct = float(m.get("maker_fee") or 0.0002) * 100.0
    funding_8h = float(m.get("funding_rate") or 0.0)  # Delta already returns % per 8h
    tick = float(m.get("tick_size") or 0.01)
    max_lev = int(m.get("max_leverage") or 10)
    cat = m.get("category", "crypto")

    # News alignment for this symbol
    rel_news = [n for n in news_items if sym in (n.get("affected_symbols") or [])]
    bull_n = sum(1 for n in rel_news if n.get("sentiment") == "bullish")
    bear_n = sum(1 for n in rel_news if n.get("sentiment") == "bearish")
    high_n = sum(1 for n in rel_news if n.get("long_term_impact") == "high")
    news_bias = "bullish" if bull_n > bear_n else "bearish" if bear_n > bull_n else "neutral"

    # === Transparent Component Scoring (0–100) ===
    # 1. Liquidity score (0–28): strongly favors deep books, penalizes thin slippage traps
    if vol_m >= 50:
        liq_score = 28
    elif vol_m >= 5:
        liq_score = 24
    elif vol_m >= 1:
        liq_score = 19
    elif vol_m >= 0.5:
        liq_score = 13
    else:
        liq_score = 4  # Thin orderbook warning (e.g. OILUSD $0.32M)

    # 2. Fee efficiency score (0–15)
    fee_score = 15 if maker_pct <= 0.011 else 11 if maker_pct <= 0.021 else 6

    # 3. Volatility / Swing suitability for 1W–1M (0–25)
    if 7.0 <= swing30 <= 25.0:
        vol_score = 25
    elif 25.0 < swing30 <= 45.0:
        vol_score = 19
    elif swing30 > 45.0:
        vol_score = 11
    else:
        vol_score = 8  # Too flat

    # 4. Regime clarity (ranging low-ER OR clean trend) (0–20)
    if er <= 0.28:
        regime = "ranging"
        regime_score = 20
    elif er <= 0.45:
        regime = "mixed_chop"
        regime_score = 15
    else:
        regime = "trending"
        regime_score = 16 if abs(chg30) >= 3.0 else 12

    # 5. Funding & News score (0–12)
    fund_abs = abs(funding_8h)
    fund_score = 8 if fund_abs <= 0.015 else 5 if fund_abs <= 0.04 else 2
    news_score = 4 if (news_bias == "neutral" or (news_bias == "bullish" and chg30 >= 0) or (news_bias == "bearish" and chg30 <= 0)) else 2
    if high_n > 0:
        news_score = min(4, news_score + 1)

    total_score = int(max(0, min(100, liq_score + fee_score + vol_score + regime_score + fund_score + news_score)))

    # === Choose Optimal Bot Type, Direction, Range & Params ===
    reasons: list[str] = []
    risks: list[str] = []

    if vol_m >= 50:
        reasons.append(f"Deep liquidity (${vol_m:.0f}M 24h vol) keeps spreads & slippage low.")
    elif vol_m < 0.5:
        risks.append(f"Thin volume (${vol_m:.2f}M 24h) — slippage can easily eat grid profits.")

    if maker_pct <= 0.011:
        reasons.append(f"Ultra-low {maker_pct:.3f}% maker fee improves net profit per grid.")

    # Decision tree for best bot type & direction
    if chg30 <= -12.0:
        # Big 30d drawdown -> DCA bounce strategy beats tight Long grid
        bot_type = "futures_dca"
        direction = "long"
        spacing_type = "dca"
        lev = min(2, max_lev)
        lower_price = snap_price(max(tick, lo30 * 0.96), tick)
        upper_price = snap_price(mp * 1.15, tick)
        grid_count = 5
        net_step_pct = 1.5 - (2 * maker_pct) - (2 * default_slip_pct)
        stop_loss = snap_price(max(tick, mp * 0.80), tick)
        take_profit = snap_price(mp * 1.12, tick)
        reasons.append(f"After a {chg30:.1f}% 30-day drop, Futures DCA lowers avg entry instead of forcing a fixed band.")
        risks.append("Further macro sell-off requires spare margin for safety orders.")
        dca_params = {
            "base_order_size": 1,
            "safety_order_size": 1,
            "max_safety_orders": 5,
            "price_deviation_pct": round(max(1.5, min(3.5, daily_atr * 0.8)), 1),
            "step_scale": 1.2,
            "volume_scale": 1.5,
            "take_profit_pct": 1.5,
            "stop_loss_pct": 18.0,
            "repeat_cycles": True,
        }
    elif regime == "trending" and chg30 >= 3.0 and pos_in_range >= 45 and news_bias != "bearish":
        # Clean uptrend -> Futures Moon or Long Futures Grid
        if cat == "crypto":
            bot_type = "futures_moon"
            direction = "long"
            spacing_type = "geometric"
            lev = min(2, max_lev)
            lower_price = snap_price(max(tick, mp * 0.70), tick)
            upper_price = snap_price(mp * 2.50, tick)
            grid_count = 60
            net_step_pct = ((math.pow(upper_price / lower_price, 1.0 / grid_count) - 1.0) * 100.0) - (2 * maker_pct)
            stop_loss = snap_price(max(tick, mp * 0.65), tick)
            take_profit = None
            reasons.append(f"Strong uptrend ({chg30:+.1f}% 30d, ER={er:.2f}) fits Futures Moon ultra-wide macro band.")
        else:
            bot_type = "futures_grid"
            direction = "long"
            spacing_type = "geometric"
            lev = min(2, max_lev)
            lower_price = snap_price(max(tick, lo30 * 0.98), tick)
            upper_price = snap_price(max(hi30 * 1.08, mp * 1.08), tick)
            rng = (upper_price - lower_price) / mp
            grid_count = max(12, min(40, int(round(rng / 0.008))))
            net_step_pct = (rng / grid_count * 100.0) - (2 * maker_pct)
            stop_loss = snap_price(max(tick, lower_price * 0.96), tick)
            take_profit = snap_price(upper_price * 1.02, tick)
            reasons.append(f"Steady trend ({chg30:+.1f}% 30d) supports a conservative Long Futures Grid.")
        risks.append("Trend reversal below lower bound leaves a Long position in drawdown.")
        dca_params = None
    else:
        # Sideways / choppy / near-range -> Adaptive Infinity Grid (best for deep-liquidity chop) or Neutral Futures Grid
        bot_type = "adaptive_infinity_grid" if (er <= 0.22 and vol_m >= 5 and swing30 >= 8.0) else "futures_grid"
        direction = "neutral"
        spacing_type = "geometric" if swing30 >= 20 else "arithmetic"
        lev = min(2 if swing30 >= 22 else 3, max_lev)
        pad_low = max(0.02, min(0.06, daily_atr * 0.012))
        pad_high = max(0.02, min(0.06, daily_atr * 0.012))
        lower_price = snap_price(max(tick, min(lo30 * (1 - pad_low), mp * 0.94)), tick)
        upper_price = snap_price(max(hi30 * (1 + pad_high), mp * 1.06), tick)
        rng = (upper_price - lower_price) / mp
        # Target ~0.6%–1.1% per grid so profit comfortably beats fees + slippage
        target_step = 0.005 if swing30 < 12 else 0.009 if swing30 < 28 else 0.012
        grid_count = max(12, min(50, int(round(rng / target_step))))
        gross_step_pct = (rng / grid_count) * 100.0
        net_step_pct = gross_step_pct - (2 * maker_pct)
        stop_loss = snap_price(max(tick, lower_price * 0.97), tick)
        take_profit = snap_price(upper_price * 1.03, tick)
        reasons.append(
            f"Range-bound behavior (ER={er:.2f}, {swing30:.1f}% 30d swing) suits Neutral Grid collecting both ways."
        )
        risks.append("Strong breakout above Upper or below Lower limit builds an opposing directional position.")
        dca_params = None

    if pos_in_range <= 12:
        risks.append(f"Trading right near 30d low ({pos_in_range:.0f}% of range) — watch for breakdown below ${lo30:.2f}.")
    elif pos_in_range >= 90:
        risks.append(f"Trading near 30d high ({pos_in_range:.0f}% of range) — watch for pullback or breakout.")

    if abs(funding_8h) > 0.02:
        risks.append(f"Elevated funding ({funding_8h:+.4f}%/8h) may add carry cost over a month.")

    if rel_news:
        reasons.append(f"{len(rel_news)} recent news alert(s) tracked (bias: {news_bias}).")

    risk_level = "Low" if (total_score >= 78 and swing30 < 18 and vol_m >= 2) else "Medium" if (total_score >= 60 and vol_m >= 0.5) else "High"

    return {
        "symbol": sym,
        "name": m.get("name", sym),
        "category": cat,
        "is_rwa": bool(m.get("is_rwa", False)),
        "score": total_score,
        "risk_level": risk_level,
        "horizon": "1–4 weeks",
        "mark_price": mp,
        "tick_size": tick,
        "contract_value": float(m.get("contract_value") or 1.0),
        "max_leverage": max_lev,
        "maker_fee": float(m.get("maker_fee") or 0.0002),
        "stats_30d": {
            "low": round(lo30, 4),
            "high": round(hi30, 4),
            "swing_pct": round(swing30, 1),
            "change_pct": round(chg30, 1),
            "pos_in_range_pct": round(pos_in_range, 0),
            "efficiency_ratio": round(er, 2),
            "daily_atr_pct": round(daily_atr, 2),
            "volume_24h_m": round(vol_m, 2),
            "funding_8h_pct": round(funding_8h, 4),
            "regime": regime,
            "news_bias": news_bias,
            "news_count": len(rel_news),
        },
        "setup": {
            "bot_type": bot_type,
            "direction": direction,
            "spacing_type": spacing_type,
            "lower_price": lower_price,
            "upper_price": upper_price,
            "grid_count": grid_count,
            "leverage": lev,
            "margin_mode": "isolated",
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "open_initial_position": (direction != "neutral" and bot_type != "futures_dca"),
            "net_profit_per_grid_pct": round(net_step_pct, 3),
            "dca": dca_params,
        },
        "reasons": reasons[:4],
        "risks": risks[:4],
    }


async def _gemini_portfolio_summary(
    picks: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> tuple[str, str, list[dict[str, str]]]:
    cfg = await _get_ai_cfg()
    enc = cfg.get("gemini_api_key_enc") or ""
    if not enc:
        return "", "quant_engine", []
    try:
        api_key = decrypt_secret(enc)
        if not api_key:
            return "", "quant_engine", []
        model = str(cfg.get("model") or DEFAULT_MODEL)
        top_compact = [
            {
                "symbol": p["symbol"],
                "category": p["category"],
                "score": p["score"],
                "risk": p["risk_level"],
                "bot": p["setup"]["bot_type"],
                "direction": p["setup"]["direction"],
                "range": [p["setup"]["lower_price"], p["setup"]["upper_price"]],
                "leverage": p["setup"]["leverage"],
                "chg30": p["stats_30d"]["change_pct"],
                "vol_m": p["stats_30d"]["volume_24h_m"],
            }
            for p in picks[:6]
        ]
        news_compact = [
            {"title": a["title"], "cat": a["category"], "sent": a["sentiment"], "imp": a["long_term_impact"]}
            for a in alerts[:6]
        ]
        prompt = (
            "You are a concise, honest crypto/macro strategist for a Delta Exchange India trader running 1-week to 1-month grid/DCA bots.\n"
            "Search the web for the latest macro, Fed, crypto, gold/silver, and stock catalysts for the top tickers below, then write a crisp 3-5 sentence portfolio recommendation:\n"
            "- Suggest splitting capital across 2-3 uncorrelated top picks (e.g. Metal + Crypto + Stock/ETF)\n"
            "- Cite key upcoming catalysts or macro risks affecting the next 1-4 weeks\n"
            "- Warn clearly about low-liquidity traps\n"
            "- NEVER promise guaranteed profits.\n\n"
            f"TOP SETUPS: {json.dumps(top_compact)}\nNEWS: {json.dumps(news_compact)}"
        )
        url = f"{GEMINI_API_BASE}/{model}:generateContent"
        async with httpx.AsyncClient(timeout=30.0) as client:
            # First try with Gemini Google Search Grounding (deep live web search using the same API key)
            resp = await client.post(
                url,
                params={"key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 450},
                },
            )
            used_search = resp.status_code == 200
            if not used_search:
                # Fallback to standard Gemini without Search Grounding if unavailable on this tier/model
                resp = await client.post(
                    url,
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 350},
                    },
                )
            if resp.status_code == 200:
                data = resp.json()
                cand = (data.get("candidates") or [{}])[0]
                text = (
                    (cand.get("content") or {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                sources: list[dict[str, str]] = []
                seen_urls: set[str] = set()
                gm = cand.get("groundingMetadata") or {}
                for chunk in gm.get("groundingChunks") or []:
                    web = chunk.get("web") or {}
                    u = str(web.get("uri") or "").strip()
                    t = str(web.get("title") or u).strip()
                    if u and u not in seen_urls:
                        seen_urls.add(u)
                        sources.append({"title": t[:80], "url": u})
                    if len(sources) >= 6:
                        break
                if text:
                    engine = "gemini_web_search" if (used_search and sources) else "gemini"
                    return text, engine, sources
    except Exception as exc:
        errors_log.warning("Gemini portfolio summary skipped: %s", exc)
    return "", "quant_engine", []


async def generate_recommendations() -> dict[str, Any]:
    """Scan live Delta markets + 30d candles + AI News alerts and save ranked 1W–1M setups."""
    db = get_db()
    mdata = await market_service.get_markets(force_refresh=False)
    by_sym = {m["symbol"].upper(): m for m in mdata["markets"]}
    selected = [by_sym[s] for s in CANDIDATE_UNIVERSE if s in by_sym]

    # Pull recent AI news alerts for sentiment alignment
    recent_alerts = await db.ai_alerts.find({}, {"_id": 0}).sort("created_at", -1).to_list(length=50)
    app_cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    default_slip = float(app_cfg.get("default_slippage_pct", 0.05))

    async def fetch_one(m: dict[str, Any]):
        try:
            c1d = await market_service.get_candles(m["symbol"], resolution="1d", lookback_hours=24 * 30)
            return _score_and_plan_market(m, c1d, recent_alerts, default_slip_pct=default_slip)
        except Exception:
            return None

    results = await asyncio.gather(*(fetch_one(m) for m in selected))
    picks = [r for r in results if r is not None]
    picks.sort(key=lambda x: x["score"], reverse=True)

    # Generate strategist summary (Gemini + Google Search Grounding if key saved, else quant summary)
    summary, summary_engine, web_sources = await _gemini_portfolio_summary(picks, recent_alerts)
    if not summary and picks:
        best_metal = next((p for p in picks if p["category"] == "commodities"), None)
        best_crypto = next((p for p in picks if p["category"] == "crypto"), None)
        best_stock = next((p for p in picks if p["category"] == "stocks"), None)
        parts = []
        if best_metal:
            parts.append(f"Calm Anchor: {best_metal['symbol']} ({best_metal['setup']['bot_type'].replace('_',' ')}, score {best_metal['score']})")
        if best_crypto:
            parts.append(f"Volatility Engine: {best_crypto['symbol']} ({best_crypto['setup']['direction'].upper()}, score {best_crypto['score']})")
        if best_stock:
            parts.append(f"Macro Hedge: {best_stock['symbol']} ({best_stock['setup']['direction'].upper()}, score {best_stock['score']})")
        summary = (
            "Suggested 1–4 week diversified split (paper-test first, 2x–3x leverage max, always use Stop-Loss): "
            + " · ".join(parts)
            + ". Avoid thin-volume pairs where slippage eats grid edge."
        )

    doc = {
        "_id": "latest_recommendations",
        "generated_at": utcnow_iso(),
        "horizon": "1 week – 1 month",
        "summary": summary,
        "summary_engine": summary_engine,
        "web_sources": web_sources,
        "total_scanned": len(picks),
        "picks": picks,
    }
    await db.ai_recommendations.replace_one({"_id": "latest_recommendations"}, doc, upsert=True)
    conn_log.info("Generated %d 1W-1M AI trade recommendations (engine=%s)", len(picks), summary_engine)
    out = dict(doc)
    out.pop("_id", None)
    return out


async def get_latest_recommendations() -> dict[str, Any] | None:
    db = get_db()
    doc = await db.ai_recommendations.find_one({"_id": "latest_recommendations"}, {"_id": 0})
    return doc
