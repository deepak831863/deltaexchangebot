from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.config import settings
from backend.db import get_db, utcnow_iso
from backend.security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from fastapi import Depends

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "delta_gridbot_session"


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class SetupRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=6, max_length=256)


async def ensure_admin_seeded() -> None:
    db = get_db()
    count = await db.users.count_documents({})
    if count == 0 and settings.admin_password and not settings.admin_password.startswith("change-me"):
        await db.users.insert_one({
            "username": settings.admin_username.strip() or "admin",
            "password_hash": hash_password(settings.admin_password),
            "role": "admin",
            "created_at": utcnow_iso(),
        })


@router.get("/status")
async def auth_status(request: Request):
    db = get_db()
    user_count = await db.users.count_documents({})
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()

    authenticated = False
    username = None
    if token:
        try:
            username = await get_current_user(request)
            authenticated = True
        except HTTPException:
            authenticated = False

    return {
        "needs_setup": user_count == 0,
        "authenticated": authenticated,
        "username": username,
    }


@router.post("/setup")
async def setup_admin(body: SetupRequest, response: Response):
    db = get_db()
    if await db.users.count_documents({}) > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin account already exists. Please log in.",
        )

    username = body.username.strip()
    await db.users.insert_one({
        "username": username,
        "password_hash": hash_password(body.password),
        "role": "admin",
        "created_at": utcnow_iso(),
    })

    token = create_access_token(username)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=settings.jwt_expire_hours * 3600,
    )
    return {"username": username, "token": token}


@router.post("/login")
async def login(body: LoginRequest, response: Response):
    db = get_db()
    user = await db.users.find_one({"username": body.username.strip()})
    if not user or not verify_password(body.password, user.get("password_hash", "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    username = user["username"]
    token = create_access_token(username)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=settings.jwt_expire_hours * 3600,
    )
    return {"username": username, "token": token}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@router.get("/me")
async def me(username: str = Depends(get_current_user)):
    return {"username": username}
