"""Cross-project Sendspin contract test against the real Bluadio service."""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from custom_components.bluadio.api import BridgeError, Client


@pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)
async def test_sendspin_end_to_end_with_service(
    tmp_path, socket_enabled, mock_service_boot_id
):
    root = Path(os.environ["BLUADIO_TEST_SERVICE"])
    spec = importlib.util.spec_from_file_location(
        "bluadio_sendspin_test", root / "tests/test_sendspin.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    dev_spec = importlib.util.spec_from_file_location(
        "bluadio_devices_ssl", root / "tests/test_devices.py"
    )
    assert dev_spec and dev_spec.loader
    dev_mod = importlib.util.module_from_spec(dev_spec)
    dev_spec.loader.exec_module(dev_mod)

    from bluadio.api import Control
    from bluadio.runtime import Database, Runtime

    context, fingerprint = dev_mod._make_ssl(tmp_path)
    db = Database(tmp_path / "live_sendspin.sqlite")
    module._seed_route(db, keep_connected=True)
    radio = module.FakeRadio()
    audio = module.FakeAudio()
    transport = module.FakeSendspinTransport()
    outputs = []

    def make_output():
        out = module.FakeSendspinOutput()
        outputs.append(out)
        return out

    service = Control(
        Runtime(
            db,
            lambda: 100.0,
            radio,
            audio,
            sendspin_transport=transport,
            sendspin_audio=make_output,
        )
    )
    await service.proxy.refresh()
    server = TestServer(service.app())
    await server.start_server(ssl=context)
    try:
        async with ClientSession() as http:
            enrollment, _ = await dev_mod._enroll(http, server, fingerprint, service)
            client = Client(
                http,
                str(server.make_url("/")).rstrip("/"),
                fingerprint.fingerprint.hex(),
                enrollment["token"],
            )
            state = await client.state(enrollment["bridge_id"])
            assert "sendspin" in state["capabilities"]
            assert "sendspin_local_announce" not in state["capabilities"]
            cfg = await client.request("GET", "sendspin/config")
            assert cfg["enabled"] is False
            assert cfg["config_revision"] is None
            await client.request(
                "PUT",
                "sendspin/config",
                {
                    "enabled": True,
                    "config_revision": "live-rev-1",
                    "server": {
                        "url": "ws://ma.local:8927/sendspin",
                        "server_id": "ma-1",
                    },
                    "speakers": {
                        module.SID: {
                            "enabled": True,
                            "route_id": module.ROUTE,
                            "allow_ha_preempt_sendspin": True,
                            "allow_sendspin_preempt_ha": True,
                        }
                    },
                },
            )
            applied_cfg = await client.request("GET", "sendspin/config")
            assert applied_cfg["config_revision"] == "live-rev-1"
            assert applied_cfg["requested_revision"] == "live-rev-1"
            assert applied_cfg["config_status"] == "applied"
            assert "url" not in (applied_cfg.get("server") or {})
            assert module.SID in transport.connected
            # Open both main events stream (HA control subscriber) and Sendspin events stream.
            main_stream = client.events()
            main_snap = await main_stream.__anext__()
            assert main_snap["type"] == "snapshot"
            stream = client.sendspin_events()
            first = await stream.__anext__()
            assert first["type"] == "sendspin.snapshot"
            assert first["sequence"] >= 1

            # Trigger Sendspin start request -> acquire Sendspin lease -> individual volume -> handoff.
            cbs = transport.callbacks[module.SID]
            cbs["stream_start"](
                {"codec": "pcm", "sample_rate": 48000, "channels": 2, "bit_depth": 16}
            )
            cbs["audio_chunk"](
                2_000_000,
                b"\x01\x00" * 16,
                {"sample_rate": 48000, "channels": 2, "bit_depth": 16},
            )
            st = await client.request("GET", "sendspin/state")
            pending = st["speakers"][0]["pending_request"]
            assert pending is not None

            from uuid import uuid4

            lease = await client.request(
                "POST",
                "leases",
                {
                    "controller_id": enrollment.get(
                        "controller_id", service.session.controller
                    ),
                    "bridge_id": enrollment["bridge_id"],
                    "speaker_id": module.SID,
                    "device_key": module.KEY,
                    "adapter_id": module.ADAPTER,
                    "lease_id": str(uuid4()),
                    "generation": 50,
                    "purpose": "playback",
                    "route_id": module.ROUTE,
                    "request_id": str(uuid4()),
                    "source": "sendspin",
                    "source_request_id": pending["request_id"],
                },
            )
            assert lease["source"] == "sendspin"
            await asyncio.sleep(0.05)

            # Individual volume succeeds.
            vol = await client.request(
                "POST",
                f"sendspin/speakers/{module.SID}/commands",
                {"command": "volume_set", "volume": 0.35},
            )
            assert vol["volume"] == 0.35

            # Group handoff blocked while scope is unknown/group.
            cbs["group_update"](
                {"group_id": "g1", "group_scope": "group", "playback_state": "playing"}
            )
            with pytest.raises(BridgeError) as err:
                await client.request(
                    "POST",
                    f"leases/{lease['lease_id']}/handoff",
                    {
                        "request_id": str(uuid4()),
                        "controller_id": service.session.controller,
                        "device_key": module.KEY,
                        "generation": 50,
                        "target_source": "mpv",
                    },
                )
            assert err.value.code == "preemption_blocked"

            # Single-scope handoff succeeds and preserves link.
            cbs["group_update"](
                {"group_id": "g1", "group_scope": "single", "playback_state": "playing"}
            )
            handoff = await client.request(
                "POST",
                f"leases/{lease['lease_id']}/handoff",
                {
                    "request_id": str(uuid4()),
                    "controller_id": service.session.controller,
                    "device_key": module.KEY,
                    "generation": 50,
                    "target_source": "mpv",
                },
            )
            assert handoff["termination_confirmed"] is True
            assert handoff["link_preserved"] is True
            await stream.aclose()
            await main_stream.aclose()
    finally:
        await server.close()
        db.db.close()
