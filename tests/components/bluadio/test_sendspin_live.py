"""Cross-project Sendspin contract test against the real Bluadio service."""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from homeassistant.components.media_player import MediaPlayerState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.media_player import Player
from custom_components.bluadio.sendspin_manager import SendspinManager, SendspinStream
from custom_components.bluadio.sessions import Sessions

pytestmark = pytest.mark.skipif(
    not os.environ.get("BLUADIO_TEST_SERVICE"), reason="Service checkout not supplied"
)


@pytest.fixture
async def live_service(tmp_path, socket_enabled, mock_service_boot_id):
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
            assert "sendspin_discovery" in state["capabilities"]
            assert "sendspin_local_announce" not in state["capabilities"]
            disc = await client.request("GET", "sendspin/discover")
            assert disc == {"servers": []}
            probed = await client.request(
                "POST",
                "sendspin/probe",
                {"url": "ws://ma.local:8927/sendspin"},
            )
            assert probed == {
                "server_id": "probed-server",
                "url": "ws://ma.local:8927/sendspin",
                "name": "Music Assistant",
            }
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

            try:
                yield SimpleNamespace(
                    client=client,
                    service=service,
                    module=module,
                    enrollment=enrollment,
                    pending=pending,
                    transport=transport,
                    outputs=outputs,
                    cbs=cbs,
                    main_stream=main_stream,
                    stream=stream,
                    first=first,
                )
            finally:
                await stream.aclose()
                await main_stream.aclose()
    finally:
        await server.close()
        db.db.close()


async def test_sendspin_end_to_end_with_service(live_service):
    live = live_service
    client, service, module = live.client, live.service, live.module
    enrollment, pending, cbs = live.enrollment, live.pending, live.cbs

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

    state = await client.request("GET", "state")
    metrics = next(
        s["playback_metrics"]
        for s in state["speakers"]
        if s["speaker_id"] == module.SID
    )
    assert metrics["buffer_ms"] >= 0
    assert metrics["late_chunks"] >= 0

    # Individual volume succeeds.
    vol = await client.request(
        "POST",
        f"sendspin/speakers/{module.SID}/commands",
        {"command": "volume_set", "volume": 0.35},
    )
    assert vol["volume"] == 0.35

    # Group handoff succeeds regardless of group_scope when opted in and playing.
    cbs["group_update"](
        {"group_id": "g1", "group_scope": "group", "playback_state": "playing"}
    )
    handoff_body = {
        "controller_id": service.session.controller,
        "device_key": module.KEY,
        "generation": 50,
        "target_source": "mpv",
    }
    for stale in ({}, {"group_id": "old"}):
        with pytest.raises(BridgeError) as err:
            await client.request(
                "POST",
                f"leases/{lease['lease_id']}/handoff",
                {**handoff_body, **stale, "request_id": str(uuid4())},
            )
        assert err.value.code == "preemption_blocked"
    handoff = await client.request(
        "POST",
        f"leases/{lease['lease_id']}/handoff",
        {
            "request_id": str(uuid4()),
            "controller_id": service.session.controller,
            "device_key": module.KEY,
            "generation": 50,
            "target_source": "mpv",
            "group_id": "g1",
        },
    )
    assert handoff["termination_confirmed"] is True
    assert handoff["link_preserved"] is True


