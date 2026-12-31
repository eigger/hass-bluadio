"""Contract for AVRCP event entities and stream ordering."""

from copy import deepcopy

from homeassistant.helpers import entity_registry as er

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_verified_events_modes_and_stream_recovery(hass, old, contract):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "avrcp"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        speaker_id=SID, input_attribution="verified", media_input_source="avrcp"
    )
    device["enabled_features"] = ["avrcp"]
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": SID,
    }
    rt.data.setdefault("avrcp_modes", {})[key] = "event"
    stream = rt.device_streams[old.bid]
    snapshot = {
        "stream_id": "stream",
        "sequence": 1,
        "device_id": None,
        "type": "device.snapshot",
        "data": {"devices": [device]},
    }
    assert await stream.process(snapshot)
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    eid = entities.async_get_entity_id("event", "bluadio", key + "-avrcp")
    assert eid and entities.async_get(eid).device_id == old.device.id
    command = {
        "stream_id": "stream",
        "sequence": 2,
        "device_id": device["device_id"],
        "type": "avrcp.command",
        "data": {
            "command": "pause",
            "connection_epoch": device["connection_epoch"],
            "input_attribution": "unknown",
        },
    }
    before = hass.states.get(eid).last_changed
    old.peer.calls.clear()
    assert await stream.process(command)
    assert hass.states.get(eid).last_changed == before
    command["sequence"] = 3
    command["data"]["input_attribution"] = "verified"
    assert await stream.process(command)
    assert hass.states.get(eid).attributes["event_type"] == "pause"
    after = hass.states.get(eid).state
    assert await stream.process(command)  # duplicate cannot fire again
    assert hass.states.get(eid).state == after
    assert not old.peer.calls
    command["sequence"] = 5
    assert not await stream.process(command)  # gap requires a fresh snapshot
    assert hass.states.get(eid).state == after
    stream.invalidate()
    snapshot["stream_id"] = "new"
    assert await stream.process(snapshot)
    command.update(stream_id="new", sequence=2)
    device["media_input_source"] = "hid"
    assert await stream.process(command)
    assert hass.states.get(eid).state == after
