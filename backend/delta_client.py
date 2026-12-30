import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.config import env_profile_key, resolve_delta_endpoints
from backend.db import get_db, utcnow_iso
from backend.logging_setup import conn_log, errors_log
from backend.security import decrypt_secret

USER_AGENT = "DeltaGridBot/1.0"


def build_query_string(params: dict[str, Any] | None) -> str:
    """Build deterministic URL query string including leading '?' when non-empty."""
    if not params:
        return ""
    filtered = {k: v for k, v in params.items() if v is not None}
    if not filtered:
        return ""
    return "?" + urlencode(sorted(filtered.items()), doseq=True)


def serialize_body(body: dict[str, Any] | list[Any] | str | None) -> str:
    if body is None or body == "":
        return ""
    if isinstance(body, str):
        return body
    return json.dumps(body, separators=(",", ":"))


def sign_request(
    api_secret: str,
    method: str,
    timestamp: str,
    path: str,
    query_string: str = "",
    body: str = "",
) -> str:
    """Compute Delta Exchange HMAC-SHA256 signature.

    signature_data = method + timestamp + path + query_string + body
    """
    method_upper = method.upper()
    if not path.startswith("/"):
        path = "/" + path
    signature_data = f"{method_upper}{timestamp}{path}{query_string}{body}"
    return hmac.new(
        api_secret.encode("utf-8"),
        signature_data.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def build_auth_headers(
    api_key: str,
    api_secret: str,
    method: str,
    path: str,
    query_string: str = "",
    body: str = "",
    timestamp: str | None = None,
) -> dict[str, str]:
    ts = str(timestamp if timestamp is not None else int(time.time()))
    sig = sign_request(api_secret, method, ts, path, query_string, body)
    return {
        "api-key": api_key,
        "timestamp": ts,
        "signature": sig,
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


class DeltaApiError(Exception):
    def __init__(self, status_code: int, message: str, raw: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.raw = raw


class DeltaClient:
    """Async REST client for Delta Exchange (India / Global / India Testnet)."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        api_secret: str = "",
        timeout: float = 15.0,
        track_failures: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout
        self.track_failures = track_failures

    @classmethod
    async def from_settings(cls, require_keys: bool = True, role: str = "primary") -> "DeltaClient":
        db = get_db()
        cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
        region = cfg.get("region", "india")
        testnet = bool(cfg.get("testnet", True))
        ep = resolve_delta_endpoints(region, testnet)
        profile = env_profile_key(region, testnet)
        storage_key = f"{profile}_hedge_short" if role == "hedge_short" else profile
        profiles = cfg.get("key_profiles") or {}
        prof_data = profiles.get(storage_key) or {}

        api_key = ""
        api_secret = ""
        key_enc = prof_data.get("api_key_enc") or ""
        sec_enc = prof_data.get("api_secret_enc") or ""

        # Backward compatibility: fallback to legacy top-level keys only for primary role
        if (
            role == "primary"
            and (not key_enc or not sec_enc)
            and not prof_data
            and cfg.get("api_key_enc")
            and cfg.get("api_secret_enc")
        ):
            if cfg.get("legacy_key_profile", "india_live") == profile:
                key_enc = cfg["api_key_enc"]
                sec_enc = cfg["api_secret_enc"]

        if key_enc and sec_enc:
            api_key = decrypt_secret(key_enc)
            api_secret = decrypt_secret(sec_enc)

        if require_keys and (not api_key or not api_secret):
            if role == "hedge_short":
                raise DeltaApiError(
                    400,
                    f"Delta Exchange nets opposite orders on a single account. To run Live Hedged (L+S) on {ep['label']}, add a 2nd Short Sub-Account API key in Settings → Live Hedge Short Sub-Account.",
                )
            raise DeltaApiError(
                400,
                f"No API keys saved for {ep['label']}. Create keys at {ep['keys_url']} and save them in Settings.",
            )
        return cls(base_url=ep["rest"], api_key=api_key, api_secret=api_secret)

    async def _record_success(self) -> None:
        if not self.track_failures:
            return
        try:
            db = get_db()
            await db.settings.update_one(
                {"_id": "app_settings", "consecutive_api_failures": {"$gt": 0}},
                {"$set": {"consecutive_api_failures": 0}},
            )
        except Exception:
            pass

    async def _record_failure(self, err_msg: str) -> None:
        if not self.track_failures:
            return
        try:
            db = get_db()
            cfg = await db.settings.find_one({"_id": "app_settings"}) or {}
            count = int(cfg.get("consecutive_api_failures", 0)) + 1
            limit = int(cfg.get("max_api_failures", 5))
            patch: dict[str, Any] = {
                "consecutive_api_failures": count,
                "updated_at": utcnow_iso(),
            }
            if count >= limit and not cfg.get("auto_paused", False):
                patch["auto_paused"] = True
                patch["auto_pause_reason"] = f"Paused after {count} consecutive API failures. Last error: {err_msg[:200]}"
                errors_log.error("CIRCUIT BREAKER TRIGGERED: %s", patch["auto_pause_reason"])
            await db.settings.update_one({"_id": "app_settings"}, {"$set": patch})
        except Exception:
            pass

    async def request_with_meta(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        auth: bool = True,
    ) -> tuple[Any, dict[str, Any]]:
        if not path.startswith("/"):
            path = "/" + path
        qs = build_query_string(params)
        body_str = serialize_body(body)
        url = f"{self.base_url}{path}{qs}"

        if auth:
            if not self.api_key or not self.api_secret:
                raise DeltaApiError(400, "API key and secret are required for authenticated requests.")
            headers = build_auth_headers(
                self.api_key, self.api_secret, method, path, query_string=qs, body=body_str
            )
        else:
            headers = {
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Content-Type": "application/json",
            }

        try:
            # Force outbound Delta API requests over IPv4 only so whitelist matches IPv4
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
            async with httpx.AsyncClient(timeout=self.timeout, transport=transport) as client:
                resp = await client.request(
                    method=method.upper(),
                    url=url,
                    headers=headers,
                    content=body_str.encode("utf-8") if body_str else None,
                )
        except httpx.HTTPError as exc:
            msg = f"Network error calling {method.upper()} {path}: {exc}"
            errors_log.error(msg)
            await self._record_failure(msg)
            raise DeltaApiError(502, msg) from exc

        try:
            data = resp.json()
        except Exception:
            data = {"raw_text": resp.text[:400]}

        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("success") is False):
            err_obj = data.get("error") if isinstance(data, dict) else None
            if isinstance(err_obj, dict):
                code = err_obj.get("code", "")
                ctx = err_obj.get("context")
                msg = f"{code}: {json.dumps(ctx)}" if ctx else str(code or err_obj)
            elif err_obj:
                msg = str(err_obj)
            else:
                msg = str(data.get("message") or data.get("raw_text") or f"HTTP {resp.status_code}")
            errors_log.error("Delta API error %s %s [%d]: %s", method.upper(), path, resp.status_code, msg)
            await self._record_failure(msg)
            raise DeltaApiError(resp.status_code, msg, raw=data)

        await self._record_success()
        conn_log.debug("Delta API OK %s %s", method.upper(), path)
        if isinstance(data, dict):
            result = data.get("result") if "result" in data else data
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            return result, meta
        return data, {}

    async def request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        auth: bool = True,
    ) -> Any:
        result, _ = await self.request_with_meta(method, path, params=params, body=body, auth=auth)
        return result

    # --- Account Endpoints ---
    async def get_wallet_balances(self) -> list[dict[str, Any]]:
        res = await self.request("GET", "/v2/wallet/balances", auth=True)
        return res if isinstance(res, list) else []

    async def get_open_orders(self, product_id: int | None = None, page_size: int = 100) -> list[dict[str, Any]]:
        """Fetch ALL open/pending orders using cursor pagination (up to 1,000 orders)."""
        all_orders: list[dict[str, Any]] = []
        after: str | None = None
        seen_ids: set[str] = set()
        for _ in range(10):
            params: dict[str, Any] = {"states": "open,pending", "page_size": int(page_size)}
            if product_id is not None:
                params["product_id"] = int(product_id)
            if after:
                params["after"] = after
            res, meta = await self.request_with_meta("GET", "/v2/orders", params=params, auth=True)
            rows = res if isinstance(res, list) else []
            if not rows:
                break
            for row in rows:
                rid = str(row.get("id") or "")
                if rid and rid in seen_ids:
                    continue
                if rid:
                    seen_ids.add(rid)
                all_orders.append(row)
            next_after = meta.get("after") if isinstance(meta, dict) else None
            if not next_after or len(rows) < page_size:
                break
            after = str(next_after)
        return all_orders

    async def get_order_history(self, page_size: int = 50) -> list[dict[str, Any]]:
        res = await self.request("GET", "/v2/orders/history", params={"page_size": page_size}, auth=True)
        return res if isinstance(res, list) else []

    async def get_positions(self) -> list[dict[str, Any]]:
        res = await self.request("GET", "/v2/positions/margined", auth=True)
        return res if isinstance(res, list) else []

    async def get_fills(self, page_size: int = 50) -> list[dict[str, Any]]:
        res = await self.request("GET", "/v2/fills", params={"page_size": page_size}, auth=True)
        return res if isinstance(res, list) else []

    # --- Trading Endpoints ---
    async def set_leverage(self, product_id: int, leverage: int) -> Any:
        return await self.request(
            "POST",
            f"/v2/products/{product_id}/orders/leverage",
            body={"leverage": str(leverage)},
            auth=True,
        )

    async def place_order(
        self,
        product_id: int,
        size: int,
        side: str,
        order_type: str = "limit_order",
        limit_price: str | None = None,
        post_only: bool = True,
        reduce_only: bool = False,
        client_order_id: str | None = None,
        time_in_force: str = "gtc",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "product_id": int(product_id),
            "size": int(size),
            "side": side.lower(),
            "order_type": order_type,
            "reduce_only": bool(reduce_only),
        }
        if order_type == "limit_order":
            if limit_price is None:
                raise ValueError("limit_price is required for limit_order")
            payload["limit_price"] = str(limit_price)
            payload["time_in_force"] = time_in_force
            payload["post_only"] = bool(post_only)
        if client_order_id:
            payload["client_order_id"] = client_order_id[:32]
        res = await self.request("POST", "/v2/orders", body=payload, auth=True)
        return res if isinstance(res, dict) else {}

    async def cancel_order(self, order_id: int | str, product_id: int) -> Any:
        return await self.request(
            "DELETE",
            "/v2/orders",
            body={"id": int(order_id), "product_id": int(product_id)},
            auth=True,
        )

    async def cancel_all_orders(self, product_id: int | None = None) -> Any:
        body: dict[str, Any] = {}
        if product_id is not None:
            body["product_id"] = int(product_id)
        return await self.request("DELETE", "/v2/orders/all", body=body, auth=True)

    async def add_position_margin(self, product_id: int, delta_margin: str) -> Any:
        return await self.request(
            "POST",
            "/v2/positions/change_margin",
            body={"product_id": int(product_id), "delta_margin": str(delta_margin)},
            auth=True,
        )

    async def get_products(self) -> list[dict[str, Any]]:
        res = await self.request("GET", "/v2/products", auth=False)
        return res if isinstance(res, list) else []

    async def get_ticker(self, symbol: str) -> dict[str, Any]:
        res = await self.request("GET", f"/v2/tickers/{symbol}", auth=False)
        return res if isinstance(res, dict) else {}
