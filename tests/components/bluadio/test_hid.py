"""HID permissions, live event privacy, and media deduplication."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import DATA_INSTANCE

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.hid import HID_CONTROLS, HID_EVENT

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_approved_hid_switch_and_private_events(hass, old, contract, monkeypatch):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "avrcp", "hid_input"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        speaker_id=SID,
        capabilities=["battery", "avrcp", "hid_input"],
        enabled_features=["battery", "avrcp"],
        input_allowlist=[],
        media_input_source="avrcp",
        hid={"state": "connected", "subtype": "keyboard", "permission_state": "ok"},
    )
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": SID,
    }
    stream = rt.device_streams[old.bid]
    assert await stream.process(
        {
            "stream_id": "s",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    switch_id = registry.async_get_entity_id("switch", "bluadio", key + "-hid")
    assert switch_id and hass.states.get(switch_id).state == "off"
    assert not registry.async_get_entity_id("event", "bluadio", key + "-hid")
    calls = []

    async def request(method, path, body=None, **kwargs):
        if method == "GET":
            return deepcopy(device)
        assert method == "PUT" and path.endswith("/config")
        calls.append(deepcopy(body))
        device.update(
            config_revision=body["config_revision"],
            enabled_features=body["enabled_features"],
            input_allowlist=body.get("input_allowlist", device["input_allowlist"]),
        )
        stream.devices[device["device_id"]] = device
        return deepcopy(device)

    monkeypatch.setattr(bridge.client, "request", request)
    switch = hass.data["switch"].get_entity(switch_id)
    with pytest.raises(BridgeError) as exc:
        await switch.async_turn_on()
    assert exc.value.translation_key == "hid_select_controls"
    assert not calls
    approved = ["key_f1", "key_playpause", "rel_wheel", "abs_x", "btn_south"]
    other_id = "11111111-0000-4000-8000-000000000020"
    other_key = old.bid + "/" + other_id
    rt.data["bluetooth_devices"][other_key] = {
        **rt.data["bluetooth_devices"][key],
        "device_id": other_id,
    }
    stream.devices[other_id] = {**device, "device_id": other_id}
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (entry.entry_id, "audio"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "audio"
            ),
        },
    )
    options = next(iter(form["data_schema"].schema.values())).container
    assert options[key] != options[other_key]
    assert (
        device["device_id"][:8] in options[key] and other_id[:8] in options[other_key]
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    form = await flow.async_configure(form["flow_id"], {"next_step_id": "hid_controls"})
    assert form["description_placeholders"]["device"] == options[key]
    assert form["step_id"] == "hid_controls" and "controls" in str(form["data_schema"])
    done = await flow.async_configure(
        form["flow_id"],
        {"controls": approved},
    )
    assert done["reason"] == "settings_saved"
    assert rt.data["hid_controls"][key] == approved
    assert rt.data["hid_enabled"].get(key) is not True
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(switch_id).state == "on"
    assert (
        calls[-1]["input_allowlist"] == approved
        and "hid_input" in calls[-1]["enabled_features"]
    )
    event_id = registry.async_get_entity_id("event", "bluadio", key + "-hid")
    assert event_id and registry.async_get(event_id).device_id == old.device.id
    assert event_id.endswith("_input_event")
    entity = hass.data["event"].get_entity(event_id)
    assert entity.extra_restore_state_data is None
    assert {"event_type", "control", "value"} <= entity._unrecorded_attributes
    logs = []
    stop_logs = hass.bus.async_listen(
        "logbook_entry", lambda event: logs.append(event.data)
    )
    details = []
    unsub = hass.bus.async_listen(
        HID_EVENT, lambda event: details.append(dict(event.data))
    )
    payload = {
        "stream_id": "s",
        "sequence": 2,
        "device_id": device["device_id"],
        "type": "hid.input",
        "data": {
            "control": "key_f1",
            "action": "press",
            "value": None,
            "connection_epoch": device["connection_epoch"],
            "source": "hid",
        },
    }
    assert await stream.process(payload)
    await hass.async_block_till_done()
    assert hass.states.get(event_id).attributes["event_type"] == "press"
    assert (
        hass.states.get(event_id).attributes["control"] == "key_f1"
        and "value" not in hass.states.get(event_id).attributes
    )
    assert len(details) == 1 and details[0]["control"] == "key_f1"
    assert len(logs) == 1 and logs[0]["entity_id"] == event_id
    assert "F1" in logs[0]["message"]
    from homeassistant.helpers.restore_state import async_get as restore_data

    saved = next(
        item
        for item in restore_data(hass).async_get_stored_states()
        if item.state.entity_id == event_id
    )
    assert (
        saved.state.attributes["control"] == "key_f1"
        and "value" not in saved.state.attributes
    )
    assert saved.extra_data is None
    original_recorder = hass.data.get(DATA_INSTANCE)
    hass.data[DATA_INSTANCE] = SimpleNamespace(exclude_event_types=set())
    try:
        payload["sequence"] = 3
        payload["data"]["action"] = "release"
        assert await stream.process(payload)
        await hass.async_block_till_done()
        assert hass.states.get(event_id).attributes["event_type"] == "release"
        assert len(logs) == 1
        stop_logs()
        assert len(details) == 1  # Recorder would store detail, so do not publish it.
        hass.data[DATA_INSTANCE].exclude_event_types.add(HID_EVENT)
        payload["sequence"] = 4
        payload["data"].update(control="rel_wheel", action="scroll_up", value=1)
        assert await stream.process(payload)
        await hass.async_block_till_done()
        assert len(details) == 2 and details[-1]["value"] == 1
        assert hass.states.get(event_id).attributes["control"] == "rel_wheel"
        hass.data[DATA_INSTANCE].exclude_event_types.clear()
        device["hid"]["subtype"] = "mouse"
        device["pointer_interval_ms"] = 250
        controls = [*approved, "btn_left", "btn_right", "rel_motion"]
        device["input_allowlist"] = controls
        rt.data["hid_controls"][key] = controls
        for button in ("btn_left", "btn_right"):
            for action in ("press", "release"):
                payload["data"].update(control=button, action=action, value=None)
                await rt.hid.handle(old.bid, payload)
                attrs = hass.states.get(event_id).attributes
                assert attrs["control"] == button and attrs["event_type"] == action
                assert "value" not in attrs
        payload["data"].update(
            control="rel_motion", action="move", value={"dx": 3, "dy": -1}
        )
        await rt.hid.handle(old.bid, payload)
        attrs = hass.states.get(event_id).attributes
        assert attrs["control"] == "rel_motion" and attrs["value"] == {
            "dx": 3,
            "dy": -1,
        }
        device["hid"]["subtype"] = "keyboard"
        payload["data"].update(control="key_f1", action="release", value=None)
        await rt.hid.handle(old.bid, payload)
        assert hass.states.get(event_id).attributes["control"] == "key_f1"
        assert "value" not in hass.states.get(event_id).attributes
        for code in ("key_f1", "btn_south"):
            payload["data"].update(control=code, action="press")
            await rt.hid.handle(old.bid, payload)
            assert hass.states.get(event_id).attributes["control"] == code
        payload["data"].update(control="key_f1", action="release")
        await rt.hid.handle(old.bid, payload)
        assert hass.states.get(event_id).attributes["control"] == "key_f1"
        device["input_allowlist"] = []
        rt.device_changed()
        assert "control" not in hass.states.get(event_id).attributes
        device["input_allowlist"] = controls
        await rt.hid.handle(old.bid, payload)
        epoch = device["connection_epoch"]
        last_event = hass.states.get(event_id).state
        device["connected"] = False
        rt.device_changed()
        assert hass.states.get(event_id).state == last_event
        assert hass.states.get(event_id).attributes["control"] == "key_f1"
        device["connected"] = True
        device["connection_epoch"] = "new"
        rt.device_changed()
        assert hass.states.get(event_id).state == last_event
        assert hass.states.get(event_id).attributes["control"] == "key_f1"
        device["connected"] = False
        device["input_allowlist"] = []
        rt.device_changed()
        assert "control" not in hass.states.get(event_id).attributes
        device["input_allowlist"] = controls
        device["connected"] = True
        device["connection_epoch"] = epoch
        await rt.hid.handle(old.bid, payload)
        assert hass.states.get(event_id).attributes["control"] == "key_f1"
        rt.data["hid_controls"][key] = ["btn_left"]
        rt.device_changed()
        assert "control" not in hass.states.get(event_id).attributes
        # Exercise every supported code with a single approved input at a time.
        device["media_input_source"] = "hid"
        for code in HID_CONTROLS:
            rt.data["hid_controls"][key] = [code]
            device["input_allowlist"] = [code]
            action, value = "press", None
            if code == "rel_motion":
                device["hid"]["subtype"] = "mouse"
                action, value = "move", {"dx": 2, "dy": 1}
            elif code == "rel_wheel":
                device["hid"]["subtype"] = "mouse"
                action, value = "scroll_down", -1
            elif code.startswith("abs_"):
                device["hid"]["subtype"] = "gamepad"
                action, value = "axis", 0.25
            payload["data"].update(control=code, action=action, value=value)
            await rt.hid.handle(old.bid, payload)
            attrs = hass.states.get(event_id).attributes
            assert attrs["control"] == code and attrs["event_type"] == action
            assert attrs.get("value") == value
        device["media_input_source"] = "avrcp"
        device["hid"]["subtype"] = "keyboard"
        device["input_allowlist"] = controls
        rt.data["hid_controls"][key] = controls
        payload["data"]["value"] = None
        await hass.async_block_till_done()
        assert len(details) == 2
    finally:
        if original_recorder is None:
            hass.data.pop(DATA_INSTANCE, None)
        else:
            hass.data[DATA_INSTANCE] = original_recorder
    before = hass.states.get(event_id).state
    payload["sequence"] = 5
    payload["data"].update(control="key_a", action="press", value=None)
    assert await stream.process(payload)
    payload["sequence"] = 6
    payload["data"]["control"] = "key_playpause"  # AVRCP owns the media key.
    assert await stream.process(payload)
    payload["sequence"] = 7
    payload["data"].update(control="key_f1", connection_epoch="old")
    assert await stream.process(payload)
    await hass.async_block_till_done()
    assert hass.states.get(event_id).state == before and len(details) == 2
    import asyncio

    switch = hass.data["switch"].get_entity(switch_id)
    await rt.device_registrations.lock.acquire()
    revocation = asyncio.create_task(switch.async_turn_off())
    await asyncio.sleep(0)
    assert key in rt.hid.revoking
    payload["sequence"] = 8
    payload["data"].update(
        control="key_f1",
        action="press",
        value=None,
        connection_epoch=device["connection_epoch"],
    )
    assert await stream.process(payload)
    assert hass.states.get(event_id).state == before and len(details) == 2
    bridge.last_update_success = False
    stream.invalidate()
    rt.device_registrations.lock.release()
    await revocation
    assert rt.data["hid_enabled"][key] is False
    assert rt.data["device_disable"][key]["hid"] is True
    unsub()


async def test_media_source_dedup_and_gamepad_axis_validation():
    from unittest.mock import Mock

    from custom_components.bluadio.avrcp import AvrcpManager
    from custom_components.bluadio.hid import HidInputManager

    device = {
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "input_attribution": "verified",
        "media_input_source": "hid",
        "capabilities": ["hid_input", "avrcp"],
        "enabled_features": ["hid_input", "avrcp"],
        "input_allowlist": ["key_playpause", "abs_x"],
        "hid": {"state": "connected", "subtype": "gamepad"},
    }
    stream = SimpleNamespace(
        available=True, supported=lambda: True, stream_id="s", devices={"did": device}
    )
    bridge = SimpleNamespace(data={"capabilities": ["hid_input", "avrcp"]})
    record = {
        "bridge_id": "bid",
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
    }
    sessions = SimpleNamespace(
        closed=False,
        device_streams={"bid": stream},
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"bid/did": record},
            "hid_enabled": {"bid/did": True},
            "hid_controls": {"bid/did": ["key_playpause", "abs_x"]},
            "avrcp_modes": {"bid/did": "event"},
        },
    )
    hid, avrcp = HidInputManager(sessions), AvrcpManager(sessions)
    received, media = Mock(), Mock()
    hid.listeners["bid/did"] = received
    avrcp.listeners["bid/did"] = media
    event = {
        "stream_id": "s",
        "device_id": "did",
        "data": {
            "control": "key_playpause",
            "action": "press",
            "value": None,
            "connection_epoch": "epoch",
            "source": "hid",
        },
    }
    await hid.handle("bid", event)
    await avrcp.handle(
        "bid",
        {
            "stream_id": "s",
            "device_id": "did",
            "data": {
                "command": "play_pause",
                "connection_epoch": "epoch",
                "input_attribution": "verified",
            },
        },
    )
    received.assert_called_once_with("press", "key_playpause", None)
    media.assert_not_called()
    event["data"].update(control="abs_x", action="axis", value=0.5)
    await hid.handle("bid", event)
    received.assert_called_with("axis", "abs_x", 0.5)
    count = received.call_count
    for value in (True, float("nan"), 10**400, -2):
        event["data"]["value"] = value
        await hid.handle("bid", event)
    assert received.call_count == count
    device["hid"]["subtype"] = "mouse"
    device["pointer_interval_ms"] = 250
    event["data"].update(control="rel_motion", action="move", value={"dx": 4, "dy": -2})
    device["input_allowlist"].append("rel_motion")
    await hid.handle("bid", event)
    assert received.call_count == count
    sessions.data["hid_controls"]["bid/did"].append("rel_motion")
    await hid.handle("bid", event)
    received.assert_called_with("move", "rel_motion", {"dx": 4, "dy": -2})
    count = received.call_count
    for invalid in (
        {"dx": True, "dy": 2},
        {"dx": 1},
        {"dx": 0, "dy": 0},
        {"dx": 1, "dy": 0, "other": 2},
    ):
        event["data"]["value"] = invalid
        await hid.handle("bid", event)
    assert received.call_count == count
    event["data"].update(control="abs_x", action="axis")
    event["data"]["value"] = 0.5
    await hid.handle("bid", event)
    assert received.call_count == count


async def test_hid_revocation_joins_existing_inflight_cleanup(contract):
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["enabled_features"] = ["hid_input", "avrcp"]
    calls = []

    async def request(method, path, body=None):
        if method == "GET":
            return device
        calls.append(body)
        return {
            "device_id": device["device_id"],
            "config_revision": body["config_revision"],
        }

    client = SimpleNamespace(
        request=request,
        lookup=AsyncMock(return_value={"kind": "device_config", "status": "succeeded"}),
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "hid_input"],
            "scopes": ["control"],
        },
        client=client,
    )
    record = {
        "bridge_id": "bid",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    original = {
        "battery": True,
        "reconnect": False,
        "avrcp": False,
        "submitted": True,
        "request_id": "prior",
    }
    sessions = SimpleNamespace(
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"key": record},
            "device_disable": {"key": original},
            "hid_enabled": {"key": True},
        },
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.queue_disable("key", False, False, hid=True)
    assert sessions.data["hid_enabled"]["key"] is False
    assert sessions.data["device_disable"]["key"]["request_id"] == "prior"
    assert await manager.process_disable("key")
    assert sessions.data["device_disable"]["key"]["hid"] is True
    assert await manager.process_disable("key")
    assert calls[0]["enabled_features"] == ["avrcp"]
    assert not sessions.data["device_disable"]


async def test_stream_gap_never_replays_hid_input():
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceStream

    handler = AsyncMock()
    stream = DeviceStream(SimpleNamespace(bridge_id="bid"), Mock(), hid_handler=handler)
    assert await stream.process(
        {
            "stream_id": "s",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": []},
        }
    )
    assert not await stream.process(
        {
            "stream_id": "s",
            "sequence": 3,
            "type": "hid.input",
            "device_id": "did",
            "data": {},
        }
    )
    handler.assert_not_awaited()
    stream.invalidate()
    assert not await stream.process(
        {
            "stream_id": "s",
            "sequence": 1,
            "type": "hid.input",
            "device_id": "did",
            "data": {},
        }
    )
    handler.assert_not_awaited()


async def test_changed_allowlist_and_enable_fail_closed_on_lost_response(contract):
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        capabilities=["battery", "hid_input"],
        enabled_features=["battery", "hid_input"],
        input_allowlist=["key_f1", "key_a"],
    )

    async def request(method, path, body=None):
        if method == "GET":
            return device
        raise BridgeError("response lost")

    bridge = SimpleNamespace(
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "hid_input"],
            "scopes": ["control"],
        },
        client=SimpleNamespace(request=request),
    )
    record = {
        "bridge_id": "bid",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions = SimpleNamespace(
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"key": record},
            "hid_enabled": {"key": True},
            "hid_controls": {"key": ["key_f1", "key_a"]},
        },
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    with pytest.raises(BridgeError):
        await manager.configure(
            "key",
            device["config_revision"],
            True,
            False,
            hid_controls=["key_f1", "key_b"],
        )
    assert sessions.data["hid_controls"]["key"] == ["key_f1"]
    assert sessions.data["device_actions"]["key"]["action"] == "config"
    sessions.data["device_actions"].clear()
    with pytest.raises(BridgeError):
        await manager.configure(
            "key", device["config_revision"], True, False, hid_enabled=True
        )
    assert sessions.data["hid_enabled"]["key"] is False


async def test_failed_control_revocation_blocks_input_locally(contract):
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceRegistrations
    from custom_components.bluadio.hid import HidInputManager

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        capabilities=["battery", "hid_input"],
        enabled_features=["battery", "hid_input"],
        input_allowlist=["key_f1"],
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "hid_input"],
            "scopes": ["control"],
        },
        client=SimpleNamespace(request=AsyncMock(return_value=device)),
    )
    record = {
        "bridge_id": "bid",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions = SimpleNamespace(
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"key": record},
            "hid_enabled": {"key": True},
            "hid_controls": {"key": ["key_f1"]},
        },
        save=AsyncMock(side_effect=OSError),
        device_changed=Mock(),
    )
    sessions.hid = HidInputManager(sessions)
    with pytest.raises(OSError):
        await DeviceRegistrations(sessions).configure(
            "key", device["config_revision"], True, False, hid_controls=[]
        )
    assert "key" in sessions.hid.revoking


async def test_hid_disable_retries_rejected_cleanup_without_losing_flags(contract):
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["enabled_features"] = ["battery", "avrcp", "hid_input"]
    writes = []

    async def request(method, path, body=None):
        if method == "GET":
            return device
        writes.append(body)
        return {
            "device_id": device["device_id"],
            "config_revision": body["config_revision"],
        }

    bridge = SimpleNamespace(
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "hid_input"],
            "scopes": ["control"],
        },
        client=SimpleNamespace(request=request),
    )
    record = {
        "bridge_id": "bid",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    rejected = {
        "battery": True,
        "reconnect": True,
        "avrcp": True,
        "hid": False,
        "next_hid": True,
        "submitted": False,
        "request_id": "old",
        "rejected": "stale_revision",
    }
    sessions = SimpleNamespace(
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"key": record},
            "device_disable": {"key": rejected},
            "hid_enabled": {"key": True},
        },
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.queue_disable("key", False, False, hid=True)
    pending = sessions.data["device_disable"]["key"]
    assert sessions.data["hid_enabled"]["key"] is False
    assert (
        pending["battery"]
        and pending["reconnect"]
        and pending["avrcp"]
        and pending["hid"]
    )
    assert (
        pending["submitted"] is False
        and "request_id" not in pending
        and "rejected" not in pending
    )
    assert await manager.process_disable("key")
    assert writes[0]["request_id"] != "old"
    assert (
        writes[0]["enabled_features"] == [] and writes[0]["reconnect_policy"] == "off"
    )


async def test_hid_disable_keeps_uncertain_rejected_operation_blocked():
    from unittest.mock import AsyncMock, Mock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    original = {
        "battery": True,
        "reconnect": False,
        "avrcp": False,
        "submitted": True,
        "request_id": "uncertain",
        "rejected": "busy",
    }
    sessions = SimpleNamespace(
        data={
            "bluetooth_devices": {"key": {}},
            "device_disable": {"key": original},
            "hid_enabled": {"key": True},
        },
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.queue_disable("key", False, False, hid=True)
    pending = sessions.data["device_disable"]["key"]
    assert pending["submitted"] is True and pending["request_id"] == "uncertain"
    assert pending["rejected"] == "busy" and pending["next_hid"] is True
    assert sessions.data["hid_enabled"]["key"] is False


async def test_input_id_migration_preserves_custom_ids_and_conflicts(hass, old):
    from custom_components.bluadio.event import migrate_input_id

    registry = er.async_get(hass)

    def create(key, name):
        return registry.async_get_or_create(
            "event",
            "bluadio",
            key + "-hid",
            suggested_object_id=name,
            device_id=old.device.id,
        )

    original = create("first", "my_room_approved_input")
    custom = create("custom", "desk_shortcut")
    conflict = create("other", "my_room_input_event")
    migrate_input_id(hass, "first")
    assert registry.async_get(original.entity_id).id == original.id
    registry.async_remove(conflict.entity_id)
    migrate_input_id(hass, "first")
    migrate_input_id(hass, "custom")
    assert registry.async_get("event.my_room_input_event").id == original.id
    assert registry.async_get(custom.entity_id).id == custom.id