@pytest.fixture
async def playing(hass, live_service):
    """Acquire through HA and feed the service WebSocket to the HA stream parser."""
    live = live_service
    mod = live.module
    bid = live.enrollment["bridge_id"]
    entry = MockConfigEntry(
        domain="bluadio",
        data={
            "controller_id": live.service.session.controller,
            "speakers": {
                mod.SID: {
                    "name": "Demo",
                    "device_key": mod.KEY,
                    "routes": {bid: mod.ROUTE},
                }
            },
            "bridges": {bid: {}},
        },
    )
    entry.add_to_hass(hass)
    bridge = SimpleNamespace(
        async_update_listeners=lambda: None,
        bridge_id=bid,
        client=live.client,
        last_update_success=True,
        data=await live.client.state(bid),
    )
    rt = Sessions(hass, entry, {bid: bridge})
    rt.renew_interval = 0.15  # Exercise HA renewal without the normal five-second wait.
    rt.data = {"generations": {}, "held": [], "owners": {}}
    rt.owners = rt.data["owners"]
    rt.levels = {}
    rt.sendspin = SendspinManager(rt)
    stream = SendspinStream(bridge, lambda: None, lambda *_: None)
    rt.sendspin.streams[bid] = stream
    assert await stream.process(live.first)
    player = Player(mod.SID, rt)

    async def receive(kind, state=None):
        async with asyncio.timeout(3):
            async for event in live.stream:
                assert await stream.process(event)
                if event["type"] == kind and (
                    state is None or stream.speakers[mod.SID]["state"] == state
                ):
                    return event["data"]
        pytest.fail("Sendspin socket closed unexpectedly")

    async def reconcile():
        bridge.data = await live.client.state(bid)
        await rt.reconcile(mod.KEY)

    try:
        owner = await rt.acquire(
            mod.KEY,
            mod.SID,
            bid,
            mod.ADAPTER,
            mod.ROUTE,
            source="sendspin",
            source_request_id=live.pending["request_id"],
        )
        live.renewal = rt.renewals[mod.KEY]
        await receive("sendspin.state_changed", "playing")
        assert player.state == MediaPlayerState.PLAYING
        live.player, live.rt, live.owner = player, rt, owner
        live.receive, live.reconcile = receive, reconcile
        yield live
    finally:
        if task := rt.renewals.pop(mod.KEY, None):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def assert_released(live):
    await asyncio.wait_for(live.renewal, timeout=3)
    assert live.module.KEY not in live.rt.owners
    assert live.module.KEY not in live.rt.uncertain
    assert (await live.rt.store.async_load())["owners"] == {}
    assert live.module.KEY not in live.rt.renewals
    assert live.module.KEY not in live.rt.lease_deadlines
    assert live.player.state == MediaPlayerState.IDLE


async def test_natural_end_waits_for_tail(playing):
    live = playing
    live.cbs["stream_end"](["player"])
    await live.reconcile()
    assert live.player.state == MediaPlayerState.PLAYING
    assert live.rt.owners[live.module.KEY] is live.owner
    live.transport.now_val_us = 1_950_000
    await live.receive("sendspin.stream_ended")
    assert live.outputs[0].finished
    assert live.outputs[0].chunks == [b"\x01\x00" * 16]
    assert live.player.state == MediaPlayerState.IDLE
    await assert_released(live)


async def test_format_change_preserves_lease(playing):
    live = playing
    fmt = {"codec": "pcm", "sample_rate": 44100, "channels": 2, "bit_depth": 16}
    live.cbs["stream_start"](fmt)
    live.cbs["audio_chunk"](2_100_000, b"N" * 16, fmt)
    live.transport.now_val_us = 2_050_000
    await live.receive("sendspin.state_changed", "playing")
    async with asyncio.timeout(3):
        while not live.outputs[0].chunks:
            await asyncio.sleep(0.01)
    assert live.outputs[0].rates == [48000, 44100]
    assert live.outputs[0].chunks == [b"N" * 16]
    await live.reconcile()
    assert live.rt.owners[live.module.KEY] is live.owner
    assert live.player.state == MediaPlayerState.PLAYING
    lease = await live.client.request("GET", "leases/" + live.owner["lease_id"])
    assert lease["status"] == "active"
    assert lease["generation"] == live.owner["generation"]
    live.cbs["stream_end"](["player"])
    await live.receive("sendspin.stream_ended")
    await assert_released(live)


async def test_sync_loss_releases_lease(playing):
    live = playing
    live.transport.synced = False
    error = await live.receive("sendspin.error")
    assert error["error_code"] == "sendspin_lead_time_insufficient"
    await live.receive("sendspin.state_changed", "idle")
    assert not live.outputs[0].chunks
    assert live.outputs[0].stopped
    await assert_released(live)


async def test_second_subscriber_preserves_sequence(playing):
    live = playing
    other = live.client.sendspin_events()
    try:
        assert (await anext(other))["type"] == "sendspin.snapshot"
        live.cbs["metadata"]({"title": "New track"})
        await live.receive("sendspin.state_changed")
        assert live.player.state == MediaPlayerState.PLAYING
        assert live.player.media_title == "New track"
    finally:
        await other.aclose()


