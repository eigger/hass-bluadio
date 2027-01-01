"""Assist configuration, bounded input and pinned response behavior."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType

from custom_components.bluadio.assist_satellite import BluadioSatellite

from .test_actions import rig  # noqa: F401
from .test_subentries import old, settled  # noqa: F401

# ruff: noqa: F811


def satellite(monkeypatch):
    config = {
        "output_id": "output",
        "output_key": "output-key",
        "bridge_id": "proxy",
        "route_id": "route",
        "pipeline_id": "pipeline",
        "ptt_control": "key_f1",
    }
    speaker = {
        "device_key": "output-key",
        "fixed": "proxy",
        "routes": {"proxy": "route"},
    }
    audio = SimpleNamespace(valid=Mock(return_value=True), capture=AsyncMock())
    player = SimpleNamespace(
        key="output-key", async_play_assist=AsyncMock(return_value=True)
    )
    entry = SimpleNamespace(
        data={"speakers": {"output": speaker}},
        async_create_background_task=lambda hass, coro, name: asyncio.create_task(coro),
    )
    sessions = SimpleNamespace(
        entry=entry,
        closed=False,
        device_changed=Mock(),
        audio_input=audio,
        players={"output": player},
        data={
            "audio_assist": {"key": config},
            "bluetooth_devices": {
                "key": {
                    "bridge_id": "proxy",
                    "device_id": "device",
                    "device_key": "input-key",
                    "adapter_id": "adapter",
                }
            },
        },
    )
    monkeypatch.setattr(
        "custom_components.bluadio.assist_satellite.DeviceConnection",
        lambda sessions, key: SimpleNamespace(device_info={}),
    )
    monkeypatch.setattr(
        "custom_components.bluadio.assist_satellite.async_get_pipeline",
        lambda hass, pipeline: SimpleNamespace(stt_engine="stt", tts_engine="tts"),
    )
    entity = BluadioSatellite(sessions, "key")
    entity.hass = SimpleNamespace(async_create_task=asyncio.create_task)
    entity.async_write_ha_state = Mock()
    return entity, config, player


@pytest.mark.asyncio
async def test_pipeline_receives_frames_and_response_stays_on_pinned_output(
    monkeypatch,
):
    entity, config, player = satellite(monkeypatch)

    async def capture(key, output, on_frame):
        assert output == "output"
        await on_frame(bytes(640))
        await asyncio.Event().wait()

    async def pipeline(audio):
        assert len(await anext(audio)) == 640
        entity.on_pipeline_event(PipelineEvent(PipelineEventType.STT_END))
        entity.on_pipeline_event(
            PipelineEvent(
                PipelineEventType.TTS_END,
                {"tts_output": {"media_id": "media-source://tts/response"}},
            )
        )

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    await entity.start()
    await entity.run_task
    player.async_play_assist.assert_awaited_once()
    args = player.async_play_assist.await_args.args
    assert args[:3] == ("media-source://tts/response", "proxy", "route")
    assert args[3]() is True
    assert config == entity.sessions.data["audio_assist"]["key"]
    assert entity.response_media is None


@pytest.mark.asyncio
async def test_changed_output_during_pipeline_suppresses_response(monkeypatch):
    entity, _, player = satellite(monkeypatch)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def capture(key, output, on_frame):
        await on_frame(bytes(640))
        await asyncio.Event().wait()

    async def pipeline(audio):
        await anext(audio)
        entered.set()
        await finish.wait()
        entity.on_pipeline_event(PipelineEvent(PipelineEventType.STT_END))
        entity.on_pipeline_event(
            PipelineEvent(
                PipelineEventType.TTS_END,
                {"tts_output": {"media_id": "media-source://tts/response"}},
            )
        )

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    await entity.start()
    await entered.wait()
    entity.sessions.entry.data["speakers"]["output"]["fixed"] = "other"
    finish.set()
    await entity.run_task
    player.async_play_assist.assert_not_awaited()


@pytest.mark.asyncio
async def test_ptt_release_before_task_start_never_opens_microphone(monkeypatch):
    entity, _, player = satellite(monkeypatch)
    monkeypatch.setattr(entity, "ptt_valid", lambda config: True)
    entity.on_ptt("press", "key_f1")
    entity.on_ptt("release", "key_f1")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    entity.sessions.audio_input.capture.assert_not_awaited()
    player.async_play_assist.assert_not_awaited()


@pytest.mark.asyncio
async def test_ptt_release_ends_capture_and_finishes_pipeline(monkeypatch):
    entity, _, player = satellite(monkeypatch)
    monkeypatch.setattr(entity, "ptt_valid", lambda config: True)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def capture(key, output, on_frame):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def pipeline(audio):
        async for _ in audio:
            pass
        entity.on_pipeline_event(
            PipelineEvent(
                PipelineEventType.TTS_END,
                {"tts_output": {"media_id": "media-source://tts/response"}},
            )
        )

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    entity.on_ptt("press", "key_f1")
    await asyncio.wait_for(started.wait(), 2)
    entity.on_ptt("release", "key_f1")
    await asyncio.wait_for(entity.run_task, 2)
    assert stopped.is_set()
    player.async_play_assist.assert_awaited_once()


async def test_response_never_acquires_after_user_intent_changes(
    hass, rig, monkeypatch
):
    entry, calls, _ = rig
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: {**speaker, "fixed": bid}}}
    )
    player = entry.runtime_data.players[sid]
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def resolve(media):
        entered.set()
        await proceed.wait()
        return "https://ha.example/response.wav"

    monkeypatch.setattr(player, "_resolve", resolve)
    calls.clear()
    task = asyncio.create_task(
        player.async_play_assist(
            "media-source://tts/response", bid, route, lambda: True
        )
    )
    await entered.wait()
    player.playlist.intent += 1
    proceed.set()
    assert await task is False
    assert not [item for item in calls if item[0] == "POST" and item[1] == "leases"]


async def test_response_uses_only_selected_pinned_route(hass, rig, monkeypatch):
    entry, calls, _ = rig
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: {**speaker, "fixed": bid}}}
    )
    player = entry.runtime_data.players[sid]
    monkeypatch.setattr(
        player, "_resolve", AsyncMock(return_value="https://ha.example/response.wav")
    )
    calls.clear()
    assert await player.async_play_assist(
        "media-source://tts/response", bid, route, lambda: True
    )
    lease = next(
        body for method, path, body in calls if method == "POST" and path == "leases"
    )
    assert lease["route_id"] == route
    command = next(
        body
        for method, path, body in calls
        if method == "POST" and path.endswith("/commands")
    )
    assert command["command"] == "play_url"
    assert not player.playlist.items


async def test_configure_pipeline_separate_pinned_output_and_ptt(
    hass, old, contract, monkeypatch
):
    from copy import deepcopy

    from homeassistant.components import assist_pipeline

    from custom_components import bluadio

    entry = old.entry
    sid, speaker = next(iter(entry.data["speakers"].items()))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: {**speaker, "fixed": old.bid}}}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    sessions = entry.runtime_data
    bridge = sessions.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "audio_input", "hid_input"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        device_key="different-input-key",
        capabilities=["audio_input", "hid_input"],
        gesture_controls=[],
    )
    key = f"{old.bid}/{device['device_id']}"
    sessions.data.setdefault("bluetooth_devices", {})[key] = {
        "group": "audio",
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions.data["hid_controls"] = {key: ["key_f1"]}
    assert await sessions.device_streams[old.bid].process(
        {
            "stream_id": "stream",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )
    monkeypatch.setattr(bluadio, "setup_assist_platform", AsyncMock(return_value=True))
    monkeypatch.setattr(
        assist_pipeline,
        "async_get_pipelines",
        lambda hass: [
            SimpleNamespace(
                id="pipeline", name="My pipeline", stt_engine="stt", tts_engine="tts"
            )
        ],
    )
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
    form = await flow.async_configure(form["flow_id"], {"device": key})
    form = await flow.async_configure(
        form["flow_id"], {"next_step_id": "assist_settings"}
    )
    assert form["step_id"] == "assist_settings"
    done = await flow.async_configure(
        form["flow_id"], {"output": sid, "pipeline": "pipeline", "ptt": "key_f1"}
    )
    assert done["reason"] == "settings_saved"
    saved = sessions.data["audio_assist"][key]
    assert (
        saved["bridge_id"] == old.bid
        and saved["route_id"] == speaker["routes"][old.bid]
    )
    assert saved["pipeline_id"] == "pipeline" and saved["ptt_control"] == "key_f1"


@pytest.mark.asyncio
async def test_capture_failure_cancels_pipeline_without_partial_command(monkeypatch):
    entity, _, player = satellite(monkeypatch)
    entered = asyncio.Event()
    pipeline_cancelled = asyncio.Event()

    async def capture(key, output, on_frame):
        await entered.wait()
        raise RuntimeError("capture lost")

    async def pipeline(audio):
        entered.set()
        try:
            async for _ in audio:
                pass
            pytest.fail("capture failure must not become normal EOF")
        except asyncio.CancelledError:
            pipeline_cancelled.set()
            raise

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    await entity.start()
    with pytest.raises(asyncio.CancelledError):
        await entity.run_task
    assert pipeline_cancelled.is_set()
    player.async_play_assist.assert_not_awaited()


@pytest.mark.asyncio
async def test_vad_end_cancels_capture_only_once(monkeypatch):
    entity, _, _ = satellite(monkeypatch)
    started, cleanup, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def capture(key, output, on_frame):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleanup.set()
            await finish.wait()

    async def pipeline(audio):
        await started.wait()
        entity.on_pipeline_event(PipelineEvent(PipelineEventType.STT_VAD_END))
        await cleanup.wait()
        entity.on_pipeline_event(PipelineEvent(PipelineEventType.STT_END))
        finish.set()
        async for _ in audio:
            pass

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    await entity.start()
    await asyncio.wait_for(entity.run_task, 2)
    assert finish.is_set()


@pytest.mark.asyncio
async def test_unexpected_capture_cancel_aborts_pipeline(monkeypatch):
    entity, _, player = satellite(monkeypatch)
    started = asyncio.Event()

    async def capture(key, output, on_frame):
        started.set()
        await asyncio.Event().wait()

    async def pipeline(audio):
        async for _ in audio:
            pass
        pytest.fail("unexpected cancellation must not execute a partial command")

    entity.sessions.audio_input.capture.side_effect = capture
    entity.async_accept_pipeline_from_satellite = pipeline
    await entity.start()
    await started.wait()
    entity.capture_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await entity.run_task
    player.async_play_assist.assert_not_awaited()


@pytest.mark.asyncio
async def test_pipeline_without_speech_is_rejected(monkeypatch):
    from homeassistant.exceptions import HomeAssistantError

    entity, _, _ = satellite(monkeypatch)
    monkeypatch.setattr(
        "custom_components.bluadio.assist_satellite.async_get_pipeline",
        lambda hass, pipeline: SimpleNamespace(stt_engine=None, tts_engine="tts"),
    )
    with pytest.raises(HomeAssistantError):
        await entity.start()
    entity.sessions.audio_input.capture.assert_not_awaited()


async def test_cancel_during_response_command_releases_new_lease(
    hass, rig, monkeypatch
):
    entry, _, _ = rig
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: {**speaker, "fixed": bid}}}
    )
    player = entry.runtime_data.players[sid]
    monkeypatch.setattr(
        player, "_resolve", AsyncMock(return_value="https://ha.example/x")
    )
    started = asyncio.Event()

    async def command(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(player.sessions, "command", command)
    task = asyncio.create_task(
        player.async_play_assist("media", bid, route, lambda: True)
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert player.key not in player.sessions.owners


async def test_announce_waits_for_matching_completion(hass, rig, monkeypatch):
    entry, _, _ = rig
    sid = next(iter(entry.data["speakers"]))
    player = entry.runtime_data.players[sid]
    owner = {"lease_id": "lease"}
    player.sessions.owners[player.key] = owner
    gate = asyncio.Event()

    async def lookup(request_id):
        await gate.wait()
        return {"kind": "command", "lease_id": "lease", "status": "succeeded"}

    monkeypatch.setattr(
        player.sessions, "client", lambda owner: SimpleNamespace(lookup=lookup)
    )
    task = asyncio.create_task(
        player.async_wait_assist(
            (owner, "request", True, player.playlist.intent), lambda: True
        )
    )
    await asyncio.sleep(0)
    assert not task.done()
    gate.set()
    await asyncio.wait_for(task, 2)
    player.sessions.owners.pop(player.key)


async def test_cancel_during_response_acquire_releases_recorded_owner(
    hass, rig, monkeypatch
):
    entry, _, _ = rig
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: {**speaker, "fixed": bid}}}
    )
    player = entry.runtime_data.players[sid]
    monkeypatch.setattr(
        player, "_resolve", AsyncMock(return_value="https://ha.example/x")
    )
    original_save = player.sessions.save
    entered = asyncio.Event()
    calls = 0

    async def save():
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await asyncio.Event().wait()
        await original_save()

    monkeypatch.setattr(player.sessions, "save", save)
    task = asyncio.create_task(
        player.async_play_assist("media", bid, route, lambda: True)
    )
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # A failed delete is retained as uncertain rather than forgetting ownership.
    owner = player.sessions.owners.get(player.key)
    assert owner is None or player.key in player.sessions.uncertain


@pytest.mark.asyncio
async def test_ptt_rejects_learning_and_avrcp_owned_media_key(monkeypatch):
    entity, config, _ = satellite(monkeypatch)
    config["ptt_control"] = "key_playpause"
    device = {
        "connected": True,
        "enabled_features": ["hid_input"],
        "input_allowlist": ["key_playpause"],
        "gesture_controls": [],
        "hid": {"state": "connected"},
    }
    entity.sessions.data.update(
        hid_enabled={"key": True}, hid_controls={"key": ["key_playpause"]}
    )
    entity.sessions.hid = SimpleNamespace(revoking=set(), learning_pending=set())
    entity.sessions.device_streams = {
        "proxy": SimpleNamespace(
            available=True, supported=lambda: True, devices={"device": device}
        )
    }
    assert entity.ptt_valid(config)
    entity.sessions.hid.learning_pending.add("key")
    assert not entity.ptt_valid(config)
    entity.sessions.hid.learning_pending.clear()
    entity.sessions.hid_learning_tasks = {
        "key": asyncio.create_task(asyncio.Event().wait())
    }
    assert not entity.ptt_valid(config)
    entity.sessions.hid_learning_tasks["key"].cancel()
    with pytest.raises(asyncio.CancelledError):
        await entity.sessions.hid_learning_tasks["key"]
    device.update(media_input_source="avrcp", enabled_features=["hid_input", "avrcp"])
    assert not entity.ptt_valid(config)
