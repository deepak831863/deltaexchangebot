"""Gemini AI Long-Term News Observer.

Periodically fetches live Crypto, RWA, Stocks, and Metals news, evaluates
long-term market impact with the user's encrypted Gemini API key, and stores
on-site notification alerts in MongoDB (`ai_alerts`).
"""

import asyncio
import json
import re
import time
import uuid
from typing import Any

import httpx

from backend.db import get_db, utcnow_iso
from backend.logging_setup import conn_log, errors_log
from backend.news_fetcher import fetch_latest_news
from backend.security import decrypt_secret

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-3.5-flash-lite"

_BULLISH_WORDS = ("surge", "rally", "bullish", "approval", "etf", "adoption", "record", "growth", "breakout", "buy", "upgrade", "rate cut", "accumulation")
_BEARISH_WORDS = ("crash", "plunge", "bearish", "ban", "lawsuit", "hack", "outflow", "recession", "tariff", "inflation", "downgrade", "rate hike", "sell-off", "slump")


async def _get_ai_cfg() -> dict[str, Any]:
    db = get_db()
    return await db.settings.find_one({"_id": "ai_settings"}) or {
        "_id": "ai_settings",
        "enabled": True,
        "model": DEFAULT_MODEL,
        "interval_minutes": 30,
        "gemini_api_key_enc": "",
        "gemini_api_key_masked": "",
        "has_key": False,
        "last_scan_at": None,
        "last_error": "",
    }


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    return data if isinstance(data, list) else []


async def test_gemini_key(api_key: str, model: str = DEFAULT_MODEL) -> str:
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": "Reply with exactly: OK"}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 16},
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {}).get("message", resp.text[:250])
            except Exception:
                err = resp.text[:250]
            raise ValueError(f"Gemini API error ({resp.status_code}): {err}")
        data = resp.json()
        text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "OK")
        )
        return text.strip()


async def _analyze_with_gemini(
    api_key: str,
    model: str,
    articles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    compact = [
        {
            "idx": i,
            "category": a["category"],
            "title": a["title"],
            "summary": a["summary"][:220],
            "matched_symbols": a["matched_symbols"],
        }
        for i, a in enumerate(articles)
    ]

    prompt = (
        "You are a senior macro & crypto market analyst observing news for a Delta Exchange India Futures Grid Bot trader.\n"
        "Analyze ONLY the news items that have real LONG-TERM impact (weeks, months, or multi-quarter) on Crypto, Stocks (tokenized xStocks like NVDA, AAPL, TSLA, GOOGL, MSFT, SPY, QQQ), RWA (tokenized treasuries/Ondo), or Metals/Commodities (Gold XAUTUSD, Silver SLVONUSD, Oil OILUSD).\n"
        "Ignore trivial short-term noise. Return a JSON array ONLY (no markdown prose) of at most 8 objects with these exact keys:\n"
        '- "idx": integer matching input idx\n'
        '- "title": crisp alert title (max 85 chars)\n'
        '- "summary": 1-2 sentences explaining the LONG-TERM market effect\n'
        '- "category": "crypto" | "stocks" | "rwa" | "commodities"\n'
        '- "affected_symbols": array of Delta symbols like ["BTCUSD","ETHUSD","SLVONUSD","XAUTUSD","OILUSD","NVDABUSD","AAPLBUSD","TSLABUSD","GOOGLBUSD","MSFTBUSD","SPYBUSD","QQQBUSD"]\n'
        '- "sentiment": "bullish" | "bearish" | "neutral" | "volatile"\n'
        '- "long_term_impact": "high" | "medium" | "low"\n'
        '- "time_horizon": "weeks" | "months" | "multi-quarter"\n'
        '- "bot_advice": 1 practical sentence for grid/DCA bot risk (e.g. leverage, range width, Long/Short/Neutral bias, Stop-Loss)\n\n'
        f"NEWS ITEMS:\n{json.dumps(compact, ensure_ascii=False)}"
    )

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "maxOutputTokens": 2048,
        },
    }
    async with httpx.AsyncClient(timeout=35.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {}).get("message", resp.text[:250])
            except Exception:
                err = resp.text[:250]
            raise ValueError(f"Gemini API error ({resp.status_code}): {err}")
        data = resp.json()
        raw_text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "[]")
        )
        return _extract_json_array(raw_text)


