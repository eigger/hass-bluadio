"""Version-isolated adapter for Home Assistant Bluetooth & habluetooth APIs.

Supports Home Assistant 2026.8.0 (habluetooth 6.26.5) through current
versions (habluetooth 7.1.2+). Missing Bluetooth integration never prevents
the Bluadio media player from loading.
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable
from typing import Any


def _load_habluetooth() -> Any | None:
    try:
        import habluetooth
    except ImportError:
        return None
    return habluetooth


def _load_ha_bluetooth() -> Any | None:
    try:
        from homeassistant.components import bluetooth
    except ImportError:
        return None
    return bluetooth


def bluetooth_manager(hass: Any) -> Any | None:
    """Return the active habluetooth manager if HA Bluetooth is loaded."""
    if hass is None:
        return None
    components = getattr(getattr(hass, "config", None), "components", ())
    data = getattr(hass, "data", {})
    if (
        "bluetooth" not in components
        and "bluetooth" not in data
        and "bluetooth_manager" not in data
    ):
        return None
    bt = _load_ha_bluetooth()
    if bt is not None and hasattr(bt, "async_get_manager"):
        try:
            return bt.async_get_manager(hass)
        except (AttributeError, KeyError, RuntimeError):
            pass
    hb = _load_habluetooth()
    if hb is not None and hasattr(hb, "get_manager"):
        try:
            return hb.get_manager()
        except (AttributeError, KeyError, RuntimeError):
            return None
    return None


def bluetooth_available(hass: Any) -> bool:
    """Return True only when HA Bluetooth integration and manager are ready."""
    return bluetooth_manager(hass) is not None


def make_allocations(
    adapter: str, slots: int, free: int, allocated: list[str]
) -> Any | None:
    hb = _load_habluetooth()
    if hb is None or not hasattr(hb, "Allocations"):
        return None
    return hb.Allocations(adapter, slots, free, allocated)


def scanning_mode(mode: str | None) -> Any | None:
    hb = _load_habluetooth()
    if hb is None or not hasattr(hb, "BluetoothScanningMode"):
        return None
    modes = hb.BluetoothScanningMode
    if mode == "active":
        return modes.ACTIVE
    if mode == "passive":
        return modes.PASSIVE
    return None


def make_connector(
    client_cls: type[Any], source: str, can_connect: Callable[[], bool]
) -> Any:
    hb = _load_habluetooth()
    if hb is None or not hasattr(hb, "HaBluetoothConnector"):
        return None
    return hb.HaBluetoothConnector(
        client=client_cls,
        source=source,
        can_connect=can_connect,
    )


def _registered_sources(manager: Any) -> dict[str, Any]:
    if manager is None:
        return {}
    sources = getattr(manager, "_sources", None)
    if isinstance(sources, dict):
        return sources
    return {}


def source_registered(hass: Any, source: str, manager: Any | None = None) -> bool:
    mgr = manager if manager is not None else bluetooth_manager(hass)
    return source in _registered_sources(mgr)


def is_local_controller_conflict(
    hass: Any, adapter_id: str, manager: Any | None = None
) -> bool:
    """Return True if this physical Bluetooth controller is already local in HA.

    Bluadio hashes the uppercase adapter MAC address with SHA-256 and prefixes
    it with ``bt-``. Compare the same hash against local (non-remote) scanner
    sources without storing or logging the MAC address.
    """
    if not adapter_id.startswith("bt-"):
        return False
    target = adapter_id.removeprefix("bt-")
    mgr = manager if manager is not None else bluetooth_manager(hass)
    if mgr is None:
        return False
    hb = _load_habluetooth()
    remote_cls = getattr(hb, "BaseHaRemoteScanner", None) if hb else None
    for src, scanner in _registered_sources(mgr).items():
        if remote_cls is not None and isinstance(scanner, remote_cls):
            continue
        if isinstance(src, str) and ":" in src:
            digest = hashlib.sha256(src.upper().encode()).hexdigest()[:24]
            if digest == target:
                return True
        adapter = getattr(scanner, "adapter", None)
        if isinstance(adapter, str) and ":" in adapter:
            digest = hashlib.sha256(adapter.upper().encode()).hexdigest()[:24]
            if digest == target:
                return True
    return False


def adapter_entries(hass: Any, entry_id: str) -> list[Any]:
    """Bluetooth adapter entries that Home Assistant made for this config entry."""
    return [
        entry
        for entry in hass.config_entries.async_entries("bluetooth")
        if entry.data.get("source_config_entry_id") == entry_id
    ]


def remove_adapter_entries(hass: Any, entry_id: str) -> None:
    """Remove the adapter entries and the stored advertisements of their scanners."""
    if not (entries := adapter_entries(hass, entry_id)) or not bluetooth_available(
        hass
    ):
        return
    bt = _load_ha_bluetooth()
    for entry in entries:
        bt.async_remove_scanner(hass, entry.unique_id)


def register_remote_scanner(
    hass: Any,
    scanner: Any,
    connection_slots: int | None = None,
    manager: Any | None = None,
    origin: dict[str, str | None] | None = None,
) -> Callable[[], None]:
    """Register a BaseHaRemoteScanner across supported HA / habluetooth versions.

    With ``origin``, Home Assistant also lists the scanner as a Bluetooth adapter.
    """
    bt = _load_ha_bluetooth()
    if manager is None and bt is not None and hasattr(bt, "async_register_scanner"):
        fn = bt.async_register_scanner
        sig = inspect.signature(fn)
        if "connection_slots" in sig.parameters:
            unreg = fn(
                hass, scanner, connection_slots=connection_slots, **(origin or {})
            )
        else:
            unreg = fn(hass, scanner)
    else:
        mgr = manager if manager is not None else bluetooth_manager(hass)
        if mgr is None:
            raise RuntimeError("Home Assistant Bluetooth manager is unavailable")
        fn = mgr.async_register_scanner
        sig = inspect.signature(fn)
        if "connection_slots" in sig.parameters:
            unreg = fn(scanner, connection_slots=connection_slots)
        else:
            unreg = fn(scanner)

    unsetup: Callable[[], None] | None = None
    if hasattr(scanner, "async_setup"):
        try:
            unsetup = scanner.async_setup()
        except Exception:
            unreg()
            raise

    def _cleanup() -> None:
        try:
            unreg()
        finally:
            if unsetup is not None:
                unsetup()

    return _cleanup