@pytest.mark.parametrize("channel", ["main_stream", "stream"])
async def test_missing_controller_discards_pending_start(live_service, channel):
    live = live_service
    await getattr(live, channel).aclose()
    async with asyncio.timeout(3):
        while True:
            state = (await live.client.request("GET", "sendspin/state"))["speakers"][0]
            if not state["ready"]:
                break
            await asyncio.sleep(0.01)
    assert state["ready_reason"] == "no_controller"
    assert not state["available"] and state["pending_request"] is None
    replacement = (
        live.client.events()
        if channel == "main_stream"
        else live.client.sendspin_events()
    )
    try:
        await anext(replacement)
        state = (await live.client.request("GET", "sendspin/state"))["speakers"][0]
        assert state["ready"] and not state["failure_reason"]
        assert state["pending_request"] is None
        assert not live.outputs
    finally:
        await replacement.aclose()


@pytest.mark.parametrize("loss", ["stream", "uncertain", "metadata", "end"])
async def test_progress_anchor_and_metadata_cleanup(playing, loss):
    live = playing
    player = live.player
    meta = {
        "timestamp": 1_000_000,
        "title": "Track",
        "artist": "Artist",
        "progress": {
            "track_progress": 1000,
            "track_duration": 60000,
            "playback_speed": 1000,
        },
    }
    live.cbs["metadata"](meta)
    await live.receive("sendspin.state_changed")
    assert player.state == MediaPlayerState.PLAYING
    assert player.media_position == 1 and player.media_duration == 60
    anchor = player.media_position_updated_at
    assert anchor is not None
    live.cbs["group_update"]({"playback_state": "playing"})
    await live.receive("sendspin.state_changed")
    assert player.state == MediaPlayerState.PLAYING
    assert player.media_position_updated_at == anchor
    live.cbs["metadata"](
        {
            **meta,
            "timestamp": 2_000_000,
            "progress": {**meta["progress"], "track_progress": 5000},
        }
    )
    await live.receive("sendspin.state_changed")
    assert player.state == MediaPlayerState.PLAYING
    assert player.media_position == 5 and player.media_position_updated_at > anchor
    if loss == "stream":
        live.rt.sendspin.streams[live.owner["bridge_id"]].invalidate()
        assert player.state is None
    elif loss == "uncertain":
        live.rt.uncertain.add(live.module.KEY)
        assert player.state is None
    elif loss == "metadata":
        live.cbs["metadata"](None)
        await live.receive("sendspin.state_changed")
        assert player.state == MediaPlayerState.PLAYING
    else:
        live.cbs["stream_end"](["player"])
        live.transport.now_val_us = 1_950_000
        await live.receive("sendspin.stream_ended")
        assert player.state == MediaPlayerState.IDLE
    assert player.media_title is None and player.media_artist is None
    assert player.media_position is None and player.media_position_updated_at is None
    assert player.media_duration is None


async def test_live_artwork_and_volume_echo_and_delay(playing):
    """Cross-project test: album art HTTP fetch, volume echo fix, and A2DP delay."""
    live = playing
    jpeg = b"\xff\xd8\xff\xe0" + b"\x22" * 48
    live.cbs["artwork"](0, jpeg)
    await live.receive("sendspin.state_changed")
    assert live.player.media_image_hash is not None
    img, ctype = await live.player.async_get_media_image()
    assert img == jpeg and ctype == "image/jpeg"

    # Clearing artwork removes it from both HA and proxy HTTP endpoint.
    live.cbs["artwork_clear"]()
    await live.receive("sendspin.state_changed")
    assert live.player.media_image_hash is None
    assert await live.player.async_get_media_image() == (None, None)

    # Volume echo regression: HA 20% -> server 80% -> server 20% ends at 20%.
    await live.client.request(
        "POST",
        f"sendspin/speakers/{live.module.SID}/commands",
        {"command": "volume_set", "volume": 0.2},
    )
    live.cbs["server_command"]({"command": "volume", "volume": 80})
    await live.receive("sendspin.state_changed")
    live.cbs["server_command"]({"command": "volume", "volume": 20})
    await live.receive("sendspin.state_changed")
    state = (await live.client.request("GET", "sendspin/state"))["speakers"][0]
    assert state["volume"] == 0.2

    # Output delay fields are exposed in state.
    assert state["output_delay_ms"] == 50.0
    assert state["output_delay_source"] == "default_fallback"


