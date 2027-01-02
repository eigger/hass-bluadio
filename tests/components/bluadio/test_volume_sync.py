"""Physical gain changes remain bound to the confirmed playback lease."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.switch import PhysicalVolumeSync


@pytest.mark.asyncio
@pytest.mark.parametrize("first_use", [True, False])
@pytest.mark.parametrize("source", ["mpv", "sendspin"])
async def test_axis_selection_and_unconfirmed_write(monkeypatch, first_use, source):
    monkeypatch.setattr(
        "custom_components.bluadio.switch.DeviceConnection",
        lambda *_: SimpleNamespace(device_info={}),
    )
    record = {"bridge_id": "bridge", "device_id": "device", "device_key": "key"}
    owner = {"lease_id": "lease", "command_id": "command", "source": source}
    report = {"volume": 0.5, "connection_epoch": "epoch", "volume_axis": "device"}
    player = SimpleNamespace(
        key="key",
        _reported=Mock(return_value={"volume": 0.25}),
        _sendspin_state=Mock(
            return_value={"lease_id": "lease", "volume": 0.5, "pcm_volume": 0.19}
        ),
        async_write_ha_state=Mock(),
    )
    target = (record, player, owner, report)
    monkeypatch.setattr(
        "custom_components.bluadio.volume.sync_target", lambda *_: target
    )
    client = SimpleNamespace(
        request=AsyncMock(
            return_value={
                "device_key": "key",
                "connection_epoch": "epoch",
                "avrcp_volume": {**report, "volume_axis": "device"},
            }
        )
    )
    stream = SimpleNamespace(devices={"device": {"device_key": "key"}})
    sessions = SimpleNamespace(
        data={},
        locks={"key": asyncio.Lock()},
        save=AsyncMock(),
        command=AsyncMock(return_value=True),
        seek_result=AsyncMock(),
        client=Mock(return_value=client),
        device_streams={"bridge": stream},
        device_changed=Mock(),
    )
    switch = PhysicalVolumeSync(sessions, "bridge/device")
    if first_use:
        from custom_components.bluadio.repairs import VolumeConsent

        monkeypatch.setattr(
            "custom_components.bluadio.volume.available_target", lambda *_: target
        )
        sessions.closed = False
        switch.pending_target = (owner, "epoch")
        flow = VolumeConsent(switch)
        assert (await flow.async_step_confirm({}))["type"] == "create_entry"
        assert sessions.data["volume_verified"][switch.key]
        assert (await flow.async_step_confirm({}))["reason"] == "volume_changed"
    else:
        await switch.async_turn_on()
    sessions.command.assert_awaited_once()
    assert sessions.command.await_args.args[2] == {
        "volume": 0.5,
        "volume_axis": "device",
        "connection_epoch": "epoch",
    }
    assert sessions.data["volume_sync"]["bridge/device"]["status"] == "active"
    assert switch.is_on
    sessions.command.side_effect = BridgeError("unknown")
    with pytest.raises(BridgeError):
        await switch.async_turn_off()
    assert sessions.data["volume_sync"]["bridge/device"]["status"] == "pending"
    with pytest.raises(BridgeError):
        await switch.async_turn_off()
    assert sessions.command.await_count == 2
    assert sessions.command.await_args.args[2] == {
        "volume": 0.19 if source == "sendspin" else 0.25
    }


def test_same_headset_requires_explicit_approval_and_matching_route():
    from custom_components.bluadio.audio_input import AudioInputManager

    device = {
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "capabilities": ["audio_input"],
        "enabled_features": ["audio_input"],
        "same_headset_switching": True,
        "profile_transition": "idle",
        "output_ready": True,
    }
    stream = SimpleNamespace(
        available=True,
        supported=lambda: True,
        devices={"did": device},
        bridge=SimpleNamespace(
            data={"capabilities": ["audio_input", "output_recovery"]}
        ),
    )
    sessions = SimpleNamespace(
        closed=False,
        entry=SimpleNamespace(
            data={"speakers": {"sid": {"device_key": "key", "fixed": "bridge"}}}
        ),
        data={
            "bluetooth_devices": {
                "key": {
                    "device_id": "did",
                    "device_key": "key",
                    "adapter_id": "adapter",
                    "bridge_id": "bridge",
                    "speaker_id": "sid",
                }
            },
            "audio_input_enabled": {"key": True},
            "audio_assist": {"key": {"output_id": "sid", "same_headset": True}},
        },
        device_streams={"bridge": stream},
    )
    manager = AudioInputManager(sessions)
    assert manager.valid("key", "sid", "epoch")
    device["same_headset_switching"] = False
    assert not manager.valid("key", "sid", "epoch")
    device["same_headset_switching"] = True
    sessions.entry.data["speakers"]["sid"]["fixed"] = "other"
    assert not manager.valid("key", "sid", "epoch")


@pytest.mark.asyncio
@pytest.mark.parametrize("removed", [False, True])
async def test_physical_write_waits_for_confirmed_report(monkeypatch, removed):
    from custom_components.bluadio.media_player import Player

    record = {"bridge_id": "bridge", "device_id": "device", "device_key": "key"}
    owner = {"lease_id": "lease", "command_id": "command"}
    report = {"volume": 0.5, "connection_epoch": "epoch", "volume_axis": "device"}
    target = (record, None, owner, report)
    monkeypatch.setattr(
        "custom_components.bluadio.volume.sync_target", lambda *_: target
    )
    client = SimpleNamespace(
        request=AsyncMock(
            return_value={
                "device_key": "key",
                "connection_epoch": "epoch",
                "avrcp_volume": {
                    "volume": 0.75,
                    "connection_epoch": "epoch",
                    "volume_axis": "device",
                },
            }
        )
    )
    stream = SimpleNamespace(devices={"device": {"device_key": "key"}})
    sessions = SimpleNamespace(
        save=AsyncMock(),
        command=AsyncMock(return_value=True),
        seek_result=AsyncMock(),
        client=Mock(return_value=client),
        device_streams={"bridge": stream},
        device_changed=Mock(),
    )
    player = Player.__new__(Player)
    player.sessions = sessions
    player.key = "key"
    saved = {"lease_id": "lease", "epoch": "epoch", "status": "active"}
    if removed:
        sessions.seek_result.side_effect = lambda *_: stream.devices.clear()
        with pytest.raises(BridgeError):
            await player._set_physical_volume("bridge/device", saved, 0.75)
        client.request.assert_not_awaited()
        assert saved["status"] == "pending"
        return
    await player._set_physical_volume("bridge/device", saved, 0.75)
    assert sessions.command.await_args.args[2] == {
        "volume": 0.75,
        "volume_axis": "device",
        "connection_epoch": "epoch",
    }
    assert stream.devices["device"]["avrcp_volume"]["volume"] == 0.75
    assert saved["status"] == "active"
    client.request.side_effect = BridgeError("unknown")
    with pytest.raises(BridgeError):
        await player._set_physical_volume("bridge/device", saved, 0.9)
    assert saved["status"] == "pending"
    with pytest.raises(BridgeError):
        await player._set_physical_volume("bridge/device", saved, 0.9)
    assert sessions.command.await_count == 2


def test_delayed_readback_preserves_physical_mute_and_rejects_changed_axis():
    from custom_components.bluadio.volume import apply_volume_readback

    before = {"connection_epoch": "epoch", "volume_axis": "device", "volume": 0.5}
    report = {**before, "volume": 0.1, "muted": True, "available": True}
    stream = SimpleNamespace(devices={"did": {"avrcp_volume": report}})
    record = {"device_id": "did"}
    apply_volume_readback(stream, record, before, {**before, "volume": 0.8})
    assert stream.devices["did"]["avrcp_volume"] is report
    report["volume_axis"] = "mpv"
    with pytest.raises(BridgeError):
        apply_volume_readback(stream, record, before, before)
    assert stream.devices["did"]["avrcp_volume"] is report
