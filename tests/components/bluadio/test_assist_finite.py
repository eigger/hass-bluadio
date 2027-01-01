"""Finite headset transitions preserve ownership and never replay commands."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bluadio.assist_satellite import BluadioSatellite


def rig():
    config = {
        "output_id": "speaker",
        "bridge_id": "bridge",
        "route_id": "route",
        "same_headset": True,
    }
    owner = {
        "lease_id": "lease",
        "generation": 3,
        "command_seq": 1,
        "command_id": "play",
        "purpose": "playback",
        "bridge_id": "bridge",
        "route_id": "route",
    }
    playlist = SimpleNamespace(play=("lease", 1), receipt="play", intent=8)
    player = SimpleNamespace(
        key="key",
        playlist=playlist,
        _reported=lambda: {
            "playback": "playing",
            "command_seq": 1,
            "finite_headset_ready": True,
        },
        _resolve=AsyncMock(return_value="https://ha.example/response"),
    )
    client = SimpleNamespace(
        lookup=AsyncMock(
            return_value={"kind": "command", "lease_id": "lease", "status": "succeeded"}
        )
    )
    session = SimpleNamespace(
        players={"speaker": player},
        owners={"key": owner},
        uncertain=set(),
        bridges={
            "bridge": SimpleNamespace(
                data={"capabilities": ["finite_headset_resume"]},
                last_update_success=True,
                async_refresh=AsyncMock(),
            )
        },
        data={"bluetooth_devices": {"device": {"device_id": "did"}}},
        audio_input=SimpleNamespace(valid=Mock(return_value=True)),
        locks={"key": asyncio.Lock()},
        client=lambda _: client,
        seek_result=AsyncMock(),
        release=AsyncMock(),
    )
    sent = []

    async def command(key, name, args, *, guard):
        owner["command_seq"] += 1
        owner["command_id"] = name + "-id"
        if not guard():
            return False
        sent.append((name, args))
        return True

    session.command = command
    sat = BluadioSatellite.__new__(BluadioSatellite)
    sat.key = "device"
    sat.sessions = session
    sat.failed = False
    sat.ptt_run = False
    sat.valid = lambda _: True
    return sat, session, config, owner, player, sent


@pytest.mark.asyncio
async def test_active_headset_waits_for_suspension_and_confirmed_finish():
    sat, session, config, owner, _player, sent = rig()
    transition = await sat._prepare_active(config, "epoch")
    assert [item[0] for item in sent] == ["pause", "finite_suspend"]
    assert sent[1][1] == {
        "device_id": "did",
        "connection_epoch": "epoch",
        "expected_command_seq": 2,
        "play_request_id": "play",
        "resume_after": True,
    }
    assert transition["proof"] == {
        "lease_id": "lease",
        "generation": 3,
        "command_seq": 3,
    }
    assert session.seek_result.await_count == 2
    assert await sat._finish_active(transition, "media")
    assert sent[-1] == (
        "finite_finish",
        {"suspend_seq": 3, "url": "https://ha.example/response", "resume": True},
    )
    assert owner["command_seq"] == 4


@pytest.mark.asyncio
async def test_user_control_or_missing_capability_blocks_transition():
    sat, session, config, owner, _player, sent = rig()
    session.bridges["bridge"].data["capabilities"] = []
    with pytest.raises(HomeAssistantError):
        await sat._prepare_active(config, "epoch")
    assert not sent
    session.bridges["bridge"].data["capabilities"] = ["finite_headset_resume"]
    transition = await sat._prepare_active(config, "epoch")
    owner["command_seq"] += 1
    assert not await sat._finish_active(transition, "media")
    assert [item[0] for item in sent] == ["pause", "finite_suspend"]
    await sat._cleanup_transition(transition)
    session.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_user_paused_track_is_not_automatically_resumed():
    sat, _session, config, _owner, player, sent = rig()
    player._reported = lambda: {
        "playback": "paused",
        "command_seq": 1,
        "finite_headset_ready": True,
    }
    transition = await sat._prepare_active(config, "epoch")
    assert [item[0] for item in sent] == ["finite_suspend"]
    assert sent[0][1]["resume_after"] is False
    assert await sat._finish_active(transition, "media")
    assert sent[-1][1]["resume"] is False


@pytest.mark.asyncio
async def test_change_during_finish_wait_does_not_release_newer_control():
    sat, session, config, owner, _player, sent = rig()
    transition = await sat._prepare_active(config, "epoch")

    async def lookup(_request_id):
        owner["command_seq"] += 1
        return {"kind": "command", "lease_id": "lease", "status": "succeeded"}

    session.client(owner).lookup.side_effect = lookup
    assert not await sat._finish_active(transition, "media")
    await sat._cleanup_transition(transition)
    session.release.assert_not_awaited()
    assert [item[0] for item in sent] == ["pause", "finite_suspend", "finite_finish"]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_pipeline_finishes_only_for_unchanged_owner(changed):
    from homeassistant.components.assist_pipeline import (
        PipelineEvent,
        PipelineEventType,
    )

    sat, session, config, owner, _player, sent = rig()
    config.update(output_key="key", pipeline_id="pipeline", ptt_control="")
    session.data["bluetooth_devices"]["device"].update(
        bridge_id="bridge", device_key="key", adapter_id="adapter"
    )
    device = {
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
        "connection_epoch": "epoch",
        "profile_transition": "idle",
        "output_ready": True,
    }
    session.bridges["bridge"].client = SimpleNamespace(
        request=AsyncMock(return_value=device)
    )
    session.device_streams = {
        "bridge": SimpleNamespace(
            devices={"did": device}, bridge=session.bridges["bridge"]
        )
    }
    session.data["audio_input_pending"] = {}
    sat.run_config = config
    sat.run_task = None
    sat.capture_task = None
    sat.ptt_held = False
    sat.tts_response_finished = Mock()
    observed = []

    async def capture(_key, _output, on_frame, *, proof):
        observed.append(proof.copy())
        await on_frame(bytes(640))
        await asyncio.Event().wait()

    async def pipeline(audio):
        assert len(await anext(audio)) == 640
        if changed:
            owner["command_seq"] += 1
        sat.on_pipeline_event(PipelineEvent(PipelineEventType.STT_END))
        sat.on_pipeline_event(
            PipelineEvent(
                PipelineEventType.TTS_END, {"tts_output": {"media_id": "media"}}
            )
        )

    session.audio_input.capture = AsyncMock(side_effect=capture)
    sat.async_accept_pipeline_from_satellite = pipeline
    await sat._run()
    assert observed == [{"lease_id": "lease", "generation": 3, "command_seq": 3}]
    assert ("finite_finish" in [item[0] for item in sent]) is not changed
    session.release.assert_not_awaited()


def test_retention_requires_capability_and_matching_approved_device():
    from custom_components.bluadio.media_player import Player

    player = Player.__new__(Player)
    player._attr_unique_id = "speaker"
    player.key = "key"
    audio = SimpleNamespace(valid=Mock(return_value=True))
    device = {"profile_transition": "idle", "output_ready": True}
    bridge = SimpleNamespace(data={"capabilities": ["finite_headset_resume"]})
    player.sessions = SimpleNamespace(
        bridges={"bridge": bridge},
        audio_input=audio,
        data={
            "audio_assist": {
                "device": {
                    "same_headset": True,
                    "output_id": "speaker",
                    "output_key": "key",
                    "bridge_id": "bridge",
                    "route_id": "route",
                }
            },
            "bluetooth_devices": {
                "device": {
                    "device_id": "did",
                    "speaker_id": "speaker",
                    "device_key": "key",
                    "adapter_id": "adapter",
                }
            },
        },
        device_streams={"bridge": SimpleNamespace(devices={"did": device})},
    )
    route = {"route_id": "route", "adapter_id": "adapter"}
    assert player._finite_headset_approved("bridge", route)
    audio.valid.return_value = None
    assert not player._finite_headset_approved("bridge", route)
    audio.valid.return_value = True
    bridge.data["capabilities"] = []
    assert not player._finite_headset_approved("bridge", route)


@pytest.mark.asyncio
async def test_unready_source_or_stop_during_preflight_never_pauses():
    sat, session, config, _owner, player, sent = rig()
    player._reported = lambda: {
        "playback": "playing",
        "command_seq": 1,
        "finite_headset_ready": False,
    }
    with pytest.raises(HomeAssistantError):
        await sat._prepare_active(config, "epoch")
    assert not sent
    player._reported = lambda: {
        "playback": "playing",
        "command_seq": 1,
        "finite_headset_ready": True,
    }

    async def stop_during_refresh():
        player.playlist.intent += 1

    session.bridges["bridge"].async_refresh.side_effect = stop_during_refresh
    with pytest.raises(HomeAssistantError):
        await sat._prepare_active(config, "epoch")
    assert not sent


@pytest.mark.asyncio
async def test_ptt_released_during_refresh_does_not_pause():
    sat, session, config, _, _, sent = rig()
    sat.ptt_run = sat.ptt_held = True
    session.bridges["bridge"].async_refresh.side_effect = lambda: setattr(
        sat, "ptt_held", False
    )
    with pytest.raises(HomeAssistantError):
        await sat._prepare_active(config, "epoch")
    assert not sent


@pytest.mark.asyncio
async def test_unknown_suspension_does_not_release_replacement_owner():
    sat, session, config, owner, _, sent = rig()
    session.seek_result.side_effect = [None, TimeoutError()]

    async def lookup(_request):
        session.owners["key"] = {**owner, "generation": 4}
        return {"status": "pending"}

    session.client(owner).lookup.side_effect = lookup
    with pytest.raises(TimeoutError):
        await sat._prepare_active(config, "epoch")
    assert [cmd for cmd, _ in sent] == ["pause", "finite_suspend"]
    session.release.assert_not_awaited()
