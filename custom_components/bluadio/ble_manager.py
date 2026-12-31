"""Per-integration coordinator for optional Bluadio BLE proxy scanners and clients.

All BLE proxy features default to OFF for both new and existing installations.
When HA Bluetooth is absent or a proxy runs an older service without the
``ble_proxy`` capability, audio playback continues unaffected.
Never logs raw BLE addresses, raw advertisement payloads, or tokens.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import aiohttp

from .api import BridgeError
from .ble_client import BluadioBleakClient
from .ble_compat import (
    bluetooth_available,
    is_local_controller_conflict,
    register_remote_scanner,
    source_registered,
)
from .ble_scanner import BluadioRemoteScanner

_LOGGER = logging.getLogger(__name__)
ADDRESS_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
VALID_ROLES = ("audio_only", "ble_only", "dual", "disabled")
BLE_OPTION_KEY = "ble_proxy"

RECOVERY_HINTS = {
    "unsupported": "Update Bluadio service to a version supporting ble_proxy.",
    "bluetooth_unavailable": "Enable Home Assistant's Bluetooth integration to use BLE proxy.",
    "local_conflict": "This controller is already managed locally by Home Assistant.",
    "unauthorized": "Re-enroll this proxy in Bluadio settings.",
    "pending_disable": "Disable saved locally. It will be applied first when the proxy reconnects.",
    "adapter_unavailable": "Check that the Bluetooth adapter is connected and powered on.",
    "slots_exhausted": "Wait for the active BLE connection to close or disconnect it.",
    "not_approved": "Approve this device's address in Bluadio BLE proxy options.",
    "ble_disabled": "Enable Bluetooth proxy in Bluadio integration options.",
}


def parse_approved_devices(text: str) -> list[dict[str, str]]:
    """Parse newline/comma separated ``MAC`` or ``MAC/public|random`` entries."""
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for chunk in re.split(r"[,\n;]+", text or ""):
        token = chunk.strip()
        if not token:
            continue
        addr_part, _, type_part = token.partition("/")
        addr = addr_part.strip().upper()
        addr_type = type_part.strip().lower() or "public"
        if not ADDRESS_RE.fullmatch(addr) or addr_type not in ("public", "random"):
            raise ValueError("Invalid approved BLE device entry")
        if (addr, addr_type) not in seen:
            seen.add((addr, addr_type))
            result.append({"address": addr, "address_type": addr_type})
    return result


def format_approved_devices(entries: list[dict[str, Any]]) -> str:
    lines = []
    for entry in entries:
        addr = entry.get("address", "")
        atype = entry.get("address_type", "public")
        if addr:
            lines.append(f"{addr}/{atype}" if atype == "random" else addr)
    return "\n".join(lines)


class BleProxyManager:
    """Owns BLE event streams, remote scanner registrations, and live Bleak clients."""

    def __init__(
        self,
        sessions: Any,
        *,
        manager_override: Any | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sessions = sessions
        self.hass = sessions.hass
        self.entry = sessions.entry
        self._manager_override = manager_override
        self._clock = clock
        self._scanners: dict[tuple[str, str], BluadioRemoteScanner] = {}
        self._unregisters: dict[tuple[str, str], Callable[[], None]] = {}
        self._clients: dict[str, BluadioBleakClient] = {}
        self._client_seq = 0
        self._client_registered_seq: dict[str, int] = {}
        self._resync_seq: dict[str, int] = {}
        self._bridge_epochs: dict[str, str] = {}
        self._ws_tasks: dict[str, asyncio.Task] = {}
        self._errors: dict[str, str] = {}
        self._connect_failures: dict[str, int] = {}
        self._closed = False
        self._seq_by_bridge: dict[str, tuple[int, int]] = {}
        self._local_conflicts: dict[str, set[str]] = {}
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)

        def _remove() -> None:
            if cb in self._listeners:
                self._listeners.remove(cb)

        return _remove

    def _notify_listeners(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _pending_disable_map(self) -> dict[str, bool]:
        return self.sessions.data.setdefault("ble_pending_disable", {})

    def bridge_options(self, bridge_id: str) -> dict[str, Any]:
        all_opts = self.entry.options.get(BLE_OPTION_KEY, {})
        if not isinstance(all_opts, dict):
            return {"enabled": False, "adapters": {}}
        raw = all_opts.get(bridge_id, {})
        if not isinstance(raw, dict):
            return {"enabled": False, "adapters": {}}
        return {
            "enabled": bool(raw.get("enabled", False)),
            "adapters": dict(raw.get("adapters", {}))
            if isinstance(raw.get("adapters"), dict)
            else {},
        }

    def is_pending_disable(self, bridge_id: str) -> bool:
        return bool(self._pending_disable_map().get(bridge_id))

    def supports_ble_proxy(self, bridge_id: str) -> bool:
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success or not bridge.data:
            return False
        caps = bridge.data.get("capabilities")
        ble = bridge.data.get("ble_proxy")
        return (
            isinstance(caps, list)
            and "ble_proxy" in caps
            and isinstance(ble, dict)
            and ble.get("version") == 1
        )

    def _bt_ready(self) -> bool:
        if self._manager_override is not None:
            return True
        return bluetooth_available(self.hass)

    def _make_client_class(
        self, bridge_id: str, adapter_id: str
    ) -> type[BluadioBleakClient]:
        mgr = self

        class _BoundClient(BluadioBleakClient):
            def __init__(self, address_or_ble_device: Any, **kwargs: Any) -> None:
                kwargs.setdefault("manager", mgr)
                kwargs.setdefault("bridge_id", bridge_id)
                kwargs.setdefault("adapter_id", adapter_id)
                super().__init__(address_or_ble_device, **kwargs)

        return _BoundClient

    def is_device_approved(
        self,
        bridge_id: str,
        adapter_id: str,
        address: str,
        address_type: str = "public",
    ) -> bool:
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"] or self.is_pending_disable(bridge_id):
            return False
        acfg = opts["adapters"].get(adapter_id, {})
        if not acfg.get("connect_enabled"):
            return False
        if acfg.get("role") not in ("ble_only", "dual"):
            return False
        target = address.upper()
        for entry in acfg.get("approved_devices", []):
            if (
                isinstance(entry, dict)
                and str(entry.get("address", "")).upper() == target
                and entry.get("address_type", "public") == address_type
            ):
                return True
        return False

    def can_connect(self, bridge_id: str, adapter_id: str) -> bool:
        if self._closed or self.is_pending_disable(bridge_id):
            return False
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"]:
            return False
        acfg = opts["adapters"].get(adapter_id, {})
        if acfg.get("role") not in ("ble_only", "dual") or not acfg.get(
            "connect_enabled"
        ):
            return False
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success:
            return False
        ble = bridge.data.get("ble_proxy") or {}
        for adapter in ble.get("adapters", []):
            if adapter.get("adapter_id") == adapter_id:
                return bool(
                    adapter.get("available")
                    and adapter.get("connectable")
                    and int(adapter.get("slots_free", 0)) > 0
                )
        return False

    def record_connect_failure(self, bridge_id: str, code: str) -> None:
        self._connect_failures[bridge_id] = self._connect_failures.get(bridge_id, 0) + 1
        self._errors[bridge_id] = code
        self._notify_listeners()

    def register_client(self, handle: str, client: BluadioBleakClient) -> None:
        self._client_seq += 1
        self._clients[handle] = client
        self._client_registered_seq[handle] = self._client_seq

    def unregister_client(self, handle: str, client: BluadioBleakClient) -> None:
        if self._clients.get(handle) is client:
            self._clients.pop(handle, None)
            self._client_registered_seq.pop(handle, None)

    def _unregister_bridge_scanners(self, bridge_id: str) -> None:
        for key in list(self._unregisters):
            if key[0] == bridge_id:
                unreg = self._unregisters.pop(key)
                self._scanners.pop(key, None)
                try:
                    unreg()
                except (KeyError, RuntimeError, ValueError):
                    _LOGGER.debug("BLE scanner unregister failed for %s", bridge_id[:8])

    def _stop_bridge_ws(self, bridge_id: str) -> None:
        if task := self._ws_tasks.pop(bridge_id, None):
            task.cancel()

    def bridge_epoch(self, bridge_id: str) -> str | None:
        bridge = self.sessions.bridges.get(bridge_id)
        if bridge and bridge.last_update_success and bridge.data:
            epoch = bridge.data.get("epoch")
            if isinstance(epoch, str) and epoch:
                return epoch
        return self._bridge_epochs.get(bridge_id)

    def _disconnect_bridge_clients(self, bridge_id: str) -> None:
        for handle, client in list(self._clients.items()):
            if client._bridge_id == bridge_id:
                client._mark_disconnected()
                self._clients.pop(handle, None)
                self._client_registered_seq.pop(handle, None)

    async def start(self) -> None:
        for bid in list(self.sessions.bridges):
            await self.sync_bridge(bid)

    async def sync_bridge(self, bridge_id: str) -> None:
        if self._closed:
            return
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge:
            return
        if bridge.last_update_success and (epoch := self.bridge_epoch(bridge_id)):
            prev_epoch = self._bridge_epochs.get(bridge_id)
            if prev_epoch is not None and prev_epoch != epoch:
                for handle, client in list(self._clients.items()):
                    if (
                        client._bridge_id == bridge_id
                        and client._epoch is not None
                        and client._epoch != epoch
                    ):
                        client._mark_disconnected()
            self._bridge_epochs[bridge_id] = epoch
        opts = self.bridge_options(bridge_id)
        # Always enforce an offline disable FIRST before starting any BLE work.
        if self.is_pending_disable(bridge_id) or not opts["enabled"]:
            self._unregister_bridge_scanners(bridge_id)
            self._stop_bridge_ws(bridge_id)
            self._disconnect_bridge_clients(bridge_id)
            if self.is_pending_disable(bridge_id) and bridge.last_update_success:
                await self._push_disable(bridge_id)
            self._notify_listeners()
            return

        if not self.supports_ble_proxy(bridge_id):
            self._unregister_bridge_scanners(bridge_id)
            self._stop_bridge_ws(bridge_id)
            if bridge.last_update_success:
                self._errors[bridge_id] = "unsupported"
            self._notify_listeners()
            return

        if not self._bt_ready():
            self._unregister_bridge_scanners(bridge_id)
            self._stop_bridge_ws(bridge_id)
            self._errors[bridge_id] = "bluetooth_unavailable"
            self._notify_listeners()
            return

        self._errors.pop(bridge_id, None)
        ble_state = bridge.data.get("ble_proxy") or {}
        self._sync_scanners_from_state(bridge_id, ble_state)
        if bridge_id not in self._ws_tasks or self._ws_tasks[bridge_id].done():
            self._ws_tasks[bridge_id] = self.entry.async_create_background_task(
                self.hass, self._watch_ble(bridge_id), "Bluadio BLE events"
            )
        self._notify_listeners()

    async def _push_disable(self, bridge_id: str) -> bool:
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success:
            return False
        if not self.supports_ble_proxy(bridge_id):
            self._pending_disable_map().pop(bridge_id, None)
            await self.sessions.save()
            return True
        try:
            await bridge.client.request(
                "PUT",
                "ble/config",
                {"enabled": False, "adapters": {}},
            )
        except BridgeError as err:
            if err.status == 401:
                self._errors[bridge_id] = "unauthorized"
                self._pending_disable_map().pop(bridge_id, None)
                await self.sessions.save()
                return True
            return False
        self._pending_disable_map().pop(bridge_id, None)
        self._errors.pop(bridge_id, None)
        await self.sessions.save()
        return True

    async def push_config(self, bridge_id: str, config: dict[str, Any]) -> None:
        """Send an enabled BLE config to the proxy and clear pending_disable."""
        bridge = self.sessions.bridges.get(bridge_id)
        if (
            not bridge
            or not bridge.last_update_success
            or not self.supports_ble_proxy(bridge_id)
        ):
            raise BridgeError("Proxy offline or does not support ble_proxy.")
        await bridge.client.request(
            "PUT",
            "ble/config",
            {"enabled": True, "adapters": dict(config.get("adapters", {}))},
        )
        self._pending_disable_map().pop(bridge_id, None)
        await self.sessions.save()
        await bridge.async_refresh()

    async def async_apply_options(self, bridge_id: str, config: dict[str, Any]) -> None:
        """Apply updated BLE options for one bridge immediately without reloading audio."""
        enabled = bool(config.get("enabled", False))
        adapters = dict(config.get("adapters", {}))
        bridge = self.sessions.bridges.get(bridge_id)

        if not enabled:
            # Block new requests and tear down scanners immediately.
            self._unregister_bridge_scanners(bridge_id)
            self._stop_bridge_ws(bridge_id)
            self._disconnect_bridge_clients(bridge_id)
            self._pending_disable_map()[bridge_id] = True
            await self.sessions.save()
            if bridge and bridge.last_update_success:
                await self._push_disable(bridge_id)
            self._notify_listeners()
            return

        # Enabling: clear pending_disable only once config is accepted.
        if bridge and bridge.last_update_success and self.supports_ble_proxy(bridge_id):
            await bridge.client.request(
                "PUT",
                "ble/config",
                {"enabled": True, "adapters": adapters},
            )
            self._pending_disable_map().pop(bridge_id, None)
            await self.sessions.save()
            await bridge.async_refresh()
        await self.sync_bridge(bridge_id)

    def _sync_scanners_from_state(
        self, bridge_id: str, ble_state: dict[str, Any]
    ) -> None:
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"] or self.is_pending_disable(bridge_id):
            self._unregister_bridge_scanners(bridge_id)
            return
        if not self._bt_ready():
            return
        conflicts: set[str] = set()
        want: dict[str, dict[str, Any]] = {}
        for adapter in ble_state.get("adapters", []):
            aid = adapter.get("adapter_id")
            if not isinstance(aid, str) or not aid:
                continue
            if not adapter.get("ble_enabled") or not adapter.get("available"):
                continue
            if is_local_controller_conflict(
                self.hass, aid, manager=self._manager_override
            ):
                conflicts.add(aid)
                continue
            want[aid] = adapter
        self._local_conflicts[bridge_id] = conflicts

        # Remove scanners that are no longer desired or changed connectability.
        for key in list(self._scanners):
            if key[0] != bridge_id:
                continue
            aid = key[1]
            existing = self._scanners[key]
            target = want.get(aid)
            if (
                target is None
                or bool(target.get("connectable")) != existing.connectable
            ):
                unreg = self._unregisters.pop(key, None)
                self._scanners.pop(key, None)
                if unreg:
                    unreg()

        for aid, adapter in want.items():
            key = (bridge_id, aid)
            if key in self._scanners:
                self._scanners[key].update_state(adapter)
                continue
            source = f"bluadio:{bridge_id}:{aid}"
            if source_registered(self.hass, source, manager=self._manager_override):
                continue
            scanner = BluadioRemoteScanner(
                bridge_id,
                aid,
                adapter,
                client_cls=self._make_client_class(bridge_id, aid),
                can_connect_fn=self.can_connect,
                clock=self._clock,
            )
            unreg = register_remote_scanner(
                self.hass,
                scanner,
                connection_slots=int(adapter.get("slots_total", 1))
                if scanner.connectable
                else None,
                manager=self._manager_override,
            )
            self._scanners[key] = scanner
            self._unregisters[key] = unreg

    def _reconcile_connections(
        self,
        bridge_id: str,
        connections: list[dict[str, Any]],
        generation: int | None,
        *,
        max_registered_seq: int | None = None,
        authoritative: bool = False,
    ) -> None:
        live_handles = {
            c.get("connection_handle"): c for c in connections if isinstance(c, dict)
        }
        for handle, client in list(self._clients.items()):
            if client._bridge_id != bridge_id:
                continue
            remote = live_handles.get(handle)
            remote_gen = remote.get("session_generation") if remote else None
            if not remote:
                if (
                    max_registered_seq is not None
                    and self._client_registered_seq.get(handle, 0) > max_registered_seq
                ):
                    if authoritative:
                        if type(generation) is int and client._generation != generation:
                            client._mark_disconnected()
                    elif type(generation) is int and client._generation < generation:
                        client._mark_disconnected()
                    continue
                client._mark_disconnected()
                continue
            if (
                not remote.get("connected")
                or (type(generation) is int and client._generation != generation)
                or (type(remote_gen) is int and client._generation != remote_gen)
            ):
                client._mark_disconnected()
                continue
            if type(remote.get("mtu")) is int:
                client._mtu = int(remote["mtu"])
            if remote.get("services_changed"):
                client.on_connection_event(remote)

    async def _resync_connections(self, bridge_id: str) -> None:
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success:
            return
        start_client_seq = self._client_seq
        my_resync = self._resync_seq.get(bridge_id, 0) + 1
        self._resync_seq[bridge_id] = my_resync
        try:
            data = await bridge.client.request("GET", "ble/connections")
        except BridgeError:
            return
        if self._resync_seq.get(bridge_id) != my_resync:
            return
        gen = data.get("generation") if type(data.get("generation")) is int else None
        self._reconcile_connections(
            bridge_id,
            list(data.get("connections", [])),
            gen,
            max_registered_seq=start_client_seq,
        )

    def handle_event(
        self,
        bridge_id: str,
        event: dict[str, Any],
        *,
        snapshot_max_seq: int | None = None,
    ) -> None:
        """Process one event from ``/v1/ble/events``."""
        if self._closed or self.is_pending_disable(bridge_id):
            return
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"]:
            return
        kind = event.get("type")
        data = event.get("data")
        if not isinstance(kind, str) or not isinstance(data, dict):
            return
        gen = event.get("generation")
        seq = event.get("seq")
        if type(gen) is int and type(seq) is int:
            prev = self._seq_by_bridge.get(bridge_id)
            if (
                prev is not None
                and (gen != prev[0] or seq > prev[1] + 1)
                and kind not in ("ble.snapshot", "ble.advertisement")
            ):
                self.entry.async_create_background_task(
                    self.hass,
                    self._resync_connections(bridge_id),
                    "Bluadio BLE resync",
                )
            self._seq_by_bridge[bridge_id] = (gen, seq)

        if kind == "ble.snapshot":
            self._resync_seq[bridge_id] = self._resync_seq.get(bridge_id, 0) + 1
            self._sync_scanners_from_state(bridge_id, data)
            if isinstance(data.get("connections"), list):
                snap_gen = (
                    data.get("generation")
                    if type(data.get("generation")) is int
                    else (gen if type(gen) is int else None)
                )
                self._reconcile_connections(
                    bridge_id,
                    data["connections"],
                    snap_gen,
                    max_registered_seq=snapshot_max_seq,
                    authoritative=True,
                )
            self._notify_listeners()
            return
        aid = data.get("adapter_id")
        if kind == "ble.advertisement" and isinstance(aid, str):
            scanner = self._scanners.get((bridge_id, aid))
            if scanner is not None:
                scanner.on_advertisement(data)
            return
        if kind == "ble.dropped" and isinstance(aid, str):
            scanner = self._scanners.get((bridge_id, aid))
            if scanner is not None:
                scanner.dropped_advertisements = int(
                    data.get("dropped_advertisements", scanner.dropped_advertisements)
                )
            self._notify_listeners()
            return
        if kind == "ble.connection":
            handle = data.get("connection_handle")
            if isinstance(handle, str) and (client := self._clients.get(handle)):
                client.on_connection_event(data)
            self._notify_listeners()
            return
        if kind == "ble.notification":
            handle = data.get("connection_handle")
            if isinstance(handle, str) and (client := self._clients.get(handle)):
                client.on_notification_event(data)
            return
        if kind == "ble.error":
            code = data.get("error_code")
            if isinstance(code, str):
                self._errors[bridge_id] = code
            if isinstance(aid, str) and code == "adapter_unavailable":
                key = (bridge_id, aid)
                unreg = self._unregisters.pop(key, None)
                self._scanners.pop(key, None)
                if unreg:
                    unreg()
            self._notify_listeners()

    async def _watch_ble(self, bridge_id: str) -> None:
        delay = 1
        bridge = self.sessions.bridges[bridge_id]
        while not self._closed:
            if (
                self.is_pending_disable(bridge_id)
                or not self.bridge_options(bridge_id)["enabled"]
            ):
                return
            try:
                ws_open_client_seq = self._client_seq
                first_snapshot = True
                async for event in bridge.client.ble_events():
                    if first_snapshot and event.get("type") == "ble.snapshot":
                        self.handle_event(
                            bridge_id, event, snapshot_max_seq=ws_open_client_seq
                        )
                        first_snapshot = False
                    else:
                        self.handle_event(bridge_id, event)
                    delay = 1
            except asyncio.CancelledError:
                raise
            except (
                aiohttp.ClientError,
                ValueError,
                TypeError,
                KeyError,
                OSError,
                TimeoutError,
                BridgeError,
            ) as err:
                if getattr(err, "status", None) == 401 or (
                    isinstance(err, aiohttp.WSServerHandshakeError)
                    and err.status == 401
                ):
                    self._errors[bridge_id] = "unauthorized"
                    self._unregister_bridge_scanners(bridge_id)
                    self._disconnect_bridge_clients(bridge_id)
                    self._notify_listeners()
                    return
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    def diagnostics(self, bridge_id: str) -> dict[str, Any]:
        """Sanitized diagnostics without addresses, raw ads, or credentials."""
        opts = self.bridge_options(bridge_id)
        bridge = self.sessions.bridges.get(bridge_id)
        ble_state = (
            (bridge.data.get("ble_proxy") or {})
            if bridge and bridge.last_update_success and bridge.data
            else {}
        )
        adapters = ble_state.get("adapters", [])
        slots_total = sum(int(a.get("slots_total", 0)) for a in adapters)
        slots_free = sum(int(a.get("slots_free", 0)) for a in adapters)
        active = sum(int(a.get("active_connections", 0)) for a in adapters)
        dropped = sum(int(a.get("dropped_advertisements", 0)) for a in adapters)
        ages = [
            float(a["last_advertisement_age_s"])
            for a in adapters
            if isinstance(a.get("last_advertisement_age_s"), (int, float))
        ]
        # Prefer local scanner monotonic age if newer.
        now = self._clock()
        for (bid, _aid), sc in self._scanners.items():
            if bid != bridge_id:
                continue
            dropped = max(dropped, sc.dropped_advertisements)
            if sc.last_advertisement_monotonic is not None:
                ages.append(max(0.0, now - sc.last_advertisement_monotonic))
        err = self._errors.get(bridge_id)
        if self.is_pending_disable(bridge_id):
            status = "pending_disable"
            err = "pending_disable"
        elif not opts["enabled"]:
            status = "off"
        elif err == "unsupported":
            status = "unsupported"
        elif err and err != "local_conflict":
            status = "error"
        elif self._local_conflicts.get(bridge_id) and not any(
            bid == bridge_id for bid, _ in self._scanners
        ):
            status = "error"
            err = "local_conflict"
        elif active > 0:
            status = "connected"
        elif any(bid == bridge_id for bid, _ in self._scanners):
            status = "scanning"
        else:
            status = "off"
        return {
            "status": status,
            "compatibility": "experimental",
            "last_advertisement_age_s": round(min(ages), 3) if ages else None,
            "dropped_advertisements": dropped,
            "slots_total": slots_total,
            "slots_free": slots_free,
            "active_connections": active,
            "connect_failures": self._connect_failures.get(bridge_id, 0),
            "last_error": err,
            "recovery_hint": RECOVERY_HINTS.get(err or "", None),
        }

    async def close(self) -> None:
        self._closed = True
        for bid in list(self._ws_tasks):
            self._stop_bridge_ws(bid)
        for bid in list(self._unregisters):
            self._unregister_bridge_scanners(bid[0])
        for handle, client in list(self._clients.items()):
            client._mark_disconnected()
            self._clients.pop(handle, None)
            self._client_registered_seq.pop(handle, None)
        self._listeners.clear()
