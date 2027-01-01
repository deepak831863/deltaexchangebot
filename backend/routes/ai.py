from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.ai_observer import DEFAULT_MODEL, _get_ai_cfg, ai_observer, test_gemini_key
from backend.ai_order_assistant import ask_ai_about_order, generate_goal_based_plan
from backend.ai_recommender import generate_recommendations, get_latest_recommendations
from backend.ai_smart_params import generate_ai_smart_params
from backend.db import get_db, utcnow_iso
from backend.security import decrypt_secret, encrypt_secret, get_current_user, mask_api_key

router = APIRouter(prefix="/api/ai", tags=["ai"], dependencies=[Depends(get_current_user)])


def _strip_id(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    out.pop("_id", None)
    return out


class AiSettingsBody(BaseModel):
    enabled: bool | None = None
    model: str | None = Field(None, min_length=4, max_length=64)
    interval_minutes: int | None = Field(None, ge=5, le=240)
    gemini_api_key: str | None = Field(None, min_length=10, max_length=256)


@router.get("/status")
async def get_ai_status():
    db = get_db()
    cfg = await _get_ai_cfg()
    unread_count = await db.ai_alerts.count_documents({"read": False})
    high_unread = await db.ai_alerts.count_documents({"read": False, "long_term_impact": "high"})
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "model": str(cfg.get("model") or DEFAULT_MODEL),
        "interval_minutes": int(cfg.get("interval_minutes", 30)),
        "has_key": bool(cfg.get("has_key") and cfg.get("gemini_api_key_enc")),
        "gemini_api_key_masked": str(cfg.get("gemini_api_key_masked") or ""),
        "last_scan_at": cfg.get("last_scan_at"),
        "last_engine": cfg.get("last_engine", ""),
        "last_error": cfg.get("last_error", ""),
        "scanning": ai_observer.scanning,
        "unread_count": unread_count,
        "high_unread_count": high_unread,
    }


@router.post("/settings")
async def update_ai_settings(body: AiSettingsBody):
    db = get_db()
    patch: dict[str, Any] = {"updated_at": utcnow_iso()}
    if body.enabled is not None:
        patch["enabled"] = bool(body.enabled)
    if body.model is not None:
        patch["model"] = body.model.strip()
    if body.interval_minutes is not None:
        patch["interval_minutes"] = int(body.interval_minutes)
    if body.gemini_api_key is not None and body.gemini_api_key.strip():
        raw_key = body.gemini_api_key.strip()
        patch["gemini_api_key_enc"] = encrypt_secret(raw_key)
        patch["gemini_api_key_masked"] = mask_api_key(raw_key)
        patch["has_key"] = True
        patch["last_error"] = ""

    await db.settings.update_one({"_id": "ai_settings"}, {"$set": patch}, upsert=True)
    return await get_ai_status()


@router.delete("/settings/key")
async def delete_gemini_key():
    db = get_db()
    await db.settings.update_one(
        {"_id": "ai_settings"},
        {
            "$set": {
                "gemini_api_key_enc": "",
                "gemini_api_key_masked": "",
                "has_key": False,
                "updated_at": utcnow_iso(),
            }
        },
        upsert=True,
    )
    return await get_ai_status()


@router.post("/test")
async def test_ai_connection():
    cfg = await _get_ai_cfg()
    enc = cfg.get("gemini_api_key_enc") or ""
    if not enc:
        raise HTTPException(status_code=400, detail="No Gemini API key saved yet. Paste your key and click Save first.")
    key = decrypt_secret(enc)
    model = str(cfg.get("model") or DEFAULT_MODEL)
    if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        model = DEFAULT_MODEL
    try:
        reply = await test_gemini_key(key, model)
        return {"ok": True, "model": model, "reply": reply}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/scan")
async def trigger_scan():
    res = await ai_observer.scan_once()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or res.get("message") or "Scan failed")
    return res


