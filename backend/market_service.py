import asyncio
import time
from typing import Any

import httpx

from backend.config import resolve_delta_endpoints
from backend.db import get_db
from backend.live_prices import live_price_hub
from backend.logging_setup import conn_log, errors_log

USER_AGENT = "DeltaGridBot/1.0"

_COMMODITY_TAGS = {"metal", "commodity", "commodities", "energy", "gold", "silver", "oil"}
_STOCK_TAGS = {"xstock", "stock", "stocks", "equity", "equities", "etf", "index"}
_RWA_TAGS = {"rwa", "tradfi"} | _COMMODITY_TAGS | _STOCK_TAGS
_SUPPORTED_CONTRACT_TYPES = {"perpetual_futures", "futures", "spot"}


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_max_leverage(product: dict[str, Any]) -> int:
    if product.get("contract_type") == "spot":
        return 1
    ui_cfg = product.get("ui_config") or {}
    slider = ui_cfg.get("leverage_slider_values") or []
    if slider:
        try:
            mx = max(int(float(v)) for v in slider)
            if mx > 0:
                return mx
        except (TypeError, ValueError):
            pass

    def_lev = _safe_float(product.get("default_leverage"), 0)
    if def_lev >= 1:
        return int(round(def_lev))

    init_margin = _safe_float(product.get("initial_margin"), 0)
    if init_margin > 0:
        return max(1, int(round(100.0 / init_margin)))
    return 10


def _classify_market(product: dict[str, Any], ticker: dict[str, Any] | None) -> dict[str, Any]:
    ct = str(product.get("contract_type") or "")
    ps = product.get("product_specs") or {}
    raw_tags = [str(t).strip() for t in (ps.get("tags") or [])]
    if ticker:
        for t in ticker.get("tags") or []:
            st = str(t).strip()
            if st and st not in raw_tags:
                raw_tags.append(st)
    tags_lower = {t.lower() for t in raw_tags}
    top_tag = str((ticker or {}).get("top_tag") or "").lower()
    desc_lower = str(product.get("description") or "").lower()

    if ct == "spot":
        return {
            "category": "spot",
            "is_rwa": False,
            "tags": raw_tags or ["spot"],
            "top_tag": top_tag or "spot",
        }

    is_stock = bool(tags_lower & _STOCK_TAGS) or "bstocks token" in desc_lower
    is_commodity = bool(tags_lower & _COMMODITY_TAGS)
    is_rwa = (
        is_stock
        or is_commodity
        or bool(tags_lower & _RWA_TAGS)
        or top_tag in ("tradfi", "rwa")
        or "ondo token" in desc_lower
        or "tether gold" in desc_lower
        or "pax gold" in desc_lower
    )

    if is_stock:
        category = "stocks"
    elif is_commodity:
        category = "commodities"
    else:
        category = "crypto"

    return {
        "category": category,
        "is_rwa": is_rwa,
        "tags": raw_tags,
        "top_tag": top_tag,
    }


def _short_name(product: dict[str, Any]) -> str:
    ui_cfg = product.get("ui_config") or {}
    alias = ui_cfg.get("alias")
    if alias:
        return str(alias)
    desc = str(product.get("description") or "")
    for marker in (" perpetual future", " Perpetual futures", " Token perpetual", " perpetual", " spot market"):
        if marker in desc:
            desc = desc.split(marker)[0].strip()
            break
    if desc:
        return desc[:48]
    ua = product.get("underlying_asset") or {}
    return str(ua.get("name") or product.get("symbol") or "")


