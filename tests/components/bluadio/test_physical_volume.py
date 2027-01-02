"""Physical volume observations never alter the active playback gain."""

from copy import deepcopy
from unittest.mock import AsyncMock

from homeassistant.const import PERCENTAGE
from homeassistant.helpers import entity_registry as er

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_volume_and_mute_are_separate_from_player(
    hass, old, contract, monkeypatch
):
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
        speaker_id=SID,
        enabled_features=["avrcp"],
        input_attribution="verified",
        media_input_source="avrcp",
    )
    device["avrcp_volume"].update(
        volume=0.5, muted=False, available=True, write_enabled=True
    )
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
        "stream_id": "s",
        "sequence": 1,
        "type": "device.snapshot",
        "data": {"devices": [device]},
    }
    assert await stream.process(snapshot)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    volume_id = registry.async_get_entity_id(
        "sensor", "bluadio", key + "-physical-volume"
    )
    mute_id = registry.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-physical-mute"
    )
    assert volume_id and mute_id
    assert registry.async_get(volume_id).device_id == old.device.id
    assert hass.states.get(volume_id).state == "50.0"
    assert hass.states.get(volume_id).attributes["unit_of_measurement"] == PERCENTAGE
    assert hass.states.get(mute_id).state == "off"
    player = rt.players[SID]
    await player.async_set_volume_level(0.8)
    sent = AsyncMock()
    monkeypatch.setattr(rt, "command", sent)
    event = {
        "stream_id": "s",
        "sequence": 2,
        "device_id": device["device_id"],
        "type": "avrcp.volume_changed",
        "data": {
            "connection_epoch": device["connection_epoch"],
            "available": True,
            "volume": 0.5,
            "muted": True,
            "echo": False,
            "write_enabled": True,
        },
    }
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "50.0"
    assert hass.states.get(mute_id).state == "on"  # A mute-only change is visible.
    assert player.volume_level == 0.8
    sent.assert_not_awaited()
    event["sequence"] = 3
    del event["data"]["volume"]
    event["data"]["muted"] = False
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "50.0"
    assert hass.states.get(mute_id).state == "off"
    event["sequence"] = 4
    event["data"].update(volume=0.0, muted=False, echo=True)
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "0.0"
    assert hass.states.get(mute_id).state == "off"
    assert player.volume_level == 0.8
    sent.assert_not_awaited()
    event["sequence"] = 5
    event["data"].update(volume=1.0, muted=False)
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "100.0"
    rt.data["avrcp_modes"][key] = "off"
    rt.device_changed()
    assert hass.states.get(volume_id).state == "unavailable"
    assert hass.states.get(mute_id).state == "unavailable"
    rt.data["avrcp_modes"][key] = "event"
    rt.device_changed()
    assert hass.states.get(volume_id).state == "100.0"
    # An unconfirmed volume command does not block verified input or readings.
    import pytest

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.switch import PhysicalVolumeSync

    with monkeypatch.context() as patch:
        target = (
            rt.data["bluetooth_devices"][key],
            player,
            {"lease_id": "test"},
            device["avrcp_volume"],
        )
        patch.setattr("custom_components.bluadio.volume.sync_target", lambda *_: target)
        failed = AsyncMock(side_effect=BridgeError("unknown"))
        patch.setattr(rt, "command", failed)
        with pytest.raises(BridgeError):
            await PhysicalVolumeSync(rt, key).async_turn_on()
        failed.assert_awaited_once()
    assert rt.data["volume_sync"][key]["status"] == "pending"
    error_id = registry.async_get_entity_id("sensor", "bluadio", SID + "-last-error-at")
    assert hass.states.get(error_id).attributes["operation"] == "volume_sync"
    assert await stream.process(
        {
            "stream_id": "s",
            "sequence": 6,
            "type": "avrcp.command",
            "device_id": device["device_id"],
            "data": {
                "command": "next",
                "connection_epoch": device["connection_epoch"],
                "input_attribution": "verified",
            },
        }
    )
    event_id = registry.async_get_entity_id("event", "bluadio", key + "-avrcp")
    assert hass.states.get(event_id).attributes["event_type"] == "next"
    event["sequence"] = 7
    event["data"].update(volume=0.65)
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "65.0"
    event["sequence"] = 8
    event["data"].update(connection_epoch="old", volume=0.1, muted=True)
    assert await stream.process(event)
    assert hass.states.get(volume_id).state == "65.0"
    assert hass.states.get(mute_id).state == "off"
    event["sequence"] = 9
    event["data"].update(
        connection_epoch=None, volume=None, muted=None, available=False
    )
    assert not await stream.process(event)
    assert hass.states.get(volume_id).state == "65.0"
    stream.invalidate()
    assert hass.states.get(volume_id).state == "65.0"
    assert hass.states.get(mute_id).state == "off"
    from custom_components.bluadio.volume import physical_volume_state

    assert physical_volume_state(rt, key) is None
    sent.assert_not_awaited()

    async def finish_removal(_key):
        del rt.data["bluetooth_devices"][key]
        rt.device_changed()
        return True

    monkeypatch.setattr(rt.device_registrations, "process_remove", finish_removal)
    await rt.process_device_removal(key)
    await hass.async_block_till_done()
    assert not registry.async_get_entity_id(
        "sensor", "bluadio", key + "-physical-volume"
    )
    assert not registry.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-physical-mute"
    )
    assert registry.async_get(old.entity.entity_id)


def test_invalid_volume_values_are_not_observations():
    from custom_components.bluadio.volume import valid_volume

    assert all(valid_volume(value) for value in (0, 0.5, 1))
    assert not any(
        valid_volume(value)
        for value in (
            True,
            False,
            -0.1,
            1.1,
            float("nan"),
            float("inf"),
            10**400,
            None,
            "0.5",
        )
    )


async def test_no_volume_entities_without_support_or_approval(hass, old, contract):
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
    device.update(capabilities=["battery"], enabled_features=["battery"])
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": None,
    }
    rt.data.setdefault("avrcp_modes", {})[key] = "event"
    stream = rt.device_streams[old.bid]
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id(
        "sensor", "bluadio", key + "-physical-volume"
    )
    assert not registry.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-physical-mute"
    )
    device["capabilities"] = ["avrcp"]
    device["enabled_features"] = ["avrcp"]
    rt.data["avrcp_modes"][key] = "off"
    stream.snapshot({"devices": [device]})
    await hass.async_block_till_done()
    assert not registry.async_get_entity_id(
        "sensor", "bluadio", key + "-physical-volume"
    )


def test_identical_device_ids_on_two_proxies_keep_separate_volume():
    from types import SimpleNamespace

    from custom_components.bluadio.volume import physical_volume_state

    def stream(value):
        device = {
            "device_id": "did",
            "device_key": "key",
            "adapter_id": "adapter",
            "connected": True,
            "connection_epoch": "epoch",
            "capabilities": ["avrcp"],
            "enabled_features": ["avrcp"],
            "avrcp_volume": {
                "available": True,
                "connection_epoch": "epoch",
                "volume": value,
                "muted": False,
            },
        }
        return SimpleNamespace(
            available=True,
            supported=lambda: True,
            bridge=SimpleNamespace(data={"capabilities": ["avrcp"]}),
            devices={"did": device},
        )

    records = {
        bid + "/did": {
            "bridge_id": bid,
            "device_id": "did",
            "device_key": "key",
            "adapter_id": "adapter",
        }
        for bid in ("one", "two")
    }
    sessions = SimpleNamespace(
        data={
            "bluetooth_devices": records,
            "avrcp_modes": {"one/did": "event", "two/did": "event"},
        },
        device_streams={"one": stream(0.1), "two": stream(0.9)},
    )
    assert physical_volume_state(sessions, "one/did")["volume"] == 0.1
    assert physical_volume_state(sessions, "two/did")["volume"] == 0.9
    sessions.device_streams["one"].devices["did"]["avrcp_volume"]["volume"] = 0
    assert physical_volume_state(sessions, "two/did")["volume"] == 0.9


async def test_consent_and_recovery_lifecycle(hass, old, contract, monkeypatch):
    from homeassistant.helpers import issue_registry as ir

    entry = old.entry
    ir.async_create_issue(
        hass,
        "bluadio",
        "volume_consent_stale",
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="volume_consent",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert not ir.async_get(hass).async_get_issue("bluadio", "volume_consent_stale")
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = [
        "bluetooth_devices",
        "avrcp",
        "device_volume",
        "output_recovery",
    ]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        speaker_id=SID,
        enabled_features=["avrcp"],
        connected=True,
        profile_transition="idle",
    )
    device["avrcp_volume"].update(volume=0.5, available=True, write_enabled=True)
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
    stream.snapshot({"devices": [device]})
    rt.device_changed()
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    uid = key + "-device-restore-output"
    sync_uid = key + "-physical-volume-sync"
    assert not registry.async_get_entity_id("button", "bluadio", uid)
    assert not registry.async_get_entity_id(
        "switch", "bluadio", key + "-physical-volume-verified"
    )
    assert not registry.async_get_entity_id("switch", "bluadio", sync_uid)
    owner = {"lease_id": "old"}
    target = ({}, rt.players[SID], owner, {"connection_epoch": "one"})
    monkeypatch.setattr(
        "custom_components.bluadio.volume.available_target", lambda *_: target
    )
    rt.device_changed()
    await hass.async_block_till_done()
    sync_entity = registry.async_get_entity_id("switch", "bluadio", sync_uid)
    assert sync_entity and hass.states.get(sync_entity).state == "off"
    assert not [
        iid
        for domain, iid in ir.async_get(hass).issues
        if domain == "bluadio" and iid.startswith("volume_consent_")
    ]
    current = stream.devices[device["device_id"]]
    current["profile_transition"] = "restore_failed"
    stream.capture_states[device["device_id"]] = (False, None)
    rt.device_changed()
    await hass.async_block_till_done()
    button = registry.async_get_entity_id("button", "bluadio", uid)
    assert button and registry.async_get(button).hidden_by is None
    current["profile_transition"] = "idle"
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get(button) is None
    monkeypatch.setattr(
        "custom_components.bluadio.volume.available_target", lambda *_: None
    )
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("switch", "bluadio", sync_uid) is None
    current["profile_transition"] = "restore_failed"
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get(button).hidden_by is None
    registry.async_update_entity(button, name="Headset recovery")
    current["profile_transition"] = "idle"
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get(button).name == "Headset recovery"
    assert hass.states.get(button).state == "unavailable"
    registry.async_update_entity(button, name=None)
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get(button) is None
    current["profile_transition"] = "restore_failed"
    rt.device_changed()
    current["profile_transition"] = "idle"
    rt.device_changed()
    await hass.async_block_till_done()
    assert registry.async_get(button) is None
