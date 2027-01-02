"""Pinned HTTPS transport. Never follow redirects or replay mutations."""

import asyncio
import json
from urllib.parse import quote

import aiohttp
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN


class BridgeError(HomeAssistantError):
    """Sanitized protocol failure."""

    @classmethod
    def translated(cls, key):
        return cls(translation_domain=DOMAIN, translation_key=key)

    update_rejected = False
    status = None  # HTTP status. None means the outcome is unknown.
    code = None  # The service's error_code, if it sent one.


class Client:
    """One authenticated bridge."""

    ws_connect_timeout = 10

    def __init__(self, session, address, fingerprint, token=None):
        self.session = session
        self.base = address + "/v1/"
        self.pin = aiohttp.Fingerprint(bytes.fromhex(fingerprint))
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    async def request(
        self, method, path, body=None, *, route=None, params=None, timeout=10
    ):
        headers = self.headers.copy()
        if route:
            headers["If-Match"] = f'"{route}"'
        try:
            async with (
                asyncio.timeout(timeout),
                self.session.request(
                    method,
                    self.base + path,
                    ssl=self.pin,
                    headers=headers,
                    json=body,
                    params=params,
                    allow_redirects=False,
                ) as response,
            ):
                if response.status == 204:
                    return None
                data = await response.json()
                if not isinstance(data, dict) or not 200 <= response.status < 300:
                    err = BridgeError(
                        f"Bluadio HTTP {response.status}. Refresh bridge state."
                    )
                    err.status = response.status
                    if isinstance(data, dict) and isinstance(
                        data.get("error_code"), str
                    ):
                        err.code = data["error_code"]
                    if method == "POST" and path == "update" and isinstance(data, dict):
                        err.update_rejected = (
                            response.status,
                            data.get("error_code"),
                        ) in (
                            (401, "unauthorized"),
                            (403, "forbidden"),
                            (404, "update_unavailable"),
                            (409, "update_unavailable"),
                            (409, "busy"),
                            (409, "version_mismatch"),
                            (409, "adapter_unavailable"),
                            (422, "invalid_argument"),
                        )
                    raise err
                return data
        except (aiohttp.ClientError, TimeoutError, ValueError, OSError):
            raise BridgeError.translated("connection") from None

    async def get_bytes(self, path, max_bytes=1024 * 1024, timeout=10):
        """Fetch bounded binary content (e.g. album artwork) without redirects."""
        try:
            async with (
                asyncio.timeout(timeout),
                self.session.get(
                    self.base + path,
                    ssl=self.pin,
                    headers=self.headers,
                    allow_redirects=False,
                ) as response,
            ):
                if response.status != 200:
                    return None, None
                ctype = response.content_type or ""
                if ctype not in ("image/jpeg", "image/png", "image/bmp"):
                    return None, None
                if (
                    response.content_length is not None
                    and response.content_length > max_bytes
                ):
                    return None, None
                chunks = []
                total = 0
                async for chunk in response.content.iter_chunked(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        return None, None
                    chunks.append(chunk)
                if not total:
                    return None, None
                return b"".join(chunks), ctype
        except (aiohttp.ClientError, TimeoutError, OSError):
            return None, None

    async def state(self, bridge_id):
        state = await self.request("GET", "state")
        if (
            state.get("bridge_id") != bridge_id
            or state.get("api_major") != 1
            or not isinstance(state.get("seq"), int)
            or not state.get("epoch")
            or any(
                not isinstance(state.get(k), list)
                for k in ("speakers", "candidates", "leases", "adapters")
            )
        ):
            raise BridgeError("Check bridge identity and API version.")
        return state

    async def lookup(self, request_id):
        return await self.request("GET", "requests/" + quote(request_id, safe=""))

    async def events(self):
        # Use an explicit Upgrade request policy. aiohttp ws_connect follows redirects.
        cm = self.session.ws_connect(
            self.base + "events", ssl=self.pin, headers=self.headers, heartbeat=30
        )
        async with asyncio.timeout(self.ws_connect_timeout):
            socket = await cm.__aenter__()
        try:
            async for message in socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                yield json.loads(message.data)
        finally:
            await cm.__aexit__(None, None, None)

    async def ble_events(self):
        """Dedicated WebSocket for BLE proxy advertisements and GATT events."""
        cm = self.session.ws_connect(
            self.base + "ble/events",
            ssl=self.pin,
            headers=self.headers,
            heartbeat=30,
        )
        async with asyncio.timeout(self.ws_connect_timeout):
            socket = await cm.__aenter__()
        try:
            async for message in socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                yield json.loads(message.data)
        finally:
            await cm.__aexit__(None, None, None)

    async def device_events(self):
        """Dedicated authenticated stream for Bluetooth device changes."""
        cm = self.session.ws_connect(
            self.base + "devices/events",
            ssl=self.pin,
            headers=self.headers,
            heartbeat=30,
        )
        async with asyncio.timeout(self.ws_connect_timeout):
            socket = await cm.__aenter__()
        try:
            async for message in socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                yield json.loads(message.data)
        finally:
            await cm.__aexit__(None, None, None)

    async def sendspin_events(self):
        """Dedicated authenticated stream for Sendspin state and start requests."""
        cm = self.session.ws_connect(
            self.base + "sendspin/events",
            ssl=self.pin,
            headers=self.headers,
            heartbeat=30,
        )
        async with asyncio.timeout(self.ws_connect_timeout):
            socket = await cm.__aenter__()
        try:
            async for message in socket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                yield json.loads(message.data)
        finally:
            await cm.__aexit__(None, None, None)
