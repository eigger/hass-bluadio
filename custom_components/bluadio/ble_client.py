"""Remote Bleak client backend pinned to one Bluadio proxy adapter and handle.

Never retries writes/pairing/unpairing on uncertain outcomes, never fails over
to another proxy, and never matches device approval by name.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.client import BaseBleakClient
from bleak.backends.descriptor import BleakGATTDescriptor
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError

from .api import BridgeError


class BluadioBleakClient(BaseBleakClient):
    """Bleak backend that forwards GATT operations to one Bluadio proxy."""

    def __init__(
        self,
        address_or_ble_device: BLEDevice | str,
        *,
        disconnected_callback: Callable[[], None] | None = None,
        timeout: float = 10.0,
        manager: Any | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            address_or_ble_device,
            disconnected_callback=disconnected_callback,
            timeout=timeout,
            **kwargs,
        )
        details: dict[str, Any] = {}
        if isinstance(address_or_ble_device, BLEDevice):
            self.address = address_or_ble_device.address.upper()
            details = dict(address_or_ble_device.details or {})
        else:
            self.address = str(address_or_ble_device).upper()

        self._bridge_id: str | None = details.get("bridge_id") or kwargs.get(
            "bridge_id"
        )
        self._adapter_id: str | None = details.get("adapter_id") or kwargs.get(
            "adapter_id"
        )
        self._source: str | None = details.get("source") or kwargs.get("source")
        self._address_type: str = details.get("address_type", "public")
        if self._address_type not in ("public", "random"):
            self._address_type = "public"
        self._manager = manager or kwargs.get("manager")
        self._handle: str | None = None
        self._generation: int | None = None
        self._epoch: str | None = None
        self._mtu: int = 23
        self._connected = False
        self._paired = False
        self._services_changed = False
        self._notify_callbacks: dict[int, Callable[[bytearray], None]] = {}
        self._char_by_handle: dict[int, BleakGATTCharacteristic] = {}
        self._desc_by_handle: dict[int, BleakGATTDescriptor] = {}
        self.services = BleakGATTServiceCollection()

    @property
    def is_connected(self) -> bool:
        return self._connected and self._handle is not None

    @property
    def mtu_size(self) -> int:
        return self._mtu

    def _require_manager(self) -> Any:
        if self._manager is None:
            raise BleakError("Bluadio BLE proxy manager is unavailable.")
        if not self._bridge_id or not self._adapter_id:
            raise BleakError("Bluadio BLE proxy source metadata is missing.")
        return self._manager

    def _client(self) -> Any:
        mgr = self._require_manager()
        bridge = mgr.sessions.bridges.get(self._bridge_id)
        if bridge is None or not bridge.last_update_success:
            raise BleakError("Bluadio proxy is offline.")
        return bridge.client

    def _require_connected(self) -> tuple[str, int]:
        if not self._connected or self._handle is None or self._generation is None:
            raise BleakError("Not connected to BLE device.")
        return self._handle, self._generation

    def _build_services(self, raw_services: list[dict[str, Any]]) -> None:
        collection = BleakGATTServiceCollection()
        self._char_by_handle.clear()
        self._desc_by_handle.clear()
        for svc_raw in raw_services:
            svc = BleakGATTService(
                obj=svc_raw,
                handle=int(svc_raw["handle"]),
                uuid=str(svc_raw["uuid"]).lower(),
            )
            collection.add_service(svc)
            for ch_raw in svc_raw.get("characteristics", []):
                ch = BleakGATTCharacteristic(
                    obj=ch_raw,
                    handle=int(ch_raw["handle"]),
                    uuid=str(ch_raw["uuid"]).lower(),
                    properties=list(ch_raw.get("properties", [])),
                    max_write_without_response_size=lambda: max(20, self._mtu - 3),
                    service=svc,
                )
                collection.add_characteristic(ch)
                self._char_by_handle[ch.handle] = ch
                for desc_raw in ch_raw.get("descriptors", []):
                    desc = BleakGATTDescriptor(
                        obj=desc_raw,
                        handle=int(desc_raw["handle"]),
                        uuid=str(desc_raw["uuid"]).lower(),
                        characteristic=ch,
                    )
                    collection.add_descriptor(desc)
                    self._desc_by_handle[desc.handle] = desc
        self.services = collection

    def on_connection_event(self, data: dict[str, Any]) -> None:
        if (
            data.get("connection_handle") != self._handle
            or data.get("session_generation") != self._generation
        ):
            # Ignore late events from previous handles or generations.
            return
        if type(data.get("mtu")) is int:
            self._mtu = int(data["mtu"])
        if data.get("services_changed"):
            self._services_changed = True
            self.services = BleakGATTServiceCollection()
            self._char_by_handle.clear()
            self._desc_by_handle.clear()
            self._notify_callbacks.clear()
        if data.get("connected") is False:
            self._mark_disconnected()

    def on_notification_event(self, data: dict[str, Any]) -> None:
        if (
            not self._connected
            or data.get("connection_handle") != self._handle
            or data.get("session_generation") != self._generation
        ):
            # Ignore late notifications from previous handles or generations.
            return
        ch_handle = data.get("characteristic_handle")
        cb = self._notify_callbacks.get(ch_handle) if type(ch_handle) is int else None
        if cb is None:
            return
        raw_hex = data.get("value", "")
        try:
            cb(bytearray.fromhex(raw_hex))
        except ValueError:
            return

    def _mark_disconnected(self) -> None:
        was = self._connected
        self._connected = False
        self._notify_callbacks.clear()
        if self._manager is not None and self._handle is not None:
            self._manager.unregister_client(self._handle, self)
        self._handle = None
        self._generation = None
        self._epoch = None
        if was and self._disconnected_callback is not None:
            self._disconnected_callback()

    async def connect(self, pair: bool = False, **kwargs: Any) -> None:
        mgr = self._require_manager()
        assert self._bridge_id and self._adapter_id
        if not mgr.is_device_approved(
            self._bridge_id, self._adapter_id, self.address, self._address_type
        ):
            mgr.record_connect_failure(self._bridge_id, "not_approved")
            raise BleakError(
                "BLE device is not approved on this Bluadio proxy adapter."
            )
        if not mgr.can_connect(self._bridge_id, self._adapter_id):
            mgr.record_connect_failure(self._bridge_id, "unavailable")
            raise BleakError(
                "Bluadio proxy BLE connection is disabled or out of slots."
            )
        client = self._client()
        req_id = str(uuid4())
        base = max(1.0, min(60.0, float(self._timeout)))
        req_timeout_s = min(60.0, max(30.0, base) if pair else base)
        http_timeout = req_timeout_s + 5.0
        mgr.begin_connect(self._bridge_id, self._adapter_id, req_id)
        try:
            resp = await client.request(
                "POST",
                "ble/connections",
                {
                    "request_id": req_id,
                    "adapter_id": self._adapter_id,
                    "address": self.address,
                    "address_type": self._address_type,
                    "timeout_s": req_timeout_s,
                    "pair": bool(pair),
                },
                timeout=http_timeout,
            )
        except asyncio.CancelledError:
            mgr.schedule_cancel_connect(self._bridge_id, self._adapter_id, req_id)
            mgr.record_connect_failure(self._bridge_id, "cancelled")
            raise
        except BridgeError as err:
            if err.status is None:
                await mgr.cancel_connect_request(
                    self._bridge_id, self._adapter_id, req_id
                )
            mgr.record_connect_failure(self._bridge_id, err.code or "connection_failed")
            raise BleakError(
                f"Bluadio BLE connect failed ({err.code or 'connection_failed'})."
            ) from err
        finally:
            mgr.end_connect(self._bridge_id, self._adapter_id, req_id)

        handle = resp.get("connection_handle")
        generation = resp.get("session_generation")
        if not isinstance(handle, str) or type(generation) is not int:
            mgr.record_connect_failure(self._bridge_id, "invalid_response")
            raise BleakError("Bluadio returned an invalid BLE connection handle.")
        self._handle = handle
        self._generation = generation
        resp_epoch = resp.get("epoch")
        self._epoch = (
            resp_epoch
            if isinstance(resp_epoch, str) and resp_epoch
            else mgr.bridge_epoch(self._bridge_id)
        )
        self._mtu = int(resp.get("mtu", 23))
        self._paired = bool(resp.get("paired", False))
        if resp.get("services_resolved") is not True:
            mgr.record_connect_failure(self._bridge_id, "services_unresolved")
            await self.disconnect()
            raise BleakError("Bluadio BLE device did not resolve GATT services.")
        self._connected = True
        mgr.register_client(handle, self)
        try:
            await self._discover(refresh=False)
        except asyncio.CancelledError:
            await self.disconnect()
            raise
        except BaseException:
            await self.disconnect()
            raise

    async def _discover(self, *, refresh: bool = False) -> None:
        handle, gen = self._require_connected()
        client = self._client()
        resp = await client.request(
            "GET",
            f"ble/connections/{handle}/services",
            params={"generation": str(gen), "refresh": "true" if refresh else "false"},
            timeout=self._timeout,
        )
        raw_services = list(resp.get("services", []))
        if not raw_services:
            raise BleakError("Bluadio BLE device returned no GATT services.")
        self._build_services(raw_services)
        self._services_changed = False

    async def clear_cache(self) -> bool:
        handle, gen = self._require_connected()
        client = self._client()
        try:
            await client.request(
                "POST",
                f"ble/connections/{handle}/clear-cache",
                {"request_id": str(uuid4()), "generation": gen},
                timeout=self._timeout,
            )
            await self._discover(refresh=True)
            return True
        except BridgeError as err:
            raise BleakError(
                f"Bluadio BLE clear_cache failed ({err.code or 'failed'})."
            ) from err

    async def disconnect(self) -> None:
        handle = self._handle
        gen = self._generation
        if handle is not None and gen is not None:
            try:
                client = self._client()
                await client.request(
                    "DELETE",
                    f"ble/connections/{handle}",
                    params={"generation": str(gen)},
                    timeout=min(10.0, self._timeout),
                )
            except (BridgeError, BleakError):
                pass
        self._mark_disconnected()

    def _resolve_char(
        self, characteristic: BleakGATTCharacteristic | int | str
    ) -> BleakGATTCharacteristic:
        if self._services_changed:
            raise BleakError(
                "GATT services changed; refresh services before accessing characteristics."
            )
        if isinstance(characteristic, BleakGATTCharacteristic):
            if self._char_by_handle.get(characteristic.handle) is not characteristic:
                raise BleakError(
                    "Stale GATT characteristic; services were refreshed or changed."
                )
            return characteristic
        if type(characteristic) is int and characteristic in self._char_by_handle:
            return self._char_by_handle[characteristic]
        found = self.services.get_characteristic(characteristic)
        if found is None:
            raise BleakError("Characteristic not found.")
        return found

    def _resolve_desc(
        self, descriptor: BleakGATTDescriptor | int | str
    ) -> BleakGATTDescriptor:
        if self._services_changed:
            raise BleakError(
                "GATT services changed; refresh services before accessing descriptors."
            )
        if isinstance(descriptor, BleakGATTDescriptor):
            if self._desc_by_handle.get(descriptor.handle) is not descriptor:
                raise BleakError(
                    "Stale GATT descriptor; services were refreshed or changed."
                )
            return descriptor
        if type(descriptor) is int and descriptor in self._desc_by_handle:
            return self._desc_by_handle[descriptor]
        found = self.services.get_descriptor(descriptor)
        if found is None:
            raise BleakError("Descriptor not found.")
        return found

    async def read_gatt_char(
        self,
        characteristic: BleakGATTCharacteristic | int | str,
        *,
        use_cached: bool = False,
        **kwargs: Any,
    ) -> bytearray:
        handle, gen = self._require_connected()
        ch = self._resolve_char(characteristic)
        try:
            resp = await self._client().request(
                "POST",
                f"ble/connections/{handle}/read",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "characteristic_handle": ch.handle,
                },
                timeout=self._timeout,
            )
            return bytearray.fromhex(resp.get("value", ""))
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE read failed ({err.code or 'outcome_unknown'})."
            ) from err

    async def read_gatt_descriptor(
        self,
        descriptor: BleakGATTDescriptor | int | str,
        *,
        use_cached: bool = False,
        **kwargs: Any,
    ) -> bytearray:
        handle, gen = self._require_connected()
        desc = self._resolve_desc(descriptor)
        try:
            resp = await self._client().request(
                "POST",
                f"ble/connections/{handle}/read",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "descriptor_handle": desc.handle,
                },
                timeout=self._timeout,
            )
            return bytearray.fromhex(resp.get("value", ""))
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE descriptor read failed ({err.code or 'outcome_unknown'})."
            ) from err

    async def write_gatt_char(
        self,
        characteristic: BleakGATTCharacteristic | int | str,
        data: bytes | bytearray | memoryview,
        response: bool = True,
    ) -> None:
        handle, gen = self._require_connected()
        ch = self._resolve_char(characteristic)
        payload = bytes(data)
        if not response and len(payload) > max(20, self._mtu - 3):
            raise BleakError("Payload exceeds MTU write-without-response limit.")
        # Never retry writes on timeout, lost response, or stale handle.
        try:
            await self._client().request(
                "POST",
                f"ble/connections/{handle}/write",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "characteristic_handle": ch.handle,
                    "value": payload.hex(),
                    "response": bool(response),
                },
                timeout=self._timeout,
            )
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE write failed ({err.code or 'outcome_unknown'}). "
                "Write was not retried."
            ) from err

    async def write_gatt_descriptor(
        self,
        descriptor: BleakGATTDescriptor | int | str,
        data: bytes | bytearray | memoryview,
    ) -> None:
        handle, gen = self._require_connected()
        desc = self._resolve_desc(descriptor)
        payload = bytes(data)
        # Never retry descriptor writes on timeout or lost response.
        try:
            await self._client().request(
                "POST",
                f"ble/connections/{handle}/write",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "descriptor_handle": desc.handle,
                    "value": payload.hex(),
                    "response": True,
                },
                timeout=self._timeout,
            )
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE descriptor write failed ({err.code or 'outcome_unknown'}). "
                "Write was not retried."
            ) from err

    async def start_notify(
        self,
        characteristic: BleakGATTCharacteristic | int | str,
        callback: Callable[[bytearray], None],
        **kwargs: Any,
    ) -> None:
        handle, gen = self._require_connected()
        ch = self._resolve_char(characteristic)
        self._notify_callbacks[ch.handle] = callback
        try:
            await self._client().request(
                "POST",
                f"ble/connections/{handle}/notify",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "characteristic_handle": ch.handle,
                    "enabled": True,
                },
                timeout=self._timeout,
            )
        except BridgeError as err:
            self._notify_callbacks.pop(ch.handle, None)
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE start_notify failed ({err.code or 'failed'})."
            ) from err

    async def stop_notify(
        self, characteristic: BleakGATTCharacteristic | int | str
    ) -> None:
        handle, gen = self._require_connected()
        ch = self._resolve_char(characteristic)
        self._notify_callbacks.pop(ch.handle, None)
        try:
            await self._client().request(
                "POST",
                f"ble/connections/{handle}/notify",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "characteristic_handle": ch.handle,
                    "enabled": False,
                },
                timeout=self._timeout,
            )
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE stop_notify failed ({err.code or 'failed'})."
            ) from err

    async def pair(self, *args: Any, **kwargs: Any) -> None:
        handle, gen = self._require_connected()
        # Never retry pairing on uncertain outcome.
        try:
            resp = await self._client().request(
                "POST",
                f"ble/connections/{handle}/pair",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "action": "pair",
                },
                timeout=max(30.0, self._timeout),
            )
            self._paired = bool(resp.get("paired", True))
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE pair failed ({err.code or 'outcome_unknown'}). "
                "Pairing was not retried."
            ) from err

    async def unpair(self) -> None:
        handle, gen = self._require_connected()
        # Never retry unpairing on uncertain outcome.
        try:
            await self._client().request(
                "POST",
                f"ble/connections/{handle}/pair",
                {
                    "request_id": str(uuid4()),
                    "generation": gen,
                    "action": "unpair",
                },
                timeout=self._timeout,
            )
            self._paired = False
        except BridgeError as err:
            if err.code == "stale_handle":
                self._mark_disconnected()
            raise BleakError(
                f"Bluadio BLE unpair failed ({err.code or 'outcome_unknown'}). "
                "Unpairing was not retried."
            ) from err
