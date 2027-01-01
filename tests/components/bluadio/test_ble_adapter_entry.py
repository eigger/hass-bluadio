"""The proxy adapter is listed on Home Assistant's own Bluetooth page."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import SelectSelector
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.ble_scanner import scanner_source
from custom_components.bluadio.registry import find_device

from .test_ble_scanner import V1, _ble_state, _empty_events

BID = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
OTHER = "bt-" + "0" * 24
SECOND = "second-bridge"


@pytest.fixture
def bluetooth(monkeypatch, request):
    """Home Assistant's real Bluetooth integration, without the system's D-Bus."""
    monkeypatch.setattr(
        "bluetooth_adapters.systems.linux.LinuxAdapters.history", {}, raising=True
    )
    monkeypatch.setattr(
        "bleak_retry_connector.bleak_manager.get_global_bluez_manager",
        AsyncMock(return_value=None),
        raising=False,
    )
    request.getfixturevalue("enable_bluetooth")


def serve(monkeypatch, states):
    """Answer each proxy from its own state. A proxy without one is offline."""

    async def request(self, method, path, body=None, **kwargs):
        if not (state := states.get(self.base.split("/")[2])):
            raise BridgeError("offline")
        if path == "ble/active-window":
            return {"active": True}
        if path == "ble/config":
            state["ble_proxy"]["enabled"] = body["enabled"]
            for adapter in state["ble_proxy"]["adapters"]:
                cfg = body["adapters"].get(adapter["adapter_id"], {})
                adapter["ble_enabled"] = body["enabled"] and cfg.get("role") == "dual"
                if "allow_all" in adapter:
                    mode = cfg.get("scan_mode", "active")
                    slots = cfg.get("max_slots", 1)
                    adapter.update(
                        requested_mode=mode,
                        scan_mode="passive" if mode == "auto" else mode,
                        slots_total=slots,
                        slots_free=slots,
                        connectable=cfg.get("connect_enabled", False),
                        allow_all=cfg.get("allow_all", False),
                    )
        if path == "state":
            return deepcopy(state)
        if path == "update":
            return deepcopy(V1["http"]["GET /v1/update"]["response"])
        return {}

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", _empty_events)
    monkeypatch.setattr(Client, "ble_events", _empty_events)


@pytest.fixture
def state(monkeypatch):
    state = _ble_state(BID)
    serve(monkeypatch, {"bridge": state})
    return state


@pytest.fixture
def two(monkeypatch):
    """Two proxies with one adapter each, by host name."""
    states = {"bridge": _ble_state(BID), "second": _ble_state(SECOND)}
    states["second"]["ble_proxy"]["adapters"][0]["adapter_id"] = OTHER
    serve(monkeypatch, states)
    return states


def options(*adapters, enabled=True):
    role = {"role": "dual", "scan_mode": "active", "connect_enabled": False}
    return {
        "ble_proxy": {
            BID: {"enabled": enabled, "adapters": {a: dict(role) for a in adapters}}
        }
    }


async def start(hass, *adapters):
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "test",
                }
            },
            "speakers": {},
            "scopes": {BID: ["control", "update"]},
        },
        options=options(*adapters),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def listed(hass, entry):
    return [
        e
        for e in hass.config_entries.async_entries("bluetooth")
        if e.data.get("source_config_entry_id") == entry.entry_id
    ]


async def test_adapter_is_listed_until_turned_off(hass, bluetooth, state):
    adapter = state["ble_proxy"]["adapters"][0]
    aid = adapter["adapter_id"]
    entry = await start(hass, aid)
    (shown,) = listed(hass, entry)
    assert shown.unique_id == scanner_source(BID, aid)
    assert shown.title == f"Bluadio {adapter['name']}"
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), shown.entry_id)
    assert device.via_device_id == find_device(entry.runtime_data, BID).id

    # A reload or an unreachable adapter keeps the same entry.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    adapter["available"] = False
    await entry.runtime_data.bridges[BID].async_refresh()
    await hass.async_block_till_done()
    assert not entry.runtime_data.ble._scanners
    assert [e.entry_id for e in listed(hass, entry)] == [shown.entry_id]

    hass.config_entries.async_update_entry(entry, options=options(aid, enabled=False))
    await hass.async_block_till_done()
    assert not listed(hass, entry)


async def test_removing_the_integration_removes_the_adapter(hass, bluetooth, state):
    entry = await start(hass, state["ble_proxy"]["adapters"][0]["adapter_id"])
    assert listed(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not listed(hass, entry)


async def test_two_adapters_do_not_take_the_entry_from_each_other(
    hass, bluetooth, state
):
    first = state["ble_proxy"]["adapters"][0]
    aid = first["adapter_id"]
    state["ble_proxy"]["adapters"].append({**first, "adapter_id": OTHER})
    entry = await start(hass, aid, OTHER)
    ble = entry.runtime_data.ble
    assert set(ble._scanners) == {(BID, aid), (BID, OTHER)}
    (shown,) = listed(hass, entry)
    assert shown.unique_id == scanner_source(BID, aid)

    # Reversed order after a reload does not matter either.
    state["ble_proxy"]["adapters"].reverse()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [e.unique_id for e in listed(hass, entry)] == [shown.unique_id]

    # The other one takes over once the listed adapter is turned off.
    first["ble_enabled"] = False
    hass.config_entries.async_update_entry(entry, options=options(OTHER))
    await hass.async_block_till_done()
    await entry.runtime_data.bridges[BID].async_refresh()
    await hass.async_block_till_done()
    assert [e.unique_id for e in listed(hass, entry)] == [scanner_source(BID, OTHER)]
    assert set(entry.runtime_data.ble._scanners) == {(BID, OTHER)}


async def test_settings_are_saved_while_the_proxy_is_off(hass, bluetooth, state):
    first = state["ble_proxy"]["adapters"][0]
    aid = first["adapter_id"]
    state["ble_proxy"]["adapters"].append(
        {**first, "adapter_id": OTHER, "name": "dongle"}
    )
    entry = await start(hass)
    hass.config_entries.async_update_entry(entry, options={})
    await hass.async_block_till_done()
    flows = hass.config_entries.options

    async def submit(flow, **values):
        base = {"role": "dual", "scan_mode": "active", "connect_enabled": True}
        return await flows.async_configure(flow["flow_id"], {**base, **values})

    flow = await flows.async_init(entry.entry_id)
    schema = flow["data_schema"].schema
    assert "approved_devices" not in schema
    assert schema["scan_mode"].config["options"] == ["auto", "active", "passive"]
    bad = await submit(flow, use_bluetooth_proxy=False, scan_mode="passive")
    assert bad["errors"] == {"scan_mode": "unsupported_passive"}
    second = await submit(
        flow, use_bluetooth_proxy=False, max_slots=3, scan_mode="auto"
    )
    assert second["step_id"] == "ble_adapter"
    assert second["description_placeholders"] == {"adapter": "dongle"}
    done = await submit(second, role="disabled", connect_enabled=False)
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    saved = entry.options["ble_proxy"][BID]
    assert saved["enabled"] is False
    assert saved["adapters"][aid]["role"] == "dual"
    assert saved["adapters"][aid]["allow_all"]
    assert saved["adapters"][aid]["max_slots"] == 3
    assert saved["adapters"][aid]["scan_mode"] == "auto"
    assert saved["adapters"][OTHER]["role"] == "disabled"
    assert not entry.runtime_data.ble._scanners
    assert not listed(hass, entry)


@pytest.mark.parametrize("language", ["en", "ko"])
async def test_every_setting_has_a_name(hass, bluetooth, state, language):
    entry = await start(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    texts = await async_get_translations(hass, language, "options", {"bluadio"})
    choices = await async_get_translations(hass, language, "selector", {"bluadio"})
    for field, kind in flow["data_schema"].schema.items():
        assert texts[f"component.bluadio.options.step.ble_proxy.data.{field}"]
        if isinstance(kind, SelectSelector):
            for option in kind.config["options"]:
                key = f"{kind.config['translation_key']}.options.{option}"
                assert choices[f"component.bluadio.selector.{key}"]


FORM = {"role": "dual", "scan_mode": "active", "connect_enabled": False}


async def test_audio_only_role_removes_the_adapter(hass, bluetooth, state):
    entry = await start(hass, state["ble_proxy"]["adapters"][0]["adapter_id"])
    assert listed(hass, entry)
    flows = hass.config_entries.options
    flow = await flows.async_init(entry.entry_id)
    assert flow["last_step"] is True
    done = await flows.async_configure(
        flow["flow_id"], {**FORM, "use_bluetooth_proxy": True, "role": "audio_only"}
    )
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["ble_proxy"][BID]["enabled"] is True
    assert not entry.runtime_data.ble._scanners
    assert not listed(hass, entry)


async def test_turning_off_needs_one_page(hass, bluetooth, state):
    """Other adapter pages must not keep BLE running."""
    first = state["ble_proxy"]["adapters"][0]
    aid = first["adapter_id"]
    state["ble_proxy"]["adapters"].append({**first, "adapter_id": OTHER})
    entry = await start(hass, aid, OTHER)
    approved = [{"address": "AA:BB:CC:DD:EE:77", "address_type": "public"}]
    saved = options(aid, OTHER)
    for adapter in saved["ble_proxy"][BID]["adapters"].values():
        adapter["approved_devices"] = approved
    hass.config_entries.async_update_entry(entry, options=saved)
    await hass.async_block_till_done()

    flows = hass.config_entries.options
    flow = await flows.async_init(entry.entry_id)
    assert flow["last_step"] is False
    done = await flows.async_configure(
        flow["flow_id"],
        {**FORM, "use_bluetooth_proxy": False},
    )
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    assert state["ble_proxy"]["enabled"] is False
    assert not entry.runtime_data.ble._scanners
    assert not listed(hass, entry)
    after = entry.options["ble_proxy"][BID]
    assert after["enabled"] is False
    for adapter in (aid, OTHER):
        assert after["adapters"][adapter]["role"] == "dual"
        assert after["adapters"][adapter]["approved_devices"] == approved


async def test_second_page_can_be_shown_again(hass, bluetooth, state):
    first = state["ble_proxy"]["adapters"][0]
    state["ble_proxy"]["adapters"].append(
        {**first, "adapter_id": OTHER, "name": "dongle"}
    )
    entry = await start(hass)
    flows = hass.config_entries.options
    flow = await flows.async_init(entry.entry_id)
    await flows.async_configure(flow["flow_id"], {**FORM, "use_bluetooth_proxy": True})
    again = await flows.async_configure(flow["flow_id"])
    assert again["step_id"] == "ble_adapter"
    assert again["description_placeholders"] == {"adapter": "dongle"}
    assert again["last_step"] is True


async def test_replaced_adapter_gives_way(hass, bluetooth, state):
    first = state["ble_proxy"]["adapters"][0]
    aid = first["adapter_id"]
    other = {**first, "adapter_id": OTHER}
    entry = await start(hass, aid, OTHER)
    bridge = entry.runtime_data.bridges[BID]

    async def report(*adapters):
        state["ble_proxy"]["adapters"] = list(adapters)
        for _ in range(2):
            await bridge.async_refresh()
            await hass.async_block_till_done()
        return [e.unique_id for e in listed(hass, entry)]

    # No adapter at all, as while BlueZ restarts, changes nothing.
    assert await report() == [scanner_source(BID, aid)]
    assert await report(first, other) == [scanner_source(BID, aid)]
    # Once the listed one is gone, the running one takes over and keeps the entry.
    assert await report(other) == [scanner_source(BID, OTHER)]
    assert await report(first, other) == [scanner_source(BID, OTHER)]


async def start_two(hass, states):
    """Both adapters on. The one of the first proxy is listed."""
    aid = states["bridge"]["ble_proxy"]["adapters"][0]["adapter_id"]
    opts = options(aid)
    opts["ble_proxy"][SECOND] = options(OTHER)["ble_proxy"][BID]
    proxy = {"fingerprint": "ab" * 32, "token": "test"}
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                BID: {"address": "https://bridge", **proxy},
                SECOND: {"address": "https://second", **proxy},
            },
            "speakers": {},
            "scopes": {b: ["control", "update"] for b in (BID, SECOND)},
        },
        options=opts,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ours = scanner_source(BID, aid)
    assert [e.unique_id for e in listed(hass, entry)] == [ours]
    return entry, ours


async def refresh(hass, entry):
    for _ in range(2):
        for bridge in entry.runtime_data.bridges.values():
            await bridge.async_refresh()
        await hass.async_block_till_done()
    return [e.unique_id for e in listed(hass, entry)]


async def test_silent_proxy_keeps_the_entry(hass, bluetooth, two):
    """An empty list or an offline proxy does not mean the adapter is gone."""
    entry, ours = await start_two(hass, two)
    state = two["bridge"]
    adapters = state["ble_proxy"]["adapters"]
    state["ble_proxy"]["adapters"] = []
    assert await refresh(hass, entry) == [ours]
    assert set(entry.runtime_data.ble._scanners) == {(SECOND, OTHER)}
    state["ble_proxy"]["adapters"] = adapters
    assert await refresh(hass, entry) == [ours]
    two["bridge"] = None
    assert await refresh(hass, entry) == [ours]
    assert set(entry.runtime_data.ble._scanners) == {(SECOND, OTHER)}


@pytest.mark.parametrize("other", ["running", "offline", "conflict"])
async def test_turned_off_adapter_is_unlisted(hass, bluetooth, two, monkeypatch, other):
    if other == "conflict":
        monkeypatch.setattr(
            "custom_components.bluadio.ble_manager.is_local_controller_conflict",
            lambda hass, aid, manager=None: aid == OTHER,
        )
    entry, ours = await start_two(hass, two)
    (before,) = listed(hass, entry)
    second = two["second"]
    if other == "offline":
        two["second"] = None
        assert await refresh(hass, entry) == [ours]

    flows = hass.config_entries.options
    flow = await flows.async_init(entry.entry_id)
    flow = await flows.async_configure(flow["flow_id"], {"bridge": BID})
    await flows.async_configure(flow["flow_id"], {**FORM, "use_bluetooth_proxy": False})
    await hass.async_block_till_done()
    theirs = scanner_source(SECOND, OTHER)
    if other == "running":
        # Moved rather than made anew, so that a custom name stays.
        assert await refresh(hass, entry) == [theirs]
        assert listed(hass, entry)[0].entry_id == before.entry_id
        return
    assert await refresh(hass, entry) == []
    if other == "offline":
        two["second"] = second
        assert await refresh(hass, entry) == [theirs]


@pytest.mark.parametrize("reload", [False, True])
async def test_swapping_adapters_at_once_keeps_an_entry(hass, bluetooth, state, reload):
    """The entry moves to the other adapter instead of being made anew."""
    first = state["ble_proxy"]["adapters"][0]
    state["ble_proxy"]["adapters"].append(
        {**first, "adapter_id": OTHER, "ble_enabled": False}
    )
    entry = await start(hass, first["adapter_id"])
    (before,) = listed(hass, entry)
    if reload:
        assert await hass.config_entries.async_unload(entry.entry_id)
        first["ble_enabled"] = False
        state["ble_proxy"]["adapters"][1]["ble_enabled"] = True
        hass.config_entries.async_update_entry(entry, options=options(OTHER))
        assert await hass.config_entries.async_setup(entry.entry_id)
    else:
        flows = hass.config_entries.options
        flow = await flows.async_init(entry.entry_id)
        page = {**FORM, "use_bluetooth_proxy": True, "role": "audio_only"}
        await flows.async_configure(flow["flow_id"], page)
        done = await flows.async_configure(flow["flow_id"], FORM)
        assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    assert await refresh(hass, entry) == [scanner_source(BID, OTHER)]
    assert listed(hass, entry)[0].entry_id == before.entry_id


async def test_public_api_clears_only_matching_source(hass, bluetooth):
    """Use HA's real Bluetooth API and let the other scanner rediscover."""
    from homeassistant.components import bluetooth as bt

    from custom_components.bluadio.ble_compat import (
        clear_source_history,
        register_remote_scanner,
        source_registered,
    )
    from custom_components.bluadio.ble_scanner import BluadioRemoteScanner

    def scanner(source):
        return BluadioRemoteScanner(
            source,
            "adapter",
            {"scan_mode": "active"},
            client_cls=object,
            can_connect_fn=lambda *_: True,
            connectable_override=True,
        )

    first, second = scanner("first"), scanner("second")
    unregister_first = register_remote_scanner(hass, first, connection_slots=1)
    unregister_second = register_remote_scanner(hass, second, connection_slots=1)
    address = "AA:BB:CC:DD:EE:01"
    payload = {"address": address, "connectable": True, "rssi": -40}
    try:
        assert source_registered(hass, first.source)
        first.on_advertisement(payload)
        assert bt.async_last_service_info(hass, address, True).source == first.source
        clear_source_history(hass, second.source, {address})
        assert bt.async_last_service_info(hass, address, True).source == first.source
        clear_source_history(hass, first.source, {address})
        assert bt.async_last_service_info(hass, address, True) is None
        second.on_advertisement(payload)
        assert bt.async_last_service_info(hass, address, True).source == second.source
    finally:
        unregister_second()
        unregister_first()


