"""AI Deep-Research Smart Parameters for 1-Week to 1-Month Grid/DCA Bots.

Uses the user's saved Gemini API key (same key as AI News Observer) with
Google Search Grounding to research live macro, token, and market-wide news,
combined with real 30-day & 7-day Delta Exchange candles and strict math
post-validation (positive net profit after fees & liquidation outside [L, U]).
"""

import json
import math
import re
from typing import Any

import httpx

from backend.ai_observer import DEFAULT_MODEL, GEMINI_API_BASE, _get_ai_cfg
from backend.ai_recommender import _atr_pct, _kaufman_er
from backend.db import get_db, utcnow_iso
from backend.grid_math import (
    estimate_liquidation_price,
    estimate_pionex_grid_launch,
    linspace_levels,
    snap_price,
)
from backend.logging_setup import conn_log, errors_log
from backend.market_service import market_service
from backend.security import decrypt_secret


def _extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


def _compute_budget_fit(
    bot_type: str,
    mark_price: float,
    cv: float,
    leverage: int,
    contracts_per_grid: int,
    investment: float,
    grid_count: int,
    levels: list[float] | None = None,
    dca_min_margin: float = 0.0,
) -> dict[str, Any]:
    """Compute exact minimum investment required & how many levels the user's budget can fill."""
    lev = max(1, int(leverage))
    cpg = max(1, int(contracts_per_grid))
    per_level_margin = (mark_price * cpg * cv) / float(lev)
    max_affordable_levels = int(investment / per_level_margin) if per_level_margin > 0 else 0

    if bot_type == "futures_dca":
        min_inv = dca_min_margin
    elif bot_type == "adaptive_infinity_grid":
        min_inv = per_level_margin * max(4, min(grid_count, 24))
    elif levels:
        min_inv = sum(p * cpg * cv for p in levels) / float(lev)
    else:
        min_inv = per_level_margin * max(4, grid_count)

    fits = investment >= min_inv
    shortfall = max(0.0, min_inv - investment)
    return {
        "user_investment": round(investment, 2),
        "min_investment_required": round(min_inv, 2),
        "recommended_investment": round(min_inv * 1.15, 2),
        "per_level_margin": round(per_level_margin, 4),
        "max_affordable_levels": max(0, max_affordable_levels),
        "fits_budget": fits,
        "shortfall": round(shortfall, 2),
    }


