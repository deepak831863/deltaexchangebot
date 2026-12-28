import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect

from backend.db import get_db, utcnow_iso
from backend.live_prices import live_price_hub
from backend.market_service import market_service
from backend.security import decode_access_token, get_current_user

router = APIRouter(prefix="/api/markets", tags=["markets"])


def compute_atr_range(candles: list[dict], mark_price: float, tick_size: float = 0.01) -> dict:
    """Compute smart price range using 14-period ATR from candles; fallback ±5%."""
    def snap(val: float) -> float:
        if tick_size and tick_size > 0:
            snapped = round(val / tick_size) * tick_size
            decimals = max(0, len(f"{tick_size:.10f}".rstrip("0").split(".")[-1]))
            return round(snapped, decimals)
        return round(val, 4)

    if len(candles) >= 15 and mark_price > 0:
        trs: list[float] = []
        for i in range(1, len(candles)):
            h = candles[i]["high"]
            l = candles[i]["low"]
            prev_c = candles[i - 1]["close"]
            trs.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
        period = min(14, len(trs))
        atr = sum(trs[-period:]) / period
        if atr > 0:
            half_band = max(mark_price * 0.02, min(mark_price * 0.25, atr * 6.0))
            lower = snap(max(tick_size, mark_price - half_band))
            upper = snap(mark_price + half_band)
            pct_range = (upper - lower) / mark_price
            rec_grids = max(6, min(60, int(round(pct_range / 0.006))))
            return {
                "lower_price": lower,
                "upper_price": upper,
                "recommended_grids": rec_grids,
                "atr": round(atr, 6),
                "source": "atr_14",
                "band_pct": round((half_band / mark_price) * 100, 2),
            }

    lower = snap(max(tick_size, mark_price * 0.95))
    upper = snap(mark_price * 1.05)
    return {
        "lower_price": lower,
        "upper_price": upper,
        "recommended_grids": 12,
        "atr": None,
        "source": "fallback_5pct",
        "band_pct": 5.0,
    }


@router.websocket("/stream")
async def stream_live_tickers(ws: WebSocket):
    """Stream real-time Delta Exchange prices over WebSocket to authenticated dashboard."""
    token = ws.cookies.get("delta_gridbot_session")
    if not token:
        await ws.close(code=4401)
        return
    try:
        decode_access_token(token)
    except HTTPException:
        await ws.close(code=4401)
        return

    await ws.accept()
    # Send full initial snapshot immediately
    try:
        if live_price_hub.tickers:
            await ws.send_text(json.dumps({
                "type": "snapshot",
                "connected": live_price_hub.connected,
                "tickers": live_price_hub.tickers,
            }))
        last_sent_ts: dict[str, int] = {}
        while True:
            await asyncio.sleep(0.8)
            batch: dict[str, dict] = {}
            for sym, tick in list(live_price_hub.tickers.items()):
                ts = tick.get("ts", 0)
                if ts > last_sent_ts.get(sym, 0):
                    batch[sym] = tick
                    last_sent_ts[sym] = ts
            if batch:
                await ws.send_text(json.dumps({
                    "type": "ticks",
                    "connected": live_price_hub.connected,
                    "tickers": batch,
                }))
            else:
                await ws.send_text(json.dumps({
                    "type": "heartbeat",
                    "connected": live_price_hub.connected,
                }))
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception:
        return


@router.get("", dependencies=[Depends(get_current_user)])
async def list_markets(
    tab: str = Query("all", description="all|rwa|favourites|crypto|commodities|stocks|spot|futures"),
    search: str = Query("", description="Symbol or name search"),
    refresh: bool = Query(False),
):
    try:
        data = await market_service.get_markets(force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Delta Exchange markets: {exc}")

    items = data["markets"]
    tab_norm = tab.lower().strip()
    if tab_norm == "rwa":
        items = [m for m in items if m["is_rwa"]]
    elif tab_norm in ("favourites", "favorites"):
        items = [m for m in items if m["is_favourite"]]
    elif tab_norm == "crypto":
        items = [m for m in items if m["category"] == "crypto"]
    elif tab_norm in ("commodities", "metals", "metal"):
        items = [m for m in items if m["category"] == "commodities"]
    elif tab_norm in ("stocks", "stock"):
        items = [m for m in items if m["category"] == "stocks"]
    elif tab_norm == "spot":
        items = [m for m in items if m["contract_type"] == "spot"]
    elif tab_norm in ("futures", "perp", "perps"):
        items = [m for m in items if m["contract_type"] in ("perpetual_futures", "futures")]

    q = search.strip().lower()
    if q:
        items = [
            m for m in items
            if q in m["symbol"].lower() or q in m["name"].lower() or q in m["description"].lower()
        ]

    return {
        "markets": items,
        "counts": data["counts"],
        "source_url": data["source_url"],
        "env_label": data["env_label"],
        "is_testnet_feed": data["is_testnet_feed"],
        "live_ws_connected": data.get("live_ws_connected", False),
        "updated_at": data["updated_at"],
        "stale": data.get("stale", False),
        "error": data.get("error"),
    }


@router.get("/live-tickers", dependencies=[Depends(get_current_user)])
async def get_live_tickers():
    return {
        "connected": live_price_hub.connected,
        "total_ticks": live_price_hub.total_ticks,
        "tickers": live_price_hub.get_snapshot(),
    }


@router.get("/{symbol}", dependencies=[Depends(get_current_user)])
async def get_market_detail(symbol: str):
    m = await market_service.get_market(symbol)
    if not m:
        raise HTTPException(status_code=404, detail=f"Market '{symbol}' not found on active Delta endpoint")
    return m


@router.get("/{symbol}/candles", dependencies=[Depends(get_current_user)])
async def get_market_candles(
    symbol: str,
    resolution: str = Query("1h"),
    hours: int = Query(168, ge=6, le=2160),
):
    try:
        candles = await market_service.get_candles(symbol, resolution=resolution, lookback_hours=hours)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch candles for {symbol}: {exc}")
    return {"symbol": symbol.upper(), "resolution": resolution, "candles": candles}


@router.get("/{symbol}/smart-params", dependencies=[Depends(get_current_user)])
async def get_smart_params(symbol: str, resolution: str = Query("1h")):
    m = await market_service.get_market(symbol)
    if not m:
        raise HTTPException(status_code=404, detail=f"Market '{symbol}' not found")
    mark_price = m["mark_price"]
    if mark_price <= 0:
        raise HTTPException(status_code=400, detail=f"No live mark price available for {symbol}")

    try:
        candles = await market_service.get_candles(symbol, resolution=resolution, lookback_hours=96)
    except Exception:
        candles = []

    res = compute_atr_range(candles, mark_price, tick_size=m["tick_size"])
    res["symbol"] = m["symbol"]
    res["mark_price"] = mark_price
    return res


@router.post("/{symbol}/favourite", dependencies=[Depends(get_current_user)])
async def toggle_favourite(symbol: str):
    sym = symbol.upper().strip()
    db = get_db()
    existing = await db.favourites.find_one({"symbol": sym})
    if existing:
        await db.favourites.delete_one({"symbol": sym})
        is_fav = False
    else:
        await db.favourites.insert_one({"symbol": sym, "created_at": utcnow_iso()})
        is_fav = True
    market_service.invalidate()
    return {"symbol": sym, "is_favourite": is_fav}
