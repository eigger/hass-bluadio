"""Remote HA BLE scanner backed by a Bluadio proxy adapter."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable
from typing import Any

from habluetooth import BaseHaRemoteScanner

from .ble_compat import make_allocations, make_connector, scanning_mode


def scanner_source(bridge_id: str, adapter_id: str) -> str:
    """Keep short legacy identifiers and compact long ones for HA's Bluetooth UI."""
    source = f"bluadio:{bridge_id}:{adapter_id}"
    if len(source) <= 20:
        return source
    return "BA-" + hashlib.sha256(source.encode()).hexdigest()[:14].upper()


def _decode_hex_map(raw: Any, *, int_keys: bool = False) -> dict[Any, bytes]:
    if not isinstance(raw, dict):
        return {}
    result: dict[Any, bytes] = {}
    for k, v in raw.items():
        if not isinstance(v, str):
            continue
        try:
            key: Any = int(k) if int_keys else str(k).lower()
            result[key] = bytes.fromhex(v)
        except (TypeError, ValueError):
            continue
    return result


class BluadioRemoteScanner(BaseHaRemoteScanner):
    """Forwards Bluadio BLE advertisements into HA's Bluetooth manager.

    Never logs raw BLE addresses, advertisement payloads, or secrets.
    """

    def __init__(
        self,
        bridge_id: str,
        adapter_id: str,
        adapter_state: dict[str, Any],
        *,
        client_cls: type[Any],
        can_connect_fn: Callable[[str, str], bool],
        clock: Callable[[], float] = time.monotonic,
        active_window: Callable[[str, str, float], Awaitable[bool]] | None = None,
        source_override: str | None = None,
        connectable_override: bool | None = None,
        is_approved_fn: Callable[[str, str], bool] | None = None,
    ) -> None:
        source = source_override or scanner_source(bridge_id, adapter_id)
        connectable = (
            bool(connectable_override)
            if connectable_override is not None
            else bool(adapter_state.get("connectable"))
        )
        mode = scanning_mode(adapter_state.get("scan_mode"))
        self._active_window = active_window
        self._window_end: asyncio.TimerHandle | None = None
        self.bridge_id = bridge_id
        self.adapter_id = adapter_id
        self._can_connect_fn = can_connect_fn
        self._is_approved_fn = is_approved_fn
        self._clock = clock
        self._slots_total = max(1, int(adapter_state.get("slots_total", 1)))
        self._slots_free = max(
            0, int(adapter_state.get("slots_free", self._slots_total))
        )
        self._allocated: list[str] = []
        self.last_advertisement_monotonic: float | None = None
        self.advertisements_received = 0
        self.dropped_advertisements = int(
            adapter_state.get("dropped_advertisements", 0)
        )

        connector = (
            make_connector(client_cls, source, self.can_connect)
            if connectable
            else None
        )
        super().__init__(
            source=source,
            adapter=source,
            connector=connector,
            connectable=connectable,
            requested_mode=scanning_mode(adapter_state.get("requested_mode")) or mode,
            current_mode=mode,
        )
        self.name = f"Bluadio {adapter_state.get('name', adapter_id)}"

    async def async_request_active_window(self, duration: float) -> bool:
        if (
            not self._active_window
            or self.requested_mode != scanning_mode("auto")
            or self.current_mode != scanning_mode("passive")
        ):
            return False
        if not await self._active_window(self.bridge_id, self.adapter_id, duration):
            return False
        self.cancel_window()
        self.set_current_mode(scanning_mode("active"))
        self._window_end = asyncio.get_running_loop().call_later(
            duration, self.set_current_mode, scanning_mode("passive")
        )
        return True

    def cancel_window(self):
        if self._window_end:
            self._window_end.cancel()
            self._window_end = None

    def can_connect(self) -> bool:
        return bool(
            self.connectable
            and self._slots_free > 0
            and self._can_connect_fn(self.bridge_id, self.adapter_id)
        )

    def forget_address(self, address: str) -> None:
        """Remove cached advertisement state for one address on this scanner."""
        prev = getattr(self, "_previous_service_info", None)
        if isinstance(prev, dict):
            prev.pop(address.upper(), None)

    def mode_changed(self, state: dict[str, Any]) -> bool:
        return self.requested_mode != scanning_mode(
            state.get("requested_mode") or state.get("scan_mode")
        )

    def update_state(self, adapter_state: dict[str, Any]) -> None:
        self._slots_total = max(1, int(adapter_state.get("slots_total", 1)))
        self._slots_free = max(
            0, int(adapter_state.get("slots_free", self._slots_total))
        )
        self.dropped_advertisements = int(
            adapter_state.get("dropped_advertisements", self.dropped_advertisements)
        )
        mode = scanning_mode(adapter_state.get("scan_mode"))
        if (
            mode == scanning_mode("passive")
            or adapter_state.get("requested_mode") != "auto"
        ):
            self.cancel_window()
        self.current_mode = mode
        self.requested_mode = scanning_mode(adapter_state.get("requested_mode")) or mode

    def get_allocations(self) -> Any:
        return make_allocations(
            self.adapter,
            self._slots_total,
            self._slots_free,
            list(self._allocated),
        )

    def on_advertisement(self, payload: dict[str, Any]) -> None:
        address = payload.get("address")
        if not isinstance(address, str) or not address:
            return
        now = self._clock()
        age_ms = payload.get("observed_age_ms", 0)
        if not isinstance(age_ms, (int, float)) or age_ms < 0:
            age_ms = 0
        observed_at = min(now, now - age_ms / 1000.0)
        rssi = payload.get("rssi")
        rssi_val = int(rssi) if type(rssi) is int else -127
        local_name = payload.get("name")
        if not isinstance(local_name, str) or not local_name:
            local_name = None
        tx_power = payload.get("tx_power")
        tx_val = int(tx_power) if type(tx_power) is int else None
        service_uuids = [
            str(u).lower()
            for u in (payload.get("service_uuids") or [])
            if isinstance(u, str)
        ]
        service_data = _decode_hex_map(payload.get("service_data"), int_keys=False)
        manufacturer_data = _decode_hex_map(
            payload.get("manufacturer_data"), int_keys=True
        )
        address_type = payload.get("address_type", "public")
        if address_type not in ("public", "random"):
            address_type = "public"
        if self.connectable and payload.get("connectable") is not True:
            return
        if (
            self.connectable
            and self._is_approved_fn is not None
            and not self._is_approved_fn(address.upper(), address_type)
        ):
            return
        details = {
            "source": self.source,
            "bridge_id": self.bridge_id,
            "adapter_id": self.adapter_id,
            "address_type": address_type,
        }
        raw_hex = payload.get("raw")
        raw_bytes: bytes | None = None
        if isinstance(raw_hex, str) and raw_hex:
            try:
                raw_bytes = bytes.fromhex(raw_hex)
            except ValueError:
                raw_bytes = None
        self.last_advertisement_monotonic = now
        self.advertisements_received += 1
        self._async_on_advertisement(
            address=address.upper(),
            rssi=rssi_val,
            local_name=local_name,
            service_uuids=service_uuids,
            service_data=service_data,
            manufacturer_data=manufacturer_data,
            tx_power=tx_val,
            details=details,
            advertisement_monotonic_time=observed_at,
        )
        if raw_bytes is not None and hasattr(self, "_async_on_raw_advertisement"):
            self._async_on_raw_advertisement(
                address.upper(),
                rssi_val,
                raw_bytes,
                details,
                observed_at,
            )
