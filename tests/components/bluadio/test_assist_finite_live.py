"""HA headset transitions against the service with simulated capture and audio."""

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from custom_components.bluadio.assist_satellite import BluadioSatellite


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
async def test_finite_assist_against_service(
    tmp_path, socket_enabled, mock_service_boot_id, monkeypatch
):
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    monkeypatch.syspath_prepend(str(root / "tests"))
    spec = importlib.util.spec_from_file_location(
        "service_finite_protocol", root / "tests/test_finite_protocol.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from test_proxy import lab

    lab_scope = lab.__wrapped__(tmp_path)
    make = await anext(lab_scope)
    finite_scope = module.finite.__wrapped__(make)
    x, grant, manager, did, epoch, calls = await anext(finite_scope)
    try:
        lid, sid, key = grant["lease_id"], grant["speaker_id"], grant["device_key"]
        track_id = x.p.playing[lid]
        owner = {
            **grant,
            "command_seq": 1,
            "command_id": track_id,
            "purpose": "playback",
        }
        config = {
            "output_id": sid,
            "bridge_id": grant["bridge_id"],
            "route_id": grant["route_id"],
            "same_headset": True,
        }
        playlist = SimpleNamespace(play=(lid, 1), receipt=track_id, intent=9)
        player = SimpleNamespace(
            key=key,
            playlist=playlist,
            _reported=lambda: x.p.speaker(sid),
            _resolve=AsyncMock(return_value="https://ha.example/response"),
        )
        client = SimpleNamespace(
            lookup=AsyncMock(side_effect=lambda rid: x.p.book.request(rid))
        )
        sessions = SimpleNamespace(
            players={sid: player},
            owners={key: owner},
            uncertain=set(),
            locks={key: asyncio.Lock()},
            bridges={
                grant["bridge_id"]: SimpleNamespace(
                    data={"capabilities": ["finite_headset_resume"]},
                    last_update_success=True,
                    async_refresh=AsyncMock(),
                )
            },
            data={"bluetooth_devices": {"device": {"device_id": did}}},
            audio_input=SimpleNamespace(valid=Mock(return_value=True)),
            client=lambda _: client,
            release=AsyncMock(),
        )

        async def command(_key, name, args, *, guard):
            owner["command_seq"] += 1
            owner["command_id"] = str(uuid4())
            if not guard():
                return False
            x.p.command(
                sid,
                {
                    "lease_id": lid,
                    "generation": owner["generation"],
                    "command_seq": owner["command_seq"],
                    "request_id": owner["command_id"],
                    "command": name,
                    "args": args,
                },
            )
            return True

        async def confirm(_client, _lease, request_id):
            await x.p.work[lid]
            assert x.p.book.request(request_id)["status"] == "succeeded"

        sessions.command = command
        sessions.seek_result = confirm
        sat = BluadioSatellite.__new__(BluadioSatellite)
        sat.key = "device"
        sat.sessions = sessions
        sat.failed = False
        sat.ptt_run = False
        sat.valid = lambda _: True
        transition = await sat._prepare_active(config, epoch)
        proof = transition["proof"]
        capture = await manager.create_audio_input_session(
            {
                "request_id": str(uuid4()),
                "device_id": did,
                "same_headset": True,
                "pause_confirmed": True,
                "playback_lease": proof,
            }
        )
        await manager.stop_audio_input_session(capture["session_id"])
        async with asyncio.timeout(3):
            while manager.profiles.get(did).state != "idle":
                await asyncio.sleep(0.01)
        assert await sat._finish_active(transition, "media")
        assert calls[-2:] == ["restore", "announce"]
        assert "resume" not in calls  # The original was already paused.
        assert x.p.book.request(owner["command_id"])["status"] == "succeeded"
    finally:
        await finite_scope.aclose()
        await lab_scope.aclose()