def _safe_enforce_grid_math(
    params: dict[str, Any],
    mark_price: float,
    tick: float,
    cv: float,
    maker_fee: float,
    max_lev: int,
    mm: float,
    investment: float,
    contracts_per_grid: int,
    extra_margin: float,
    stats: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Clamp & verify AI parameters with exact grid math across ALL 5 bot types."""
    bot_type = str(params.get("bot_type") or "futures_grid").lower()
    if bot_type not in ("futures_grid", "cross_margin_grid", "futures_moon", "futures_dca", "adaptive_infinity_grid"):
        bot_type = "futures_grid"

    direction = str(params.get("direction") or "neutral").lower()
    if bot_type == "futures_moon":
        direction = "long"
    elif bot_type == "adaptive_infinity_grid":
        direction = "neutral"
    elif bot_type == "futures_dca" and direction not in ("long", "short"):
        direction = "long"
    elif direction not in ("long", "short", "neutral"):
        direction = "neutral"

    spacing = str(params.get("spacing_type") or ("geometric" if bot_type == "futures_moon" else "arithmetic")).lower()
    if spacing not in ("arithmetic", "geometric"):
        spacing = "arithmetic"

    lower = float(params.get("lower_price") or mark_price * (0.70 if bot_type == "futures_moon" else 0.90))
    upper = float(params.get("upper_price") or mark_price * (2.50 if bot_type == "futures_moon" else 1.10))
    if lower <= 0 or lower >= mark_price:
        lower = mark_price * (0.70 if bot_type == "futures_moon" else 0.90)
    if upper <= mark_price:
        upper = mark_price * (2.50 if bot_type == "futures_moon" else 1.10)
    lower = snap_price(max(tick, lower), tick)
    upper = snap_price(max(lower + tick * 4, upper), tick)

    grid_count = int(max(4, min(100, int(params.get("grid_count") or (60 if bot_type == "futures_moon" else 16)))))
    leverage = int(max(1, min(max_lev, int(params.get("leverage") or 2))))

    # Auto-reduce grid count until net profit per pair after BOTH maker fees > 0
    while grid_count > 4:
        levels = linspace_levels(lower, upper, grid_count, tick, spacing_type=spacing)
        min_pair_pct = min(
            ((levels[i + 1] - levels[i]) - (levels[i + 1] + levels[i]) * maker_fee) / max(1e-12, levels[i]) * 100.0
            for i in range(len(levels) - 1)
        )
        if min_pair_pct > 0.05:
            break
        grid_count = max(4, grid_count - 2)

    # Auto-reduce leverage until liquidation price is safely OUTSIDE [lower, upper]
    while leverage > 1 and direction in ("long", "short"):
        liq = estimate_liquidation_price(mark_price, leverage, direction, maintenance_margin_pct=mm, extra_margin=extra_margin)
        if liq is None or not (lower <= liq <= upper):
            break
        leverage -= 1

    # Tailored DCA parameters
    dca_params: dict[str, Any] | None = None
    dca_min_margin = 0.0
    if bot_type == "futures_dca":
        from backend.dca_engine import build_dca_ladder

        daily_atr = float((stats or {}).get("daily_atr_pct") or 2.0)
        dev_pct = round(max(0.5, min(5.0, float((params.get("dca") or {}).get("price_deviation_pct") or max(1.2, daily_atr * 0.7)))), 1)
        max_so = int(max(2, min(10, int((params.get("dca") or {}).get("max_safety_orders") or 4))))
        tp_pct = round(max(0.6, min(10.0, float((params.get("dca") or {}).get("take_profit_pct") or max(1.2, dev_pct * 0.8)))), 1)
        sl_pct = round(max(5.0, min(50.0, float((params.get("dca") or {}).get("stop_loss_pct") or 18.0))), 1)
        ladder = build_dca_ladder(
            entry_price=mark_price,
            direction=direction,
            base_order_size=max(1, contracts_per_grid),
            safety_order_size=max(1, contracts_per_grid),
            max_safety_orders=max_so,
            price_deviation_pct=dev_pct,
            step_scale=1.0,
            volume_scale=1.5,
            take_profit_pct=tp_pct,
            contract_value=cv,
            leverage=leverage,
            tick_size=tick,
        )
        dca_min_margin = float(ladder["min_required_margin"])
        dca_params = {
            "base_order_size": max(1, contracts_per_grid),
            "safety_order_size": max(1, contracts_per_grid),
            "max_safety_orders": max_so,
            "price_deviation_pct": dev_pct,
            "step_scale": 1.0,
            "volume_scale": 1.5,
            "take_profit_pct": tp_pct,
            "stop_loss_pct": sl_pct,
            "repeat_cycles": True,
        }

    # Tailored Adaptive Infinity Grid parameters
    adaptive_params: dict[str, Any] | None = None
    if bot_type == "adaptive_infinity_grid":
        daily_atr = float((stats or {}).get("daily_atr_pct") or 1.8)
        fee_floor = round(2.0 * maker_fee * 100.0 + 0.15, 2)
        min_sp = round(max(fee_floor, min(1.5, daily_atr * 0.25)), 2)
        max_sp = round(max(min_sp + 0.5, min(6.0, daily_atr * 1.4)), 2)
        per_lvl = (mark_price * max(1, contracts_per_grid) * cv) / float(max(1, leverage))
        max_fit = int(investment / per_lvl) if per_lvl > 0 else 12
        max_lvls = int(max(6, min(32, max_fit if max_fit >= 6 else 12)))
        grid_count = min(grid_count, max_lvls)
        if grid_count % 2 != 0:
            grid_count = max(4, grid_count - 1)
        lower = snap_price(max(tick, mark_price * ((1.0 - min_sp / 100.0) ** (grid_count // 2))), tick)
        upper = snap_price(mark_price * ((1.0 + min_sp / 100.0) ** (grid_count // 2)), tick)
        adaptive_params = {
            "atr_period": 14,
            "volatility_interval": "1h",
            "volatility_multiplier": 0.5,
            "min_grid_spacing_pct": min_sp,
            "max_grid_spacing_pct": max_sp,
            "max_active_grid_levels": max_lvls,
            "shift_threshold_pct": round(max(0.6, min(2.5, min_sp * 2.0)), 2),
            "shift_cooldown_sec": 300,
            "max_drawdown_pct": 18.0,
        }

    sl = params.get("stop_loss")
    tp = params.get("take_profit")
    if sl is not None:
        sl_f = float(sl)
        if direction == "long" and sl_f >= lower:
            sl_f = lower * 0.97
        elif direction == "short" and sl_f <= upper:
            sl_f = upper * 1.03
        elif direction == "neutral" and sl_f >= lower:
            sl_f = lower * 0.97
        sl = snap_price(max(tick, sl_f), tick)
    else:
        sl = snap_price(upper * 1.04 if direction == "short" else max(tick, lower * 0.97), tick)

    if tp is not None:
        tp_f = float(tp)
        if direction == "long" and tp_f <= upper:
            tp_f = upper * 1.03
        elif direction == "short" and tp_f >= lower:
            tp_f = lower * 0.97
        elif direction == "neutral" and tp_f <= upper:
            tp_f = upper * 1.03
        tp = snap_price(max(tick, tp_f), tick)
    else:
        tp = snap_price(max(tick, lower * 0.97) if direction == "short" else upper * 1.03, tick)

    open_init = direction in ("long", "short") and bot_type not in ("futures_dca", "adaptive_infinity_grid")
    final_levels = linspace_levels(lower, upper, grid_count, tick, spacing_type=spacing)
    launch = estimate_pionex_grid_launch(
        lower_price=lower,
        upper_price=upper,
        grid_count=grid_count,
        mark_price=mark_price,
        investment=max(1.0, investment),
        leverage=leverage,
        direction=direction,
        spacing_type=spacing,
        contract_value=cv,
        contracts_per_grid=max(1, contracts_per_grid),
        tick_size=tick,
        maker_fee=maker_fee,
        maintenance_margin_pct=mm,
        extra_margin=extra_margin,
    )
    budget_fit = _compute_budget_fit(
        bot_type=bot_type,
        mark_price=mark_price,
        cv=cv,
        leverage=leverage,
        contracts_per_grid=contracts_per_grid,
        investment=investment,
        grid_count=grid_count,
        levels=final_levels,
        dca_min_margin=dca_min_margin,
    )
    instant_margin_pct = round((launch["estimate_margin_used"] / max(1.0, investment)) * 100.0, 1) if open_init else 0.0
    if open_init and launch["buys_below"] + launch["sells_above"] > 0:
        side_cnt = launch["sells_above"] if direction == "long" else launch["buys_below"]
        instant_level_pct = round(side_cnt / (launch["buys_below"] + launch["sells_above"]) * 100.0, 1)
    else:
        instant_level_pct = 0.0

    launch["instant_margin_pct"] = instant_margin_pct
    launch["instant_level_pct"] = instant_level_pct
    launch.pop("levels", None)

    cleaned = {
        "bot_type": bot_type,
        "direction": direction,
        "spacing_type": spacing,
        "lower_price": lower,
        "upper_price": upper,
        "grid_count": grid_count,
        "leverage": leverage,
        "stop_loss": sl,
        "take_profit": tp,
        "open_initial_position": open_init,
        "dca": dca_params,
        "adaptive": adaptive_params,
    }
    return cleaned, launch, budget_fit


def _quant_baseline(
    market: dict[str, Any],
    candles_1d: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
) -> dict[str, Any]:
    mp = float(market["mark_price"])
    tick = float(market["tick_size"])
    if len(candles_1d) >= 7:
        ordered = sorted(candles_1d, key=lambda c: c["time"])
        closes = [float(c["close"]) for c in ordered]
        hi30 = max(float(c["high"]) for c in ordered)
        lo30 = min(float(c["low"]) for c in ordered)
        open0 = float(ordered[0]["open"]) or closes[0]
        chg30 = ((mp - open0) / open0 * 100.0) if open0 > 0 else 0.0
        swing30 = ((hi30 - lo30) / mp * 100.0) if mp > 0 else 10.0
        er = _kaufman_er(closes)
        daily_atr = _atr_pct(ordered, mp)
    else:
        hi30, lo30, chg30, swing30, er, daily_atr = mp * 1.08, mp * 0.92, 0.0, 16.0, 0.30, 2.5

    sym = market["symbol"]
    rel = [n for n in news_items if sym in (n.get("affected_symbols") or []) or n.get("long_term_impact") == "high"]
    bull = sum(1 for n in rel if n.get("sentiment") == "bullish")
    bear = sum(1 for n in rel if n.get("sentiment") == "bearish")

    if er >= 0.45 and chg30 >= 5.0 and bull >= bear:
        direction = "long"
        bot_type = "futures_moon" if market.get("category") == "crypto" and chg30 >= 12.0 else "futures_grid"
        spacing = "geometric"
        lower = lo30 * 0.96 if bot_type == "futures_grid" else mp * 0.72
        upper = max(hi30 * 1.12, mp * 1.15) if bot_type == "futures_grid" else mp * 1.85
        lev = 2
        basis = [f"30d uptrend ({chg30:+.1f}%) with high trend efficiency (ER={er:.2f}) favors LONG bias."]
    elif er >= 0.45 and chg30 <= -5.0 and bear >= bull:
        direction = "short"
        bot_type = "futures_grid"
        spacing = "geometric"
        lower = min(lo30 * 0.88, mp * 0.85)
        upper = hi30 * 1.04
        lev = 2
        basis = [f"30d downtrend ({chg30:+.1f}%) with strong directional efficiency (ER={er:.2f}) favors SHORT bias."]
    else:
        direction = "neutral"
        bot_type = "futures_grid"
        spacing = "geometric" if swing30 >= 20 else "arithmetic"
        pad = max(0.03, min(0.08, daily_atr * 0.015))
        lower = min(lo30 * (1 - pad), mp * 0.93)
        upper = max(hi30 * (1 + pad), mp * 1.07)
        lev = 2
        basis = [f"Range-bound / mixed 30d regime (ER={er:.2f}, swing {swing30:.1f}%) favors NEUTRAL grid harvesting both sides."]

    rng_pct = (upper - lower) / mp
    target_step = 0.008 if swing30 >= 16 else 0.005
    grids = max(10, min(45, int(round(rng_pct / target_step))))
    sl = upper * 1.04 if direction == "short" else lower * 0.96
    tp = lower * 0.96 if direction == "short" else upper * 1.03

    basis.append(f"30d range ${lo30:,.4g}–${hi30:,.4g} with {daily_atr:.2f}% avg daily ATR used for buffer padding.")
    basis.append(f"Conservative {lev}x leverage keeps estimated liquidation outside the grid band.")

    return {
        "params": {
            "bot_type": bot_type,
            "direction": direction,
            "spacing_type": spacing,
            "lower_price": snap_price(max(tick, lower), tick),
            "upper_price": snap_price(upper, tick),
            "grid_count": grids,
            "leverage": lev,
            "stop_loss": snap_price(max(tick, sl), tick),
            "take_profit": snap_price(max(tick, tp), tick),
        },
        "stats": {
            "low_30d": round(lo30, 6),
            "high_30d": round(hi30, 6),
            "change_30d_pct": round(chg30, 2),
            "swing_30d_pct": round(swing30, 2),
            "efficiency_ratio": round(er, 3),
            "daily_atr_pct": round(daily_atr, 2),
            "volume_24h_m": round(float(market.get("volume_24h") or 0.0) / 1e6, 2),
            "funding_8h_pct": round(float(market.get("funding_rate") or 0.0), 4),
            "maker_fee_pct": round(float(market.get("maker_fee") or 0.0002) * 100.0, 4),
        },
        "basis": basis,
        "catalysts": ["Quant baseline derived from Delta 30-day candles & funding (add Gemini key for live web research)."],
        "risks": ["Strong macro breakout outside range or sudden high-impact news can trigger stop-loss."],
    }


async def generate_ai_smart_params(
    symbol: str,
    investment: float = 100.0,
    contracts_per_grid: int = 1,
    extra_margin: float = 0.0,
    bot_type_hint: str | None = None,
) -> dict[str, Any]:
    """Deep-research 1W–1M smart parameters using Gemini + Google Search Grounding."""
    market = await market_service.get_market(symbol)
    if not market:
        raise ValueError(f"Market '{symbol}' not found")
    mp = float(market.get("mark_price") or 0.0)
    if mp <= 0:
        raise ValueError(f"No live mark price available for {symbol}")

    tick = float(market.get("tick_size") or 0.01)
    cv = float(market.get("contract_value") or 1.0)
    maker_fee = float(market.get("maker_fee") or 0.0002)
    max_lev = int(market.get("max_leverage") or 10)
    mm = float(market.get("maintenance_margin") or 0.5)

    candles_1d = await market_service.get_candles(market["symbol"], resolution="1d", lookback_hours=24 * 30)
    db = get_db()
    news_items = await db.ai_alerts.find(
        {"$or": [{"affected_symbols": market["symbol"]}, {"long_term_impact": "high"}]},
        {"_id": 0, "title": 1, "category": 1, "sentiment": 1, "long_term_impact": 1, "created_at": 1},
    ).sort("created_at", -1).to_list(length=12)

    base = _quant_baseline(market, candles_1d, news_items)
    chosen_params = dict(base["params"])
    if bot_type_hint in ("futures_grid", "cross_margin_grid", "futures_dca", "futures_moon", "adaptive_infinity_grid"):
        chosen_params["bot_type"] = bot_type_hint
        if bot_type_hint == "futures_moon":
            chosen_params["direction"] = "long"
            chosen_params["spacing_type"] = "geometric"
        elif bot_type_hint == "adaptive_infinity_grid":
            chosen_params["direction"] = "neutral"
        elif bot_type_hint == "futures_dca" and chosen_params["direction"] == "neutral":
            chosen_params["direction"] = "long"
    basis = base["basis"]
    catalysts = base["catalysts"]
    risks = base["risks"]
    summary = "Quant 30-day technical baseline. Save a Gemini API key in AI News for live web-researched AI parameters."
    engine = "quant_engine"
    web_sources: list[dict[str, str]] = []
    confidence = 62

    ai_cfg = await _get_ai_cfg()
    enc = ai_cfg.get("gemini_api_key_enc") or ""
    if enc:
        try:
            api_key = decrypt_secret(enc)
            model = str(ai_cfg.get("model") or DEFAULT_MODEL)
            if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
                model = DEFAULT_MODEL
            prompt = (
                f"You are a senior quantitative futures strategist researching a 1-WEEK TO 1-MONTH bot setup for {market['symbol']} ({market.get('name', '')}, category={market.get('category')}) on Delta Exchange India.\n"
                "Search the web for the latest major catalysts, Fed/macro drivers, earnings/ETF flows, and geopolitical/sector risks affecting this asset over the next 1–4 weeks.\n"
                f"MARKET DATA: {json.dumps({'mark_price': mp, 'stats_30d': base['stats'], 'max_leverage': max_lev, 'baseline': base['params']})}\n"
                f"RECENT HIGH-IMPACT / SYMBOL NEWS: {json.dumps(news_items[:8])}\n\n"
                "Return ONLY valid JSON (no markdown fences, no extra prose) with these exact keys:\n"
                "{\n"
                '  "bot_type": "futures_grid" | "futures_moon",\n'
                '  "direction": "long" | "short" | "neutral",\n'
                '  "spacing_type": "arithmetic" | "geometric",\n'
                '  "lower_price": number (< mark_price),\n'
                '  "upper_price": number (> mark_price),\n'
                '  "grid_count": integer (8 to 50),\n'
                '  "leverage": integer (1 to 5, keep liquidation safely outside range),\n'
                '  "stop_loss": number,\n'
                '  "take_profit": number,\n'
                '  "confidence": integer (0 to 100),\n'
                '  "summary": "2 concise sentences summarizing thesis & expected horizon behavior. NEVER guarantee profit.",\n'
                '  "basis": ["bullet explaining why Long/Short/Neutral", "bullet explaining lower/upper range", "bullet explaining grid count & fee edge", "bullet explaining SL/TP placement"],\n'
                '  "catalysts": ["up to 3 concrete macro/token catalysts found in research"],\n'
                '  "risks": ["up to 3 key downside/invalidating risks"]\n'
                "}"
            )
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            async with httpx.AsyncClient(timeout=40.0) as client:
                resp = await client.post(
                    url,
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "tools": [{"google_search": {}}],
                        "generationConfig": {"temperature": 0.25, "maxOutputTokens": 900},
                    },
                )
                used_search = resp.status_code == 200
                if not used_search:
                    resp = await client.post(
                        url,
                        params={"key": api_key},
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"temperature": 0.25, "maxOutputTokens": 750},
                        },
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    raw_text = (cand.get("content") or {}).get("parts", [{}])[0].get("text", "")
                    parsed = _extract_json_object(raw_text)
                    gm = cand.get("groundingMetadata") or {}
                    seen_u: set[str] = set()
                    for chunk in gm.get("groundingChunks") or []:
                        web = chunk.get("web") or {}
                        u = str(web.get("uri") or "").strip()
                        t = str(web.get("title") or u).strip()
                        if u and u not in seen_u:
                            seen_u.add(u)
                            web_sources.append({"title": t[:80], "url": u})
                        if len(web_sources) >= 6:
                            break
                    if parsed:
                        final_bt = bot_type_hint if bot_type_hint in ("futures_grid", "cross_margin_grid", "futures_dca", "futures_moon", "adaptive_infinity_grid") else parsed.get("bot_type", base["params"]["bot_type"])
                        chosen_params = {
                            "bot_type": final_bt,
                            "direction": parsed.get("direction", base["params"]["direction"]),
                            "spacing_type": parsed.get("spacing_type", base["params"]["spacing_type"]),
                            "lower_price": parsed.get("lower_price", base["params"]["lower_price"]),
                            "upper_price": parsed.get("upper_price", base["params"]["upper_price"]),
                            "grid_count": parsed.get("grid_count", base["params"]["grid_count"]),
                            "leverage": parsed.get("leverage", base["params"]["leverage"]),
                            "stop_loss": parsed.get("stop_loss", base["params"]["stop_loss"]),
                            "take_profit": parsed.get("take_profit", base["params"]["take_profit"]),
                        }
                        if isinstance(parsed.get("basis"), list) and parsed["basis"]:
                            basis = [str(x)[:220] for x in parsed["basis"][:5]]
                        if isinstance(parsed.get("catalysts"), list) and parsed["catalysts"]:
                            catalysts = [str(x)[:200] for x in parsed["catalysts"][:4]]
                        if isinstance(parsed.get("risks"), list) and parsed["risks"]:
                            risks = [str(x)[:200] for x in parsed["risks"][:4]]
                        if parsed.get("summary"):
                            summary = str(parsed["summary"])[:500]
                        if parsed.get("confidence") is not None:
                            confidence = int(max(0, min(100, int(parsed["confidence"]))))
                        engine = "gemini_web_search" if (used_search and web_sources) else "gemini"
        except Exception as exc:
            errors_log.warning("AI Smart Parameters Gemini fallback for %s: %s", symbol, exc)

    safe_params, launch_split, budget_fit = _safe_enforce_grid_math(
        params=chosen_params,
        mark_price=mp,
        tick=tick,
        cv=cv,
        maker_fee=maker_fee,
        max_lev=max_lev,
        mm=mm,
        investment=investment,
        contracts_per_grid=contracts_per_grid,
        extra_margin=extra_margin,
        stats=base["stats"],
    )

    conn_log.info("AI Smart Params %s -> %s %s [%s–%s] %d grids %dx min=$%.2f (%s)", market["symbol"], safe_params["bot_type"], safe_params["direction"], safe_params["lower_price"], safe_params["upper_price"], safe_params["grid_count"], safe_params["leverage"], budget_fit["min_investment_required"], engine)
    return {
        "symbol": market["symbol"],
        "mark_price": mp,
        "horizon": "1 week – 1 month",
        "generated_at": utcnow_iso(),
        "engine": engine,
        "confidence": confidence,
        "summary": summary,
        "params": safe_params,
        "launch_split": launch_split,
        "budget_fit": budget_fit,
        "stats": base["stats"],
        "basis": basis,
        "catalysts": catalysts,
        "risks": risks,
        "web_sources": web_sources,
    }
