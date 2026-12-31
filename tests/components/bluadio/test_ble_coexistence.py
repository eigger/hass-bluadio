"""Tests for BLE options flow, offline disable, runtime toggle, recovery, and privacy."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from habluetooth import BluetoothManager
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.ble_manager import BleProxyManager

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())


async def _empty_events(self):
    return
    yield


def _ble_state(bid: str, aid: str, *, enabled: bool = False):
    state = deepcopy(V1["http"]["GET /v1/state"]["response"])
    state["bridge_id"] = bid
    state["capabilities"] = ["self_update", "ble_proxy"]
    ble = deepcopy(V1["ble_proxy"]["state"])
    ble["enabled"] = enabled
    ble["adapters"][0].update(
        {
            "adapter_id": aid,
            "ble_enabled": enabled,
            "scan_mode": "active" if enabled else "none",
            "supported_scan_modes": ["active"],
            "connect_enabled": False,
            "connectable": False,
        }
    )
    state["ble_proxy"] = ble
    return state


async def test_options_flow_and_runtime_disable_offline_first(
    hass, monkeypatch, caplog
):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    approved = "11:22:33:44:55:66"
    put_calls = []
    online = [True]
    ble_enabled = [False]

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            if not online[0]:
                raise BridgeError("offline")
            return _ble_state(bid, aid, enabled=ble_enabled[0])
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/config" and method == "PUT":
            put_calls.append(deepcopy(body))
            ble_enabled[0] = bool(body["enabled"])
            return {"version": 1, "enabled": ble_enabled[0], "adapters": {}}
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
                    "token": "super-secret-token",
                }
            },
            "speakers": {},
            "scopes": {bid: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    import habluetooth

    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)

    # Open options flow: defaults to OFF, exposes experimental warning and only active scan mode.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] == "form"
    assert flow["step_id"] == "ble_proxy"
    assert "experimental" in flow["description_placeholders"]["compatibility"]

    # Invalid address rejected.
    bad = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "use_bluetooth_proxy": True,
            f"{aid}_role": "dual",
            f"{aid}_scan_mode": "active",
            f"{aid}_connect_enabled": True,
            f"{aid}_approved_devices": "not-a-mac",
        },
    )
    assert bad["type"] == "form"
    assert bad["errors"][f"{aid}_approved_devices"] == "invalid_address"

    # Valid enable succeeds and activates scanner without reloading entry.
    ok = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "use_bluetooth_proxy": True,
            f"{aid}_role": "dual",
            f"{aid}_scan_mode": "active",
            f"{aid}_connect_enabled": False,
            f"{aid}_approved_devices": approved,
        },
    )
    assert ok["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data is rt  # No reload; audio runtime preserved!
    assert put_calls[-1]["enabled"] is True
    assert f"bluadio:{bid}:{aid}" in bt_mgr._sources

    # Go offline and disable via options flow -> pending_disable saved, scanner removed.
    online[0] = False
    await rt.bridges[bid].async_refresh()
    flow2 = await hass.config_entries.options.async_init(entry.entry_id)
    off = await hass.config_entries.options.async_configure(
        flow2["flow_id"], {"use_bluetooth_proxy": False}
    )
    assert off["type"] == "create_entry"
    await hass.async_block_till_done()
    assert rt.ble.is_pending_disable(bid) is True
    assert f"bluadio:{bid}:{aid}" not in bt_mgr._sources
    assert rt.ble.diagnostics(bid)["status"] == "pending_disable"

    # Reconnect -> pending disable is pushed FIRST before any scanning restarts.
    put_calls.clear()
    online[0] = True
    await rt.bridges[bid].async_refresh()
    await hass.async_block_till_done()
    assert put_calls[0] == {"enabled": False, "adapters": {}}
    assert rt.ble.is_pending_disable(bid) is False
    assert f"bluadio:{bid}:{aid}" not in bt_mgr._sources
    assert rt.ble.diagnostics(bid)["status"] == "off"

    # Privacy check: sensor diagnostics and logs exclude raw address and token.
    diag_json = json.dumps(rt.ble.diagnostics(bid))
    assert approved not in diag_json
    assert "super-secret-token" not in diag_json
    assert approved not in caplog.text
    assert "super-secret-token" not in caplog.text

    await hass.config_entries.async_unload(entry.entry_id)


async def test_ble_dropped_and_dongle_removal_and_diagnose_privacy(hass, monkeypatch):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    state = _ble_state(bid, aid, enabled=True)

    async def request(self, method, path, body=None, **kwargs):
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
                    "token": "secret",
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
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    import habluetooth

    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(bid)
    source = f"bluadio:{bid}:{aid}"
    assert source in bt_mgr._sources

    # Dropped ad event reflected in diagnostics.
    rt.ble.handle_event(
        bid,
        {
            "source": source,
            "generation": 1,
            "seq": 1,
            "type": "ble.dropped",
            "data": {"adapter_id": aid, "dropped_advertisements": 12},
        },
    )
    assert rt.ble.diagnostics(bid)["dropped_advertisements"] == 12

    # Dongle removal event unregisters scanner and sets recovery hint.
    rt.ble.handle_event(
        bid,
        {
            "source": source,
            "generation": 1,
            "seq": 2,
            "type": "ble.error",
            "data": {"adapter_id": aid, "error_code": "adapter_unavailable"},
        },
    )
    assert source not in bt_mgr._sources
    diag = rt.ble.diagnostics(bid)
    assert diag["status"] == "error"
    assert diag["last_error"] == "adapter_unavailable"
    assert diag["recovery_hint"]
    assert "secret" not in json.dumps(diag)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_token_revocation_tears_down_ble_and_sets_recovery_hint(
    hass, monkeypatch
):
    """401 on /v1/ble/events unregisters scanner and surfaces unauthorized recovery hint."""
    import aiohttp

    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    state = _ble_state(bid, aid, enabled=True)

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    async def revoked_ble_events(self):
        raise aiohttp.WSServerHandshakeError(
            request_info=None, history=(), status=401, message="Unauthorized"
        )
        yield

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", revoked_ble_events)

    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                bid: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "revoked-token",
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
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    import habluetooth

    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(bid)
    await hass.async_block_till_done()

    diag = rt.ble.diagnostics(bid)
    assert diag["status"] == "error"
    assert diag["last_error"] == "unauthorized"
    assert "Re-enroll" in diag["recovery_hint"]
    assert f"bluadio:{bid}:{aid}" not in bt_mgr._sources
    assert "revoked-token" not in json.dumps(diag)
    await hass.config_entries.async_unload(entry.entry_id)


def test_r08_readme_descriptions_match_hass_standards():
    root = Path(__file__).resolve().parents[3]
    standards = json.loads((root / ".hass-standards.json").read_text())
    descriptions = standards["readme"]["descriptions"]
    for filename, lang in (("README.md", "en"), ("README.ko.md", "ko")):
        text = (root / filename).read_text()
        header = text.split("<!-- hass-standards:header:start -->", 1)[1].split(
            "<!-- hass-standards:header:end -->", 1
        )[0]
        assert descriptions[lang] in header


async def test_item4_and_item5_scan_failure_display_recovery_and_seq_guard(
    hass, monkeypatch
):
    """Per-adapter outcome_unknown stays visible across polls and preserves healthy adapter."""
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    a1 = "bt-adapter1"
    a2 = "bt-adapter2"
    state = _ble_state(bid, a1, enabled=True)
    second = deepcopy(state["ble_proxy"]["adapters"][0])
    second.update(
        {
            "adapter_id": a2,
            "ble_enabled": True,
            "scan_mode": "none",
            "error_code": "outcome_unknown",
        }
    )
    state["ble_proxy"]["adapters"].append(second)
    resync_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/connections":
            resync_calls.append(True)
            return {"generation": 1, "connections": []}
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
                        a1: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": False,
                            "max_slots": 1,
                            "approved_devices": [],
                        },
                        a2: {
                            "role": "dual",
                            "scan_mode": "active",
                            "connect_enabled": False,
                            "max_slots": 1,
                            "approved_devices": [],
                        },
                    },
                }
            }
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    import habluetooth

    bt_mgr = BluetoothManager()
    bt_mgr._loop = hass.loop
    habluetooth.set_manager(bt_mgr)
    rt = entry.runtime_data
    rt.ble = BleProxyManager(rt, manager_override=bt_mgr)
    await rt.ble.sync_bridge(bid)

    # Healthy adapter 1 stays registered; failing adapter 2 is NOT registered and error persists.
    assert f"bluadio:{bid}:{a1}" in bt_mgr._sources
    assert f"bluadio:{bid}:{a2}" not in bt_mgr._sources
    diag = rt.ble.diagnostics(bid)
    assert diag["last_error"] == "outcome_unknown"
    assert diag["adapter_errors"] == {a2: "outcome_unknown"}
    assert diag["recovery_hint"]

    # Routine poll must NOT wipe outcome_unknown.
    await rt.ble.sync_bridge(bid)
    diag2 = rt.ble.diagnostics(bid)
    assert diag2["last_error"] == "outcome_unknown"
    assert diag2["adapter_errors"] == {a2: "outcome_unknown"}

    # When ONLY failing adapter exists, status must be "error", never "scanning".
    state["ble_proxy"]["adapters"] = [second]
    await rt.bridges[bid].async_refresh()
    await rt.ble.sync_bridge(bid)
    diag_only = rt.ble.diagnostics(bid)
    assert diag_only["status"] == "error"
    assert diag_only["last_error"] == "outcome_unknown"
    assert f"bluadio:{bid}:{a1}" not in bt_mgr._sources
    assert f"bluadio:{bid}:{a2}" not in bt_mgr._sources

    # Recovery: once scan_mode="active" and error_code=None, status becomes scanning & error clears.
    second["scan_mode"] = "active"
    second["error_code"] = None
    await rt.bridges[bid].async_refresh()
    await rt.ble.sync_bridge(bid)
    diag_rec = rt.ble.diagnostics(bid)
    assert diag_rec["status"] == "scanning"
    assert diag_rec["last_error"] is None
    assert diag_rec["adapter_errors"] == {}
    assert f"bluadio:{bid}:{a2}" in bt_mgr._sources

    # Item 5: non-regressing seq cursor prevents backwards-seq ads from triggering resyncs.
    rt.ble.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}",
            "generation": 1,
            "seq": 0,
            "type": "ble.snapshot",
            "data": state["ble_proxy"],
        },
    )
    rt.ble.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{a2}",
            "generation": 1,
            "seq": 10,
            "type": "ble.notification",
            "data": {
                "connection_handle": "h1",
                "session_generation": 1,
                "characteristic_handle": 1,
                "uuid": "00002a19-0000-1000-8000-00805f9b34fb",
                "value": "01",
            },
        },
    )
    # Wait for any initial resync from seq jump 0 -> 10 to settle, then clear.
    await hass.async_block_till_done()
    resync_calls.clear()
    rt.ble.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{a2}",
            "generation": 1,
            "seq": 5,
            "type": "ble.advertisement",
            "data": {
                "adapter_id": a2,
                "observed_age_ms": 0,
                "address": "11:22:33:44:55:66",
                "address_type": "public",
                "rssi": -60,
                "name": "OldSeqAd",
            },
        },
    )
    rt.ble.handle_event(
        bid,
        {
            "source": f"bluadio:{bid}:{a2}",
            "generation": 1,
            "seq": 11,
            "type": "ble.notification",
            "data": {
                "connection_handle": "h1",
                "session_generation": 1,
                "characteristic_handle": 1,
                "uuid": "00002a19-0000-1000-8000-00805f9b34fb",
                "value": "02",
            },
        },
    )
    await hass.async_block_till_done()
    assert resync_calls == []

    await hass.config_entries.async_unload(entry.entry_id)


async def test_p1_05_pending_disable_preserved_on_401_and_unsupported(
    hass, monkeypatch
):
    bid = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
    aid = "bt-adapter1"
    state = _ble_state(bid, aid, enabled=True)
    mode = ["401"]
    put_calls = []

    async def request(self, method, path, body=None, **kwargs):
        if path == "state":
            s = deepcopy(state)
            if mode[0] == "unsupported":
                s["capabilities"] = ["self_update"]
                s.pop("ble_proxy", None)
            return s
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        if path == "ble/config" and method == "PUT":
            put_calls.append(deepcopy(body))
            if mode[0] == "401":
                err = BridgeError("unauthorized")
                err.status = 401
                raise err
            state["ble_proxy"]["enabled"] = bool(body["enabled"])
            return {"version": 1, "enabled": bool(body["enabled"]), "adapters": {}}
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
        options={"ble_proxy": {bid: {"enabled": False, "adapters": {}}}},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.ble._pending_disable_map()[bid] = True

    # 401 MUST NOT drop pending_disable.
    await rt.ble.sync_bridge(bid)
    assert rt.ble.is_pending_disable(bid) is True
    assert rt.ble.diagnostics(bid)["status"] == "error"
    assert rt.ble.diagnostics(bid)["last_error"] == "unauthorized"

    # Older service without ble_proxy MUST NOT drop pending_disable either.
    mode[0] = "unsupported"
    await rt.bridges[bid].async_refresh()
    await rt.ble.sync_bridge(bid)
    assert rt.ble.is_pending_disable(bid) is True
    assert rt.ble.diagnostics(bid)["status"] == "off"

    # Once auth & capability recover, pending disable is pushed FIRST and cleared on 2xx.
    put_calls.clear()
    mode[0] = "ok"
    await rt.bridges[bid].async_refresh()
    await hass.async_block_till_done()
    assert put_calls == [{"enabled": False, "adapters": {}}]
    assert rt.ble.is_pending_disable(bid) is False
    assert rt.ble.diagnostics(bid)["status"] == "off"

    await hass.config_entries.async_unload(entry.entry_id)
