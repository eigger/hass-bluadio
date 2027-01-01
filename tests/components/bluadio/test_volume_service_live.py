"""Physical-volume commands against the pinned service and a fake radio."""

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from custom_components.bluadio.media_player import Player
from custom_components.bluadio.switch import PhysicalVolumeSync


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
async def test_physical_volume_real_service(
    tmp_path, socket_enabled, mock_service_boot_id, monkeypatch
):
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    monkeypatch.syspath_prepend(str(root / "tests"))
    spec = importlib.util.spec_from_file_location(
        "service_proxy_tests", root / "tests/test_proxy.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from bluadio.devices import DeviceManager, _DeviceRecord
    from bluadio.proxy import Proxy
    from bluadio.runtime import Database, Runtime, Session
    from test_devices import FakeDeviceRadio

    controller = str(uuid4())
    db = Database(tmp_path / "volume.sqlite")
    db.save(Session(controller, bytes(32), "test", ["https://ha.example"]))
    radio = module.Fake()
    clock = [0]
    proxy = Proxy(Runtime(db, lambda: clock[0], radio, radio), lambda *_: None)
    await proxy.refresh()
    x = SimpleNamespace(p=proxy, radio=radio, clock=clock, controller=controller, db=db)
    manager = None
    try:
        grant = await module.register(x)
        proxy.acquire(grant, controller)
        sid, lid = grant["speaker_id"], grant["lease_id"]
        initial = module.command(grant)
        proxy.command(sid, initial)
        await proxy.work[lid]
        original_gain = proxy.speaker(sid)["volume"]
        backend = FakeDeviceRadio()
        epoch, did = str(uuid4()), str(uuid4())
        address = "12:34:56:78:90:AB"
        manager = DeviceManager(db.identity(), db, backend, lambda: clock[0])
        rec = _DeviceRecord(
            did,
            grant["device_key"],
            "onboard",
            address,
            sid,
            False,
            1,
            "Speaker",
            None,
            ["avrcp"],
            "off",
            [],
            connected=True,
            connection_epoch=epoch,
        )
        rec.capabilities = ["avrcp"]
        manager._records[did] = rec
        manager.avrcp.on_connected(did, epoch)
        manager.observe_avrcp_volume(
            did, connection_epoch=epoch, raw_volume=40, available=True, signal_seq=1
        )
        backend.can_write_device_volume = lambda *_: True
        writes = []

        async def write(adapter, addr, raw, *, valid, before_write):
            assert valid()
            before_write()
            writes.append(raw)
            return raw

        backend.write_device_volume = write
        proxy.set_device_volume = manager.set_device_volume
        proxy.mark_mpv_volume = manager.mark_mpv_volume
        key = "bridge/" + did
        record = {
            "bridge_id": "bridge",
            "device_id": did,
            "device_key": grant["device_key"],
            "adapter_id": "onboard",
            "speaker_id": sid,
        }
        stream = SimpleNamespace(
            available=True,
            supported=lambda: True,
            bridge=SimpleNamespace(
                data={"capabilities": ["bluetooth_devices", "avrcp", "device_volume"]}
            ),
            devices={did: manager.get_device(did)},
        )
        owner = {
            **grant,
            "bridge_id": "bridge",
            "command_seq": 1,
            "purpose": "playback",
        }
        player = Player.__new__(Player)
        player.key = grant["device_key"]
        player._attr_unique_id = sid
        player._reported = lambda: proxy.speaker(sid)
        player.async_write_ha_state = Mock()
        client = SimpleNamespace(
            request=AsyncMock(side_effect=lambda method, path: manager.get_device(did))
        )
        sessions = SimpleNamespace(
            data={
                "bluetooth_devices": {key: record},
                "avrcp_modes": {key: "event"},
                "volume_verified": {key: True},
            },
            players={sid: player},
            owners={player.key: owner},
            uncertain=set(),
            device_streams={"bridge": stream},
            bridges={"bridge": stream.bridge},
            locks={player.key: asyncio.Lock()},
            save=AsyncMock(),
            client=lambda _: client,
            device_changed=Mock(),
        )
        player.sessions = sessions

        async def command(_, name, args, *, guard):
            assert guard()
            owner["command_seq"] += 1
            body = {
                "lease_id": lid,
                "generation": grant["generation"],
                "request_id": str(uuid4()),
                "command_seq": owner["command_seq"],
                "command": name,
                "args": args,
            }
            owner["command_id"] = body["request_id"]
            proxy.command(sid, body)
            await proxy.work[lid]
            return True

        async def result(_, lease_id, request_id):
            assert (
                lease_id == lid
                and proxy.book.request(request_id)["status"] == "succeeded"
            )

        sessions.command = command
        sessions.seek_result = result
        monkeypatch.setattr(
            "custom_components.bluadio.switch.DeviceConnection",
            lambda *_: SimpleNamespace(device_info={}),
        )
        switch = PhysicalVolumeSync(sessions, key)
        await switch.async_turn_on()
        assert writes == [] and switch.is_on
        await player._set_physical_volume(key, sessions.data["volume_sync"][key], 0.5)
        assert writes == [64]
        assert manager.get_device(did)["avrcp_volume"]["raw_volume"] == 64
        assert proxy.speaker(sid)["volume"] == original_gain
        await switch.async_turn_off()
        assert not switch.is_on
        assert proxy.speaker(sid)["volume"] == original_gain
        assert manager.get_device(did)["avrcp_volume"]["volume_axis"] == "mpv"
        assert writes == [64]
    finally:
        if manager:
            await manager.stop()
        await proxy.stop()
        db.db.close()
