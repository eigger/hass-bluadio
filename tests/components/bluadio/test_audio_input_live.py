"""Optional S-D7 contract against the service with a fake capture source."""

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from custom_components.bluadio.api import Client
from custom_components.bluadio.audio_input import AudioInputManager
from custom_components.bluadio.device_manager import DeviceRegistrations, DeviceStream


class Capture:
    def __init__(self):
        self.frames = asyncio.Queue()
        self.closed = False

    async def has_source(self, adapter_id, address):
        return {"available": True}

    async def open_capture(self, adapter_id, address, *, valid, on_error):
        return self

    async def read_frame(self):
        return await self.frames.get()

    async def close(self):
        self.closed = True


class Profile:
    def __init__(self):
        self.profile = "a2dp-sink"
        self.calls = []

    async def current_profile(self, adapter_id, address):
        return {
            "profile": self.profile,
            "output_ready": self.profile == "a2dp-sink",
            "input_ready": self.profile != "a2dp-sink",
        }

    async def switch_profile(self, adapter_id, address, target, *, valid):
        assert valid()
        self.profile = target
        self.calls.append(target)
        return {
            "profile": target,
            "output_ready": target == "a2dp-sink",
            "input_ready": target != "a2dp-sink",
        }


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
async def test_microphone_with_service_and_fake_source(
    tmp_path, socket_enabled, mock_service_boot_id
):
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    spec = importlib.util.spec_from_file_location(
        "bluadio_audio_devices", root / "tests/test_devices.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from bluadio.api import Control
    from bluadio.bluez import HFP_HF
    from bluadio.runtime import Database, Runtime

    context, fingerprint = module._make_ssl(tmp_path)
    db, radio, source = (
        Database(tmp_path / "capture.sqlite"),
        module.FakeDeviceRadio(),
        Capture(),
    )
    radio.devices[(module.ADAPTER_ID, module.DEV_ADDR)] = {
        "paired": True,
        "connected": True,
        "name": "Headset",
        "uuids": [HFP_HF],
        "battery_available": False,
        "signal_seq": 1,
    }
    profile = Profile()
    service = Control(
        Runtime(
            db,
            lambda: 100.0,
            radio,
            None,
            devices=radio,
            audio_input=source,
            profile_switch=profile,
        )
    )
    await service.proxy.refresh()
    server = TestServer(service.app())
    await server.start_server(ssl=context)
    try:
        async with ClientSession() as http:
            enrollment, _ = await module._enroll(http, server, fingerprint, service)
            client = Client(
                http,
                str(server.make_url("/")).rstrip("/"),
                fingerprint.fingerprint.hex(),
                enrollment["token"],
            )
            bridge = SimpleNamespace(
                last_update_success=True,
                data=await client.state(enrollment["bridge_id"]),
                client=client,
                bridge_id=enrollment["bridge_id"],
            )
            sessions = SimpleNamespace(
                bridges={bridge.bridge_id: bridge},
                entry=SimpleNamespace(
                    data={"speakers": {"out": {"device_key": "separate-output"}}}
                ),
                closed=False,
                removing=set(),
                data={},
                save=AsyncMock(),
                device_changed=Mock(),
                restart_device_stream=Mock(),
            )
            registrations = DeviceRegistrations(sessions)
            scan = await client.request(
                "POST", "scans", {"scope": "devices", "adapter_id": module.ADAPTER_ID}
            )
            await asyncio.sleep(0.05)
            found = await client.request("GET", "scans/" + scan["scan_id"])
            request_id = await registrations.register(
                bridge.bridge_id, found["candidates"][0]
            )
            for _ in range(30):
                result = await registrations.finish(request_id)
                if result.get("status") != "pending":
                    break
                await asyncio.sleep(0.1)
            assert result["status"] == "succeeded"
            key, record = next(iter(sessions.data["bluetooth_devices"].items()))
            current = await client.request("GET", "devices/" + record["device_id"])
            await registrations.configure(
                key,
                current["config_revision"],
                "battery" in current["enabled_features"],
                False,
                audio_input_enabled=True,
            )
            stream = DeviceStream(bridge, Mock())
            events = client.device_events()
            assert await stream.process(await asyncio.wait_for(anext(events), 2))
            sessions.device_streams = {bridge.bridge_id: stream}
            manager = AudioInputManager(sessions)
            seen = []

            async def frame(data):
                seen.append(len(data))

            task = asyncio.create_task(manager.capture(key, "out", frame))
            for _ in range(100):
                if (
                    service.devices.audio_input.device_status(record["device_id"])[
                        "state"
                    ]
                    == "capturing"
                ):
                    break
                await asyncio.sleep(0.01)
            await source.frames.put(bytes(640))
            for _ in range(100):
                if seen:
                    break
                await asyncio.sleep(0.01)
            await source.frames.put(None)
            await asyncio.wait_for(task, 3)
            assert seen == [640]
            assert source.closed
            assert not sessions.data["audio_input_pending"]
            from uuid import uuid4

            if "audio_input_cancel_missing" in bridge.data["capabilities"]:
                missing = {"request_id": str(uuid4()), "device_id": record["device_id"]}
                sessions.data["audio_input_pending"][key] = {
                    **missing,
                    "bridge_id": bridge.bridge_id,
                }
                await manager.reconcile(key)
                assert key not in sessions.data["audio_input_pending"]
                assert (await client.lookup(missing["request_id"]))[
                    "status"
                ] == "cancelled"

            unclaimed = await client.request(
                "POST",
                "audio-input/sessions",
                {
                    "request_id": str(uuid4()),
                    "device_id": record["device_id"],
                    "max_duration_s": 30,
                    "same_headset": False,
                },
            )
            import aiohttp

            with pytest.raises(aiohttp.WSServerHandshakeError) as rejected:
                await http.ws_connect(
                    client.base
                    + "audio-input/sessions/"
                    + unclaimed["session_id"]
                    + "/stream",
                    headers=client.headers,
                    ssl=client.pin,
                )
            assert rejected.value.status == 401
            await client.request(
                "DELETE", "audio-input/sessions/" + unclaimed["session_id"]
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            await registrations.configure(
                key,
                current["config_revision"],
                "battery" in current["enabled_features"],
                False,
                same_headset_switching=True,
            )
            service.devices.profiles.mark_restored(
                record["device_id"], output_ready=True
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            stream.snapshot({"devices": [current]})
            record["speaker_id"] = "out"
            sessions.entry.data["speakers"]["out"] = {
                "device_key": record["device_key"],
                "fixed": bridge.bridge_id,
            }
            sessions.data["audio_assist"] = {
                key: {"output_id": "out", "same_headset": True}
            }
            sessions.owners = {}
            source.closed = False
            seen.clear()
            task = asyncio.create_task(manager.capture(key, "out", frame))
            for _ in range(100):
                if (
                    service.devices.audio_input.device_status(record["device_id"])[
                        "state"
                    ]
                    == "capturing"
                ):
                    break
                await asyncio.sleep(0.01)
            await source.frames.put(bytes(640))
            for _ in range(100):
                if seen:
                    break
                await asyncio.sleep(0.01)
            await source.frames.put(None)
            await asyncio.wait_for(task, 3)
            for _ in range(100):
                current = await client.request("GET", "devices/" + record["device_id"])
                if (
                    current["profile_transition"] == "idle"
                    and current["output_ready"] is True
                ):
                    break
                await asyncio.sleep(0.01)
            assert seen == [640]
            assert len(profile.calls) == 2
            assert (
                current["profile_transition"] == "idle"
                and current["output_ready"] is True
            )
            await events.aclose()
    finally:
        await server.close()
        db.db.close()