async def test_live_local_overlay_cancel_and_timeout(playing):
    """Send real HA requests through the service while a simulated decoder waits."""
    live = playing
    started = asyncio.Event()
    finished = asyncio.Event()

    async def overlay(*_args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    audio = live.service.runtime.audio
    audio.play_overlay = overlay
    bridge = live.rt.bridges[live.owner["bridge_id"]]
    bridge.data = await live.client.state(bridge.bridge_id)
    ss = live.rt.sendspin
    sid, key = live.module.SID, live.module.KEY

    async def resolve(_mid):
        return "https://ha.example/tts.mp3"

    target = ss.announcement_target(sid, key)
    task = asyncio.create_task(ss.local_announce(sid, key, resolve, "tts", {}, target))
    try:
        await asyncio.wait_for(started.wait(), 2)
        live.cbs["stream_clear"](None)
        with pytest.raises(BridgeError) as stale:
            await asyncio.wait_for(task, 2)
        assert stale.value.status == 409
        assert finished.is_set()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # With the HA stream still behind, the service must reject the original token.
    with pytest.raises(BridgeError) as delayed:
        await ss.local_announce(sid, key, resolve, "tts", {}, target)
    assert delayed.value.status == 409

    async def timeout(*_args):
        raise TimeoutError

    audio.play_overlay = timeout
    async with asyncio.timeout(2):
        while ss.announcement_target(sid, key) == target:
            await live.receive("sendspin.state_changed")
    with pytest.raises(BridgeError) as error:
        await ss.local_announce(
            sid, key, resolve, "tts", {}, ss.announcement_target(sid, key)
        )
    assert error.value.status == 504
    assert error.value.code == "playback_failed"


async def test_live_idle_volume_bound_to_connection(live_service):
    live = live_service
    sid = live.module.SID
    await live.client.request(
        "POST",
        f"sendspin/requests/{live.pending['request_id']}/reject",
        {"reason": "rejected"},
    )
    state = (await live.client.request("GET", "sendspin/state"))["speakers"][0]
    path = f"sendspin/speakers/{sid}/commands"
    body = {
        "idle": True,
        "connection_epoch": state["connection_epoch"],
        "route_id": live.module.ROUTE,
        "command": "volume_set",
        "volume": 0.18,
    }
    with pytest.raises(BridgeError):
        await live.client.request(
            "POST", path, {**body, "connection_epoch": str(uuid4())}
        )
    assert (await live.client.request("POST", path, body))["volume"] == 0.18
    assert live.transport.states[-1][2] == 18
    assert not live.service.proxy.book.live()
    live.cbs["server_command"]({"command": "mute", "mute": True})
    state = (await live.client.request("GET", "sendspin/state"))["speakers"][0]
    assert state["muted"] and state["volume"] == 0.18
    assert state["volume_revision"] == state["mute_revision"] == 1


async def test_live_paired_state_push_and_disconnect(hass, live_service):
    """Verify paired boolean flows from live service push into HA SendspinManager."""
    live = live_service
    mod = live.module
    bid = live.enrollment["bridge_id"]
    entry = MockConfigEntry(
        domain="bluadio",
        data={
            "controller_id": live.service.session.controller,
            "speakers": {
                mod.SID: {
                    "name": "Demo",
                    "device_key": mod.KEY,
                    "routes": {bid: mod.ROUTE},
                }
            },
            "bridges": {bid: {}},
        },
    )
    entry.add_to_hass(hass)
    bridge = SimpleNamespace(
        async_update_listeners=lambda: None,
        bridge_id=bid,
        client=live.client,
        last_update_success=True,
        data=await live.client.state(bid),
    )
    rt = Sessions(hass, entry, {bid: bridge})
    rt.data = {
        "generations": {},
        "held": [],
        "owners": {},
        "sendspin": {
            "servers": {bid: {"enabled": True, "server_id": "ma-1"}},
            "speakers": {
                mod.SID: {"enabled": True, "bridge_id": bid, "route_id": mod.ROUTE}
            },
        },
    }
    rt.owners = rt.data["owners"]
    rt.levels = {}
    ss = SendspinManager(rt)
    rt.sendspin = ss
    stream = SendspinStream(bridge, ss._notify, lambda *_: None)
    ss.streams[bid] = stream
    assert await stream.process(live.first)
    assert ss.speaker_paired(mod.SID) is None

    live.cbs["pairing_changed"](True)
    async with asyncio.timeout(3):
        async for event in live.stream:
            assert await stream.process(event)
            if ss.speaker_paired(mod.SID) is True:
                break
    assert ss.speaker_paired(mod.SID) is True

    live.cbs["disconnect"]()
    async with asyncio.timeout(3):
        async for event in live.stream:
            assert await stream.process(event)
            if ss.speaker_paired(mod.SID) is None:
                break
    assert ss.speaker_paired(mod.SID) is None
