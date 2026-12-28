import asyncio
import json
import time
from typing import Any

import websockets

from backend.config import resolve_delta_endpoints
from backend.logging_setup import conn_log, errors_log


def _f(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


class LivePriceHub:
    """Maintains a single public WebSocket stream to Delta Exchange (v2/ticker all).

    Broadcasts live prices, 24h changes, and timestamps to:
    - MarketService (instant overlay on /api/markets)
    - BotWorker (sub-second live prices for paper trading & SL/TP checks)
    - Browser clients via /api/markets/stream WebSocket
    """

    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._ws_url: str = resolve_delta_endpoints("india", testnet=False)["ws"]
        self.connected = False
        self.tickers: dict[str, dict[str, Any]] = {}
        self.dirty_symbols: set[str] = set()
        self.last_tick_at: float = 0.0
        self.total_ticks: int = 0

    def start(self, region: str = "india") -> None:
        self._ws_url = resolve_delta_endpoints(region, testnet=False)["ws"]
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run_loop())
        conn_log.info("LivePriceHub started for %s", self._ws_url)

    async def switch_region(self, region: str) -> None:
        new_url = resolve_delta_endpoints(region, testnet=False)["ws"]
        if new_url == self._ws_url and self._task and not self._task.done():
            return
        await self.stop()
        self.tickers.clear()
        self.dirty_symbols.clear()
        self.start(region)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self.connected = False
        conn_log.info("LivePriceHub stopped")

    def get_snapshot(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        if not symbols:
            return dict(self.tickers)
        wanted = {s.upper() for s in symbols}
        return {k: v for k, v in self.tickers.items() if k.upper() in wanted}

    def drain_dirty(self) -> dict[str, dict[str, Any]]:
        if not self.dirty_symbols:
            return {}
        syms = list(self.dirty_symbols)
        self.dirty_symbols.clear()
        return {s: self.tickers[s] for s in syms if s in self.tickers}

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                conn_log.info("LivePriceHub connecting to %s", self._ws_url)
                async with websockets.connect(
                    self._ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                ) as ws:
                    await ws.send(json.dumps({
                        "type": "subscribe",
                        "payload": {"channels": [{"name": "v2/ticker", "symbols": ["all"]}]},
                    }))
                    self.connected = True
                    backoff = 1.0
                    conn_log.info("LivePriceHub subscribed to v2/ticker [all] on %s", self._ws_url)

                    while not self._stop.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=35.0)
                        except asyncio.TimeoutError:
                            await ws.ping()
                            continue

                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue

                        if msg.get("type") != "v2/ticker":
                            continue
                        sym = str(msg.get("symbol") or "").upper()
                        if not sym:
                            continue

                        mark = _f(msg.get("mark_price"), 0.0)
                        close = _f(msg.get("close"), mark)
                        if mark <= 0 and close > 0:
                            mark = close
                        if mark <= 0:
                            continue

                        chg = _f(msg.get("mark_change_24h"), 0.0)
                        if chg == 0.0:
                            chg = _f(msg.get("ltp_change_24h"), 0.0)
                        quotes = msg.get("quotes") or {}
                        now_s = time.time()

                        self.tickers[sym] = {
                            "symbol": sym,
                            "mark_price": mark,
                            "last_price": close,
                            "change_24h": round(chg, 4),
                            "best_bid": _f(quotes.get("best_bid"), mark),
                            "best_ask": _f(quotes.get("best_ask"), mark),
                            "volume_24h": _f(msg.get("turnover_usd"), 0.0),
                            "funding_rate": _f(msg.get("funding_rate"), 0.0),
                            "ts": int(now_s * 1000),
                        }
                        self.dirty_symbols.add(sym)
                        self.last_tick_at = now_s
                        self.total_ticks += 1

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                errors_log.warning("LivePriceHub WS disconnected (%s); retrying in %.1fs", exc, backoff)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2.0)

        self.connected = False


live_price_hub = LivePriceHub()
