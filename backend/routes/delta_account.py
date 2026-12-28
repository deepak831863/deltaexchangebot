from fastapi import APIRouter, Depends, HTTPException

from backend.delta_client import DeltaApiError, DeltaClient
from backend.security import get_current_user

router = APIRouter(prefix="/api/delta", tags=["delta"], dependencies=[Depends(get_current_user)])


def _raise_delta(exc: DeltaApiError) -> None:
    code = exc.status_code if 400 <= exc.status_code < 600 else 502
    raise HTTPException(status_code=code, detail=exc.message)


@router.get("/orders")
async def get_open_orders():
    try:
        client = await DeltaClient.from_settings(require_keys=True)
        items = await client.get_open_orders()
        return {"items": items, "endpoint": client.base_url}
    except DeltaApiError as exc:
        _raise_delta(exc)


@router.get("/positions")
async def get_positions():
    try:
        client = await DeltaClient.from_settings(require_keys=True)
        items = await client.get_positions()
        return {"items": items, "endpoint": client.base_url}
    except DeltaApiError as exc:
        _raise_delta(exc)


@router.get("/fills")
async def get_fills():
    try:
        client = await DeltaClient.from_settings(require_keys=True)
        items = await client.get_fills(page_size=100)
        return {"items": items, "endpoint": client.base_url}
    except DeltaApiError as exc:
        _raise_delta(exc)


@router.get("/history")
async def get_order_history():
    try:
        client = await DeltaClient.from_settings(require_keys=True)
        items = await client.get_order_history(page_size=100)
        return {"items": items, "endpoint": client.base_url}
    except DeltaApiError as exc:
        _raise_delta(exc)