@pytest.mark.parametrize("other_source_wins", [False, True])
async def test_partial_approval_removal_does_not_restore_revoked_scanner(
    hass, bluetooth, state, monkeypatch, other_source_wins
):
    """HA must not restore a revoked scanner record after re-registration."""
    from homeassistant.components import bluetooth as bt

    from custom_components.bluadio.ble_compat import register_remote_scanner
    from custom_components.bluadio.ble_scanner import BluadioRemoteScanner

    adapter = state["ble_proxy"]["adapters"][0]
    adapter["connectable"] = True
    aid = adapter["adapter_id"]
    entry = await start(hass, aid)
    manager = entry.runtime_data.ble
    revoked, retained = "AA:BB:CC:DD:EE:10", "AA:BB:CC:DD:EE:11"
    approved = {(revoked, "public"), (retained, "public")}
    monkeypatch.setattr(manager, "_approved_set", lambda *_: frozenset(approved))
    manager._sync_scanners_from_state(BID, state["ble_proxy"])
    scanner = manager._scanners[(BID, aid)]
    payload = {"address": revoked, "connectable": True, "rssi": -60}
    other = BluadioRemoteScanner(
        "other",
        "adapter",
        {"scan_mode": "active"},
        client_cls=object,
        can_connect_fn=lambda *_: True,
        connectable_override=True,
    )
    unregister_other = register_remote_scanner(hass, other, connection_slots=1)
    try:
        if other_source_wins:
            other.on_advertisement({**payload, "rssi": -30})
        scanner.on_advertisement(payload)
        owner = bt.async_last_service_info(hass, revoked, True)
        assert owner.source == (other.source if other_source_wins else scanner.source)
        approved.remove((revoked, "public"))
        manager._sync_scanners_from_state(BID, state["ble_proxy"])
        assert manager._scanners[(BID, aid)] is not scanner
        devices = bt.async_scanner_devices_by_address(hass, revoked, True)
        assert scanner.source not in [d.scanner.source for d in devices]
        if other_source_wins:
            assert other.source in [d.scanner.source for d in devices]
    finally:
        unregister_other()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_all_devices_slots_and_auto_mode(hass, bluetooth, state):
    from habluetooth import BluetoothScanningMode

    adapter = state["ble_proxy"]["adapters"][0]
    adapter.update(allow_all=False, supported_scan_modes=["active", "passive"])
    aid = adapter["adapter_id"]
    entry = await start(hass, aid)
    manager = entry.runtime_data.ble
    flows = hass.config_entries.options
    initial = manager._scanners[BID, aid]
    assert len(initial.source) <= 17
    for slots in (3, 2):
        flow = await flows.async_init(entry.entry_id)
        result = await flows.async_configure(
            flow["flow_id"],
            {
                **FORM,
                "use_bluetooth_proxy": True,
                "connect_enabled": True,
                "max_slots": slots,
                "scan_mode": "auto",
            },
        )
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        scanner = manager._scanners[BID, aid]
        assert scanner is not initial
        assert scanner.connectable
        assert scanner.get_allocations().slots == slots
        assert manager.is_device_approved(BID, aid, "11:22:33:44:55:66", "random")
        assert scanner.requested_mode == BluetoothScanningMode.AUTO
        assert scanner.current_mode == BluetoothScanningMode.PASSIVE
        initial = scanner
    assert await scanner.async_request_active_window(2)
    assert scanner.current_mode == BluetoothScanningMode.ACTIVE
    await hass.config_entries.async_unload(entry.entry_id)


async def test_legacy_adapter_kept_offline_and_old_service_warns(
    hass, bluetooth, state
):
    adapter = state["ble_proxy"]["adapters"][0]
    aid = adapter["adapter_id"]
    entry = await start(hass, aid)
    (shown,) = listed(hass, entry)
    flows = hass.config_entries.options
    flow = await flows.async_init(entry.entry_id)
    result = await flows.async_configure(
        flow["flow_id"], {**FORM, "use_bluetooth_proxy": True, "connect_enabled": True}
    )
    assert result["errors"] == {"base": "update_ble_service"}
    hass.config_entries.async_update_entry(shown, unique_id=f"bluadio:{BID}:{aid}")
    adapter["available"] = False
    await entry.runtime_data.bridges[BID].async_refresh()
    await hass.async_block_till_done()
    assert [e.entry_id for e in listed(hass, entry)] == [shown.entry_id]
    adapter["available"] = True
    await entry.runtime_data.bridges[BID].async_refresh()
    await hass.async_block_till_done()
    (again,) = listed(hass, entry)
    assert again.entry_id == shown.entry_id
    assert again.unique_id == scanner_source(BID, aid)
