"""Optional cross-project test against a supplied, pinned service checkout."""

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.device_manager import DeviceRegistrations, DeviceStream


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
async def test_real_service_device_registration_and_removal(
    tmp_path, socket_enabled, mock_service_boot_id
):
    """Exercise real HTTPS, SQLite and mock radio with the HA transport/manager."""
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    spec = importlib.util.spec_from_file_location(
        "bluadio_service_device_tests", root / "tests/test_devices.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from bluadio.api import Control
    from bluadio.bluez import AVRCP_UUIDS
    from bluadio.runtime import Database, Runtime

    from custom_components.bluadio.avrcp import AvrcpManager

    context, fingerprint = module._make_ssl(tmp_path)
    db = Database(tmp_path / "service.sqlite")
    radio = module.FakeDeviceRadio()
    radio.devices[(module.ADAPTER_ID, module.DEV_ADDR)] = {
        "paired": False,
        "connected": False,
        "name": "BT Sensor",
        "uuids": [module.BATTERY_SERVICE, next(iter(AVRCP_UUIDS))],
        "battery_percentage": 0,
        "battery_source": "bluez_battery1",
        "battery_available": True,
        "signal_seq": 1,
    }
    service = Control(Runtime(db, lambda: 100.0, radio, None, devices=radio))
    await service.proxy.refresh()
    server = TestServer(service.app())
    await server.start_server(ssl=context)
    try:
        async with ClientSession() as session:
            enrollment, _ = await module._enroll(session, server, fingerprint, service)
            client = Client(
                session,
                str(server.make_url("/")).rstrip("/"),
                fingerprint.fingerprint.hex(),
                enrollment["token"],
            )
            state = await client.state(enrollment["bridge_id"])
            bridge = SimpleNamespace(
                last_update_success=True,
                data=state,
                client=client,
                bridge_id=enrollment["bridge_id"],
            )
            sessions = SimpleNamespace(
                bridges={enrollment["bridge_id"]: bridge},
                entry=SimpleNamespace(data={"speakers": {}}),
                closed=False,
                removing=set(),
                data={},
                save=AsyncMock(),
                device_changed=Mock(),
                restart_device_stream=Mock(),
            )
            manager = DeviceRegistrations(sessions)
            assert DeviceStream(bridge, Mock()).supported()
            scan = await client.request(
                "POST", "scans", {"scope": "devices", "adapter_id": module.ADAPTER_ID}
            )
            await asyncio.sleep(0.05)
            radio.scan_obs(
                {
                    "address": module.DEV_ADDR,
                    "name": "BT Sensor",
                    "sink": False,
                    "audio": False,
                    "uuids": [module.BATTERY_SERVICE],
                    "battery": True,
                    "rssi": -50,
                }
            )
            found = await client.request("GET", "scans/" + scan["scan_id"])
            assert not any(
                call[0] in ("pair_device", "connect_device") for call in radio.calls
            )
            original_request = client.request
            submitted = []

            async def lose_registration_response(method, path, body=None, **kwargs):
                response = await original_request(method, path, body, **kwargs)
                if method == "POST" and path == "devices":
                    submitted.append(body["request_id"])
                    raise BridgeError("Simulated response loss")
                return response

            client.request = lose_registration_response
            with pytest.raises(BridgeError):
                await manager.register(enrollment["bridge_id"], found["candidates"][0])
            client.request = original_request
            request_id = next(iter(sessions.data["device_registrations"]))
            assert submitted == [request_id]
            for _ in range(30):
                result = await manager.finish(request_id)
                if result.get("status") != "pending":
                    break
                await asyncio.sleep(0.1)
            assert result["status"] == "succeeded"
            key, record = next(iter(sessions.data["bluetooth_devices"].items()))
            assert record["device_id"] == result["device_id"]
            await manager.action(key, "connect")
            events = client.device_events()
            stream = DeviceStream(bridge, Mock())
            assert await stream.process(await asyncio.wait_for(anext(events), 2))
            connects = sum(call[0] == "connect_device" for call in radio.calls)
            for sequence, level in ((5, 100), (6, 0)):
                radio.observer(
                    {
                        "type": "battery_changed",
                        "adapter_id": module.ADAPTER_ID,
                        "address": module.DEV_ADDR,
                        "percentage": level,
                        "source": "bluez_battery1",
                        "available": True,
                        "signal_seq": sequence,
                    }
                )
                event = await asyncio.wait_for(anext(events), 2)
                assert event["type"] == "battery.changed"
                assert await stream.process(event)
                assert (
                    stream.devices[record["device_id"]]["battery"]["percentage"]
                    == level
                )
            assert sum(call[0] == "connect_device" for call in radio.calls) == connects
            await events.aclose()
            current = await client.request("GET", "devices/" + record["device_id"])
            assert "avrcp" in current["capabilities"]
            await manager.configure(
                key, current["config_revision"], True, False, "event"
            )
            avrcp = AvrcpManager(sessions)
            sessions.device_streams = {
                enrollment["bridge_id"]: DeviceStream(bridge, Mock(), avrcp.handle)
            }
            sessions.players = {}
            sessions.owners = {}
            observed = Mock()
            avrcp.listeners[key] = observed
            events = client.device_events()
            assert await sessions.device_streams[enrollment["bridge_id"]].process(
                await asyncio.wait_for(anext(events), 2)
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            epoch = current["connection_epoch"]
            assert (
                service.devices.observe_avrcp_command(
                    record["device_id"],
                    command="pause",
                    connection_epoch=epoch,
                    verified_source=False,
                    multiple_candidates=True,
                )
                is None
            )
            assert (
                service.devices.observe_avrcp_command(
                    record["device_id"],
                    command="pause",
                    connection_epoch=epoch,
                    verified_source=True,
                )
                is not None
            )
            for _ in range(4):
                event = await asyncio.wait_for(anext(events), 2)
                assert await sessions.device_streams[enrollment["bridge_id"]].process(
                    event
                )
                if event["type"] == "avrcp.command":
                    break
            observed.assert_called_once_with("pause")
            before_calls = list(radio.calls)
            for signal, raw, muted in ((8, 64, False), (9, None, True)):
                radio.observer(
                    {
                        "type": "avrcp_volume_changed",
                        "adapter_id": module.ADAPTER_ID,
                        "address": module.DEV_ADDR,
                        "raw_volume": raw,
                        "muted": muted,
                        "available": True,
                        "signal_seq": signal,
                    }
                )
                volume_event = await asyncio.wait_for(anext(events), 2)
                assert volume_event["type"] == "avrcp.volume_changed"
                assert await sessions.device_streams[enrollment["bridge_id"]].process(
                    volume_event
                )
                report = sessions.device_streams[enrollment["bridge_id"]].devices[
                    record["device_id"]
                ]["avrcp_volume"]
                assert report["volume"] == round(64 / 127, 4)
                assert report["muted"] is muted
            assert radio.calls == before_calls
            await events.aclose()
            current = await client.request("GET", "devices/" + record["device_id"])
            await manager.configure(key, current["config_revision"], True, False, "off")
            for _ in range(30):
                if any(call[0] == "unregister_avrcp_player" for call in radio.calls):
                    break
                await asyncio.sleep(0.05)
            assert any(call[0] == "unregister_avrcp_player" for call in radio.calls)
            await manager.action(key, "disconnect")
            service.devices.external_bond_users = lambda *_: {"shared_output"}
            with pytest.raises(BridgeError) as rejected:
                await client.request(
                    "DELETE",
                    "devices/" + record["device_id"],
                    params={"unpair": "false"},
                )
            assert rejected.value.code == "shared_device"
            assert (await client.request("GET", "devices/" + record["device_id"]))[
                "device_id"
            ] == record["device_id"]
            await manager.queue_remove(key)
            assert await manager.process_remove(key)
            assert not sessions.data["bluetooth_devices"]
            assert not any(call[0] == "remove_device" for call in radio.calls)
    finally:
        await server.close()
        db.db.close()
