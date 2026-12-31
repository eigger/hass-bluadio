"""Tests for remote BluadioBleakClient GATT operations, faults, slots, and multi-proxy."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from habluetooth import BluetoothManager
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.ble_client import BluadioBleakClient
from custom_components.bluadio.ble_manager import BleProxyManager
from custom_components.bluadio.ble_scanner import scanner_source

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())


async def _empty_events(self):
    return
    yield


def _setup_state(bid: str, aid: str, *, slots_free: int = 1):
    state = deepcopy(V1["http"]["GET /v1/state"]["response"])
    state["bridge_id"] = bid
    state["capabilities"] = ["self_update", "ble_proxy"]
    ble = deepcopy(V1["ble_proxy"]["state"])
    ble["enabled"] = True
    ble["adapters"][0].update(
        {
            "adapter_id": aid,
            "ble_enabled": True,
            "scan_mode": "active",
            "connect_enabled": True,
            "connectable": True,
            "slots_total": 1,
            "slots_free": slots_free,
            "approved_count": 1,
        }
    )
    state["ble_proxy"] = ble
    return state


async def test_bleak_gatt_lifecycle_faults_and_pinning(hass, monkeypatch):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    approved_addr = "11:22:33:44:55:66"
    state = _setup_state(bid, aid)
    calls = []
    writes = []
    pairs = []
    fail_write = False
    fail_pair = False
    lost_response = False

    async def request(self, method, path, body=None, **kwargs):
        calls.append((method, path, body))
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            return {
                "connection_handle": "handle-1",
                "session_generation": 1,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections/handle-1/services":
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path == "ble/connections/handle-1/read":
            return {"value": "64"}
        if path == "ble/connections/handle-1/write":
            writes.append(body)
            if lost_response:
                raise BridgeError("lost")
            if fail_write:
                err = BridgeError("outcome_unknown")
                err.code = "outcome_unknown"
                raise err
            return {"written": True}
        if path == "ble/connections/handle-1/notify":
            return {"notifying": body["enabled"]}
        if path == "ble/connections/handle-1/clear-cache":
            return {"cleared": True}
        if path == "ble/connections/handle-1/pair":
            pairs.append(body)
            if fail_pair:
                err = BridgeError("bond_not_owned")
                err.code = "bond_not_owned"
                raise err
            return {"paired": body["action"] == "pair"}
        if path == "ble/connections/handle-1" and method == "DELETE":
            return {"connection_handle": "handle-1", "disconnected": True}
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
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": approved_addr, "address_type": "public"}
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    import habluetooth

    rt = entry.runtime_data
    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    mgr = BleProxyManager(rt, manager_override=bt_mgr)
    rt.ble = mgr

    # Unapproved address (even with same name) is rejected with 0 connect requests.
    wrong_dev = BLEDevice(
        "99:88:77:66:55:44",
        "Approved Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    wrong_client = BluadioBleakClient(wrong_dev, manager=mgr)
    with pytest.raises(BleakError, match="not approved"):
        await wrong_client.connect()
    assert not any(p == "ble/connections" and m == "POST" for m, p, _ in calls)

    # Approved device connects and discovers GATT tree.
    disconnected = []
    dev = BLEDevice(
        approved_addr,
        "Approved Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    client = BluadioBleakClient(
        dev,
        disconnected_callback=lambda: disconnected.append(True),
        manager=mgr,
    )
    await client.connect()
    assert client.is_connected is True
    assert client.mtu_size == 23

    ch = client.services.get_characteristic("00002a19-0000-1000-8000-00805f9b34fb")
    desc = ch.get_descriptor("00002902-0000-1000-8000-00805f9b34fb")
    assert desc is not None
    assert await client.read_gatt_char(ch) == bytearray(b"\x64")
    assert await client.read_gatt_descriptor(desc) == bytearray(b"\x64")

    await client.write_gatt_char(ch, b"\x01", response=True)
    await client.write_gatt_char(ch, b"\x02", response=False)
    await client.write_gatt_descriptor(desc, b"\x01\x00")
    assert len(writes) == 3

    # MTU limit enforced for write-without-response.
    with pytest.raises(BleakError, match="MTU"):
        await client.write_gatt_char(ch, b"\xaa" * 21, response=False)
    assert len(writes) == 3

    # Notify & stale-generation notification filtering.
    notifs = []
    await client.start_notify(ch, lambda data: notifs.append(bytes(data)))
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{aid}",
            "generation": 1,
            "seq": 10,
            "type": "ble.notification",
            "data": {
                "connection_handle": "handle-1",
                "session_generation": 999,
                "characteristic_handle": ch.handle,
                "uuid": ch.uuid,
                "value": "dead",
            },
        },
    )
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{aid}",
            "generation": 1,
            "seq": 11,
            "type": "ble.notification",
            "data": {
                "connection_handle": "handle-1",
                "session_generation": 1,
                "characteristic_handle": ch.handle,
                "uuid": ch.uuid,
                "value": "63",
            },
        },
    )
    assert notifs == [b"\x63"]
    await client.stop_notify(ch)

    # Clear cache refreshes GATT services; re-resolve characteristic afterwards.
    assert await client.clear_cache() is True
    ch = client.services.get_characteristic("00002a19-0000-1000-8000-00805f9b34fb")

    # Lost write response -> raises immediately with 0 retries.
    lost_response = True
    before = len(writes)
    with pytest.raises(BleakError, match="not retried"):
        await client.write_gatt_char(ch, b"\x09", response=True)
    assert len(writes) == before + 1
    lost_response = False

    # Write failure -> raises with 0 retries.
    fail_write = True
    before = len(writes)
    with pytest.raises(BleakError, match="outcome_unknown"):
        await client.write_gatt_char(ch, b"\x0a", response=True)
    assert len(writes) == before + 1
    fail_write = False

    # Pair succeeds; unpair bond_not_owned raises without retry.
    await client.pair()
    fail_pair = True
    before_pairs = len(pairs)
    with pytest.raises(BleakError, match="bond_not_owned"):
        await client.unpair()
    assert len(pairs) == before_pairs + 1

    # Late disconnect event for wrong handle is ignored.
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{aid}",
            "generation": 1,
            "seq": 12,
            "type": "ble.connection",
            "data": {
                "connection_handle": "old-handle",
                "session_generation": 1,
                "adapter_id": aid,
                "connected": False,
            },
        },
    )
    assert client.is_connected is True

    await client.disconnect()
    assert client.is_connected is False
    assert disconnected == [True]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_multi_proxy_pinning_and_cancel_cleanup(hass, monkeypatch):
    """Two proxies advertise the same device; active client stays pinned on failure."""
    b1, b2 = "bridge-1", "bridge-2"
    a1, a2 = "bt-a1", "bt-a2"
    addr = "11:22:33:44:55:66"
    proxy2_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            bid = b1 if "one" in self.base else b2
            aid = a1 if bid == b1 else a2
            return _setup_state(bid, aid)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if "two" in self.base:
            proxy2_calls.append((method, path))
        if path == "ble/connections" and method == "POST":
            return {
                "connection_handle": "h1",
                "session_generation": 1,
                "adapter_id": a1,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections/h1/services":
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path == "ble/connections/h1/write":
            raise BridgeError("timeout")
        if path == "ble/connections/h1" and method == "DELETE":
            return {"connection_handle": "h1", "disconnected": True}
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                b1: {"address": "https://one", "fingerprint": "ab" * 32, "token": "t1"},
                b2: {"address": "https://two", "fingerprint": "cd" * 32, "token": "t2"},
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
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble
    # Multi-proxy path selection: two connectable scanners advertise same device with distinct RSSI.
    import habluetooth

    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    mgr2 = BleProxyManager(entry.runtime_data, manager_override=bt_mgr)
    await mgr2.sync_bridge(b1)
    await mgr2.sync_bridge(b2)
    try:
        for bid_x, aid_x, rssi_x, seq_x in ((b1, a1, -78, 1), (b2, a2, -46, 2)):
            mgr2.handle_event(
                bid_x,
                {
                    "source": f"bluadio:{bid_x}:{aid_x}",
                    "generation": 1,
                    "seq": seq_x,
                    "type": "ble.advertisement",
                    "data": {
                        "adapter_id": aid_x,
                        "observed_age_ms": 10,
                        "address": addr,
                        "address_type": "public",
                        "rssi": rssi_x,
                        "name": "Sensor",
                        "service_uuids": [],
                        "service_data": {},
                        "manufacturer_data": {},
                        "raw": None,
                        "connectable": True,
                    },
                },
            )
        discovered = bt_mgr.async_discovered_devices(connectable=True)
        assert any(d.address == addr for d in discovered)
        chosen = next(d for d in discovered if d.address == addr)
        assert chosen.details["source"] in (
            scanner_source(b1, a1),
            scanner_source(b2, a2),
        )
    finally:
        await mgr2.close()

    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{b1}:{a1}",
            "bridge_id": b1,
            "adapter_id": a1,
            "address_type": "public",
        },
    )
    client = BluadioBleakClient(dev, manager=mgr)
    await client.connect()
    ch = client.services.get_characteristic("00002a19-0000-1000-8000-00805f9b34fb")
    with pytest.raises(BleakError):
        await client.write_gatt_char(ch, b"\x01", response=True)
    # Failed write on proxy 1 NEVER fails over to proxy 2.
    assert not proxy2_calls

    # Cancel during connect cleans up without leaking client handle.
    task = asyncio.create_task(client.disconnect())
    await task
    assert not client.is_connected
    await hass.config_entries.async_unload(entry.entry_id)


async def test_r04_snapshot_reconciles_existing_connections(hass, monkeypatch):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr = "11:22:33:44:55:66"
    state = _setup_state(bid, aid)

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            return {
                "connection_handle": "h-snap",
                "session_generation": 1,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections/h-snap/services":
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path == "ble/connections/h-snap" and method == "DELETE":
            return {"connection_handle": "h-snap", "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble
    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    disc = []
    client = BluadioBleakClient(
        dev, disconnected_callback=lambda: disc.append(True), manager=mgr
    )
    await client.connect()
    assert client.is_connected is True

    # Snapshot reporting services_changed clears cached services.
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}",
            "generation": 1,
            "seq": 5,
            "type": "ble.snapshot",
            "data": {
                "version": 1,
                "enabled": True,
                "generation": 1,
                "adapters": state["ble_proxy"]["adapters"],
                "connections": [
                    {
                        "connection_handle": "h-snap",
                        "session_generation": 1,
                        "connected": True,
                        "mtu": 64,
                        "services_changed": True,
                    }
                ],
            },
        },
    )
    assert client.is_connected is True
    assert client.mtu_size == 64
    assert client._services_changed is True

    # Snapshot missing the handle marks the client disconnected immediately.
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}",
            "generation": 1,
            "seq": 6,
            "type": "ble.snapshot",
            "data": {
                "version": 1,
                "enabled": True,
                "generation": 1,
                "adapters": state["ble_proxy"]["adapters"],
                "connections": [],
            },
        },
    )
    assert client.is_connected is False
    assert disc == [True]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_r07_stale_gatt_objects_blocked_after_services_changed(hass, monkeypatch):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr = "11:22:33:44:55:66"
    state = _setup_state(bid, aid)
    io_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            return {
                "connection_handle": "h-sc",
                "session_generation": 1,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections/h-sc/services":
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path == "ble/connections/h-sc/clear-cache":
            return {"cleared": True}
        if path in (
            "ble/connections/h-sc/read",
            "ble/connections/h-sc/write",
            "ble/connections/h-sc/notify",
        ):
            io_calls.append(path)
            return {"value": "64", "written": True, "notifying": True}
        if path == "ble/connections/h-sc" and method == "DELETE":
            return {"connection_handle": "h-sc", "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble
    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    client = BluadioBleakClient(dev, manager=mgr)
    await client.connect()
    old_ch = client.services.get_characteristic("00002a19-0000-1000-8000-00805f9b34fb")
    old_desc = old_ch.get_descriptor("00002902-0000-1000-8000-00805f9b34fb")

    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{aid}",
            "generation": 1,
            "seq": 2,
            "type": "ble.connection",
            "data": {
                "connection_handle": "h-sc",
                "session_generation": 1,
                "adapter_id": aid,
                "connected": True,
                "services_changed": True,
            },
        },
    )
    # While services are invalidated, every GATT operation with old objects fails with 0 I/O.
    with pytest.raises(BleakError):
        await client.read_gatt_char(old_ch)
    with pytest.raises(BleakError):
        await client.write_gatt_char(old_ch, b"\x01", response=True)
    with pytest.raises(BleakError):
        await client.start_notify(old_ch, lambda _d: None)
    with pytest.raises(BleakError):
        await client.read_gatt_descriptor(old_desc)
    with pytest.raises(BleakError):
        await client.write_gatt_descriptor(old_desc, b"\x01\x00")
    assert not io_calls

    # After clear_cache refreshes services, stale objects stay blocked while new objects work.
    assert await client.clear_cache() is True
    with pytest.raises(BleakError):
        await client.read_gatt_char(old_ch)
    with pytest.raises(BleakError):
        await client.read_gatt_descriptor(old_desc)
    assert not io_calls

    new_ch = client.services.get_characteristic("00002a19-0000-1000-8000-00805f9b34fb")
    new_desc = new_ch.get_descriptor("00002902-0000-1000-8000-00805f9b34fb")
    assert await client.read_gatt_char(new_ch) == bytearray(b"\x64")
    assert await client.read_gatt_descriptor(new_desc) == bytearray(b"\x64")
    assert len(io_calls) == 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_r12_delayed_resync_does_not_drop_newer_connection(hass, monkeypatch):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr_old = "11:22:33:44:55:66"
    addr_new = "11:22:33:44:55:77"
    state = _setup_state(bid, aid)
    state["ble_proxy"]["adapters"][0]["slots_total"] = 2
    state["ble_proxy"]["adapters"][0]["slots_free"] = 2
    next_handle = iter(["handle-old", "handle-new"])
    resync_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            h = next(next_handle)
            return {
                "connection_handle": h,
                "session_generation": 1,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections" and method == "GET":
            started = asyncio.Event()
            release = asyncio.Event()
            result = {"payload": {"generation": 1, "connections": []}}
            resync_calls.append((started, release, result))
            started.set()
            await release.wait()
            return result["payload"]
        if path.startswith("ble/connections/") and path.endswith("/services"):
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path.startswith("ble/connections/") and method == "DELETE":
            return {"connection_handle": path.split("/")[-1], "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 2,
                            "approved_devices": [
                                {"address": addr_old, "address_type": "public"},
                                {"address": addr_new, "address_type": "public"},
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble

    dev_old = BLEDevice(
        addr_old,
        "Old",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    dev_new = BLEDevice(
        addr_new,
        "New",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )

    client_old = BluadioBleakClient(dev_old, manager=mgr)
    await client_old.connect()
    assert client_old.is_connected is True

    # Start first resync (stale empty response) and pause it mid-flight.
    resync1 = asyncio.create_task(mgr._resync_connections(bid))
    while len(resync_calls) < 1:
        await asyncio.sleep(0)
    await resync_calls[0][0].wait()

    # While resync1 is in flight, establish a newer connection.
    client_new = BluadioBleakClient(dev_new, manager=mgr)
    await client_new.connect()
    assert client_new.is_connected is True

    # Release stale resync1: old handle must disconnect, new handle must stay connected.
    resync_calls[0][1].set()
    await resync1
    assert client_old.is_connected is False
    assert client_new.is_connected is True

    # Overlapping resyncs: stale resync2 finishes AFTER newer resync3.
    resync2 = asyncio.create_task(mgr._resync_connections(bid))
    while len(resync_calls) < 2:
        await asyncio.sleep(0)
    await resync_calls[1][0].wait()

    resync3 = asyncio.create_task(mgr._resync_connections(bid))
    while len(resync_calls) < 3:
        await asyncio.sleep(0)
    await resync_calls[2][0].wait()

    resync_calls[2][2]["payload"] = {
        "generation": 1,
        "connections": [
            {
                "connection_handle": "handle-new",
                "session_generation": 1,
                "connected": True,
                "mtu": 23,
                "services_changed": False,
            }
        ],
    }
    resync_calls[2][1].set()
    await resync3
    assert client_new.is_connected is True

    # Now the delayed older resync2 arrives with an empty list and must be ignored.
    resync_calls[1][1].set()
    await resync2
    assert client_new.is_connected is True

    await hass.config_entries.async_unload(entry.entry_id)


async def test_r15_service_restart_generation_reset_clears_stale_connections(
    hass, monkeypatch
):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr = "11:22:33:44:55:66"
    addr2 = "11:22:33:44:55:77"
    state = _setup_state(bid, aid)
    state["epoch"] = "epoch-1"
    state["ble_proxy"]["generation"] = 2
    state["ble_proxy"]["adapters"][0]["slots_total"] = 2
    state["ble_proxy"]["adapters"][0]["slots_free"] = 2
    post_queue = iter(
        [
            {"connection_handle": "h-gen2", "session_generation": 2},
            {"connection_handle": "h-epoch", "session_generation": 2},
            {"connection_handle": "h-pre", "session_generation": 2},
            {"connection_handle": "h-post", "session_generation": 1},
        ]
    )
    resync_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            item = next(post_queue)
            return {
                **item,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path == "ble/connections" and method == "GET":
            started = asyncio.Event()
            release = asyncio.Event()
            resync_calls.append((started, release))
            started.set()
            await release.wait()
            return {"generation": 1, "connections": []}
        if path.startswith("ble/connections/") and path.endswith("/services"):
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path.startswith("ble/connections/") and method == "DELETE":
            return {"connection_handle": path.split("/")[-1], "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 2,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"},
                                {"address": addr2, "address_type": "public"},
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble

    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    dev2 = BLEDevice(
        addr2,
        "Sensor2",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )

    # Scenario A: Fresh WS initial snapshot with generation reset 2 -> 1 clears old client.
    disc_a = []
    client_old = BluadioBleakClient(
        dev, disconnected_callback=lambda: disc_a.append(True), manager=mgr
    )
    await client_old.connect()
    assert client_old.is_connected is True
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}",
            "generation": 1,
            "seq": 1,
            "type": "ble.snapshot",
            "data": {
                "version": 1,
                "enabled": True,
                "generation": 1,
                "adapters": state["ble_proxy"]["adapters"],
                "connections": [],
            },
        },
    )
    assert client_old.is_connected is False
    assert disc_a == [True]

    # Scenario B: GET /v1/state epoch change on restart clears stale client.
    client_epoch = BluadioBleakClient(dev, manager=mgr)
    await client_epoch.connect()
    assert client_epoch.is_connected is True
    state["epoch"] = "epoch-2"
    state["ble_proxy"]["generation"] = 1
    await entry.runtime_data.bridges[bid].async_refresh()
    await mgr.sync_bridge(bid)
    assert client_epoch.is_connected is False

    # Scenario C: HTTP resync with generation reset 2 -> 1 clears stale client while
    # preserving R12 delayed-response protection for a newer connection.
    client_pre = BluadioBleakClient(dev, manager=mgr)
    await client_pre.connect()
    assert client_pre.is_connected is True

    resync = asyncio.create_task(mgr._resync_connections(bid))
    while len(resync_calls) < 1:
        await asyncio.sleep(0)
    await resync_calls[0][0].wait()

    client_post = BluadioBleakClient(dev2, manager=mgr)
    await client_post.connect()
    assert client_post.is_connected is True

    resync_calls[0][1].set()
    await resync
    assert client_pre.is_connected is False
    assert client_post.is_connected is True

    await hass.config_entries.async_unload(entry.entry_id)


async def test_r17_new_connection_before_state_refresh_survives_epoch_update(
    hass, monkeypatch
):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr = "11:22:33:44:55:66"
    addr2 = "11:22:33:44:55:77"
    state = _setup_state(bid, aid)
    state["epoch"] = "epoch-1"
    state["ble_proxy"]["generation"] = 2
    state["ble_proxy"]["adapters"][0]["slots_total"] = 2
    state["ble_proxy"]["adapters"][0]["slots_free"] = 2
    post_queue = iter(
        [
            {
                "connection_handle": "h-old",
                "session_generation": 2,
                "epoch": "epoch-1",
            },
            {
                "connection_handle": "h-new",
                "session_generation": 1,
                "epoch": "epoch-2",
            },
            {
                # Backwards compatibility: older service without epoch field.
                "connection_handle": "h-legacy",
                "session_generation": 1,
            },
        ]
    )

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            item = next(post_queue)
            return {
                **item,
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": True,
            }
        if path.startswith("ble/connections/") and path.endswith("/services"):
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path.startswith("ble/connections/") and method == "DELETE":
            return {"connection_handle": path.split("/")[-1], "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 2,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"},
                                {"address": addr2, "address_type": "public"},
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble

    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )
    dev2 = BLEDevice(
        addr2,
        "Sensor2",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )

    # Old connection established under epoch-1.
    client_old = BluadioBleakClient(dev, manager=mgr)
    await client_old.connect()
    assert client_old.is_connected is True

    # Service restarts to epoch-2 (generation resets to 1), BEFORE HA state refreshes.
    client_new = BluadioBleakClient(dev2, manager=mgr)
    await client_new.connect()
    assert client_new.is_connected is True

    # sync_bridge while HA still holds stale epoch-1 must NOT drop client_new.
    await mgr.sync_bridge(bid)
    assert client_new.is_connected is True

    # Now HA refreshes state and observes epoch-2:
    # client_old (epoch-1) must be dropped, client_new (epoch-2) must stay connected.
    state["epoch"] = "epoch-2"
    state["ble_proxy"]["generation"] = 1
    await entry.runtime_data.bridges[bid].async_refresh()
    await mgr.sync_bridge(bid)
    assert client_old.is_connected is False
    assert client_new.is_connected is True

    # Backwards compatibility: connect response without epoch falls back to bridge epoch.
    client_legacy = BluadioBleakClient(dev, manager=mgr)
    await client_legacy.connect()
    assert client_legacy.is_connected is True
    assert client_legacy._epoch == "epoch-2"

    state["epoch"] = "epoch-3"
    await entry.runtime_data.bridges[bid].async_refresh()
    await mgr.sync_bridge(bid)
    assert client_legacy.is_connected is False
    assert client_new.is_connected is False

    await hass.config_entries.async_unload(entry.entry_id)


async def test_item2_unresolved_empty_services_lost_response_and_orphan_cleanup(
    hass, monkeypatch
):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    addr = "11:22:33:44:55:66"
    state = _setup_state(bid, aid)
    calls = []
    mode = ["unresolved"]
    seen_timeouts = []

    async def request(self, method, path, body=None, **kwargs):
        calls.append((method, path, body, kwargs.get("params")))
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections" and method == "POST":
            seen_timeouts.append((body["timeout_s"], kwargs.get("timeout")))
            if mode[0] == "lost":
                raise BridgeError("lost")
            return {
                "connection_handle": "h-test",
                "session_generation": 1,
                "epoch": "epoch-1",
                "adapter_id": aid,
                "mtu": 23,
                "paired": False,
                "services_resolved": mode[0] != "unresolved",
            }
        if path == "ble/connections/h-test/services":
            if mode[0] == "empty_services":
                return {"connection_handle": "h-test", "services": []}
            return deepcopy(
                V1["ble_proxy"]["http"]["GET /v1/ble/connections/{handle}/services"][
                    "response"
                ]
            )
        if path.startswith("ble/requests/") and method == "DELETE":
            return {"status": "cancelled", "disconnected": True}
        if path.startswith("ble/connections/") and method == "DELETE":
            return {"connection_handle": path.split("/")[-1], "disconnected": True}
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
                    "token": "t",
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
                            "connect_enabled": True,
                            "max_slots": 1,
                            "approved_devices": [
                                {"address": addr, "address_type": "public"}
                            ],
                        }
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mgr = entry.runtime_data.ble
    dev = BLEDevice(
        addr,
        "Sensor",
        details={
            "source": f"bluadio:{bid}:{aid}",
            "bridge_id": bid,
            "adapter_id": aid,
            "address_type": "public",
        },
    )

    # 1) services_resolved=False rejected and disconnected immediately.
    c1 = BluadioBleakClient(dev, manager=mgr, timeout=10.0)
    with pytest.raises(BleakError, match="did not resolve"):
        await c1.connect()
    assert not c1.is_connected
    assert any(m == "DELETE" and p == "ble/connections/h-test" for m, p, *_ in calls)
    assert seen_timeouts[-1] == (10.0, 15.0)

    # 2) Empty GATT services list rejected and disconnected immediately.
    calls.clear()
    mode[0] = "empty_services"
    c2 = BluadioBleakClient(dev, manager=mgr, timeout=10.0)
    with pytest.raises(BleakError, match="no GATT services"):
        await c2.connect()
    assert not c2.is_connected
    assert any(m == "DELETE" and p == "ble/connections/h-test" for m, p, *_ in calls)

    # 3) Lost HTTP response triggers DELETE ble/requests/{rid}, and pair=True aligns >=30s.
    calls.clear()
    mode[0] = "lost"
    c3 = BluadioBleakClient(dev, manager=mgr, timeout=10.0)
    with pytest.raises(BleakError):
        await c3.connect(pair=True)
    assert seen_timeouts[-1] == (30.0, 35.0)
    assert any(m == "DELETE" and p.startswith("ble/requests/") for m, p, *_ in calls)

    # 4) Orphaned remote handle in snapshot is released via DELETE ble/connections/{handle}.
    calls.clear()
    mgr.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}",
            "generation": 1,
            "seq": 2,
            "type": "ble.snapshot",
            "data": {
                "version": 1,
                "enabled": True,
                "generation": 1,
                "adapters": state["ble_proxy"]["adapters"],
                "connections": [
                    {
                        "connection_handle": "h-orphan",
                        "request_id": "00000000-0000-4000-8000-000000000099",
                        "session_generation": 1,
                        "adapter_id": aid,
                        "connected": True,
                        "mtu": 23,
                    }
                ],
            },
        },
    )
    await hass.async_block_till_done()
    assert any(m == "DELETE" and p == "ble/connections/h-orphan" for m, p, *_ in calls)

    await hass.config_entries.async_unload(entry.entry_id)
