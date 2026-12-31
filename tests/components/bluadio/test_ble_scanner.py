"""Tests for HA remote BLE scanner, capability negotiation, and advertisement flow."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from copy import deepcopy
from pathlib import Path

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from habluetooth import BluetoothManager, BluetoothScanningMode
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import Client
from custom_components.bluadio.ble_compat import is_local_controller_conflict
from custom_components.bluadio.ble_manager import BleProxyManager
from custom_components.bluadio.ble_scanner import scanner_source

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())


async def _empty_events(self):
    return
    yield


def _ble_state(bridge_id: str, *, connectable: bool = False, enabled: bool = True):
    state = deepcopy(V1["http"]["GET /v1/state"]["response"])
    state["bridge_id"] = bridge_id
    state["capabilities"] = ["self_update", "ble_proxy"]
    ble = deepcopy(V1["ble_proxy"]["state"])
    ble["enabled"] = enabled
    ble["adapters"][0].update(
        {
            "adapter_id": "bt-" + hashlib.sha256(b"AA:BB:CC:DD:EE:01").hexdigest()[:24],
            "ble_enabled": enabled,
            "scan_mode": "active" if enabled else "none",
            "connect_enabled": connectable,
            "connectable": connectable,
        }
    )
    state["ble_proxy"] = ble
    return state


async def test_default_off_and_older_service_audio_unaffected(
    hass, contract, monkeypatch
):
    """Existing/new installs default BLE off, and older proxies still load audio."""
    bid = contract["http"]["GET /v1/state"]["response"]["bridge_id"]
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                bid: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "test",
                }
            },
            "speakers": {},
            "scopes": {bid: ["control", "update"]},
        },
    )
    ble_ws_called = []

    async def ble_events(self):
        ble_ws_called.append(True)
        return
        yield

    monkeypatch.setattr(Client, "ble_events", ble_events)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert not ble_ws_called
    diag = entry.runtime_data.ble.diagnostics(bid)
    assert diag["status"] == "off"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_local_controller_conflict_prevents_duplicate_registration():
    mac = "AA:BB:CC:DD:EE:01"
    adapter_id = "bt-" + hashlib.sha256(mac.encode()).hexdigest()[:24]

    class FakeLocalScanner:
        source = mac
        adapter = mac

    class FakeManager:
        def async_current_scanners(self):
            return [FakeLocalScanner()]

    assert is_local_controller_conflict(None, adapter_id, manager=FakeManager()) is True
    other_id = "bt-" + hashlib.sha256(b"AA:BB:CC:DD:EE:99").hexdigest()[:24]
    assert is_local_controller_conflict(None, other_id, manager=FakeManager()) is False


async def test_bthome_and_ibeacon_flow_to_ha_manager_and_unload(hass, monkeypatch):
    """Ad-only scanner registers connectable=False and forwards BTHome + iBeacon ads."""
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    state = _ble_state(bid, connectable=False, enabled=True)
    aid = state["ble_proxy"]["adapters"][0]["adapter_id"]

    async def request(self, method, path, *args, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)

    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                bid: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "test",
                }
            },
            "speakers": {},
            "scopes": {bid: ["control", "update"]},
        },
        options={
            "ble_proxy": {
                bid: {
                    "enabled": True,
                    "adapters": {
                        aid: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": False,
                            "max_slots": 1,
                            "approved_devices": [],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)

    # Set up a real habluetooth BluetoothManager without touching host HCI.
    import habluetooth

    class RecordingManager(BluetoothManager):
        def _discover_service_info(self, service_info):
            received.append(
                (service_info.device, service_info.advertisement, service_info.source)
            )

    bt_mgr = RecordingManager()
    bt_mgr._loop = hass.loop
    prev_mgr = getattr(habluetooth, "_manager", None)
    habluetooth.set_manager(bt_mgr)
    received: list[tuple[BLEDevice, AdvertisementData, str]] = []

    def on_adv(device, advertisement):
        bleak_received.append((device, advertisement))

    bleak_received: list[tuple[BLEDevice, AdvertisementData]] = []
    unsub_cb = bt_mgr.async_register_bleak_callback(on_adv, {})

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(bid)
    try:
        source = scanner_source(bid, aid)
        assert source in bt_mgr._sources
        scanner = bt_mgr._sources[source]
        assert scanner.connectable is False
        assert scanner.current_mode == BluetoothScanningMode.ACTIVE

        # BTHome v2 advertisement.
        rt.ble.handle_event(
            bid,
            {
                "source": source,
                "generation": 1,
                "seq": 1,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": aid,
                    "observed_age_ms": 250,
                    "address": "11:22:33:44:55:66",
                    "address_type": "public",
                    "rssi": -58,
                    "name": "BTHome Temp",
                    "tx_power": 0,
                    "service_uuids": ["0000fcd2-0000-1000-8000-00805f9b34fb"],
                    "service_data": {
                        "0000fcd2-0000-1000-8000-00805f9b34fb": "4000010264"
                    },
                    "manufacturer_data": {},
                    "raw": None,
                    "connectable": False,
                },
            },
        )
        # iBeacon advertisement.
        ibeacon_hex = "0215" + "11" * 16 + "00010002c5"
        rt.ble.handle_event(
            bid,
            {
                "source": source,
                "generation": 1,
                "seq": 2,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": aid,
                    "observed_age_ms": 100,
                    "address": "22:33:44:55:66:77",
                    "address_type": "public",
                    "rssi": -62,
                    "name": None,
                    "tx_power": None,
                    "service_uuids": [],
                    "service_data": {},
                    "manufacturer_data": {"76": ibeacon_hex},
                    "raw": None,
                    "connectable": False,
                },
            },
        )

        # Verify advertisements reached HA Bluetooth consumer & excluded from connectable list.
        assert bt_mgr.async_scanner_count(connectable=False) >= 1
        assert len(bt_mgr.async_discovered_devices(connectable=False)) == 2
        assert len(bt_mgr.async_discovered_devices(connectable=True)) == 0
        bthome = next(r for r in received if r[0].address == "11:22:33:44:55:66")
        assert bthome[1].service_data[
            "0000fcd2-0000-1000-8000-00805f9b34fb"
        ] == bytes.fromhex("4000010264")
        assert bthome[0].details["source"] == source
        ibeacon = next(r for r in received if r[0].address == "22:33:44:55:66:77")
        assert ibeacon[1].manufacturer_data[0x004C] == bytes.fromhex(ibeacon_hex)
        assert scanner.last_advertisement_monotonic <= time.monotonic()

        # Flood 500 ads while an async audio request runs concurrently.
        done = asyncio.Event()

        async def audio_op():
            await asyncio.sleep(0)
            done.set()

        task = asyncio.create_task(audio_op())
        for i in range(500):
            rt.ble.handle_event(
                bid,
                {
                    "source": source,
                    "generation": 1,
                    "seq": 3 + i,
                    "type": "ble.advertisement",
                    "data": {
                        "adapter_id": aid,
                        "observed_age_ms": 0,
                        "address": "33:44:55:66:77:88",
                        "address_type": "public",
                        "rssi": -70,
                        "name": "Flood",
                        "service_uuids": [],
                        "service_data": {},
                        "manufacturer_data": {"76": f"{i:04x}"},
                        "raw": None,
                        "connectable": False,
                    },
                },
            )
        await asyncio.wait_for(task, 2)
        assert done.is_set()
    finally:
        unsub_cb()
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        habluetooth.set_manager(prev_mgr)

    # Zero duplicate or leaked scanners after unload.
    assert source not in bt_mgr._sources


async def test_item3_approved_only_connectable_and_best_path_selection(
    hass, monkeypatch
):
    """Unapproved addresses stay receive-only; real habluetooth chooses weaker approved path."""
    import habluetooth
    from habluetooth.wrappers import HaBleakClientWrapper

    b1 = "00000000-0000-4000-8000-000000000101"
    b2 = "00000000-0000-4000-8000-000000000102"
    a1 = "bt-adapter1"
    a2 = "bt-adapter2"
    shared_addr = "AA:BB:CC:11:22:33"
    random_addr = "AA:BB:CC:11:22:44"

    state1 = _ble_state(b1, connectable=True, enabled=True)
    state1["ble_proxy"]["adapters"][0]["adapter_id"] = a1
    state2 = _ble_state(b2, connectable=True, enabled=True)
    state2["ble_proxy"]["adapters"][0]["adapter_id"] = a2

    async def request(self, method, path, *args, **kwargs):
        if path == "state":
            return deepcopy(state1 if "bridge1" in self.base else state2)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)

    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                b1: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t1",
                },
                b2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t2",
                },
            },
            "speakers": {},
            "scopes": {b1: ["control", "update"], b2: ["control", "update"]},
        },
        options={
            "ble_proxy": {
                # Proxy 1: connectable enabled, but EMPTY approved_devices!
                b1: {
                    "enabled": True,
                    "adapters": {
                        a1: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [],
                        }
                    },
                },
                # Proxy 2: connectable enabled, ONLY (shared_addr, public) approved.
                b2: {
                    "enabled": True,
                    "adapters": {
                        a2: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": shared_addr, "address_type": "public"}
                            ],
                        }
                    },
                },
            }
        },
    )
    entry.add_to_hass(hass)
    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    prev_mgr = getattr(habluetooth, "_manager", None)
    habluetooth.set_manager(bt_mgr)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(b1)
    await rt.ble.sync_bridge(b2)
    try:
        assert rt.ble.can_connect(b1, a1) is False
        assert rt.ble.can_connect(b2, a2) is True

        # Stronger RSSI (-45) on unapproved Proxy 1; weaker RSSI (-75) on approved Proxy 2.
        rt.ble.handle_event(
            b1,
            {
                "source": f"bluadio:{b1}:{a1}",
                "generation": 1,
                "seq": 1,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": a1,
                    "observed_age_ms": 0,
                    "address": shared_addr,
                    "address_type": "public",
                    "rssi": -45,
                    "name": "DualPath",
                    "service_uuids": [],
                    "service_data": {},
                    "manufacturer_data": {},
                    "raw": None,
                    "connectable": True,
                },
            },
        )
        rt.ble.handle_event(
            b2,
            {
                "source": f"bluadio:{b2}:{a2}",
                "generation": 1,
                "seq": 1,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": a2,
                    "observed_age_ms": 0,
                    "address": shared_addr,
                    "address_type": "public",
                    "rssi": -75,
                    "name": "DualPath",
                    "service_uuids": [],
                    "service_data": {},
                    "manufacturer_data": {},
                    "raw": None,
                    "connectable": True,
                },
            },
        )
        # Wrong address type (random) on Proxy 2 must remain receive-only.
        rt.ble.handle_event(
            b2,
            {
                "source": f"bluadio:{b2}:{a2}",
                "generation": 1,
                "seq": 2,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": a2,
                    "observed_age_ms": 0,
                    "address": random_addr,
                    "address_type": "random",
                    "rssi": -50,
                    "name": "UnapprovedRandom",
                    "service_uuids": [],
                    "service_data": {},
                    "manufacturer_data": {},
                    "raw": None,
                    "connectable": True,
                },
            },
        )

        # Only approved (shared_addr, public) is connectable, and ONLY via Proxy 2.
        connectable_devs = bt_mgr.async_discovered_devices(connectable=True)
        assert [d.address for d in connectable_devs] == [shared_addr]
        best_dev = bt_mgr.async_ble_device_from_address(shared_addr, True)
        assert best_dev is not None
        assert best_dev.details["source"] == scanner_source(b2, a2)
        assert bt_mgr.async_ble_device_from_address(random_addr, True) is None
        assert bt_mgr.async_ble_device_from_address(random_addr, False) is not None

        wrapper = HaBleakClientWrapper(shared_addr)
        selected = wrapper._async_get_best_available_backend_and_device(bt_mgr)
        assert selected.scanner.source == scanner_source(b2, a2)

        # Unapproved-only empty approved_devices proxy keeps receive-only visibility.
        all_devs = {
            d.address for d in bt_mgr.async_discovered_devices(connectable=False)
        }
        assert {shared_addr, random_addr}.issubset(all_devs)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        habluetooth.set_manager(prev_mgr)
    assert scanner_source(b1, a1) not in bt_mgr._sources
    assert scanner_source(b2, a2) not in bt_mgr._sources
    assert scanner_source(b2, a2) + ":rx" not in bt_mgr._sources


async def test_p1_06_service_connectable_false_overrides_local_approval(
    hass, monkeypatch
):
    """If service reports connectable=False on an ad, HA keeps it receive-only."""
    import habluetooth
    from habluetooth.wrappers import HaBleakClientWrapper

    b1 = "00000000-0000-4000-8000-000000000201"
    b2 = "00000000-0000-4000-8000-000000000202"
    a1, a2 = "bt-a1", "bt-a2"
    addr = "AA:BB:CC:22:33:44"

    state1 = _ble_state(b1, connectable=True, enabled=True)
    state1["ble_proxy"]["adapters"][0]["adapter_id"] = a1
    state2 = _ble_state(b2, connectable=True, enabled=True)
    state2["ble_proxy"]["adapters"][0]["adapter_id"] = a2

    async def request(self, method, path, *args, **kwargs):
        if path == "state":
            return deepcopy(state1 if "bridge1" in self.base else state2)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)

    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                b1: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t1",
                },
                b2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t2",
                },
            },
            "speakers": {},
            "scopes": {b1: ["control", "update"], b2: ["control", "update"]},
        },
        options={
            "ble_proxy": {
                b1: {
                    "enabled": True,
                    "adapters": {
                        a1: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                },
                b2: {
                    "enabled": True,
                    "adapters": {
                        a2: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                },
            }
        },
    )
    entry.add_to_hass(hass)
    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    prev_mgr = getattr(habluetooth, "_manager", None)
    habluetooth.set_manager(bt_mgr)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(b1)
    await rt.ble.sync_bridge(b2)
    try:
        # Proxy 1 has stronger RSSI (-40) and HA local approval, BUT service ad says connectable=False!
        rt.ble.handle_event(
            b1,
            {
                "source": f"bluadio:{b1}:{a1}",
                "generation": 1,
                "seq": 1,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": a1,
                    "observed_age_ms": 0,
                    "address": addr,
                    "address_type": "public",
                    "rssi": -40,
                    "name": "Target",
                    "connectable": False,
                },
            },
        )
        # Proxy 2 has weaker RSSI (-75), HA local approval, AND service ad says connectable=True.
        rt.ble.handle_event(
            b2,
            {
                "source": f"bluadio:{b2}:{a2}",
                "generation": 1,
                "seq": 1,
                "type": "ble.advertisement",
                "data": {
                    "adapter_id": a2,
                    "observed_age_ms": 0,
                    "address": addr,
                    "address_type": "public",
                    "rssi": -75,
                    "name": "Target",
                    "connectable": True,
                },
            },
        )
        dev_conn = bt_mgr.async_ble_device_from_address(addr, True)
        assert dev_conn is not None
        assert dev_conn.details["source"] == scanner_source(b2, a2)
        wrapper = HaBleakClientWrapper(addr)
        selected = wrapper._async_get_best_available_backend_and_device(bt_mgr)
        assert selected.scanner.source == scanner_source(b2, a2)
        assert bt_mgr.async_ble_device_from_address(addr, False) is not None
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        habluetooth.set_manager(prev_mgr)


async def test_r25_connectable_true_to_false_invalidates_history_and_fails_over(
    hass, monkeypatch
) -> None:
    """R25: Revoking connectable=True invalidates stale connectable path immediately."""
    import habluetooth
    from habluetooth.wrappers import HaBleakClientWrapper

    b1 = "00000000-0000-4000-8000-000000000301"
    b2 = "00000000-0000-4000-8000-000000000302"
    a1, a2 = "bt-a1", "bt-a2"
    addr = "AA:BB:CC:DD:EE:25"

    state1 = _ble_state(b1, connectable=True, enabled=True)
    state1["ble_proxy"]["adapters"][0]["adapter_id"] = a1
    state2 = _ble_state(b2, connectable=True, enabled=True)
    state2["ble_proxy"]["adapters"][0]["adapter_id"] = a2

    async def request(self, method, path, *args, **kwargs):
        if path == "state":
            return deepcopy(state1 if "bridge1" in self.base else state2)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)

    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                b1: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t1",
                },
                b2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t2",
                },
            },
            "speakers": {},
            "scopes": {b1: ["control", "update"], b2: ["control", "update"]},
        },
        options={
            "ble_proxy": {
                b1: {
                    "enabled": True,
                    "adapters": {
                        a1: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                },
                b2: {
                    "enabled": True,
                    "adapters": {
                        a2: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                },
            }
        },
    )
    entry.add_to_hass(hass)
    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    prev_mgr = getattr(habluetooth, "_manager", None)
    habluetooth.set_manager(bt_mgr)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(b1)
    await rt.ble.sync_bridge(b2)
    try:

        def _ad(bid: str, aid: str, rssi: int, connectable: bool, seq: int) -> None:
            rt.ble.handle_event(
                bid,
                {
                    "source": f"bluadio:{bid}:{aid}",
                    "generation": 1,
                    "seq": seq,
                    "type": "ble.advertisement",
                    "data": {
                        "adapter_id": aid,
                        "observed_age_ms": 0,
                        "address": addr,
                        "address_type": "public",
                        "rssi": rssi,
                        "name": "Target",
                        "connectable": connectable,
                    },
                },
            )

        # Single proxy: True -> False -> True
        _ad(b1, a1, -40, True, 1)
        info = bt_mgr.async_last_service_info(addr, True)
        assert info is not None and info.source == scanner_source(b1, a1)
        assert len(bt_mgr.async_scanner_devices_by_address(addr, True)) == 1

        _ad(b1, a1, -40, False, 2)
        assert bt_mgr.async_last_service_info(addr, True) is None
        assert bt_mgr.async_scanner_devices_by_address(addr, True) == []
        rx_info = bt_mgr.async_last_service_info(addr, False)
        assert rx_info is not None and rx_info.source == scanner_source(b1, a1) + ":rx"

        _ad(b1, a1, -40, True, 3)
        info_restored = bt_mgr.async_last_service_info(addr, True)
        assert info_restored is not None and info_restored.source == scanner_source(
            b1, a1
        )

        # Two-proxy failover: Proxy 1 (-40) flips True -> False while Proxy 2 (-75) stays True.
        _ad(b2, a2, -75, True, 1)
        assert bt_mgr.async_last_service_info(addr, True).source == scanner_source(
            b1, a1
        )

        _ad(b1, a1, -40, False, 4)
        after = bt_mgr.async_last_service_info(addr, True)
        assert after is None
        # HA chooses a new path when the other proxy next advertises.
        _ad(b2, a2, -75, True, 2)
        after = bt_mgr.async_last_service_info(addr, True)
        assert after is not None and after.source == scanner_source(b2, a2)
        devs = bt_mgr.async_scanner_devices_by_address(addr, True)
        assert [d.scanner.source for d in devs] == [scanner_source(b2, a2)]
        dev_conn = bt_mgr.async_ble_device_from_address(addr, True)
        assert dev_conn is not None
        assert dev_conn.details["source"] == scanner_source(b2, a2)
        wrapper = HaBleakClientWrapper(addr)
        selected = wrapper._async_get_best_available_backend_and_device(bt_mgr)
        assert selected.scanner.source == scanner_source(b2, a2)

        # Temporary slot exhaustion does not drop approval; slot recovery restores can_connect().
        sc2 = rt.ble._scanners[(b2, a2)]
        sc2._slots_free = 0
        assert sc2.can_connect() is False
        _ad(b2, a2, -75, True, 3)
        sc2._slots_free = 1
        assert sc2.can_connect() is True
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        habluetooth.set_manager(prev_mgr)
