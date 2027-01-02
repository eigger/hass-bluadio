"""Automatic physical gain synchronization remains bound to confirmed playback leases."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.volume import VolumeSyncManager


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["mpv", "sendspin"])
async def test_axis_selection_and_unconfirmed_write(monkeypatch, source):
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
        closed=False,
        data={},
        locks={"key": asyncio.Lock()},
        save=AsyncMock(),
        command=AsyncMock(return_value=True),
        seek_result=AsyncMock(),
        client=Mock(return_value=client),
        device_streams={"bridge": stream},
        device_changed=Mock(),
    )
    manager = VolumeSyncManager(sessions)
    await manager.set_axis("bridge/device", True)
    sessions.command.assert_awaited_once()
    assert sessions.command.await_args.args[2] == {
        "volume": 0.5,
        "volume_axis": "device",
        "connection_epoch": "epoch",
    }
    assert sessions.data["volume_sync"]["bridge/device"]["status"] == "active"
    sessions.command.side_effect = BridgeError("unknown")
    with pytest.raises(BridgeError):
        await manager.set_axis("bridge/device", False)
    assert sessions.data["volume_sync"]["bridge/device"]["status"] == "pending"
    with pytest.raises(BridgeError):
        await manager.set_axis("bridge/device", False)
    assert sessions.command.await_count == 2
    assert sessions.command.await_args.args[2] == {
        "volume": 0.19 if source == "sendspin" else 0.25
    }


@pytest.mark.asyncio
async def test_auto_volume_sync_on_new_lease_and_reconnect(monkeypatch):
    key = "bridge/device"
    record = {"bridge_id": "bridge", "device_id": "device", "device_key": "key"}
    owner = {"lease_id": "lease-1", "command_id": "cmd-1", "source": "mpv"}
    report = {"volume": 0.4, "connection_epoch": "e1", "volume_axis": "mpv"}
    player = SimpleNamespace(
        key="key",
        _reported=Mock(return_value={"volume": 0.25, "playback": "playing"}),
        _sendspin_state=Mock(return_value=None),
        async_write_ha_state=Mock(),
    )

    def current_target(*_):
        return (record, player, owner, report)

    monkeypatch.setattr("custom_components.bluadio.volume.sync_target", current_target)

    async def fake_request(method, path):
        return {
            "device_key": "key",
            "connection_epoch": report["connection_epoch"],
            "avrcp_volume": {
                **report,
                "volume_axis": current_axis["value"],
            },
        }

    current_axis = {"value": "mpv"}

    async def fake_command(_key, _cmd, args, *, guard):
        assert guard()
        current_axis["value"] = args.get("volume_axis", "mpv")
        report["volume_axis"] = current_axis["value"]
        return True

    client = SimpleNamespace(request=AsyncMock(side_effect=fake_request))
    stream = SimpleNamespace(devices={"device": {"device_key": "key"}})
    sessions = SimpleNamespace(
        closed=False,
        data={"bluetooth_devices": {key: record}},
        locks={"key": asyncio.Lock()},
        save=AsyncMock(),
        command=AsyncMock(side_effect=fake_command),
        seek_result=AsyncMock(),
        client=Mock(return_value=client),
        device_streams={"bridge": stream},
        device_changed=Mock(),
    )
    manager = VolumeSyncManager(sessions)

    # Disabled by default: scheduling does nothing.
    manager.schedule()
    assert not manager._tasks
    sessions.command.assert_not_awaited()

    # Enabling applies immediately to the active lease.
    await manager.set_enabled(key, True)
    assert sessions.data["volume_sync_enabled"][key] is True
    assert sessions.data["volume_sync"][key] == {
        "lease_id": "lease-1",
        "epoch": "e1",
        "status": "active",
    }
    assert sessions.command.await_count == 1

    # Calling schedule again for the same active lease/epoch is a no-op.
    manager.schedule()
    assert not manager._tasks

    # Mid-lease reconnect (new connection_epoch, reset to mpv) auto-reactivates.
    report["connection_epoch"] = "e2"
    report["volume_axis"] = "mpv"
    current_axis["value"] = "mpv"
    manager.schedule()
    await asyncio.gather(*list(manager._tasks.values()))
    assert sessions.data["volume_sync"][key] == {
        "lease_id": "lease-1",
        "epoch": "e2",
        "status": "active",
    }
    assert sessions.command.await_count == 2

    # Disabling immediately reverts back to mpv.
    await manager.set_enabled(key, False)
    assert key not in sessions.data["volume_sync"]
    assert current_axis["value"] == "mpv"
    assert sessions.command.await_count == 3

    # New lease while enabled auto-activates again without manual toggle.
    await manager.set_enabled(key, True, apply=False)
    owner = {"lease_id": "lease-2", "command_id": "cmd-2", "source": "mpv"}
    report["connection_epoch"] = "e3"
    report["volume_axis"] = "mpv"
    current_axis["value"] = "mpv"
    manager.schedule()
    await asyncio.gather(*list(manager._tasks.values()))
    assert sessions.data["volume_sync"][key] == {
        "lease_id": "lease-2",
        "epoch": "e3",
        "status": "active",
    }
    assert sessions.command.await_count == 4


@pytest.mark.asyncio
async def test_auto_volume_sync_never_retries_failure_or_pending(monkeypatch):
    key = "bridge/device"
    record = {"bridge_id": "bridge", "device_id": "device", "device_key": "key"}
    owner = {"lease_id": "lease-1", "command_id": "cmd-1", "source": "mpv"}
    report = {"volume": 0.4, "connection_epoch": "e1", "volume_axis": "mpv"}
    player = SimpleNamespace(
        key="key",
        _reported=Mock(return_value={"volume": 0.25, "playback": "playing"}),
        _sendspin_state=Mock(return_value=None),
        async_write_ha_state=Mock(),
    )
    monkeypatch.setattr(
        "custom_components.bluadio.volume.sync_target",
        lambda *_: (record, player, owner, report),
    )
    sessions = SimpleNamespace(
        closed=False,
        data={
            "bluetooth_devices": {key: record},
            "volume_sync_enabled": {key: True},
        },
        locks={"key": asyncio.Lock()},
        save=AsyncMock(),
        command=AsyncMock(side_effect=BridgeError("unknown")),
        seek_result=AsyncMock(),
        client=Mock(),
        device_streams={"bridge": SimpleNamespace(devices={"device": {}})},
        device_changed=Mock(),
    )
    manager = VolumeSyncManager(sessions)
    manager.schedule()
    await asyncio.gather(*list(manager._tasks.values()))
    assert sessions.data["volume_sync"][key]["status"] == "pending"
    assert sessions.command.await_count == 1

    # Re-scheduling on same lease (even after epoch change) never retries pending.
    report["connection_epoch"] = "e2"
    manager.schedule()
    assert not manager._tasks
    assert sessions.command.await_count == 1
    await manager.stop_all()


@pytest.mark.asyncio
async def test_disable_after_reconnect_clears_stale_marker_without_command(
    monkeypatch,
):
    key = "bridge/device"
    record = {"bridge_id": "bridge", "device_id": "device", "device_key": "key"}
    owner = {"lease_id": "lease-1", "command_id": "cmd-1", "source": "mpv"}
    report = {"volume": 0.4, "connection_epoch": "e2", "volume_axis": "mpv"}
    player = SimpleNamespace(
        key="key",
        _reported=Mock(return_value={"volume": 0.25, "playback": "playing"}),
        _sendspin_state=Mock(return_value=None),
        async_write_ha_state=Mock(),
    )
    monkeypatch.setattr(
        "custom_components.bluadio.volume.sync_target",
        lambda *_: (record, player, owner, report),
    )
    sessions = SimpleNamespace(
        closed=False,
        data={
            "bluetooth_devices": {key: record},
            "volume_sync_enabled": {key: False},
            "volume_sync": {
                key: {"lease_id": "lease-1", "epoch": "e1", "status": "active"}
            },
        },
        locks={"key": asyncio.Lock()},
        save=AsyncMock(),
        command=AsyncMock(),
        seek_result=AsyncMock(),
        client=Mock(),
        device_streams={"bridge": SimpleNamespace(devices={"device": {}})},
        device_changed=Mock(),
    )
    manager = VolumeSyncManager(sessions)
    manager.schedule()
    await asyncio.gather(*list(manager._tasks.values()))
    assert key not in sessions.data["volume_sync"]
    sessions.command.assert_not_awaited()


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