def _rule_based_fallback(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic fallback when no Gemini API key is configured yet."""
    out: list[dict[str, Any]] = []
    for i, a in enumerate(articles[:8]):
        low = f"{a['title']} {a['summary']}".lower()
        b_hits = sum(1 for w in _BULLISH_WORDS if w in low)
        s_hits = sum(1 for w in _BEARISH_WORDS if w in low)
        if b_hits > s_hits:
            sentiment = "bullish"
            advice = "Macro tone leans bullish — consider Long bias or wider upper target on grids."
        elif s_hits > b_hits:
            sentiment = "bearish"
            advice = "Macro tone leans bearish — tighten Stop-Loss or lower leverage on Long grids."
        else:
            sentiment = "neutral"
            advice = "Neutral/mixed headline — sideways Neutral grid suits range-bound chop."
        impact = "high" if (b_hits + s_hits >= 2) else "medium"
        out.append({
            "idx": i,
            "title": a["title"][:95],
            "summary": a["summary"][:220] or "Add your Gemini API key above for full AI long-term impact analysis.",
            "category": a["category"],
            "affected_symbols": a["matched_symbols"] or ["BTCUSD"],
            "sentiment": sentiment,
            "long_term_impact": impact,
            "time_horizon": "weeks",
            "bot_advice": advice,
        })
    return out


class AiNewsObserver:
    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self.scanning = False

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())
        conn_log.info("AiNewsObserver started")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        conn_log.info("AiNewsObserver stopped")

    async def scan_once(self) -> dict[str, Any]:
        if self.scanning:
            return {"ok": False, "message": "Scan already running"}
        self.scanning = True
        db = get_db()
        try:
            cfg = await _get_ai_cfg()
            articles = await fetch_latest_news(limit_per_feed=8)
            if not articles:
                raise ValueError("No news articles could be fetched from RSS feeds.")

            # Filter out already-alerted hashes
            existing = await db.ai_alerts.find(
                {"dedupe_hash": {"$in": [a["dedupe_hash"] for a in articles]}},
                {"dedupe_hash": 1},
            ).to_list(length=200)
            existing_set = {d["dedupe_hash"] for d in existing}
            fresh = [a for a in articles if a["dedupe_hash"] not in existing_set]
            if not fresh:
                now_iso = utcnow_iso()
                await db.settings.update_one(
                    {"_id": "ai_settings"},
                    {"$set": {"last_scan_at": now_iso, "last_error": ""}},
                    upsert=True,
                )
                return {"ok": True, "new_alerts": 0, "checked": len(articles), "source": "cache"}

            used_engine = "rule_based"
            model = str(cfg.get("model") or DEFAULT_MODEL)
            key_enc = cfg.get("gemini_api_key_enc") or ""
            analyzed: list[dict[str, Any]] = []

            if key_enc:
                api_key = decrypt_secret(key_enc)
                if api_key:
                    analyzed = await _analyze_with_gemini(api_key, model, fresh[:16])
                    used_engine = model
            else:
                analyzed = _rule_based_fallback(fresh[:8])

            now_iso = utcnow_iso()
            inserted = 0
            for item in analyzed:
                try:
                    idx = int(item.get("idx", -1))
                except (TypeError, ValueError):
                    idx = -1
                src = fresh[idx] if 0 <= idx < len(fresh) else fresh[0]
                dedupe = src["dedupe_hash"]
                if await db.ai_alerts.find_one({"dedupe_hash": dedupe}):
                    continue

                cat = str(item.get("category") or src["category"]).lower()
                if cat not in ("crypto", "stocks", "rwa", "commodities"):
                    cat = src["category"]
                sent = str(item.get("sentiment") or "neutral").lower()
                if sent not in ("bullish", "bearish", "neutral", "volatile"):
                    sent = "neutral"
                imp = str(item.get("long_term_impact") or "medium").lower()
                if imp not in ("high", "medium", "low"):
                    imp = "medium"

                doc = {
                    "id": uuid.uuid4().hex[:14],
                    "dedupe_hash": dedupe,
                    "title": str(item.get("title") or src["title"])[:140],
                    "summary": str(item.get("summary") or src["summary"])[:500],
                    "category": cat,
                    "affected_symbols": [str(s).upper() for s in (item.get("affected_symbols") or src["matched_symbols"] or [])][:6],
                    "sentiment": sent,
                    "long_term_impact": imp,
                    "time_horizon": str(item.get("time_horizon") or "weeks")[:30],
                    "bot_advice": str(item.get("bot_advice") or "")[:300],
                    "source_url": src.get("url", ""),
                    "pub_date": src.get("pub_date", ""),
                    "engine": used_engine,
                    "read": False,
                    "created_at": now_iso,
                }
                await db.ai_alerts.insert_one(doc)
                inserted += 1

            await db.settings.update_one(
                {"_id": "ai_settings"},
                {"$set": {"last_scan_at": now_iso, "last_error": "", "last_engine": used_engine}},
                upsert=True,
            )
            # Auto-prune oldest alerts beyond 200 to keep VPS/MongoDB memory lean
            total_alerts = await db.ai_alerts.count_documents({})
            if total_alerts > 200:
                oldest = await db.ai_alerts.find({}, {"id": 1}).sort("created_at", 1).limit(total_alerts - 200).to_list(length=500)
                if oldest:
                    await db.ai_alerts.delete_many({"id": {"$in": [d["id"] for d in oldest]}})
            conn_log.info("AiNewsObserver scan done: %d new alerts (engine=%s)", inserted, used_engine)
            return {"ok": True, "new_alerts": inserted, "checked": len(fresh), "engine": used_engine}
        except Exception as exc:
            err = str(exc)
            errors_log.error("AiNewsObserver scan failed: %s", err)
            await db.settings.update_one(
                {"_id": "ai_settings"},
                {"$set": {"last_error": err[:300], "last_scan_at": utcnow_iso()}},
                upsert=True,
            )
            return {"ok": False, "error": err}
        finally:
            self.scanning = False

    async def _loop(self) -> None:
        # Wait briefly after boot before first automatic scan
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass

        while not self._stop.is_set():
            cfg = await _get_ai_cfg()
            if cfg.get("enabled", True):
                await self.scan_once()
            interval_min = max(5, int(cfg.get("interval_minutes", 30)))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_min * 60.0)
            except asyncio.TimeoutError:
                pass


ai_observer = AiNewsObserver()
