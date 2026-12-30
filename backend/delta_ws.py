import asyncio
import json
import socket
import time
from typing import Any, Awaitable, Callable

import websockets

from backend.delta_client import sign_request
from backend.logging_setup import conn_log, errors_log

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class DeltaWebSocketClient:
    """Private WebSocket client for Delta Exchange orders, fills, and positions.

    Features:
    - HMAC-SHA256 key-auth
    - Heartbeat (ping/pong)
    - Exponential backoff on reconnect
    """

    def __init__(
        self,
        ws_url: str,
        api_key: str,
        api_secret: str,
        on_event: EventCallback,
    ) -> None:
        self.ws_url = ws_url
        self.api_key = api_key
        self.api_secret = api_secret
        self.on_event = on_event
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self.connected = False
        self.status_text = "Connecting…"

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.connected = False
        self.status_text = "Live stream idle"

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self.status_text = f"Connecting to {self.ws_url}"
                conn_log.info("WS connecting to %s", self.ws_url)
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=5,
                    family=socket.AF_INET,
                ) as ws:
                    # Authenticate and WAIT for key-auth confirmation before subscribing
                    ts = str(int(time.time()))
                    sig = sign_request(self.api_secret, "GET", ts, "/live")
                    await ws.send(json.dumps({
                        "type": "key-auth",
                        "payload": {
                            "api-key": self.api_key,
                            "signature": sig,
                            "timestamp": ts,
                        },
                    }))

                    authed = False
                    deadline = time.monotonic() + 6.0
                    while time.monotonic() < deadline:
                        raw_auth = await asyncio.wait_for(ws.recv(), timeout=max(0.5, deadline - time.monotonic()))
                        try:
                            auth_msg = json.loads(raw_auth)
                        except Exception:
                            continue
                        if isinstance(auth_msg, dict) and auth_msg.get("type") == "key-auth":
                            if auth_msg.get("success") is True:
                                authed = True
                            else:
                                err_txt = str(auth_msg.get("message") or auth_msg.get("error") or auth_msg)
                                raise RuntimeError(f"Delta WS key-auth rejected: {err_txt}")
                            break
                        if isinstance(auth_msg, dict):
                            await self.on_event(auth_msg)

                    if not authed:
                        raise RuntimeError("Delta WS key-auth timed out before confirmation")

                    await ws.send(json.dumps({
                        "type": "subscribe",
                        "payload": {
                            "channels": [
                                {"name": "orders", "symbols": ["all"]},
                                {"name": "positions", "symbols": ["all"]},
                                {"name": "v2/user_trades", "symbols": ["all"]},
                            ]
                        },
                    }))

                    self.connected = True
                    self.status_text = "Live stream connected"
                    backoff = 1.0
                    conn_log.info("WS authenticated and subscribed to private channels")

                    while not self._stop.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=35.0)
                        except asyncio.TimeoutError:
                            # Heartbeat check
                            await ws.ping()
                            continue

                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        if isinstance(msg, dict):
                            await self.on_event(msg)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                self.status_text = f"WS reconnecting in {int(backoff)}s…"
                errors_log.warning("WS disconnected (%s); retrying in %.1fs", exc, backoff)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(60.0, backoff * 2.0)

        self.connected = False
        self.status_text = "Live stream idle"
