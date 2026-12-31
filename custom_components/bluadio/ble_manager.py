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
    adapter_entries,
    bluetooth_available,
    is_local_controller_conflict,
    register_remote_scanner,
    remove_adapter_entries,
    source_registered,
)
from .ble_scanner import BluadioRemoteScanner
from .const import DOMAIN
from .registry import find_device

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
    "powered_off": "Power on the Bluetooth adapter on the Bluadio host and refresh.",
    "outcome_unknown": "Previous BLE scan or operation outcome is unknown. Wait for recovery or restart the Bluadio service/BlueZ if it persists.",
    "timeout": "BLE operation timed out. Check signal strength and proxy load before retrying.",
    "gatt_failed": "GATT operation failed on the BLE device. Refresh services or reconnect.",
    "dual_mode_unsupported": "Dual-mode BR/EDR+LE devices cannot be opened via the BLE proxy.",
    "bond_not_owned": "This OS pairing is not owned by the Bluadio BLE proxy and was preserved.",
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
        self._rx_scanners: dict[tuple[str, str], BluadioRemoteScanner] = {}
        self._scanner_approved: dict[tuple[str, str], frozenset[tuple[str, str]]] = {}
        self._unregisters: dict[tuple[str, str], Callable[[], None]] = {}
        self._clients: dict[str, BluadioBleakClient] = {}
        self._inflight_connects: dict[tuple[str, str], set[str]] = {}
        self._orphan_closing: set[tuple[str, str]] = set()
        self._pushing_config: set[str] = set()
        self._client_seq = 0
        self._client_registered_seq: dict[str, int] = {}
        self._resync_seq: dict[str, int] = {}
        self._bridge_epochs: dict[str, str] = {}
        self._ws_tasks: dict[str, asyncio.Task] = {}
        self._errors: dict[str, str] = {}
        self._adapter_errors: dict[tuple[str, str], str] = {}
        self._last_ble_state: dict[str, dict[str, Any]] = {}
        self._connect_failures: dict[str, int] = {}
        self._closed = False
        self._seq_by_bridge: dict[str, tuple[int, int]] = {}
        self._local_conflicts: dict[str, set[str]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._listed: str | None = None  # Source last listed as an adapter.
        self._started = False  # All proxies have been synced once.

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

    def _configured_sources(self) -> set[str]:
        """Sources the user has enabled, including those offline right now."""
        return {
            f"bluadio:{bid}:{aid}"
            for bid in self.sessions.bridges
            if (opts := self.bridge_options(bid))["enabled"]
            and not self.is_pending_disable(bid)
            for aid, cfg in opts["adapters"].items()
            if cfg.get("role") in ("ble_only", "dual")
        }

    def _unplugged(self, source: str) -> bool:
        """Whether an online proxy lists its adapters without this one.

        An empty list says nothing: BlueZ may just be restarting.
        """
        for bid, bridge in self.sessions.bridges.items():
            if source.startswith(prefix := f"bluadio:{bid}:"):
                if not self.supports_ble_proxy(bid):
                    return False
                adapters = bridge.data["ble_proxy"].get("adapters") or []
                known = {a.get("adapter_id") for a in adapters}
                return bool(known) and source.removeprefix(prefix) not in known
        return False

    def _lists(self, source: str) -> bool:
        """Whether this source is the one shown on Home Assistant's Bluetooth page.

        Home Assistant keeps one adapter entry per config entry and moves it to
        whichever source registered last. Stay with one source, so that several
        adapters do not keep taking the entry from each other. An unplugged adapter
        gives way to another one, but keeps the entry while there is no other.
        """
        configured = self._configured_sources()
        present = {s for s in configured if not self._unplugged(s)}
        listed = next(
            (e.unique_id for e in adapter_entries(self.hass, self.entry.entry_id)),
            None,
        )
        if listed not in present:
            listed = self._listed
        return source in configured and (listed == source or listed not in present)

    def _origin(self, bridge_id: str, source: str) -> dict[str, str | None] | None:
        if not self._lists(source):
            return None
        self._listed = source
        device = find_device(self.sessions, bridge_id)
        return {
            "source_domain": DOMAIN,
            "source_model": "Bluadio",
            "source_config_entry_id": self.entry.entry_id,
            "source_device_id": device.id if device else None,
        }

    def _drop_unused_adapter(self) -> None:
        """Unlist an adapter the user turned off, not one that is only offline.

        A running adapter takes the entry over instead, which keeps its name and area.
        So call this only after the scanners were registered.
        """
        configured = self._configured_sources()
        if any(s.source in configured for s in self._scanners.values()):
            return
        entries = adapter_entries(self.hass, self.entry.entry_id)
        if any(e.unique_id not in configured for e in entries):
            self._listed = None
            remove_adapter_entries(self.hass, self.entry.entry_id)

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

    def _approved_set(
        self, bridge_id: str, adapter_id: str
    ) -> frozenset[tuple[str, str]]:
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"] or self.is_pending_disable(bridge_id):
            return frozenset()
        acfg = opts["adapters"].get(adapter_id, {})
        if not acfg.get("connect_enabled"):
            return frozenset()
        if acfg.get("role") not in ("ble_only", "dual"):
            return frozenset()
        entries: set[tuple[str, str]] = set()
        for entry in acfg.get("approved_devices", []):
            if isinstance(entry, dict) and isinstance(entry.get("address"), str):
                addr = entry["address"].upper()
                atype = entry.get("address_type", "public")
                if atype in ("public", "random"):
                    entries.add((addr, atype))
        return frozenset(entries)

    def is_device_approved(
        self,
        bridge_id: str,
        adapter_id: str,
        address: str,
        address_type: str = "public",
    ) -> bool:
        return (address.upper(), address_type) in self._approved_set(
            bridge_id, adapter_id
        )

    def can_connect(self, bridge_id: str, adapter_id: str) -> bool:
        if self._closed or self.is_pending_disable(bridge_id):
            return False
        if not self._approved_set(bridge_id, adapter_id):
            return False
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success:
            return False
        ble = self._last_ble_state.get(bridge_id) or (
            bridge.data.get("ble_proxy") or {}
        )
        local_active = sum(
            1
            for c in self._clients.values()
            if c._bridge_id == bridge_id
            and c._adapter_id == adapter_id
            and c.is_connected
        ) + len(self._inflight_connects.get((bridge_id, adapter_id), ()))
        for adapter in ble.get("adapters", []):
            if adapter.get("adapter_id") == adapter_id:
                slots_total = int(adapter.get("slots_total", 1))
                remote_free = int(adapter.get("slots_free", 0))
                effective_free = min(remote_free, max(0, slots_total - local_active))
                return bool(
                    adapter.get("available")
                    and adapter.get("connectable")
                    and effective_free > 0
                )
        return False

    def begin_connect(self, bridge_id: str, adapter_id: str, request_id: str) -> None:
        self._inflight_connects.setdefault((bridge_id, adapter_id), set()).add(
            request_id
        )

    def end_connect(self, bridge_id: str, adapter_id: str, request_id: str) -> None:
        key = (bridge_id, adapter_id)
        bucket = self._inflight_connects.get(key)
        if bucket is not None:
            bucket.discard(request_id)
            if not bucket:
                self._inflight_connects.pop(key, None)

    async def cancel_connect_request(
        self, bridge_id: str, adapter_id: str, request_id: str
    ) -> None:
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not bridge.last_update_success:
            return
        try:
            await bridge.client.request(
                "DELETE",
                f"ble/requests/{request_id}",
                timeout=5.0,
            )
        except BridgeError as err:
            if err.status == 404:
                await self._resync_connections(bridge_id)
        except asyncio.CancelledError:
            raise

    def schedule_cancel_connect(
        self, bridge_id: str, adapter_id: str, request_id: str
    ) -> None:
        if self._closed:
            return
        self.entry.async_create_background_task(
            self.hass,
            self.cancel_connect_request(bridge_id, adapter_id, request_id),
            "Bluadio BLE cancel connect",
        )

    async def _close_orphan_handle(
        self, bridge_id: str, handle: str, generation: int
    ) -> None:
        key = (bridge_id, handle)
        try:
            bridge = self.sessions.bridges.get(bridge_id)
            if not bridge or not bridge.last_update_success:
                return
            await bridge.client.request(
                "DELETE",
                f"ble/connections/{handle}",
                params={"generation": str(generation)},
                timeout=5.0,
            )
        except BridgeError:
            return
        finally:
            self._orphan_closing.discard(key)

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

    def _bt_mgr(self) -> Any | None:
        if self._manager_override is not None:
            return self._manager_override
        from .ble_compat import bluetooth_manager

        return bluetooth_manager(self.hass)

    def _clear_connectable_history(
        self, source: str, addresses: set[str] | None = None
    ) -> None:
        mgr = self._bt_mgr()
        history = getattr(mgr, "_connectable_history", None)
        if not isinstance(history, dict):
            return
        removed: list[str] = []
        for addr in list(history):
            info = history.get(addr)
            if (
                info is not None
                and getattr(info, "source", None) == source
                and (addresses is None or addr.upper() in addresses)
            ):
                history.pop(addr, None)
                removed.append(addr)
        if not removed:
            return
        scanners = getattr(mgr, "_connectable_scanners", ())
        for addr in removed:
            addr_up = addr.upper()
            best_key: tuple[bool, int] | None = None
            best_info: Any = None
            for other in scanners:
                if getattr(other, "source", None) == source:
                    continue
                prev = getattr(other, "_previous_service_info", None)
                if not isinstance(prev, dict):
                    continue
                cand = prev.get(addr) or prev.get(addr_up)
                if cand is None:
                    continue
                can_conn_fn = getattr(other, "can_connect", None)
                can_conn = bool(can_conn_fn()) if callable(can_conn_fn) else True
                rssi = getattr(cand, "rssi", -127)
                rssi_val = int(rssi) if type(rssi) is int else -127
                key = (can_conn, rssi_val)
                if best_key is None or key > best_key:
                    best_key = key
                    best_info = cand
            if best_info is not None:
                history[addr] = best_info

    def _invalidate_connectable_address(
        self, bridge_id: str, adapter_id: str, address: str
    ) -> None:
        scanner = self._scanners.get((bridge_id, adapter_id))
        if scanner is not None and scanner.connectable:
            addr_up = address.upper()
            scanner.forget_address(addr_up)
            self._clear_connectable_history(scanner.source, {addr_up})
            mgr = self._bt_mgr()
            all_hist = getattr(mgr, "_all_history", None)
            if isinstance(all_hist, dict):
                entry = all_hist.get(addr_up)
                if (
                    entry is not None
                    and getattr(entry, "source", None) == scanner.source
                ):
                    all_hist.pop(addr_up, None)

    def _unregister_adapter_scanners(
        self, key: tuple[str, str], *, removed_addrs: set[str] | None = None
    ) -> None:
        unreg = self._unregisters.pop(key, None)
        scanner = self._scanners.pop(key, None)
        self._rx_scanners.pop(key, None)
        self._scanner_approved.pop(key, None)
        if scanner is not None and scanner.connectable:
            self._clear_connectable_history(scanner.source, removed_addrs)
        if unreg:
            try:
                unreg()
            except (KeyError, RuntimeError, ValueError):
                _LOGGER.debug("BLE scanner unregister failed for %s", key[0][:8])

    def _unregister_bridge_scanners(self, bridge_id: str) -> None:
        keys = {k for k in self._unregisters if k[0] == bridge_id}
        keys |= {k for k in self._scanners if k[0] == bridge_id}
        keys |= {k for k in self._rx_scanners if k[0] == bridge_id}
        for key in keys:
            self._unregister_adapter_scanners(key)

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
        self._started = True
        self._drop_unused_adapter()

    async def sync_bridge(self, bridge_id: str) -> None:
        await self._sync_bridge(bridge_id)
        if self._started and not self._closed:
            self._drop_unused_adapter()

    async def _sync_bridge(self, bridge_id: str) -> None:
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
            if bridge_id in self._pushing_config:
                self._notify_listeners()
                return
            if bridge.last_update_success and self.supports_ble_proxy(bridge_id):
                remote_enabled = (bridge.data.get("ble_proxy") or {}).get(
                    "enabled"
                ) is True
                if self.is_pending_disable(bridge_id) or remote_enabled:
                    await self._push_disable(bridge_id)
            elif (
                bridge.last_update_success
                and self._errors.get(bridge_id) == "unauthorized"
            ):
                self._errors.pop(bridge_id, None)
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

        if self._errors.get(bridge_id) in (
            "unsupported",
            "bluetooth_unavailable",
            "unauthorized",
        ):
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
            # Keep pending_disable saved until the proxy supports ble_proxy again.
            return False
        try:
            await bridge.client.request(
                "PUT",
                "ble/config",
                {"enabled": False, "adapters": {}},
            )
        except BridgeError as err:
            if err.status == 401:
                self._errors[bridge_id] = "unauthorized"
            # Do NOT clear pending_disable until the service confirms 2xx.
            return False
        self._pending_disable_map().pop(bridge_id, None)
        if self._errors.get(bridge_id) == "unauthorized":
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
        self._pushing_config.add(bridge_id)
        try:
            await bridge.client.request(
                "PUT",
                "ble/config",
                {"enabled": True, "adapters": dict(config.get("adapters", {}))},
            )
            self._pending_disable_map().pop(bridge_id, None)
            await self.sessions.save()
            await bridge.async_refresh()
        finally:
            self._pushing_config.discard(bridge_id)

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
            self._drop_unused_adapter()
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
        self._last_ble_state[bridge_id] = ble_state
        opts = self.bridge_options(bridge_id)
        if not opts["enabled"] or self.is_pending_disable(bridge_id):
            self._unregister_bridge_scanners(bridge_id)
            return
        if not self._bt_ready():
            return
        conflicts: set[str] = set()
        want: dict[str, tuple[dict[str, Any], bool, frozenset[tuple[str, str]]]] = {}
        seen_aids: set[str] = set()
        for adapter in ble_state.get("adapters", []):
            aid = adapter.get("adapter_id")
            if not isinstance(aid, str) or not aid:
                continue
            seen_aids.add(aid)
            err_code = adapter.get("error_code")
            if isinstance(err_code, str) and err_code:
                self._adapter_errors[(bridge_id, aid)] = err_code
                continue
            if not adapter.get("ble_enabled"):
                self._adapter_errors.pop((bridge_id, aid), None)
                continue
            if not adapter.get("available"):
                continue
            scan_mode = adapter.get("scan_mode")
            if scan_mode not in ("active", "passive"):
                # Configured as enabled, but scanning is not actually active yet.
                continue
            self._adapter_errors.pop((bridge_id, aid), None)
            if is_local_controller_conflict(
                self.hass, aid, manager=self._manager_override
            ):
                conflicts.add(aid)
                continue
            approved_set = self._approved_set(bridge_id, aid)
            effective_connectable = bool(adapter.get("connectable")) and bool(
                approved_set
            )
            want[aid] = (adapter, effective_connectable, approved_set)
        self._local_conflicts[bridge_id] = conflicts

        # Remove scanners that are no longer desired, changed connectability,
        # or lost previously approved device entries.
        for key in list(self._scanners):
            if key[0] != bridge_id:
                continue
            aid = key[1]
            existing = self._scanners[key]
            target = want.get(aid)
            if target is None:
                self._unregister_adapter_scanners(key)
                continue
            if existing.source != self._listed and self._lists(existing.source):
                # The listed adapter was turned off or unplugged.
                # Register again to replace it.
                self._unregister_adapter_scanners(key)
                continue
            _adapter, effective_connectable, approved_set = target
            prev_approved = self._scanner_approved.get(key, frozenset())
            removed_entries = prev_approved - approved_set
            if effective_connectable != existing.connectable or removed_entries:
                removed_addrs = {addr for addr, _atype in removed_entries} or None
                self._unregister_adapter_scanners(key, removed_addrs=removed_addrs)

        for aid, (adapter, effective_connectable, approved_set) in want.items():
            key = (bridge_id, aid)
            if key in self._scanners:
                self._scanners[key].update_state(adapter)
                if rx := self._rx_scanners.get(key):
                    rx.update_state(adapter)
                self._scanner_approved[key] = approved_set
                continue
            source = f"bluadio:{bridge_id}:{aid}"
            if source_registered(self.hass, source, manager=self._manager_override):
                continue
            if not effective_connectable:
                scanner = BluadioRemoteScanner(
                    bridge_id,
                    aid,
                    adapter,
                    client_cls=self._make_client_class(bridge_id, aid),
                    can_connect_fn=self.can_connect,
                    clock=self._clock,
                    connectable_override=False,
                )
                unreg = register_remote_scanner(
                    self.hass,
                    scanner,
                    connection_slots=None,
                    manager=self._manager_override,
                    origin=self._origin(bridge_id, source),
                )
                self._scanners[key] = scanner
                self._unregisters[key] = unreg
                self._scanner_approved[key] = approved_set
            else:
                rx_source = f"{source}:rx"
                if source_registered(
                    self.hass, rx_source, manager=self._manager_override
                ):
                    continue
                scanner = BluadioRemoteScanner(
                    bridge_id,
                    aid,
                    adapter,
                    client_cls=self._make_client_class(bridge_id, aid),
                    can_connect_fn=self.can_connect,
                    clock=self._clock,
                    connectable_override=True,
                    is_approved_fn=lambda addr, atype, bid=bridge_id, a=aid: (
                        self.is_device_approved(bid, a, addr, atype)
                    ),
                )
                rx_scanner = BluadioRemoteScanner(
                    bridge_id,
                    aid,
                    adapter,
                    client_cls=self._make_client_class(bridge_id, aid),
                    can_connect_fn=lambda _b, _a: False,
                    clock=self._clock,
                    source_override=rx_source,
                    connectable_override=False,
                )
                unreg_main = register_remote_scanner(
                    self.hass,
                    scanner,
                    connection_slots=int(adapter.get("slots_total", 1)),
                    manager=self._manager_override,
                    origin=self._origin(bridge_id, source),
                )
                try:
                    unreg_rx = register_remote_scanner(
                        self.hass,
                        rx_scanner,
                        connection_slots=None,
                        manager=self._manager_override,
                    )
                except Exception:
                    unreg_main()
                    raise

                def _unreg_both(
                    u1: Callable[[], None] = unreg_main,
                    u2: Callable[[], None] = unreg_rx,
                ) -> None:
                    try:
                        u1()
                    finally:
                        u2()

                self._scanners[key] = scanner
                self._rx_scanners[key] = rx_scanner
                self._unregisters[key] = _unreg_both
                self._scanner_approved[key] = approved_set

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

        # Release orphaned remote handles whose HTTP connect response was lost.
        for handle, remote in live_handles.items():
            if not isinstance(handle, str) or handle in self._clients:
                continue
            if not remote.get("connected"):
                continue
            remote_gen = remote.get("session_generation")
            if type(remote_gen) is not int:
                if type(generation) is int:
                    remote_gen = generation
                else:
                    continue
            remote_aid = remote.get("adapter_id")
            req_id = remote.get("request_id")
            if isinstance(req_id, str) and isinstance(remote_aid, str):
                if req_id in self._inflight_connects.get((bridge_id, remote_aid), ()):
                    continue
            elif isinstance(remote_aid, str) and self._inflight_connects.get(
                (bridge_id, remote_aid)
            ):
                continue
            orphan_key = (bridge_id, handle)
            if orphan_key in self._orphan_closing:
                continue
            self._orphan_closing.add(orphan_key)
            self.entry.async_create_background_task(
                self.hass,
                self._close_orphan_handle(bridge_id, handle, remote_gen),
                "Bluadio BLE orphan cleanup",
            )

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
            if prev is None or kind == "ble.snapshot" or gen != prev[0]:
                self._seq_by_bridge[bridge_id] = (gen, seq)
            else:
                self._seq_by_bridge[bridge_id] = (gen, max(prev[1], seq))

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
            key = (bridge_id, aid)
            scanner = self._scanners.get(key)
            if scanner is None:
                return
            if scanner.connectable:
                addr = data.get("address")
                addr_type = data.get("address_type", "public")
                if addr_type not in ("public", "random"):
                    addr_type = "public"
                service_connectable = data.get("connectable") is True
                approved = isinstance(addr, str) and self.is_device_approved(
                    bridge_id, aid, addr, addr_type
                )
                if not service_connectable or not approved:
                    if isinstance(addr, str) and addr:
                        self._invalidate_connectable_address(bridge_id, aid, addr)
                    if (rx := self._rx_scanners.get(key)) is not None:
                        rx.on_advertisement(data)
                elif self.can_connect(bridge_id, aid):
                    scanner.on_advertisement(data)
                elif (rx := self._rx_scanners.get(key)) is not None:
                    rx.on_advertisement(data)
            else:
                scanner.on_advertisement(data)
            return
        if kind == "ble.dropped" and isinstance(aid, str):
            key = (bridge_id, aid)
            dropped_val = int(data.get("dropped_advertisements", 0))
            scanner = self._scanners.get(key)
            if scanner is not None:
                scanner.dropped_advertisements = max(
                    dropped_val, scanner.dropped_advertisements
                )
            if (rx := self._rx_scanners.get(key)) is not None:
                rx.dropped_advertisements = max(dropped_val, rx.dropped_advertisements)
            self._notify_listeners()
            return
        if kind == "ble.connection":
            handle = data.get("connection_handle")
            if isinstance(handle, str) and (client := self._clients.get(handle)):
                client.on_connection_event(data)
            if isinstance(aid, str) and (sc := self._scanners.get((bridge_id, aid))):
                local_active = sum(
                    1
                    for c in self._clients.values()
                    if c._bridge_id == bridge_id
                    and c._adapter_id == aid
                    and c.is_connected
                )
                sc._slots_free = max(0, sc._slots_total - local_active)
            self._notify_listeners()
            return
        if kind == "ble.notification":
            handle = data.get("connection_handle")
            if isinstance(handle, str) and (client := self._clients.get(handle)):
                client.on_notification_event(data)
            return
        if kind == "ble.error":
            code = data.get("error_code")
            if isinstance(aid, str) and aid:
                if isinstance(code, str):
                    self._adapter_errors[(bridge_id, aid)] = code
                if code in ("adapter_unavailable", "outcome_unknown"):
                    self._unregister_adapter_scanners((bridge_id, aid))
            elif isinstance(code, str):
                self._errors[bridge_id] = code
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
        ble_state = self._last_ble_state.get(bridge_id)
        if ble_state is None:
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
        for sc_map in (self._scanners, self._rx_scanners):
            for (bid, _aid), sc in sc_map.items():
                if bid != bridge_id:
                    continue
                dropped = max(dropped, sc.dropped_advertisements)
                if sc.last_advertisement_monotonic is not None:
                    ages.append(max(0.0, now - sc.last_advertisement_monotonic))
        adapter_errors = {
            aid: code
            for (bid, aid), code in self._adapter_errors.items()
            if bid == bridge_id and code
        }
        bridge_err = self._errors.get(bridge_id)
        err = bridge_err or next(iter(adapter_errors.values()), None)
        has_scanning = any(bid == bridge_id for bid, _ in self._scanners)
        if self.is_pending_disable(bridge_id):
            if (
                bridge
                and bridge.last_update_success
                and not self.supports_ble_proxy(bridge_id)
            ):
                status = "off"
                err = None
            elif bridge_err == "unauthorized":
                status = "error"
                err = "unauthorized"
            else:
                status = "pending_disable"
                err = "pending_disable"
        elif not opts["enabled"]:
            status = "off"
        elif bridge_err == "unsupported":
            status = "unsupported"
        elif bridge_err and bridge_err != "local_conflict":
            status = "error"
        elif active > 0:
            status = "connected"
        elif has_scanning:
            status = "scanning"
        elif err:
            status = "error"
        elif self._local_conflicts.get(bridge_id):
            status = "error"
            err = "local_conflict"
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
            "adapter_errors": adapter_errors,
            "recovery_hint": RECOVERY_HINTS.get(err or "", None),
        }

    async def close(self) -> None:
        self._closed = True
        for bid in list(self._ws_tasks):
            self._stop_bridge_ws(bid)
        bridge_ids = {k[0] for k in self._unregisters}
        bridge_ids |= {k[0] for k in self._scanners}
        bridge_ids |= {k[0] for k in self._rx_scanners}
        for bid in bridge_ids:
            self._unregister_bridge_scanners(bid)
        for handle, client in list(self._clients.items()):
            client._mark_disconnected()
            self._clients.pop(handle, None)
            self._client_registered_seq.pop(handle, None)
        self._listeners.clear()