class MarketService:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._cache_ts: dict[str, float] = {}
        self._ttl_seconds = 10.0
        self._products_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._products_ttl = 60.0
        self._testnet_symbols: set[str] = set()
        self._testnet_ts: float = 0.0

    async def get_active_rest_url(self) -> tuple[str, str, bool]:
        """Always return full region live public feed for discovery, live prices, and charts."""
        db = get_db()
        cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
        region = cfg.get("region", "india")
        testnet = bool(cfg.get("testnet", True))
        # Always pull complete token universe (all crypto + RWA + stocks + metals + futures + spot)
        ep = resolve_delta_endpoints(region, testnet=False)
        return ep["rest"], ep["label"], testnet

    async def _refresh_testnet_symbols(self, client: httpx.AsyncClient) -> set[str]:
        now = time.monotonic()
        if self._testnet_symbols and (now - self._testnet_ts) < 300.0:
            return self._testnet_symbols
        try:
            t_ep = resolve_delta_endpoints("india", testnet=True)["rest"]
            r = await client.get(f"{t_ep}/v2/products", timeout=6.0)
            if r.status_code == 200:
                rows = r.json().get("result") or []
                self._testnet_symbols = {
                    str(p.get("symbol")).upper()
                    for p in rows
                    if p.get("contract_type") in _SUPPORTED_CONTRACT_TYPES and p.get("symbol")
                }
                self._testnet_ts = now
        except Exception:
            pass
        return self._testnet_symbols

    def _overlay_live_prices(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Overlay real-time WebSocket ticks from LivePriceHub onto cached markets."""
        if not live_price_hub.tickers:
            return payload
        markets = []
        for m in payload["markets"]:
            tick = live_price_hub.tickers.get(m["symbol"].upper())
            if tick:
                nm = dict(m)
                nm["mark_price"] = tick["mark_price"]
                nm["last_price"] = tick["last_price"]
                nm["change_24h"] = tick["change_24h"]
                nm["best_bid"] = tick["best_bid"]
                nm["best_ask"] = tick["best_ask"]
                if tick.get("volume_24h", 0) > 0:
                    nm["volume_24h"] = tick["volume_24h"]
                nm["funding_rate"] = tick.get("funding_rate", m["funding_rate"])
                markets.append(nm)
            else:
                markets.append(m)
        out = dict(payload)
        out["markets"] = markets
        out["live_ws_connected"] = live_price_hub.connected
        return out

    async def get_markets(self, force_refresh: bool = False) -> dict[str, Any]:
        rest_url, env_label, is_testnet_mode = await self.get_active_rest_url()
        cache_key = rest_url
        now = time.monotonic()

        if (
            not force_refresh
            and cache_key in self._cache
            and (now - self._cache_ts.get(cache_key, 0)) < self._ttl_seconds
        ):
            return self._overlay_live_prices(self._cache[cache_key])

        async with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and cache_key in self._cache
                and (now - self._cache_ts.get(cache_key, 0)) < self._ttl_seconds
            ):
                return self._overlay_live_prices(self._cache[cache_key])

            try:
                async with httpx.AsyncClient(
                    timeout=15.0,
                    headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                ) as client:
                    prod_cached = self._products_cache.get(cache_key)
                    if not force_refresh and prod_cached and (now - prod_cached[0]) < self._products_ttl:
                        products_raw = prod_cached[1]
                        t_resp, testnet_syms = await asyncio.gather(
                            client.get(f"{rest_url}/v2/tickers"),
                            self._refresh_testnet_symbols(client),
                        )
                        t_resp.raise_for_status()
                        tickers_raw = t_resp.json().get("result") or []
                    else:
                        p_resp, t_resp, testnet_syms = await asyncio.gather(
                            client.get(f"{rest_url}/v2/products"),
                            client.get(f"{rest_url}/v2/tickers"),
                            self._refresh_testnet_symbols(client),
                        )
                        p_resp.raise_for_status()
                        t_resp.raise_for_status()
                        products_raw = p_resp.json().get("result") or []
                        tickers_raw = t_resp.json().get("result") or []
                        self._products_cache[cache_key] = (now, products_raw)

                ticker_map: dict[str, dict[str, Any]] = {
                    str(t.get("symbol")): t for t in tickers_raw if t.get("symbol")
                }

                db = get_db()
                fav_docs = await db.favourites.find({}, {"symbol": 1}).to_list(length=500)
                fav_set = {d["symbol"] for d in fav_docs}

                markets: list[dict[str, Any]] = []
                for p in products_raw:
                    ct = str(p.get("contract_type") or "")
                    if ct not in _SUPPORTED_CONTRACT_TYPES:
                        continue
                    if p.get("state") not in ("live", None):
                        continue
                    symbol = str(p.get("symbol") or "")
                    if not symbol:
                        continue
                    tk = ticker_map.get(symbol)
                    cls = _classify_market(p, tk)
                    mark_price = _safe_float((tk or {}).get("mark_price"), 0.0)
                    last_price = _safe_float((tk or {}).get("close"), mark_price)
                    if mark_price <= 0 and last_price > 0:
                        mark_price = last_price
                    change_24h = _safe_float((tk or {}).get("mark_change_24h"), 0.0)
                    if change_24h == 0.0 and tk:
                        change_24h = _safe_float(tk.get("ltp_change_24h"), 0.0)
                    quotes = (tk or {}).get("quotes") or {}
                    best_bid = _safe_float(quotes.get("best_bid"), mark_price)
                    best_ask = _safe_float(quotes.get("best_ask"), mark_price)
                    ui_cfg = p.get("ui_config") or {}
                    markets.append({
                        "id": p.get("id"),
                        "symbol": symbol,
                        "name": _short_name(p),
                        "description": str(p.get("description") or ""),
                        "contract_type": ct,
                        "category": cls["category"],
                        "is_rwa": cls["is_rwa"],
                        "on_testnet": symbol.upper() in testnet_syms,
                        "tags": cls["tags"],
                        "top_tag": cls["top_tag"],
                        "max_leverage": _extract_max_leverage(p),
                        "default_leverage": int(round(_safe_float(p.get("default_leverage"), 2))),
                        "leverage_slider_values": ui_cfg.get("leverage_slider_values") or [1, 2, 5, 10],
                        "tick_size": _safe_float(p.get("tick_size"), 0.01),
                        "contract_value": _safe_float(p.get("contract_value"), 1.0),
                        "contract_unit_currency": str(p.get("contract_unit_currency") or ""),
                        "quoting_asset": str((p.get("quoting_asset") or {}).get("symbol") or "USD"),
                        "settling_asset": str((p.get("settling_asset") or {}).get("symbol") or "USD"),
                        "maker_fee": _safe_float(p.get("maker_commission_rate"), 0.0002),
                        "taker_fee": _safe_float(p.get("taker_commission_rate"), 0.0005),
                        "initial_margin": _safe_float(p.get("initial_margin"), 1.0),
                        "maintenance_margin": _safe_float(p.get("maintenance_margin"), 0.5),
                        "mark_price": mark_price,
                        "last_price": last_price,
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "change_24h": round(change_24h, 4),
                        "volume_24h": _safe_float((tk or {}).get("turnover_usd"), 0.0),
                        "funding_rate": _safe_float((tk or {}).get("funding_rate"), 0.0),
                        "trading_status": str(p.get("trading_status") or "operational"),
                        "sort_priority": int(ui_cfg.get("sort_priority") or 999),
                        "is_favourite": symbol in fav_set,
                        "min_size": 1,
                    })

                markets.sort(key=lambda m: (m["sort_priority"], m["symbol"]))
                rwa_count = sum(1 for m in markets if m["is_rwa"])
                payload = {
                    "markets": markets,
                    "counts": {
                        "all": len(markets),
                        "rwa": rwa_count,
                        "favourites": sum(1 for m in markets if m["is_favourite"]),
                        "crypto": sum(1 for m in markets if m["category"] == "crypto"),
                        "commodities": sum(1 for m in markets if m["category"] == "commodities"),
                        "stocks": sum(1 for m in markets if m["category"] == "stocks"),
                        "spot": sum(1 for m in markets if m["contract_type"] == "spot"),
                        "futures": sum(1 for m in markets if m["contract_type"] in ("perpetual_futures", "futures")),
                    },
                    "source_url": rest_url,
                    "env_label": env_label,
                    "is_testnet_feed": is_testnet_mode,
                    "live_ws_connected": live_price_hub.connected,
                    "updated_at": int(time.time()),
                }
                self._cache[cache_key] = payload
                self._cache_ts[cache_key] = now
                conn_log.info(
                    "Refreshed %d markets (%d RWA, %d spot) from %s",
                    len(markets),
                    rwa_count,
                    payload["counts"]["spot"],
                    rest_url,
                )
                return self._overlay_live_prices(payload)
            except Exception as exc:
                errors_log.error("Failed fetching markets from %s: %s", rest_url, exc)
                if cache_key in self._cache:
                    stale = self._overlay_live_prices(self._cache[cache_key])
                    stale["stale"] = True
                    stale["error"] = str(exc)
                    return stale
                raise

    async def get_market(self, symbol: str, force_refresh: bool = False) -> dict[str, Any] | None:
        sym = symbol.upper()
        data = await self.get_markets(force_refresh=force_refresh)
        for m in data["markets"]:
            if m["symbol"].upper() == sym:
                return m
        return None

    async def get_live_prices(self, symbols: list[str] | None = None) -> dict[str, float]:
        # Prefer ultra-fast WebSocket ticks from LivePriceHub first
        out: dict[str, float] = {}
        wanted = {s.upper() for s in symbols} if symbols else None

        if live_price_hub.tickers:
            for sym, tick in live_price_hub.tickers.items():
                if wanted is None or sym in wanted:
                    if tick["mark_price"] > 0:
                        out[sym] = tick["mark_price"]

        # Fill any missing symbols from REST cache
        if wanted is None or len(out) < len(wanted):
            data = await self.get_markets(force_refresh=False)
            for m in data["markets"]:
                sym = m["symbol"].upper()
                if (wanted is None or sym in wanted) and sym not in out:
                    if m["mark_price"] > 0:
                        out[sym] = m["mark_price"]
        return out

    async def get_candles(
        self,
        symbol: str,
        resolution: str = "1h",
        lookback_hours: int = 168,
    ) -> list[dict[str, Any]]:
        rest_url, _, _ = await self.get_active_rest_url()
        end = int(time.time())
        start = end - max(3600, lookback_hours * 3600)
        url = f"{rest_url}/v2/history/candles"
        params = {
            "resolution": resolution,
            "symbol": symbol.upper(),
            "start": start,
            "end": end,
        }
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        ) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            rows = resp.json().get("result") or []

        seen: set[int] = set()
        candles: list[dict[str, Any]] = []
        for r in rows:
            ts = int(r.get("time") or 0)
            if ts <= 0 or ts in seen:
                continue
            seen.add(ts)
            candles.append({
                "time": ts,
                "open": _safe_float(r.get("open")),
                "high": _safe_float(r.get("high")),
                "low": _safe_float(r.get("low")),
                "close": _safe_float(r.get("close")),
                "volume": _safe_float(r.get("volume")),
            })
        candles.sort(key=lambda c: c["time"])
        return candles

    def invalidate(self) -> None:
        self._cache_ts.clear()


market_service = MarketService()
