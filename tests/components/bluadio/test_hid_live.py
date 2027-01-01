"""Optional real-service HID contract test with a fake Bluetooth backend."""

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
from custom_components.bluadio.device_manager import DeviceRegistrations, DeviceStream
from custom_components.bluadio.hid import HidInputManager, default_controls
from custom_components.bluadio.hid_learning import learn_button


class FakeHidBackend:
    def __init__(self):
        self.approved = []
        self.subtype = "keyboard"
        self.state = "connected"

    def set_observer(self, callback):
        self.observer = callback

    def sync_approved(self, devices):
        self.approved = list(devices)

    def status(self, device_id):
        return {
            "state": self.state,
            "subtype": self.subtype,
            "permission_state": "ok",
            "recovery": None,
        }

    def rescan(self):
        pass

    def close(self):
        pass


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
@pytest.mark.parametrize("hid_transport", ["classic", "ble"])
async def test_service_hid_approval_and_media_dedup(
    tmp_path, socket_enabled, hid_transport, mock_service_boot_id
):
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    spec = importlib.util.spec_from_file_location(
        "bluadio_service_device_tests", root / "tests/test_devices.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from bluadio.api import Control
    from bluadio.bluez import AVRCP_UUIDS, HID_CLASSIC, HID_HOGP
    from bluadio.hid_evdev import EV_ABS, EV_KEY, EV_REL
    from bluadio.runtime import Database, Runtime

    context, fingerprint = module._make_ssl(tmp_path)
    db = Database(tmp_path / "hid.sqlite")
    radio, backend = module.FakeDeviceRadio(), FakeHidBackend()
    radio.devices[(module.ADAPTER_ID, module.DEV_ADDR)] = {
        "paired": True,
        "connected": True,
        "name": "Keyboard",
        "uuids": [
            HID_CLASSIC if hid_transport == "classic" else HID_HOGP,
            next(iter(AVRCP_UUIDS)),
            module.BATTERY_SERVICE,
        ],
        "battery_available": False,
        "signal_seq": 1,
    }
    service = Control(
        Runtime(db, lambda: 100.0, radio, None, devices=radio, hid=backend)
    )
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
            bridge = SimpleNamespace(
                last_update_success=True,
                data=await client.state(enrollment["bridge_id"]),
                client=client,
                bridge_id=enrollment["bridge_id"],
            )
            sessions = SimpleNamespace(
                bridges={bridge.bridge_id: bridge},
                entry=SimpleNamespace(data={"speakers": {}}),
                closed=False,
                removing=set(),
                data={},
                save=AsyncMock(),
                device_changed=Mock(),
                restart_device_stream=Mock(),
            )
            manager = DeviceRegistrations(sessions)
            scan = await client.request(
                "POST", "scans", {"scope": "devices", "adapter_id": module.ADAPTER_ID}
            )
            await asyncio.sleep(0.05)
            found = await client.request("GET", "scans/" + scan["scan_id"])
            request_id = await manager.register(
                bridge.bridge_id, found["candidates"][0]
            )
            for _ in range(30):
                result = await manager.finish(request_id)
                if result.get("status") != "pending":
                    break
                await asyncio.sleep(0.1)
            assert result["status"] == "succeeded"
            key, record = next(iter(sessions.data["bluetooth_devices"].items()))
            current = await client.request("GET", "devices/" + record["device_id"])
            # Cross CI also runs against the peer's main branch before merge.
            if current.get("standard_hid_keys"):
                approved = [k for k in default_controls(current) if k != "key_a"]
                assert len(approved) > 64
                code, control = 79, "key_kp1"
            else:
                approved = ["key_f1", "key_playpause", "rel_wheel"]
                code, control = 59, "key_f1"
            await manager.configure(
                key,
                current["config_revision"],
                True,
                False,
                hid_controls=[*approved, "abs_x"],
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            await manager.configure(
                key, current["config_revision"], True, False, "event", hid_enabled=True
            )
            hid = HidInputManager(sessions)
            sessions.device_streams = {
                bridge.bridge_id: DeviceStream(bridge, Mock(), hid_handler=hid.handle)
            }
            observed = Mock()
            hid.listeners[key] = observed
            events = client.device_events()
            assert await sessions.device_streams[bridge.bridge_id].process(
                await asyncio.wait_for(anext(events), 2)
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            epoch = current["connection_epoch"]
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_KEY,
                code=30,
                value=1,
            )  # Unapproved key.
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_KEY,
                code=164,
                value=1,
            )  # AVRCP owns media key.
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_KEY,
                code=code,
                value=1,
            )
            event = await asyncio.wait_for(anext(events), 2)
            assert event["type"] == "hid.input" and event["data"]["control"] == control
            assert await sessions.device_streams[bridge.bridge_id].process(event)
            observed.assert_called_once_with("press", control, None)
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_REL,
                code=8,
                value=1,
            )
            wheel = await asyncio.wait_for(anext(events), 2)
            assert await sessions.device_streams[bridge.bridge_id].process(wheel)
            observed.assert_called_with("scroll_up", "rel_wheel", 1)
            # A node disappearing blocks delivery until the service reports it again.
            backend.state = "unavailable"
            backend.observer(
                {
                    "type": "hid_status",
                    "device_id": record["device_id"],
                    "adapter_id": module.ADAPTER_ID,
                    "address": module.DEV_ADDR,
                    "state": "unavailable",
                }
            )
            assert await sessions.device_streams[bridge.bridge_id].process(
                await asyncio.wait_for(anext(events), 2)
            )
            count = observed.call_count
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_KEY,
                code=59,
                value=0,
            )
            assert await sessions.device_streams[bridge.bridge_id].process(
                await asyncio.wait_for(anext(events), 2)
            )
            assert observed.call_count == count
            backend.state, backend.subtype = "connected", "gamepad"
            backend.observer(
                {
                    "type": "hid_status",
                    "device_id": record["device_id"],
                    "adapter_id": module.ADAPTER_ID,
                    "address": module.DEV_ADDR,
                    "state": "connected",
                }
            )
            assert await sessions.device_streams[bridge.bridge_id].process(
                await asyncio.wait_for(anext(events), 2)
            )
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_ABS,
                code=0,
                value=16384,
                abs_range=(-32768, 32767),
            )
            axis = await asyncio.wait_for(anext(events), 2)
            assert await sessions.device_streams[bridge.bridge_id].process(axis)
            assert observed.call_args.args[:2] == ("axis", "abs_x")
            # Learning uses a second stream and must not send the captured
            # control to the ordinary device stream.
            learning = asyncio.create_task(learn_button(sessions, key))
            for _ in range(100):
                state = service.devices.hid._states.get(record["device_id"])
                if state and state.learn:
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("Learning did not start")
            service.devices.observe_hid_raw(
                record["device_id"],
                connection_epoch=epoch,
                event_type=EV_KEY,
                code=60,
                value=1,
            )
            assert await asyncio.wait_for(learning, 2) == ("key_f2", epoch)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(anext(events), 0.05)
            await events.aclose()
            current = await client.request("GET", "devices/" + record["device_id"])
            await manager.configure(
                key,
                current["config_revision"],
                True,
                False,
                hid_controls=[
                    "key_f1",
                    "key_playpause",
                    "rel_wheel",
                    "abs_x",
                    "key_f2",
                ],
                hid_gesture_controls=["key_f2"],
                learned_button={
                    "id": "stable",
                    "name": "Button",
                    "control": "key_f2",
                    "actions": ["short_press"],
                },
                learned_epoch=epoch,
            )
            current = await client.request("GET", "devices/" + record["device_id"])
            assert current["gesture_controls"] == ["key_f2"]
            connects = sum(call[0] == "connect_device" for call in radio.calls)
            await manager.queue_disable(key, False, False, hid=True)
            assert sessions.data["hid_enabled"][key] is False
            assert await manager.process_disable(key)
            current = await client.request("GET", "devices/" + record["device_id"])
            assert "hid_input" not in current["enabled_features"]
            assert not backend.approved
            assert sum(call[0] == "connect_device" for call in radio.calls) == connects
    finally:
        await server.close()
        db.db.close()
