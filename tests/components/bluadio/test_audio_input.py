"""Bounded microphone session, revocation and status contract."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.audio_input import AudioInputManager
from custom_components.bluadio.device_manager import DeviceStream

from .test_subentries import old, settled  # noqa: F401

# ruff: noqa: F811


def rig():
    device = {
        "device_id": "device",
        "device_key": "input-key",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "enabled_features": ["audio_input"],
        "capabilities": ["audio_input"],
        "audio_input": {"state": "idle"},
    }
    client = SimpleNamespace(
        request=AsyncMock(),
        lookup=AsyncMock(),
        headers={"Authorization": "secret"},
        pin="pin",
        base="https://proxy/v1/",
        session=SimpleNamespace(),
    )
    bridge = SimpleNamespace(
        bridge_id="proxy",
        client=client,
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "audio_input"],
            "scopes": ["control"],
        },
    )
    stream = DeviceStream(bridge, Mock())
    stream.snapshot({"devices": [device]})
    stream.stream_id = "stream"
    stream.sequence = 1
    sessions = SimpleNamespace(
        closed=False,
        entry=SimpleNamespace(data={"speakers": {"out": {"device_key": "output-key"}}}),
        data={
            "bluetooth_devices": {
                "proxy/device": {
                    "bridge_id": "proxy",
                    "device_id": "device",
                    "device_key": "input-key",
                    "adapter_id": "adapter",
                }
            },
            "audio_input_enabled": {"proxy/device": True},
        },
        bridges={"proxy": bridge},
        device_streams={"proxy": stream},
        save=AsyncMock(),
    )
    return AudioInputManager(sessions), client, stream


class Socket:
    close_code = 1000

    async def close(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def __aiter__(self):
        return self

    async def __anext__(self):
        if getattr(self, "sent", False):
            raise StopAsyncIteration
        self.sent = True
        return SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=bytes(640))


@pytest.mark.asyncio
async def test_one_session_validates_frames_and_stops_without_storing_audio():
    manager, client, _ = rig()

    def request(method, path, body=None):
        if method == "POST":
            return {
                "session_id": "session",
                "stream_token": "private",
                "device_id": "device",
                "adapter_id": "adapter",
                "status": "waiting",
                "connection_epoch": "epoch",
                "sample_rate": 16000,
                "channels": 1,
                "format": "pcm_s16le",
                "frame_ms": 20,
                "frame_bytes": 640,
            }
        assert method == "DELETE"
        return {"session_id": "session", "status": "stopped"}

    client.request.side_effect = request
    client.session.ws_connect = Mock(return_value=Socket())
    frames = []

    async def on_frame(frame):
        frames.append(len(frame))

    await manager.capture("proxy/device", "out", on_frame)
    assert frames == [640]
    assert manager.sessions.data["audio_input_pending"] == {}
    assert "private" not in str(manager.sessions.data)
    assert (
        client.session.ws_connect.call_args.kwargs["headers"]["X-Bluadio-Stream-Token"]
        == "private"
    )
    assert client.request.await_args_list[0].args[2]["same_headset"] is False


@pytest.mark.asyncio
async def test_unknown_creation_is_not_repeated_and_reconciles_by_lookup():
    manager, client, _ = rig()
    client.request.side_effect = BridgeError("connection lost")
    client.lookup.return_value = {
        "kind": "audio_input_session",
        "status": "pending",
        "device_id": "device",
    }
    with pytest.raises(BridgeError):
        await manager.capture("proxy/device", "out", AsyncMock())
    assert client.request.await_count == 1
    with pytest.raises(BridgeError):
        await manager.capture("proxy/device", "out", AsyncMock())
    client.lookup.return_value = {
        "kind": "audio_input_session",
        "status": "succeeded",
        "session_id": "session",
        "device_id": "device",
    }
    client.request.side_effect = None
    client.request.return_value = {"session_id": "session", "status": "stopped"}
    await manager.reconcile("proxy/device")
    assert manager.sessions.data["audio_input_pending"] == {}
    assert client.request.await_args.args[:2] == (
        "DELETE",
        "audio-input/sessions/session",
    )


@pytest.mark.asyncio
async def test_capture_requires_approval_and_separate_output():
    manager, client, _ = rig()
    manager.sessions.data["audio_input_enabled"]["proxy/device"] = False
    with pytest.raises(BridgeError):
        await manager.capture("proxy/device", "out", AsyncMock())
    manager.sessions.data["audio_input_enabled"]["proxy/device"] = True
    manager.sessions.entry.data["speakers"]["out"]["device_key"] = "input-key"
    with pytest.raises(BridgeError):
        await manager.capture("proxy/device", "out", AsyncMock())
    client.request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["abnormal_close", "text", "error"])
async def test_abnormal_streams_raise_sanitized_error(mode):
    manager, client, _ = rig()
    client.request.side_effect = [
        {
            "session_id": "session",
            "stream_token": "private",
            "device_id": "device",
            "adapter_id": "adapter",
            "status": "waiting",
            "connection_epoch": "epoch",
            "sample_rate": 16000,
            "channels": 1,
            "format": "pcm_s16le",
            "frame_ms": 20,
            "frame_bytes": 640,
        },
        {"session_id": "session", "status": "stopped"},
    ]

    class FailedSocket(Socket):
        close_code = 1011 if mode == "abnormal_close" else 1000

        async def __anext__(self):
            if mode == "abnormal_close":
                raise StopAsyncIteration
            return SimpleNamespace(
                type=aiohttp.WSMsgType.TEXT
                if mode == "text"
                else aiohttp.WSMsgType.ERROR,
                data="private server detail",
            )

    client.session.ws_connect = Mock(return_value=FailedSocket())
    with pytest.raises(BridgeError) as error:
        await manager.capture("proxy/device", "out", AsyncMock())
    assert "private" not in str(error.value)
    assert client.request.await_args.args[0] == "DELETE"


@pytest.mark.asyncio
async def test_stream_status_only_marks_actual_started_and_loses_certainty_on_disconnect():
    _, _, stream = rig()
    assert stream.capture_states["device"][0] is False
    event = {
        "stream_id": "stream",
        "sequence": 2,
        "device_id": "device",
        "type": "audio_input.started",
        "data": {"session_id": "session", "connection_epoch": "epoch"},
    }
    assert await stream.process(event)
    assert stream.capture_states["device"][0] is True
    stream.invalidate()
    assert not stream.capture_states


@pytest.mark.asyncio
async def test_revocation_cancels_active_delivery_and_stops_session():
    manager, client, _ = rig()
    client.request.side_effect = [
        {
            "session_id": "session",
            "stream_token": "private",
            "device_id": "device",
            "adapter_id": "adapter",
            "status": "waiting",
            "connection_epoch": "epoch",
            "sample_rate": 16000,
            "channels": 1,
            "format": "pcm_s16le",
            "frame_ms": 20,
            "frame_bytes": 640,
        },
        {"session_id": "session", "status": "stopped"},
    ]
    client.session.ws_connect = Mock(return_value=Socket())
    entered = asyncio.Event()

    async def on_frame(frame):
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(manager.capture("proxy/device", "out", on_frame))
    await entered.wait()
    manager.revoking.add("proxy/device")
    await manager.stop("proxy/device")
    assert task.cancelled()
    assert client.request.await_args.args[:2] == (
        "DELETE",
        "audio-input/sessions/session",
    )


@pytest.mark.asyncio
async def test_bridge_loss_cancels_blocked_consumer_and_defers_cleanup():
    manager, client, stream = rig()
    client.request.side_effect = [
        {
            "session_id": "session",
            "stream_token": "private",
            "device_id": "device",
            "adapter_id": "adapter",
            "status": "waiting",
            "connection_epoch": "epoch",
            "sample_rate": 16000,
            "channels": 1,
            "format": "pcm_s16le",
            "frame_ms": 20,
            "frame_bytes": 640,
        },
        {"session_id": "session", "status": "stopped"},
    ]
    client.session.ws_connect = Mock(return_value=Socket())
    entered = asyncio.Event()

    async def on_frame(frame):
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(manager.capture("proxy/device", "out", on_frame))
    await entered.wait()
    stream.bridge.last_update_success = False
    manager.device_changed()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.request.await_count == 1
    assert manager.sessions.data["audio_input_pending"]
    stream.bridge.last_update_success = True
    stream.bridge.data["capabilities"].remove("audio_input")
    await manager.reconcile("proxy/device")
    assert client.request.await_count == 1
    stream.bridge.data["capabilities"].append("audio_input")
    await manager.reconcile("proxy/device")
    assert not manager.sessions.data["audio_input_pending"]


async def test_microphone_platforms_default_off_and_show_confirmed_capture(
    hass, old, contract, monkeypatch
):
    from copy import deepcopy

    from homeassistant.helpers import entity_registry as er

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "audio_input"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        capabilities=["audio_input"], enabled_features=[], audio_input={"state": "idle"}
    )
    key = f"{old.bid}/{device['device_id']}"
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    stream = rt.device_streams[old.bid]
    assert await stream.process(
        {
            "stream_id": "stream",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id("switch", "bluadio", key + "-microphone")
    sensor_id = registry.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-microphone-capturing"
    )
    assert hass.states.get(sensor_id).state == "off"
    writes = []

    async def request(method, path, body=None, **kwargs):
        if method == "GET":
            return deepcopy(device)
        writes.append(body)
        device.update(
            config_revision=body["config_revision"],
            enabled_features=body["enabled_features"],
        )
        return deepcopy(device)

    monkeypatch.setattr(bridge.client, "request", request)
    await rt.device_registrations.configure(
        key,
        device["config_revision"],
        "battery" in device["enabled_features"],
        device.get("reconnect_policy") == "auto",
        audio_input_enabled=True,
    )
    assert writes and "audio_input" in writes[0]["enabled_features"]
    assert not rt.data.get("audio_input_pending")
    assert await stream.process(
        {
            "stream_id": "stream",
            "sequence": 2,
            "type": "audio_input.started",
            "device_id": device["device_id"],
            "data": {
                "session_id": "session",
                "connection_epoch": device["connection_epoch"],
            },
        }
    )
    await hass.async_block_till_done()
    assert hass.states.get(sensor_id).state == "on"
    stream.invalidate()
    await hass.async_block_till_done()
    assert hass.states.get(sensor_id).state == "unavailable"


@pytest.mark.asyncio
async def test_same_headset_capture_requires_idle_and_explicit_approval():
    manager, client, stream = rig()
    key = "proxy/device"
    sessions = manager.sessions
    sessions.owners = {"input-key": {"lease_id": "active"}}
    sessions.entry.data["speakers"]["out"] = {
        "device_key": "input-key",
        "fixed": "proxy",
    }
    sessions.data["bluetooth_devices"][key]["speaker_id"] = "out"
    sessions.data["audio_assist"] = {key: {"output_id": "out", "same_headset": True}}
    stream.bridge.data["capabilities"].append("output_recovery")
    stream.devices["device"].update(
        same_headset_switching=True, profile_transition="idle", output_ready=True
    )
    with pytest.raises(BridgeError):
        await manager.capture(key, "out", AsyncMock())
    client.request.assert_not_awaited()
    sessions.owners.clear()

    def request(method, path, body=None):
        if method == "POST":
            return {
                "session_id": "session",
                "stream_token": "private",
                "device_id": "device",
                "adapter_id": "adapter",
                "status": "waiting",
                "connection_epoch": "epoch",
                "sample_rate": 16000,
                "channels": 1,
                "format": "pcm_s16le",
                "frame_ms": 20,
                "frame_bytes": 640,
            }
        return {"session_id": "session", "status": "stopped"}

    client.request.side_effect = request
    client.session.ws_connect = Mock(return_value=Socket())
    await manager.capture(key, "out", AsyncMock())
    body = client.request.await_args_list[0].args[2]
    assert body["same_headset"] is True and body["pause_confirmed"] is True
    assert not sessions.data["audio_input_pending"]


@pytest.mark.asyncio
async def test_active_headset_capture_uses_only_current_lease_proof():
    manager, client, stream = rig()
    key = "proxy/device"
    sessions = manager.sessions
    owner = {
        "lease_id": "lease",
        "generation": 2,
        "command_seq": 4,
        "bridge_id": "proxy",
    }
    sessions.owners = {"input-key": owner}
    sessions.uncertain = set()
    sessions.entry.data["speakers"]["out"] = {
        "device_key": "input-key",
        "fixed": "proxy",
    }
    sessions.data["bluetooth_devices"][key]["speaker_id"] = "out"
    sessions.data["audio_assist"] = {key: {"output_id": "out", "same_headset": True}}
    stream.bridge.data["capabilities"].extend(
        ["output_recovery", "finite_headset_resume"]
    )
    stream.devices["device"].update(
        same_headset_switching=True, profile_transition="idle", output_ready=True
    )
    proof = {"lease_id": "lease", "generation": 2, "command_seq": 4}
    assert manager.valid(key, "out", "epoch", proof)
    owner["command_seq"] = 5
    assert not manager.valid(key, "out", "epoch", proof)
    with pytest.raises(BridgeError):
        await manager.capture(key, "out", AsyncMock(), proof=proof)
    client.request.assert_not_awaited()
    owner["command_seq"] = 4

    def request(method, path, body=None):
        if method == "POST":
            return {
                "session_id": "session",
                "stream_token": "private",
                "device_id": "device",
                "adapter_id": "adapter",
                "status": "waiting",
                "connection_epoch": "epoch",
                "sample_rate": 16000,
                "channels": 1,
                "format": "pcm_s16le",
                "frame_ms": 20,
                "frame_bytes": 640,
            }
        return {"session_id": "session", "status": "stopped"}

    client.request.side_effect = request
    client.session.ws_connect = Mock(return_value=Socket())
    await manager.capture(key, "out", AsyncMock(), proof=proof)
    assert client.request.await_args_list[0].args[2]["playback_lease"] == proof


async def test_missing_creation_requires_confirmed_cancellation():
    manager, client, stream = rig()
    key = "proxy/device"
    pending = manager.sessions.data["audio_input_pending"] = {
        key: {"request_id": "r", "device_id": "device", "bridge_id": "proxy"}
    }
    missing = BridgeError()
    missing.status, missing.code = 404, "not_found"
    client.lookup.side_effect = missing
    with pytest.raises(BridgeError):
        await manager.reconcile(key)
    client.request.assert_not_awaited()
    stream.bridge.data["capabilities"].append("audio_input_cancel_missing")
    result = {
        "kind": "audio_input_session",
        "request_id": "r",
        "device_id": "device",
        "status": "cancelled",
    }
    for change in (
        {"request_id": "other"},
        {"device_id": "other"},
        {"status": "pending"},
    ):
        client.request.return_value = {**result, **change}
        await manager.reconcile(key)
        assert key in pending
    client.request.return_value = result
    await manager.reconcile(key)
    assert not pending
    client.request.assert_awaited_with(
        "POST", "audio-input/cancel-missing", {"request_id": "r", "device_id": "device"}
    )
