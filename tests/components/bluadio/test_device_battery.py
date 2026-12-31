"""Battery values come only from approved, connection-scoped reports."""

from copy import deepcopy

from homeassistant.const import PERCENTAGE
from homeassistant.helpers import entity_registry as er

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_battery_lifecycle_and_epoch(hass, old, contract):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "battery"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["speaker_id"] = SID
    device["battery"]["percentage"] = 0
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": SID,
    }
    stream = rt.device_streams[old.bid]
    event = {
        "stream_id": "stream",
        "sequence": 1,
        "device_id": None,
        "type": "device.snapshot",
        "data": {"devices": [device]},
    }
    assert await stream.process(event)
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    eid = entities.async_get_entity_id("sensor", "bluadio", key + "-battery")
    assert eid and hass.states.get(eid).state == "0"
    assert hass.states.get(eid).attributes["unit_of_measurement"] == PERCENTAGE
    assert entities.async_get(eid).device_id == old.device.id
    epoch = device["connection_epoch"]
    update = {
        "stream_id": "stream",
        "sequence": 2,
        "device_id": device["device_id"],
        "type": "battery.changed",
        "data": {"connection_epoch": "old", "available": True, "percentage": 85},
    }
    assert await stream.process(update)
    assert hass.states.get(eid).state == "0"
    update["sequence"] = 3
    update["data"] = {"connection_epoch": epoch, "available": True, "percentage": 100}
    assert await stream.process(update)
    assert hass.states.get(eid).state == "100"
    update["sequence"] = 4
    update["data"] = {"connection_epoch": epoch, "available": False, "percentage": None}
    assert await stream.process(update)
    assert hass.states.get(eid).state == "unavailable"
    # An unattributed disconnect invalidation must not clear a later connection's 0%.
    stream.invalidate()
    device["connection_epoch"] = "new"
    device["battery"] = {"connection_epoch": "new", "available": True, "percentage": 0}
    event["stream_id"] = "next"
    assert await stream.process(event)
    assert hass.states.get(eid).state == "0"
    update.update(stream_id="next", sequence=2)
    update["data"] = {"connection_epoch": None, "available": False, "percentage": None}
    assert not await stream.process(update)
    assert hass.states.get(eid).state == "0"
    stream.invalidate()
    assert hass.states.get(eid).state == "unavailable"
    device["connected"] = False
    stream.snapshot({"devices": [device]})
    assert hass.states.get(eid).state == "unavailable"
    device["connected"] = True
    stream.snapshot({"devices": [device]})
    assert hass.states.get(eid).state == "0"
    device["enabled_features"] = []
    stream.snapshot({"devices": [device]})
    assert hass.states.get(eid).state == "unavailable"
    assert not any(
        method == "POST" and (path.endswith("/connect") or path == "devices")
        for method, path in old.peer.calls
    )


async def test_unsupported_or_unapproved_device_has_no_battery_entity(
    hass, old, contract
):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "battery"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["capabilities"] = ["audio_output"]
    device["enabled_features"] = []
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": None,
    }
    stream = rt.device_streams[old.bid]
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    assert not entities.async_get_entity_id("sensor", "bluadio", key + "-battery")
    device["capabilities"] = None
    device["enabled_features"] = None
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    assert not entities.async_get_entity_id("sensor", "bluadio", key + "-battery")
    device["capabilities"] = ["audio_output", "battery"]
    device["enabled_features"] = []
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    assert not entities.async_get_entity_id("sensor", "bluadio", key + "-battery")
    device["enabled_features"] = ["battery"]
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    assert entities.async_get_entity_id("sensor", "bluadio", key + "-battery")
