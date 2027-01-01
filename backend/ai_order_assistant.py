"""Goal-Based AI Grid Planner & Inline Order Q&A Assistant.

1. `compute_goal_based_plan(...)`: Given the user's EXACT investment ($) and target net
   profit per grid (%), calculates the exact Delta-accurate price range, grid count,
   leverage, min required margin, and SL/TP — then enriches with Gemini research.
2. `ask_ai_about_order(...)`: Answers ANY question the user types about the exact
   order currently being configured in GridCreateModal, using the live draft order,
   real Delta contract math, and recent high-impact news alerts.
"""

import json
import math
from typing import Any

import httpx

from backend.ai_observer import DEFAULT_MODEL, GEMINI_API_BASE, _get_ai_cfg
from backend.ai_recommender import _atr_pct, _kaufman_er
from backend.db import get_db, utcnow_iso
from backend.grid_math import estimate_liquidation_price, linspace_levels, snap_price
from backend.logging_setup import errors_log
from backend.market_service import market_service
from backend.security import decrypt_secret


def calculate_exact_goal_plan(
    mark_price: float,
    investment: float,
    target_profit_pct: float,
    leverage: int,
    max_leverage: int,
    contracts_per_grid: int,
    contract_value: float,
    tick_size: float,
    maker_fee: float,
    maintenance_margin_pct: float = 0.5,
    direction: str = "neutral",
    bot_type: str = "futures_grid",
) -> dict[str, Any]:
    """Deterministic exact math: fit the widest safe grid inside `investment` at `target_profit_pct` net/grid."""
    mp = max(tick_size, float(mark_price))
    inv = max(1.0, float(investment))
    cv = float(contract_value) if contract_value > 0 else 1.0
    cpg = max(1, int(contracts_per_grid))
    lev = max(1, min(int(max_leverage), int(leverage)))
    fee_rt_pct = 2.0 * float(maker_fee) * 100.0
    net_target = max(0.05, float(target_profit_pct))
    gross_step_pct = net_target + fee_rt_pct  # exact step so (gross - 2*fee) == target!

    per_level_margin = (mp * cpg * cv) / float(lev)
    max_levels_raw = int(inv / per_level_margin) if per_level_margin > 0 else 0

    # Keep symmetric even count [4..60], or tell user exact minimum needed for 4 grids
    usable_grids = max(4, min(60, (max_levels_raw // 2) * 2)) if max_levels_raw >= 4 else 4
    half = usable_grids // 2
    step_frac = gross_step_pct / 100.0

    # Geometric step keeps EVERY grid pair at the exact target % profit!
    lower = snap_price(max(tick_size, mp * ((1.0 + step_frac) ** (-half))), tick_size)
    upper = snap_price(mp * ((1.0 + step_frac) ** half), tick_size)
    if upper <= lower:
        lower = snap_price(max(tick_size, mp * 0.96), tick_size)
        upper = snap_price(mp * 1.04, tick_size)

    # Reduce leverage if liquidation falls inside [lower, upper] for Long/Short
    while lev > 1 and direction in ("long", "short"):
        liq = estimate_liquidation_price(mp, lev, direction, maintenance_margin_pct=maintenance_margin_pct)
        if liq is None or not (lower <= liq <= upper):
            break
        lev -= 1

    levels = linspace_levels(lower, upper, usable_grids, tick_size, spacing_type="geometric")
    min_margin_needed = sum(p * cpg * cv for p in levels) / float(lev)
    actual_step_pct = ((math.pow(upper / lower, 1.0 / usable_grids) - 1.0) * 100.0) if (lower > 0 and upper > lower) else gross_step_pct
    actual_net_pct = actual_step_pct - fee_rt_pct
    fits = inv >= min_margin_needed
    liq_final = estimate_liquidation_price(mp, lev, "long" if direction == "hedged" else direction, maintenance_margin_pct=maintenance_margin_pct)

    return {
        "bot_type": bot_type if bot_type in ("futures_grid", "cross_margin_grid", "futures_moon", "adaptive_infinity_grid") else "futures_grid",
        "direction": direction if direction in ("long", "short", "neutral") else "neutral",
        "spacing_type": "geometric",
        "lower_price": lower,
        "upper_price": upper,
        "grid_count": usable_grids,
        "leverage": lev,
        "stop_loss": snap_price(upper * 1.03 if direction == "short" else max(tick_size, lower * 0.97), tick_size),
        "take_profit": snap_price(max(tick_size, lower * 0.97) if direction == "short" else upper * 1.03, tick_size),
        "open_initial_position": direction in ("long", "short") and bot_type != "adaptive_infinity_grid",
        "target_net_profit_pct": round(net_target, 3),
        "gross_step_pct": round(gross_step_pct, 3),
        "actual_net_profit_pct": round(actual_net_pct, 3),
        "fee_round_trip_pct": round(fee_rt_pct, 3),
        "range_pct_below": round(((mp - lower) / mp) * 100.0, 2),
        "range_pct_above": round(((upper - mp) / mp) * 100.0, 2),
        "per_level_margin": round(per_level_margin, 4),
        "max_affordable_levels": max(0, max_levels_raw),
        "min_investment_required": round(min_margin_needed, 2),
        "recommended_investment": round(max(inv, min_margin_needed * 1.05), 2),
        "fits_budget": fits,
        "shortfall": round(max(0.0, min_margin_needed - inv), 2),
        "liquidation_price": round(liq_final, 6) if liq_final else None,
        "adaptive": (
            {
                "atr_period": 14,
                "volatility_interval": "1h",
                "volatility_multiplier": 0.5,
                "min_grid_spacing_pct": round(max(0.15, gross_step_pct), 2),
                "max_grid_spacing_pct": round(max(0.6, gross_step_pct * 3.0), 2),
                "max_active_grid_levels": usable_grids,
                "shift_threshold_pct": round(max(0.5, gross_step_pct * 1.5), 2),
                "shift_cooldown_sec": 300,
                "max_drawdown_pct": 18.0,
            }
            if bot_type == "adaptive_infinity_grid"
            else None
        ),
    }


async def generate_goal_based_plan(
    symbol: str,
    investment: float,
    target_profit_pct: float,
    leverage: int = 2,
    contracts_per_grid: int = 1,
    direction: str = "auto",
    bot_type: str = "futures_grid",
) -> dict[str, Any]:
    market = await market_service.get_market(symbol)
    if not market:
        raise ValueError(f"Market '{symbol}' not found")
    mp = float(market.get("mark_price") or 0.0)
    if mp <= 0:
        raise ValueError(f"No live mark price available for {symbol}")

    # Determine direction from 30d candles if user chose 'auto'
    chosen_dir = direction.lower()
    candles = await market_service.get_candles(market["symbol"], resolution="1d", lookback_hours=24 * 30)
    er = 0.30
    chg30 = 0.0
    atr_pct = 2.0
    if len(candles) >= 7:
        ordered = sorted(candles, key=lambda c: c["time"])
        closes = [float(c["close"]) for c in ordered]
        open0 = float(ordered[0]["open"]) or closes[0]
        chg30 = ((mp - open0) / open0 * 100.0) if open0 > 0 else 0.0
        er = _kaufman_er(closes)
        atr_pct = _atr_pct(ordered, mp)
    if chosen_dir == "auto":
        if bot_type == "adaptive_infinity_grid":
            chosen_dir = "neutral"
        elif bot_type == "futures_moon":
            chosen_dir = "long"
        elif er >= 0.45 and chg30 >= 5.0:
            chosen_dir = "long"
        elif er >= 0.45 and chg30 <= -5.0:
            chosen_dir = "short"
        else:
            chosen_dir = "neutral"

    plan = calculate_exact_goal_plan(
        mark_price=mp,
        investment=investment,
        target_profit_pct=target_profit_pct,
        leverage=leverage,
        max_leverage=int(market.get("max_leverage") or 10),
        contracts_per_grid=contracts_per_grid,
        contract_value=float(market.get("contract_value") or 1.0),
        tick_size=float(market.get("tick_size") or 0.01),
        maker_fee=float(market.get("maker_fee") or 0.0002),
        maintenance_margin_pct=float(market.get("maintenance_margin") or 0.5),
        direction=chosen_dir,
        bot_type=bot_type,
    )

    fit_msg = (
        "Your budget fits!"
        if plan["fits_budget"]
        else f"Need +${plan['shortfall']:.2f} more (or increase leverage/reduce contracts) to fill all {plan['grid_count']} grids."
    )
    explanation = (
        f"With ${investment:.2f} at {plan['leverage']}x on {market['symbol']}, each level needs ~${plan['per_level_margin']:.2f}. "
        f"To earn {target_profit_pct:.2f}% NET per grid (after {plan['fee_round_trip_pct']:.3f}% round-trip Delta fees), "
        f"each step must be {plan['gross_step_pct']:.3f}%, giving {plan['grid_count']} grids across "
        f"${plan['lower_price']:,.4g}–${plan['upper_price']:,.4g} (−{plan['range_pct_below']}% / +{plan['range_pct_above']}%). "
        f"{fit_msg}"
    )
    engine = "math_engine"
    ai_cfg = await _get_ai_cfg()
    enc = ai_cfg.get("gemini_api_key_enc") or ""
    if enc:
        try:
            api_key = decrypt_secret(enc)
            model = str(ai_cfg.get("model") or DEFAULT_MODEL)
            if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
                model = DEFAULT_MODEL
            prompt = (
                f"In 2-3 concise, honest sentences, evaluate this exact grid plan for {market['symbol']} on Delta Exchange India.\n"
                f"PLAN: {json.dumps(plan)}\n"
                f"30D STATS: change={chg30:.1f}%, Kaufman_ER={er:.2f}, daily_ATR={atr_pct:.2f}%.\n"
                "Comment on whether the range fits the asset's volatility, mention the main downside risk, and never promise guaranteed profits."
            )
            url = f"{GEMINI_API_BASE}/{model}:generateContent"
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(
                    url,
                    params={"key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.25, "maxOutputTokens": 260}},
                )
                if resp.status_code == 200:
                    text = (
                        (resp.json().get("candidates") or [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                        .strip()
                    )
                    if text:
                        explanation = text
                        engine = "gemini"
        except Exception as exc:
            errors_log.warning("Goal plan Gemini explanation fallback: %s", exc)

    return {
        "symbol": market["symbol"],
        "mark_price": mp,
        "generated_at": utcnow_iso(),
        "engine": engine,
        "explanation": explanation,
        "plan": plan,
    }


async def ask_ai_about_order(
    question: str,
    order_context: dict[str, Any],
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Answer any user question about the draft order they are configuring right now."""
    q = (question or "").strip()
    if not q:
        raise ValueError("Question cannot be empty")

    sym = str(order_context.get("symbol") or "").upper()
    db = get_db()
    news_items = await db.ai_alerts.find(
        {"$or": [{"affected_symbols": sym}, {"long_term_impact": "high"}]},
        {"_id": 0, "title": 1, "sentiment": 1, "long_term_impact": 1, "created_at": 1},
    ).sort("created_at", -1).to_list(length=6)

    ai_cfg = await _get_ai_cfg()
    enc = ai_cfg.get("gemini_api_key_enc") or ""
    if not enc:
        # Helpful deterministic reply when no Gemini key is saved
        mp = float(order_context.get("mark_price") or 0.0)
        inv = float(order_context.get("investment") or 0.0)
        min_req = float(order_context.get("min_required_margin") or 0.0)
        net_g = float(order_context.get("profit_net_pct") or 0.0)
        lev = order_context.get("leverage", 2)
        d = order_context.get("direction", "neutral")
        reply = (
            f"Based on your current {sym} {str(d).upper()} draft (${inv:.2f} at {lev}x, price ${mp:,.4g}):\n"
            f"• Min margin needed: ${min_req:.2f} ({'budget covers it' if inv >= min_req else f'shortfall ${min_req - inv:.2f}'})\n"
            f"• Net profit per grid after fees: {net_g:.3f}% ({'positive edge' if net_g > 0 else 'WARNING: negative or zero after fees!'})\n"
            "• Save a free Gemini API key in AI News to unlock full conversational answers & live web search!"
        )
        return {"answer": reply, "engine": "quant_fallback", "web_sources": [], "answered_at": utcnow_iso()}

    api_key = decrypt_secret(enc)
    model = str(ai_cfg.get("model") or DEFAULT_MODEL)
    if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        model = DEFAULT_MODEL

    recent_chat = "\n".join(
        f"{m.get('role','user').upper()}: {str(m.get('text',''))[:300]}"
        for m in (history or [])[-6:]
    )
    prompt = (
        "You are a concise, honest Delta Exchange India futures grid assistant embedded inside the order placement form.\n"
        "Answer the trader's question directly using their EXACT draft order numbers below (and live web search if helpful for catalysts/risks).\n"
        "Be practical, concrete, and brief (3–6 short lines max). NEVER promise guaranteed profits.\n\n"
        f"DRAFT ORDER: {json.dumps(order_context)}\n"
        f"RECENT HIGH-IMPACT NEWS: {json.dumps(news_items)}\n"
        + (f"PREVIOUS CHAT:\n{recent_chat}\n" if recent_chat else "")
        + f"\nUSER QUESTION: {q}"
    )

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    web_sources: list[dict[str, str]] = []
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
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
                resp = await client.post(
                    url,
                    params={"key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.3, "maxOutputTokens": 380}},
                )
            if resp.status_code == 200:
                cand = (resp.json().get("candidates") or [{}])[0]
                text = (cand.get("content") or {}).get("parts", [{}])[0].get("text", "").strip()
                gm = cand.get("groundingMetadata") or {}
                seen_u: set[str] = set()
                for chunk in gm.get("groundingChunks") or []:
                    web = chunk.get("web") or {}
                    u = str(web.get("uri") or "").strip()
                    t = str(web.get("title") or u).strip()
                    if u and u not in seen_u:
                        seen_u.add(u)
                        web_sources.append({"title": t[:70], "url": u})
                    if len(web_sources) >= 4:
                        break
                if text:
                    return {
                        "answer": text,
                        "engine": "gemini_web_search" if (used_search and web_sources) else "gemini",
                        "web_sources": web_sources,
                        "answered_at": utcnow_iso(),
                    }
    except Exception as exc:
        errors_log.warning("Ask AI about order failed: %s", exc)
        return {
            "answer": f"Gemini API temporarily unavailable: {str(exc)[:160]}",
            "engine": "error",
            "web_sources": [],
            "answered_at": utcnow_iso(),
        }

    return {"answer": "Could not generate an AI answer right now. Please try again.", "engine": "error", "web_sources": [], "answered_at": utcnow_iso()}
