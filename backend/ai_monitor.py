"""Autonomous 30-Minute AI Trade Monitor (AI Auto-Guard).

Periodically inspects ONLY active bots where `ai_monitor_enabled=True`:
- Pulls fresh high-impact market-wide news + symbol news (ignores minor noise)
- Checks live price, PnL, drawdown, and range behavior
- Calls Gemini (same saved API key + optional Google Search Grounding)
- Auto-stops & closes position ONLY when:
    action == "STOP_CLOSE" AND confidence >= 80 AND impact_scope in ("market_wide", "sector")
- Logs every check (timestamp, verdict, confidence, reason) to the bot history and raises an alert if stopped.
"""

import asyncio
import json
import uuid
from typing import Any

import httpx

from backend.ai_observer import DEFAULT_MODEL, GEMINI_API_BASE, _get_ai_cfg, ai_observer
from backend.ai_smart_params import _extract_json_object
from backend.db import get_db, utcnow_iso
from backend.dca_engine import stop_dca_paper_bot
from backend.dual_grid_engine import stop_hedged_paper_bot
from backend.logging_setup import conn_log, errors_log
from backend.market_service import market_service
from backend.paper_engine import stop_paper_bot
from backend.safety import record_event
from backend.security import decrypt_secret
from backend.worker import stop_live_bot, stop_live_hedged_bot

CHECK_INTERVAL_SECONDS = 30 * 60  # Every 30 minutes
STOP_CONFIDENCE_THRESHOLD = 80


