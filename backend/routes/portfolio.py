import time

from fastapi import APIRouter, Depends, Query

from backend.db import get_db
from backend.security import get_current_user

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"], dependencies=[Depends(get_current_user)])

_RANGE_SECONDS = {
    "1h": 3600,
    "24h": 86400,
    "7d": 7 * 86400,
    "all": 0,
}


@router.get("/pnl")
async def get_portfolio_pnl(range: str = Query("all", pattern="^(1h|24h|7d|all)$")):
    """Return perpetual PnL series combining running and stopped bots. History is never pruned."""
    db = get_db()
    window = _RANGE_SECONDS.get(range, 0)
    query = {}
    if window > 0:
        query = {"time": {"$gte": int(time.time()) - window}}

    rows = await db.pnl_snapshots.find(query, {"_id": 0}).sort("time", 1).to_list(length=50000)

    # Always append a live synthetic point reflecting current aggregate bot state
    all_bots = await db.bots.find({}, {"grid_profit": 1, "total_pnl": 1, "status": 1}).to_list(length=1000)
    if all_bots:
        now_ts = int(time.time())
        grid_profit = round(sum(float(b.get("grid_profit", 0.0)) for b in all_bots), 6)
        total_pnl = round(sum(float(b.get("total_pnl", 0.0)) for b in all_bots), 6)
        running_count = sum(1 for b in all_bots if b.get("status") in ("running", "waiting_trigger"))
        if not rows or rows[-1]["time"] < now_ts:
            rows.append({
                "timestamp": "",
                "time": now_ts,
                "grid_profit": grid_profit,
                "total_pnl": total_pnl,
                "running_count": running_count,
            })

    return {"range": range, "snapshots": rows}