@router.get("/alerts")
async def list_alerts(
    category: str = Query("all", pattern="^(all|crypto|stocks|rwa|commodities)$"),
    impact: str = Query("all", pattern="^(all|high|medium|low)$"),
    unread_only: bool = Query(False),
    limit: int = Query(60, ge=1, le=200),
):
    db = get_db()
    q: dict[str, Any] = {}
    if category != "all":
        q["category"] = category
    if impact != "all":
        q["long_term_impact"] = impact
    if unread_only:
        q["read"] = False
    rows = await db.ai_alerts.find(q).sort("created_at", -1).to_list(length=limit)
    unread_count = await db.ai_alerts.count_documents({"read": False})
    return {"alerts": [_strip_id(r) for r in rows], "unread_count": unread_count}


@router.post("/alerts/{alert_id}/read")
async def mark_alert_read(alert_id: str):
    db = get_db()
    await db.ai_alerts.update_one({"id": alert_id}, {"$set": {"read": True}})
    return {"ok": True}


@router.post("/alerts/read-all")
async def mark_all_read():
    db = get_db()
    res = await db.ai_alerts.update_many({"read": False}, {"$set": {"read": True}})
    return {"ok": True, "updated": res.modified_count}


@router.delete("/alerts/clear/read")
async def delete_read_alerts():
    db = get_db()
    res = await db.ai_alerts.delete_many({"read": True})
    return {"ok": True, "deleted": res.deleted_count}


@router.delete("/alerts/clear/all")
async def delete_all_alerts():
    db = get_db()
    res = await db.ai_alerts.delete_many({})
    return {"ok": True, "deleted": res.deleted_count}


@router.delete("/alerts/{alert_id}")
async def delete_alert(alert_id: str):
    db = get_db()
    await db.ai_alerts.delete_one({"id": alert_id})
    return {"ok": True}


class AiSmartParamsBody(BaseModel):
    symbol: str
    investment: float = Field(100.0, gt=0)
    contracts_per_grid: int = Field(1, ge=1)
    extra_margin: float = Field(0.0, ge=0.0)
    bot_type: str | None = None


@router.post("/smart-params")
async def get_ai_smart_params(body: AiSmartParamsBody):
    try:
        return await generate_ai_smart_params(
            symbol=body.symbol,
            investment=body.investment,
            contracts_per_grid=body.contracts_per_grid,
            extra_margin=body.extra_margin,
            bot_type_hint=body.bot_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI Smart Parameters error: {exc}")


class GoalPlanBody(BaseModel):
    symbol: str
    investment: float = Field(..., gt=0)
    target_profit_pct: float = Field(..., gt=0, le=20.0)
    leverage: int = Field(2, ge=1, le=100)
    contracts_per_grid: int = Field(1, ge=1)
    direction: str = Field("auto", pattern="^(auto|long|short|neutral)$")
    bot_type: str = Field("futures_grid", pattern="^(futures_grid|cross_margin_grid|futures_dca|futures_moon|adaptive_infinity_grid)$")


@router.post("/goal-plan")
async def ai_goal_plan(body: GoalPlanBody):
    try:
        return await generate_goal_based_plan(
            symbol=body.symbol,
            investment=body.investment,
            target_profit_pct=body.target_profit_pct,
            leverage=body.leverage,
            contracts_per_grid=body.contracts_per_grid,
            direction=body.direction,
            bot_type=body.bot_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Goal planner error: {exc}")


class AskOrderBody(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    order_context: dict[str, Any] = {}
    history: list[dict[str, str]] = []


@router.post("/ask-order")
async def ai_ask_order(body: AskOrderBody):
    try:
        return await ask_ai_about_order(
            question=body.question,
            order_context=body.order_context,
            history=body.history,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI Order Assistant error: {exc}")


@router.get("/recommendations")
async def get_recommendations():
    data = await get_latest_recommendations()
    if not data:
        data = await generate_recommendations()
    return data


@router.post("/recommendations/refresh")
async def refresh_recommendations():
    return await generate_recommendations()