async def _evaluate_bot_with_ai(
    bot: dict[str, Any],
    mark_price: float,
    high_impact_news: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return structured verdict: {action, confidence, impact_scope, reason, key_signal, engine, web_sources}."""
    ai_cfg = await _get_ai_cfg()
    enc = ai_cfg.get("gemini_api_key_enc") or ""
    if not enc:
        return {
            "action": "HOLD",
            "confidence": 0,
            "impact_scope": "none",
            "reason": "No Gemini API key configured — Auto-Guard skipped AI judgment (holding position).",
            "key_signal": "no_api_key",
            "engine": "skipped_no_key",
            "web_sources": [],
        }

    api_key = decrypt_secret(enc)
    model = str(ai_cfg.get("model") or DEFAULT_MODEL)
    if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        model = DEFAULT_MODEL

    sym = bot["symbol"]
    lower = float(bot.get("lower_price") or 0)
    upper = float(bot.get("upper_price") or 0)
    invest = max(1.0, float(bot.get("actual_investment") or 1.0))
    total_pnl = float(bot.get("total_pnl") or 0.0)
    pnl_pct = (total_pnl / invest) * 100.0
    out_of_range = (mark_price < lower or mark_price > upper) if lower > 0 and upper > lower else False

    compact_news = [
        {
            "title": n.get("title"),
            "category": n.get("category"),
            "sentiment": n.get("sentiment"),
            "impact": n.get("long_term_impact"),
            "symbols": n.get("affected_symbols", []),
            "published_at": n.get("published_at") or n.get("created_at"),
        }
        for n in high_impact_news[:12]
    ]
    bot_snapshot = {
        "symbol": sym,
        "bot_type": bot.get("bot_type", "futures_grid"),
        "direction": bot.get("direction"),
        "range": [lower, upper],
        "mark_price": mark_price,
        "out_of_range": out_of_range,
        "leverage": bot.get("leverage"),
        "position_size": bot.get("position_size", 0),
        "entry_price": bot.get("entry_price", 0),
        "investment": invest,
        "total_pnl": round(total_pnl, 4),
        "pnl_pct": round(pnl_pct, 2),
        "ai_entry_thesis": bot.get("ai_thesis", ""),
    }

    prompt = (
        "You are an ultra-disciplined AI risk guard monitoring a live 1-week to 1-month futures grid/DCA bot.\n"
        "Search the web for any BREAKING, MAJOR, MARKET-WIDE news in the last few hours affecting the whole market or this symbol's sector.\n"
        "STRICT RULE: Return action='STOP_CLOSE' ONLY if:\n"
        "  (1) MAJOR HIGH-IMPACT market-wide or sector-wide news decisively reverses this bot's direction/thesis (e.g. surprise Fed emergency/hike, major exchange hack, stablecoin depeg, war/tariff shock, regulatory ban, major ETF shock) — NEVER stop on normal everyday minor headlines! OR\n"
        "  (2) Price & PnL show severe structural breakdown completely invalidating the bot's expectation.\n"
        "Otherwise return action='HOLD'.\n\n"
        f"BOT: {json.dumps(bot_snapshot)}\n"
        f"RECENT HIGH-IMPACT NEWS: {json.dumps(compact_news)}\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "action": "HOLD" | "STOP_CLOSE",\n'
        '  "confidence": integer (0-100),\n'
        '  "impact_scope": "market_wide" | "sector" | "minor" | "none",\n'
        '  "reason": "1-2 concise sentences citing exact catalyst or why holding is appropriate.",\n'
        '  "key_signal": "short 3-6 word label"\n'
        "}"
    )

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    web_sources: list[dict[str, str]] = []
    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            resp = await client.post(
                url,
                params={"key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.15, "maxOutputTokens": 400},
                },
            )
            used_search = resp.status_code == 200
            if not used_search:
                resp = await client.post(
                    url,
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.15, "maxOutputTokens": 300},
                    },
                )
            if resp.status_code == 200:
                data = resp.json()
                cand = (data.get("candidates") or [{}])[0]
                raw = (cand.get("content") or {}).get("parts", [{}])[0].get("text", "")
                parsed = _extract_json_object(raw)
                gm = cand.get("groundingMetadata") or {}
                seen_u: set[str] = set()
                for chunk in gm.get("groundingChunks") or []:
                    web = chunk.get("web") or {}
                    u = str(web.get("uri") or "").strip()
                    t = str(web.get("title") or u).strip()
                    if u and u not in seen_u:
                        seen_u.add(u)
                        web_sources.append({"title": t[:80], "url": u})
                    if len(web_sources) >= 5:
                        break
                if parsed:
                    action = str(parsed.get("action") or "HOLD").upper()
                    if action not in ("HOLD", "STOP_CLOSE"):
                        action = "HOLD"
                    scope = str(parsed.get("impact_scope") or "none").lower()
                    if scope not in ("market_wide", "sector", "minor", "none"):
                        scope = "minor"
                    conf = int(max(0, min(100, int(parsed.get("confidence") or 0))))
                    return {
                        "action": action,
                        "confidence": conf,
                        "impact_scope": scope,
                        "reason": str(parsed.get("reason") or "No major thesis break detected.")[:400],
                        "key_signal": str(parsed.get("key_signal") or "monitoring")[:60],
                        "engine": "gemini_web_search" if (used_search and web_sources) else "gemini",
                        "web_sources": web_sources,
                    }
    except Exception as exc:
        errors_log.warning("AI Auto-Guard check failed for %s: %s", sym, exc)
        return {
            "action": "HOLD",
            "confidence": 0,
            "impact_scope": "none",
            "reason": f"AI check error (holding safely): {str(exc)[:140]}",
            "key_signal": "check_error",
            "engine": "error",
            "web_sources": [],
        }

    return {
        "action": "HOLD",
        "confidence": 0,
        "impact_scope": "none",
        "reason": "AI returned unparseable output — holding safely.",
        "key_signal": "parse_fallback",
        "engine": "error",
        "web_sources": [],
    }


async def check_single_bot(bot: dict[str, Any], high_impact_news: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run one AI Auto-Guard evaluation on a single active bot and stop it ONLY if high-confidence market-wide break."""
    db = get_db()
    sym = bot["symbol"]
    prices = await market_service.get_live_prices([sym])
    mp = prices.get(sym, float(bot.get("mark_price") or 0.0))

    if high_impact_news is None:
        high_impact_news = await db.ai_alerts.find(
            {"long_term_impact": "high"},
            {"_id": 0},
        ).sort("created_at", -1).to_list(length=15)

    verdict = await _evaluate_bot_with_ai(bot, mp, high_impact_news)
    checked_at = utcnow_iso()
    should_stop = (
        bool(bot.get("ai_monitor_enabled", False))
        and verdict["action"] == "STOP_CLOSE"
        and verdict["confidence"] >= STOP_CONFIDENCE_THRESHOLD
        and verdict["impact_scope"] in ("market_wide", "sector")
    )

    entry = {
        "checked_at": checked_at,
        "mark_price": mp,
        "action": verdict["action"],
        "confidence": verdict["confidence"],
        "impact_scope": verdict["impact_scope"],
        "reason": verdict["reason"],
        "key_signal": verdict["key_signal"],
        "engine": verdict["engine"],
        "web_sources": verdict["web_sources"],
        "auto_stopped": should_stop,
    }

    await db.bots.update_one(
        {"id": bot["id"]},
        {
            "$push": {"ai_monitor_history": {"$each": [entry], "$slice": -30}},
            "$set": {
                "ai_last_check_at": checked_at,
                "ai_last_verdict": entry,
                "updated_at": checked_at,
            },
        },
    )

    if should_stop:
        stop_reason = f"ai_guard ({verdict['impact_scope']}, {verdict['confidence']}%): {verdict['reason'][:120]}"
        conn_log.warning("[AI AUTO-GUARD] STOPPING %s bot %s -> %s", sym, bot["id"], stop_reason)
        if bot.get("mode") == "paper":
            if bot.get("bot_type") == "futures_dca":
                await stop_dca_paper_bot(bot, mark_price=mp, close_position=True, reason=stop_reason)
            elif bot.get("direction") == "hedged":
                await stop_hedged_paper_bot(bot, mark_price=mp, reason=stop_reason, close_positions=True)
            else:
                await stop_paper_bot(bot, close_position=True, mark_price=mp, reason=stop_reason)
        else:
            if bot.get("direction") == "hedged":
                await stop_live_hedged_bot(bot, close_position=True, reason=stop_reason)
            else:
                await stop_live_bot(bot, close_position=True, reason=stop_reason)

        await db.ai_alerts.insert_one({
            "id": uuid.uuid4().hex[:16],
            "dedupe_hash": f"aiguard-{bot['id']}-{uuid.uuid4().hex[:8]}",
            "title": f"AI Auto-Guard stopped {sym} ({bot.get('direction','').upper()})",
            "summary": verdict["reason"],
            "source": "AI Auto-Guard",
            "url": "",
            "category": "crypto",
            "affected_symbols": [sym],
            "sentiment": "bearish" if bot.get("direction") == "long" else "volatile",
            "long_term_impact": "high",
            "horizon": "immediate",
            "engine": verdict["engine"],
            "published_at": checked_at,
            "created_at": checked_at,
            "read": False,
        })
        await record_event("critical", "ai_guard_stop", stop_reason, bot_id=bot["id"])
    else:
        conn_log.info("[AI AUTO-GUARD] %s -> %s (%d%%, %s)", sym, verdict["action"], verdict["confidence"], verdict["impact_scope"])

    return entry


class AiTradeMonitor:
    """Runs every 30 minutes to evaluate active bots that opted into AI Auto-Guard."""

    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())
        conn_log.info("AiTradeMonitor started (every 30 min)")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def run_cycle(self) -> int:
        db = get_db()
        monitored = await db.bots.find(
            {"ai_monitor_enabled": True, "status": {"$in": ["running", "waiting_trigger"]}}
        ).to_list(length=100)
        if not monitored:
            return 0
        # Refresh news feed first so market-wide breaking headlines are current
        try:
            await ai_observer.scan_once()
        except Exception:
            pass
        high_news = await db.ai_alerts.find(
            {"long_term_impact": "high"},
            {"_id": 0},
        ).sort("created_at", -1).to_list(length=15)
        for b in monitored:
            try:
                await check_single_bot(b, high_impact_news=high_news)
            except Exception as exc:
                errors_log.warning("AI Monitor cycle error on %s: %s", b.get("symbol"), exc)
        return len(monitored)

    async def _loop(self) -> None:
        # Initial short wait so app & market feeds finish booting
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=120.0)
            return
        except asyncio.TimeoutError:
            pass
        while not self._stop.is_set():
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                errors_log.error("AiTradeMonitor loop error: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=CHECK_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass


ai_trade_monitor = AiTradeMonitor()
