import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.config import env_profile_key, resolve_delta_endpoints
from backend.db import get_db, utcnow_iso
from backend.delta_client import DeltaApiError, DeltaClient
from backend.live_prices import live_price_hub
from backend.logging_setup import conn_log
from backend.market_service import market_service
from backend.security import (
    encrypt_secret,
    get_current_user,
    mask_api_key,
)

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_user)])

_server_ip_cache: dict[str, Any] = {"ipv4": "", "ipv6": "", "ts": 0.0}


async def _fetch_ip_url(url: str, ipv4_only: bool = False) -> str:
    try:
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0") if ipv4_only else None
        async with httpx.AsyncClient(timeout=4.0, transport=transport) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                if "json" in url:
                    return str(resp.json().get("ip") or "").strip()
                return resp.text.strip()
    except Exception:
        pass
    return ""


async def get_public_server_ips() -> tuple[str, str]:
    now = time.monotonic()
    if (_server_ip_cache["ipv4"] or _server_ip_cache["ipv6"]) and (now - _server_ip_cache["ts"]) < 600:
        return _server_ip_cache["ipv4"] or "Unable to detect", _server_ip_cache["ipv6"] or "Not available"

    ipv4 = await _fetch_ip_url("https://api.ipify.org?format=json", ipv4_only=True)
    if not ipv4:
        ipv4 = await _fetch_ip_url("https://ipv4.icanhazip.com", ipv4_only=True)

    ipv6 = await _fetch_ip_url("https://api6.ipify.org?format=json", ipv4_only=False)
    if ":" not in ipv6:
        ipv6 = ""

    if ipv4:
        _server_ip_cache["ipv4"] = ipv4
    if ipv6:
        _server_ip_cache["ipv6"] = ipv6
    _server_ip_cache["ts"] = now
    return _server_ip_cache["ipv4"] or "Unable to detect", _server_ip_cache["ipv6"] or "Not detected"


async def serialize_settings(include_ip: bool = True) -> dict[str, Any]:
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    pw = await db.paper_wallet.find_one({"_id": "paper_usdt"}) or {}
    region = cfg.get("region", "india")
    testnet = bool(cfg.get("testnet", True))
    trading_mode = cfg.get("trading_mode", "paper")
    ep = resolve_delta_endpoints(region, testnet)
    profile = env_profile_key(region, testnet)
    profiles = cfg.get("key_profiles") or {}

    # Migrate legacy saved keys cleanly into profile dict in memory for display
    legacy_prof = cfg.get("legacy_key_profile", "india_live")
    saved_profiles: dict[str, dict[str, Any]] = {}
    for pk in ("india_live", "global_live", "india_testnet", "global_demo"):
        pd = profiles.get(pk) or {}
        has_pk = bool(pd.get("api_key_enc") and pd.get("api_secret_enc"))
        masked_pk = pd.get("api_key_masked", "")
        if not has_pk and pk == legacy_prof and cfg.get("api_key_enc") and cfg.get("api_secret_enc") and pk not in profiles:
            has_pk = True
            masked_pk = cfg.get("api_key_masked", "")
        saved_profiles[pk] = {"has_keys": has_pk, "api_key_masked": masked_pk}

    active_prof = saved_profiles.get(profile, {"has_keys": False, "api_key_masked": ""})
    hs_prof = profiles.get(f"{profile}_hedge_short") or {}
    has_hedge_short = bool(hs_prof.get("api_key_enc") and hs_prof.get("api_secret_enc"))
    hedge_short_masked = hs_prof.get("api_key_masked", "")

    if trading_mode == "live":
        badge_text = f"LIVE · {ep['label']}"
    else:
        badge_text = f"PAPER · {ep['label']}"

    if include_ip:
        server_ip, server_ipv6 = await get_public_server_ips()
    else:
        server_ip = _server_ip_cache["ipv4"] or ""
        server_ipv6 = _server_ip_cache["ipv6"] or ""

    return {
        "trading_mode": trading_mode,
        "testnet": testnet,
        "region": region,
        "active_profile": profile,
        "active_endpoint": ep["rest"],
        "active_ws_endpoint": ep["ws"],
        "keys_url": ep["keys_url"],
        "env_label": ep["label"],
        "badge_text": badge_text,
        "api_key_masked": active_prof["api_key_masked"],
        "has_keys": active_prof["has_keys"],
        "has_hedge_short_keys": has_hedge_short,
        "hedge_short_key_masked": hedge_short_masked,
        "saved_profiles": saved_profiles,
        "server_ip": server_ip,
        "server_ipv6": server_ipv6,
        "force_ipv4": True,
        "daily_max_loss": float(cfg.get("daily_max_loss", 500.0)),
        "max_api_failures": int(cfg.get("max_api_failures", 5)),
        "default_slippage_pct": float(cfg.get("default_slippage_pct", 0.05)),
        "auto_paused": bool(cfg.get("auto_paused", False)),
        "auto_pause_reason": str(cfg.get("auto_pause_reason", "")),
        "consecutive_api_failures": int(cfg.get("consecutive_api_failures", 0)),
        "paper_balance": float(pw.get("balance", 10000.0)),
        "paper_initial_balance": float(pw.get("initial_balance", 10000.0)),
    }


class UpdateSettingsBody(BaseModel):
    trading_mode: str | None = Field(None, pattern="^(paper|live)$")
    testnet: bool | None = None
    region: str | None = Field(None, pattern="^(india|global)$")
    daily_max_loss: float | None = Field(None, gt=0)
    max_api_failures: int | None = Field(None, ge=1, le=50)
    default_slippage_pct: float | None = Field(None, ge=0.0, le=5.0)


class SaveKeysBody(BaseModel):
    region: str = Field("india", pattern="^(india|global)$")
    testnet: bool | None = None
    api_key: str = Field(..., min_length=4, max_length=256)
    api_secret: str = Field(..., min_length=4, max_length=512)


@router.get("")
async def get_settings():
    return await serialize_settings(include_ip=True)


@router.put("")
async def update_settings(body: UpdateSettingsBody):
    db = get_db()
    patch: dict[str, Any] = {"updated_at": utcnow_iso()}
    if body.trading_mode is not None:
        patch["trading_mode"] = body.trading_mode
    if body.testnet is not None:
        patch["testnet"] = body.testnet
    if body.region is not None:
        patch["region"] = body.region
    if body.daily_max_loss is not None:
        patch["daily_max_loss"] = float(body.daily_max_loss)
    if body.max_api_failures is not None:
        patch["max_api_failures"] = int(body.max_api_failures)
    if body.default_slippage_pct is not None:
        patch["default_slippage_pct"] = float(body.default_slippage_pct)

    await db.settings.update_one({"_id": "app_settings"}, {"$set": patch}, upsert=True)
    market_service.invalidate()
    if body.region is not None:
        await live_price_hub.switch_region(body.region)
    conn_log.info("Settings updated: %s", {k: v for k, v in patch.items() if k != "updated_at"})
    return await serialize_settings(include_ip=True)


@router.post("/keys")
async def save_keys(body: SaveKeysBody):
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    key = body.api_key.strip()
    secret = body.api_secret.strip()
    masked = mask_api_key(key)
    testnet = bool(body.testnet) if body.testnet is not None else bool(cfg.get("testnet", True))
    profile = env_profile_key(body.region, testnet)

    await db.settings.update_one(
        {"_id": "app_settings"},
        {
            "$set": {
                "region": body.region,
                "testnet": testnet,
                f"key_profiles.{profile}": {
                    "api_key_enc": encrypt_secret(key),
                    "api_secret_enc": encrypt_secret(secret),
                    "api_key_masked": masked,
                    "has_keys": True,
                },
                "consecutive_api_failures": 0,
                "updated_at": utcnow_iso(),
            }
        },
        upsert=True,
    )
    conn_log.info("Saved encrypted API keys for profile=%s masked=%s", profile, masked)
    return await serialize_settings(include_ip=True)


@router.delete("/keys")
async def delete_keys():
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    profile = env_profile_key(cfg.get("region", "india"), bool(cfg.get("testnet", True)))
    patch: dict[str, Any] = {
        f"key_profiles.{profile}": {
            "api_key_enc": "",
            "api_secret_enc": "",
            "api_key_masked": "",
            "has_keys": False,
        },
        "updated_at": utcnow_iso(),
    }
    if cfg.get("legacy_key_profile", "india_live") == profile:
        patch["api_key_enc"] = ""
        patch["api_secret_enc"] = ""
        patch["api_key_masked"] = ""
        patch["has_keys"] = False
    await db.settings.update_one({"_id": "app_settings"}, {"$set": patch})
    conn_log.info("Deleted stored Delta API keys for profile=%s", profile)
    return await serialize_settings(include_ip=True)


@router.post("/test-connection")
async def test_connection():
    try:
        client = await DeltaClient.from_settings(require_keys=True)
        # Don't trip circuit breaker on an intentional user test
        client.track_failures = False
        balances = await client.get_wallet_balances()
        return {
            "ok": True,
            "endpoint": client.base_url,
            "balances": balances,
        }
    except DeltaApiError as exc:
        raise HTTPException(status_code=exc.status_code if 400 <= exc.status_code < 600 else 502, detail=exc.message)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/resume")
async def resume_auto_pause():
    db = get_db()
    await db.settings.update_one(
        {"_id": "app_settings"},
        {
            "$set": {
                "auto_paused": False,
                "auto_pause_reason": "",
                "consecutive_api_failures": 0,
                "updated_at": utcnow_iso(),
            }
        },
    )
    conn_log.info("Trading resumed manually; auto-pause cleared")
    return await serialize_settings(include_ip=True)


class SaveHedgeShortKeyBody(BaseModel):
    api_key: str = Field(..., min_length=4, max_length=256)
    api_secret: str = Field(..., min_length=4, max_length=512)


@router.post("/hedge-short-keys")
async def save_hedge_short_keys(body: SaveHedgeShortKeyBody):
    """Save 2nd Delta Sub-Account API key for the Short leg of Live Hedged (L+S) mode."""
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    profile = env_profile_key(cfg.get("region", "india"), bool(cfg.get("testnet", True)))
    storage_key = f"{profile}_hedge_short"
    key = body.api_key.strip()
    secret = body.api_secret.strip()
    masked = mask_api_key(key)
    await db.settings.update_one(
        {"_id": "app_settings"},
        {
            "$set": {
                f"key_profiles.{storage_key}": {
                    "api_key_enc": encrypt_secret(key),
                    "api_secret_enc": encrypt_secret(secret),
                    "api_key_masked": masked,
                    "has_keys": True,
                },
                "updated_at": utcnow_iso(),
            }
        },
        upsert=True,
    )
    conn_log.info("Saved encrypted Hedge Short Sub-Account keys for profile=%s masked=%s", storage_key, masked)
    return await serialize_settings(include_ip=True)


@router.delete("/hedge-short-keys")
async def delete_hedge_short_keys():
    db = get_db()
    cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
    profile = env_profile_key(cfg.get("region", "india"), bool(cfg.get("testnet", True)))
    storage_key = f"{profile}_hedge_short"
    await db.settings.update_one(
        {"_id": "app_settings"},
        {
            "$set": {
                f"key_profiles.{storage_key}": {
                    "api_key_enc": "",
                    "api_secret_enc": "",
                    "api_key_masked": "",
                    "has_keys": False,
                },
                "updated_at": utcnow_iso(),
            }
        },
    )
    conn_log.info("Deleted Hedge Short Sub-Account keys for profile=%s", storage_key)
    return await serialize_settings(include_ip=True)


@router.post("/test-hedge-short-connection")
async def test_hedge_short_connection():
    try:
        client = await DeltaClient.from_settings(require_keys=True, role="hedge_short")
        client.track_failures = False
        balances = await client.get_wallet_balances()
        return {
            "ok": True,
            "endpoint": client.base_url,
            "balances": balances,
        }
    except DeltaApiError as exc:
        raise HTTPException(status_code=exc.status_code if 400 <= exc.status_code < 600 else 502, detail=exc.message)
