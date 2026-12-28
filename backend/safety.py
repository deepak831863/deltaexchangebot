from datetime import datetime, timezone
from typing import Any

from backend.db import get_db
from backend.delta_client import DeltaApiError, DeltaClient
from backend.logging_setup import errors_log


_LOCKING_STATUSES = ["running", "waiting_trigger", "paused"]


async def get_wallet_breakdown(mode: str | None = None) -> dict[str, Any]:
    """Return total balance, margin locked by active bots, and FREE unallocated balance.

    Enforces strict multi-bot isolation: a second bot can NEVER reuse margin locked by
    an already-running bot. Bots in 'waiting_funds' or 'stopped' lock $0.
    """
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    active_mode = mode or cfg.get("trading_mode", "paper")

    total_balance = 0.0
    if active_mode == "paper":
        pw = await db.paper_wallet.find_one({"_id": "paper_usdt"}) or {}
        total_balance = float(pw.get("balance", 10000.0))
    else:
        try:
            client = await DeltaClient.from_settings(require_keys=True)
            client.track_failures = False
            balances = await client.get_wallet_balances()
            preferred = ("USD", "USDT", "INR")
            picked = False
            for sym in preferred:
                for b in balances:
                    if str(b.get("asset_symbol") or "").upper() == sym:
                        total_balance = max(0.0, float(b.get("balance") or b.get("available_balance") or 0.0))
                        picked = True
                        break
                if picked:
                    break
            if not picked and balances:
                total_balance = max(0.0, float(balances[0].get("balance") or balances[0].get("available_balance") or 0.0))
        except DeltaApiError as exc:
            errors_log.warning("Balance lookup failed: %s", exc.message)
            total_balance = 0.0

    # Strict locked reservation across all active/running/waiting_trigger/paused bots
    locking = await db.bots.find(
        {"mode": active_mode, "status": {"$in": _LOCKING_STATUSES}},
        {"id": 1, "symbol": 1, "status": 1, "actual_investment": 1, "allocated_margin": 1, "reserved_margin": 1},
    ).to_list(length=1000)

    bots_locked: list[dict[str, Any]] = []
    locked_total = 0.0
    for b in locking:
        amt = float(b.get("reserved_margin") or b.get("actual_investment") or b.get("allocated_margin") or 0.0)
        locked_total += amt
        bots_locked.append({
            "id": b["id"],
            "symbol": b["symbol"],
            "status": b["status"],
            "locked": round(amt, 4),
        })

    free_balance = max(0.0, total_balance - locked_total)
    return {
        "mode": active_mode,
        "total_balance": round(total_balance, 4),
        "locked_balance": round(locked_total, 4),
        "free_balance": round(free_balance, 4),
        "available": round(free_balance, 4),
        "active_bots": bots_locked,
    }


async def get_available_balance(mode: str | None = None) -> float:
    wb = await get_wallet_breakdown(mode)
    return float(wb["free_balance"])


async def check_daily_loss_limit() -> tuple[bool, float, float]:
    """Return (breached, daily_pnl, daily_max_loss)."""
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    max_loss = float(cfg.get("daily_max_loss", 500.0))
    if max_loss <= 0:
        return False, 0.0, max_loss

    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    fills = await db.fills.find(
        {"timestamp": {"$gte": today_start}},
        {"realized_pnl": 1, "fee": 1},
    ).to_list(length=5000)
    daily_pnl = sum(float(f.get("realized_pnl", 0.0)) - float(f.get("fee", 0.0)) for f in fills)
    return (daily_pnl <= -max_loss), daily_pnl, max_loss


def check_max_position(current_pos: int, order_side: str, order_size: int, max_position: int) -> bool:
    if max_position <= 0:
        return True
    delta = order_size if order_side.lower() == "buy" else -order_size
    projected = abs(current_pos + delta)
    return projected <= max_position


async def is_trading_paused() -> tuple[bool, str]:
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    if cfg.get("auto_paused"):
        return True, str(cfg.get("auto_pause_reason") or "Trading is auto-paused")
    return False, ""


async def record_event(level: str, category: str, message: str, bot_id: str | None = None, meta: dict[str, Any] | None = None) -> None:
    db = get_db()
    await db.events.insert_one({
        "level": level,
        "category": category,
        "message": message,
        "bot_id": bot_id,
        "meta": meta or {},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })
