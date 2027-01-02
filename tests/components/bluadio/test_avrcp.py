"""AVRCP input requires an approved mode and verified source."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bluadio.avrcp import AvrcpManager

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_control_requires_original_owner_and_epoch():
    stream = SimpleNamespace(available=True, stream_id="stream", supported=lambda: True)
    device = {
        "device_id": "did",
        "device_key": "dkey",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "input_attribution": "verified",
        "media_input_source": "avrcp",
        "capabilities": ["avrcp"],
        "enabled_features": ["avrcp"],
    }
    stream.devices = {"did": device}
    bridge = SimpleNamespace(
        data={"capabilities": ["avrcp"]}, last_update_success=True, observed_at=10
    )
    record = {
        "bridge_id": "bid",
        "device_id": "did",
        "device_key": "dkey",
        "adapter_id": "adapter",
        "speaker_id": "sid",
    }
    owner = {
        "accepted": True,
        "purpose": "playback",
        "bridge_id": "bid",
        "speaker_id": "sid",
        "adapter_id": "adapter",
        "route_id": "route",
        "lease_id": "lease",
        "generation": 1,
        "controller_id": "controller",
        "device_key": "dkey",
    }
    bridge.data["leases"] = [{**owner, "status": "active", "ttl_s": 15}]
    seen = []

    async def run(command, guard):
        seen.append((command, guard()))

    player = SimpleNamespace(
        avrcp_command=run, _reported=lambda: {"playback": "playing"}
    )
    sessions = SimpleNamespace(
        closed=False,
        device_streams={"bid": stream},
        bridges={"bid": bridge},
        data={
            "bluetooth_devices": {"bid/did": record},
            "avrcp_modes": {"bid/did": "control"},
        },
        players={"sid": player},
        owners={"dkey": owner},
        lease_deadlines={"dkey": (owner, 24)},
        uncertain=set(),
        entry=SimpleNamespace(
            data={
                "speakers": {"sid": {"device_key": "dkey", "routes": {"bid": "route"}}}
            }
        ),
        hass=SimpleNamespace(loop=SimpleNamespace(time=lambda: 11)),
        lease_time=15,
    )
    import asyncio

    sessions.entry.async_create_background_task = lambda _hass, coro, _name: (
        asyncio.create_task(coro)
    )
    manager = AvrcpManager(sessions)
    emitted = Mock()
    manager.listeners["bid/did"] = emitted
    event = {
        "stream_id": "stream",
        "device_id": "did",
        "data": {
            "command": "pause",
            "connection_epoch": "epoch",
            "input_attribution": "verified",
        },
    }
    await manager.handle("bid", event)
    await asyncio.sleep(0)
    assert seen == [("pause", True)] and emitted.call_count == 1
    sessions.owners["dkey"] = {**owner, "bridge_id": "other"}
    await manager.handle("bid", event)
    await asyncio.sleep(0)
    assert seen[-1] == ("pause", False)
    sessions.owners["dkey"] = owner
    sessions.lease_deadlines["dkey"] = (owner, 10)
    await manager.handle("bid", event)
    await asyncio.sleep(0)
    assert seen[-1] == ("pause", False)  # Expired or almost expired lease.
    sessions.lease_deadlines["dkey"] = (owner, 40)
    sessions.hass.loop.time = lambda: 31  # Coordinator snapshot is over 20s old.
    await manager.handle("bid", event)
    await asyncio.sleep(0)
    assert seen[-1] == ("pause", True)
    sessions.data["avrcp_modes"]["bid/did"] = "event"
    count = len(seen)
    await manager.handle("bid", event)
    assert len(seen) == count  # Event-only mode never controls playback.
    sessions.data["avrcp_modes"]["bid/did"] = "off"
    before = emitted.call_count
    await manager.handle("bid", event)
    assert emitted.call_count == before
    sessions.data["avrcp_modes"]["bid/did"] = "control"
    before = emitted.call_count
    device["input_attribution"] = "ambiguous"
    await manager.handle("bid", event)
    assert emitted.call_count == before
    device["input_attribution"] = "verified"
    event["data"]["connection_epoch"] = "old"
    await manager.handle("bid", event)
    assert emitted.call_count == before


async def test_mode_configuration_requires_explicit_service_success(contract):
    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["input_attribution"] = "verified"
    key = "bid/" + device["device_id"]
    calls = []

    async def request(method, path, body=None):
        if method == "GET":
            return device
        calls.append(body)
        return {
            "device_id": device["device_id"],
            "config_revision": body["config_revision"],
        }

    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices", "avrcp"], "scopes": ["control"]},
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
        data={"bluetooth_devices": {key: record}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.configure(key, device["config_revision"], True, False, "event")
    assert sessions.data["avrcp_modes"][key] == "event"
    assert set(calls[0]["enabled_features"]) == {"battery", "avrcp"}
    device["media_input_source"] = "hid"
    with pytest.raises(BridgeError):
        await manager.configure(key, device["config_revision"], True, False, "control")
    assert len(calls) == 1
    device["media_input_source"] = "avrcp"

    async def fail(method, path, body=None):
        if method == "GET":
            return device
        raise BridgeError("lost")

    bridge.client.request = fail
    with pytest.raises(BridgeError):
        await manager.configure(key, device["config_revision"], True, False, "control")
    assert sessions.data["avrcp_modes"][key] == "event"
    assert sessions.data["device_actions"][key]["action"] == "config"

    # The pending config must not suppress previously approved observations.
    from custom_components.bluadio.device_manager import DeviceStream
    from custom_components.bluadio.volume import physical_volume_state

    sessions.closed = False
    bridge.bridge_id = "bid"
    avrcp = AvrcpManager(sessions)
    avrcp.listeners[key] = Mock()
    stream = DeviceStream(bridge, Mock(), avrcp.handle)
    sessions.device_streams = {"bid": stream}
    device["enabled_features"] = ["avrcp"]
    event = {"stream_id": "s", "device_id": device["device_id"]}
    assert await stream.process(
        {
            **event,
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )
    epoch = device["connection_epoch"]
    assert await stream.process(
        {
            **event,
            "sequence": 2,
            "type": "avrcp.command",
            "data": {
                "connection_epoch": epoch,
                "input_attribution": "verified",
                "command": "pause",
            },
        }
    )
    avrcp.listeners[key].assert_called_once_with("pause")
    assert await stream.process(
        {
            **event,
            "sequence": 3,
            "type": "avrcp.volume_changed",
            "data": {"connection_epoch": epoch, "available": True, "volume": 0.42},
        }
    )
    assert physical_volume_state(sessions, key)["volume"] == 0.42


async def test_play_pause_executes_once_only_after_guard_under_lock():
    import asyncio

    from custom_components.bluadio.media_player import Player

    lock = asyncio.Lock()
    command = AsyncMock()
    player = SimpleNamespace(
        key="dkey",
        sessions=SimpleNamespace(locks={"dkey": lock}, command=command),
        _reported=lambda: {"playback": "playing"},
        async_write_ha_state=Mock(),
    )
    await Player.avrcp_command(player, "play_pause", lambda: True)
    assert command.await_count == 1
    assert command.await_args.args == ("dkey", "pause", {})
    command.reset_mock()
    allowed = [True]
    await lock.acquire()
    task = asyncio.create_task(
        Player.avrcp_command(player, "pause", lambda: allowed[0])
    )
    await asyncio.sleep(0)
    allowed[0] = False
    lock.release()
    await task
    command.assert_not_awaited()


async def test_verified_attribution_change_is_seen_before_next_button():
    from custom_components.bluadio.device_manager import DeviceStream

    bridge = SimpleNamespace(bridge_id="bid")
    handler = AsyncMock()
    stream = DeviceStream(bridge, Mock(), handler)
    device = {
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
        "connection_epoch": "epoch",
        "input_attribution": "unknown",
    }
    assert await stream.process(
        {
            "stream_id": "s",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )
    changed = {
        "stream_id": "s",
        "sequence": 2,
        "device_id": "did",
        "type": "device.capabilities_changed",
        "data": {**device, "input_attribution": "verified"},
    }
    assert await stream.process(changed)
    assert stream.devices["did"]["input_attribution"] == "verified"
    button = {
        "stream_id": "s",
        "sequence": 3,
        "device_id": "did",
        "type": "avrcp.command",
        "data": {
            "command": "pause",
            "connection_epoch": "epoch",
            "input_attribution": "verified",
        },
    }
    assert await stream.process(button)
    handler.assert_awaited_once_with("bid", button)


async def test_verified_button_controls_only_current_speaker_once(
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
        input_attribution="verified",
        media_input_source="avrcp",
        enabled_features=["avrcp"],
    )
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": SID,
    }
    rt.data.setdefault("avrcp_modes", {})[key] = "control"
    owner = await rt.acquire(
        old.record["device_key"],
        SID,
        old.bid,
        device["adapter_id"],
        old.record["routes"][old.bid],
    )
    bridge.data["leases"] = [{**owner, "status": "active", "ttl_s": 15}]
    rt.lease_deadlines[old.record["device_key"]] = (owner, hass.loop.time() + 10)
    bridge.data["speakers"][0].update(
        lease_id=owner["lease_id"], generation=owner["generation"], playback="playing"
    )
    bridge.observed_at = hass.loop.time()
    sent = AsyncMock()
    monkeypatch.setattr(rt, "command", sent)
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
    event = {
        "stream_id": "s",
        "sequence": 2,
        "type": "avrcp.command",
        "device_id": device["device_id"],
        "data": {
            "command": "play_pause",
            "connection_epoch": device["connection_epoch"],
            "input_attribution": "verified",
        },
    }
    assert await stream.process(event)
    await hass.async_block_till_done()
    assert sent.await_count == 1
    assert sent.await_args.args == (old.record["device_key"], "pause", {})
    assert await stream.process(event)
    await hass.async_block_till_done()
    sent.assert_awaited_once()
    rt.owners[old.record["device_key"]]["route_id"] = "other"
    event["sequence"] = 3
    assert await stream.process(event)
    await hass.async_block_till_done()
    sent.assert_awaited_once()


async def test_offline_disable_suppresses_input_before_remote_cleanup(contract):
    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["enabled_features"] = ["battery", "avrcp"]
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
        last_update_success=False,
        data={"capabilities": ["bluetooth_devices", "avrcp"], "scopes": ["control"]},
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
        data={"bluetooth_devices": {"key": record}, "avrcp_modes": {"key": "control"}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.queue_disable("key", False, False, True)
    assert sessions.data["avrcp_modes"]["key"] == "off"
    assert not await manager.process_disable("key")
    assert not writes
    bridge.last_update_success = True
    assert await manager.process_disable("key")
    assert writes[0]["enabled_features"] == ["battery"]


async def test_unverified_next_does_not_reconcile_or_change_queue():
    import asyncio

    from custom_components.bluadio.media_player import Player

    reconcile = AsyncMock()
    player = SimpleNamespace(
        key="key",
        sessions=SimpleNamespace(locks={"key": asyncio.Lock()}),
        playlist=SimpleNamespace(items=["track"]),
        _reconcile_ended=reconcile,
    )
    await Player._advance(player, 1, guard=lambda: False)
    reconcile.assert_not_awaited()


@pytest.mark.parametrize("change", ["revoke", "owner_removed"])
async def test_next_during_resolution_never_reacquires_or_sends(change):
    import asyncio

    from custom_components.bluadio.media_player import Player

    started, release = asyncio.Event(), asyncio.Event()
    allowed = [True]

    async def resolve(_media):
        started.set()
        await release.wait()
        return "https://ha.example/media"

    sessions = SimpleNamespace(
        owners={"key": object()}, acquire=AsyncMock(), command=AsyncMock()
    )
    player = SimpleNamespace(
        playlist=SimpleNamespace(intent=0),
        sessions=sessions,
        key="key",
        _resolve=resolve,
        route=Mock(),
    )
    guard = lambda **_kwargs: allowed[0]
    task = asyncio.create_task(
        Player._start(player, [("music", "media", {})], 0, guard=guard)
    )
    await started.wait()
    if change == "revoke":
        allowed[0] = False
    else:
        sessions.owners.clear()
    release.set()
    assert await task is False
    player.route.assert_not_called()
    sessions.acquire.assert_not_awaited()
    sessions.command.assert_not_awaited()


async def test_revocation_during_command_save_restores_owner_without_sending():
    import asyncio

    from custom_components.bluadio.sessions import Sessions

    started, release = asyncio.Event(), asyncio.Event()
    saves = []

    async def save():
        saves.append(True)
        if len(saves) == 1:
            started.set()
            await release.wait()

    owner = {
        "purpose": "playback",
        "lease_id": "lease",
        "generation": 1,
        "speaker_id": "sid",
        "command_seq": 4,
        "command_id": "previous",
    }
    original = dict(owner)
    client = SimpleNamespace(request=AsyncMock())
    sessions = SimpleNamespace(
        owners={"key": owner},
        closed=False,
        uncertain=set(),
        save=save,
        client=lambda _: client,
    )
    allowed = [True]
    task = asyncio.create_task(
        Sessions.command(sessions, "key", "pause", {}, guard=lambda: allowed[0])
    )
    await started.wait()
    allowed[0] = False
    release.set()
    assert await task is False
    assert owner == original and len(saves) == 2
    client.request.assert_not_awaited()


def test_only_fully_matching_renewal_extends_confirmed_deadline():
    from custom_components.bluadio.sessions import Sessions

    owner = {
        "lease_id": "lease",
        "generation": 1,
        "controller_id": "controller",
        "bridge_id": "bridge",
        "device_key": "key",
        "speaker_id": "speaker",
        "adapter_id": "adapter",
        "route_id": "route",
        "purpose": "playback",
    }
    sessions = SimpleNamespace(owners={"key": owner}, lease_deadlines={}, lease_time=15)
    result = {**owner, "status": "active", "ttl_s": 15}
    Sessions.confirm_lease_deadline(sessions, "key", owner, result, 0)
    assert sessions.lease_deadlines["key"] == (owner, 14)
    Sessions.confirm_lease_deadline(sessions, "key", owner, result, 20)
    assert sessions.lease_deadlines["key"] == (owner, 34)
    Sessions.confirm_lease_deadline(
        sessions, "key", owner, {**result, "route_id": "other"}, 25
    )
    assert "key" not in sessions.lease_deadlines
