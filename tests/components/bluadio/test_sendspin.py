"""Home Assistant Sendspin automatic switching tests (H-SS1..H-SS4)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.diagnostics import async_get_config_entry_diagnostics
from custom_components.bluadio.media_player import Player
from custom_components.bluadio.sendspin_manager import SendspinManager, SendspinStream
from custom_components.bluadio.sessions import Sessions

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())
BID = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
CONTROLLER = "00000000-0000-4000-8000-000000000002"
ADAPTER = "adapter-demo"
SID = "00000000-0000-4000-8000-000000000003"
ROUTE = "00000000-0000-4000-8000-000000000004"
KEY = "ab" * 32


def _echo_config(body):
    body = body or {}
    srv = body.get("server")
    return {
        "enabled": bool(body.get("enabled")),
        "server": (
            {"server_id": srv["server_id"], "configured": True}
            if isinstance(srv, dict) and srv.get("server_id")
            else None
        ),
        "config_revision": body.get("config_revision"),
        "requested_revision": body.get("config_revision"),
        "config_status": "applied",
        "speakers": json.loads(json.dumps(body.get("speakers", {}))),
    }


@pytest.mark.parametrize(("endpoint", "case"), V1["sendspin"]["http"].items())
async def test_sendspin_transport_contract(endpoint, case):
    session = MagicMock()
    client = Client(session, "https://bridge", "ab" * 32, "test")
    method, path = endpoint.replace("/v1/", "").split(" ")[0:2]
    if case["status"] == 101:
        import aiohttp

        ws = session.ws_connect.return_value.__aenter__.return_value
        ws.__aiter__.return_value = [
            aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(e), "")
            for e in V1["sendspin"]["events"]
        ]
        assert [e async for e in client.sendspin_events()] == V1["sendspin"]["events"]
    elif endpoint.endswith("/artwork"):
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 16
        response = session.get.return_value.__aenter__.return_value
        response.status = case["status"]
        response.content_type = case["response"]["content_type"]
        response.content_length = len(jpeg)

        async def _chunks(_size):
            yield jpeg

        response.content.iter_chunked = _chunks
        assert await client.get_bytes(path) == (jpeg, "image/jpeg")
    else:
        response = session.request.return_value.__aenter__.return_value
        response.status = case["status"]
        response.json = AsyncMock(return_value=case["response"])
        result = await client.request(method, path, case["body"])
        assert result == case["response"]


async def test_older_service_without_sendspin_makes_zero_calls(
    hass: HomeAssistant, monkeypatch
):
    calls = []

    async def request(self, method, path, *args, **kwargs):
        calls.append((method, path))
        if path == "state":
            state = dict(V1["http"]["GET /v1/state"]["response"])
            state["capabilities"] = ["self_update"]
            return state
        return V1["http"][f"{method} /v1/{path}"]["response"]

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": KEY,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not any("sendspin" in path for _, path in calls)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["proxies"][0]["sendspin"]["supported"] is False
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_sendspin_start_preemption_group_and_announce(
    hass: HomeAssistant, monkeypatch
):
    sent = []

    async def request(self, method, path, body=None, *args, **kwargs):
        sent.append((method, path, body))
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path == f"sendspin/speakers/{SID}/commands":
            if body.get("idle"):
                return {
                    "volume": body.get("volume", 0.5),
                    "muted": body.get("muted", False),
                    "status": "sent",
                    "command": body.get("command"),
                }
            return {"status": "sent", "command": body.get("command")}
        if path.endswith("/commands"):
            return {"request_id": body["request_id"]}
        if path == "leases":
            return {
                **body,
                "status": "active",
                "ttl_s": 15,
                "termination_confirmed": False,
            }
        if path.endswith("/handoff"):
            return {
                "lease_id": path.split("/")[1],
                "request_id": body["request_id"],
                "target_source": body["target_source"],
                "status": "released",
                "termination_confirmed": True,
                "link_preserved": True,
                "error_code": None,
            }
        if path.startswith("sendspin/requests/") and path.endswith("/reject"):
            return {"status": "rejected"}
        if path.startswith("leases/"):
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": BID,
                "device_key": KEY,
                "generation": 1,
                "status": "released",
                "termination_confirmed": True,
            }
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    # Keep fixture setup deterministic by pointing device_key to v1.json key.
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_ha_preempt_sendspin=False,
        allow_sendspin_preempt_ha=False,
    )
    stream = ss.streams[BID]
    stream.available = True
    player = rt.players[SID]
    player._attr_volume_level = 0.15
    player._attr_is_volume_muted = True
    levels = stream.speakers[SID] = {
        "speaker_id": SID,
        "state": "idle",
        "route_id": ROUTE,
        "ready": True,
        "connected_to_server": True,
        "connection_epoch": "epoch",
        "volume_revision": 0,
        "mute_revision": 0,
        "volume": 0.5,
        "muted": False,
    }
    stream.changed()
    assert player.volume_level == 0.15 and player.is_volume_muted
    levels.update(volume_revision=1, volume=0.23)
    stream.changed()
    assert player.volume_level == 0.23 and player.is_volume_muted
    levels.update(mute_revision=1, muted=False)
    stream.changed()
    assert not player.is_volume_muted
    await player.async_set_volume_level(0.32)
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "idle": True,
            "command": "volume_set",
            "volume": 0.32,
            "connection_epoch": "epoch",
            "route_id": ROUTE,
        },
    )
    await player.async_mute_volume(True)
    assert sent[-1][2]["muted"] is True and not rt.owners
    levels.update(connection_epoch="reconnect", volume_revision=0, mute_revision=0)
    stream.changed()
    assert player.volume_level == 0.32 and player.is_volume_muted
    stream.speakers.clear()
    # Idle Sendspin start acquires persisted source=sendspin lease.
    await ss.handle_start_requested(
        BID,
        {
            "request_id": "00000000-0000-4000-8000-000000000090",
            "speaker_id": SID,
            "route_id": ROUTE,
            "adapter_id": "adapter-demo",
            "device_key": dev_key,
            "server_id": "ma-1",
        },
    )
    owner = rt.owners[dev_key]
    assert owner["source"] == "sendspin"
    assert owner["source_request_id"] == "00000000-0000-4000-8000-000000000090"

    # Inject group state = playing + metadata + group_scope = group.
    stream: SendspinStream = ss.streams[BID]
    stream.available = True
    stream.speakers[SID] = {
        "speaker_id": SID,
        "state": "playing",
        "group_scope": "group",
        "group_id": "g1",
        "connection_epoch": "epoch-1",
        "controller_active": True,
        "supported_commands": [
            "play",
            "pause",
            "stop",
            "next",
            "previous",
            "seek",
            "repeat_off",
            "repeat_one",
            "repeat_all",
            "shuffle",
            "unshuffle",
        ],
        "volume": 0.4,
        "muted": False,
        "metadata": {"title": "Song", "artist": "Artist"},
    }
    player: Player = rt.players[SID]
    assert player.state == MediaPlayerState.PLAYING
    assert player.media_title == "Song"
    assert player.extra_state_attributes["playback_source"] == "sendspin"
    assert player.extra_state_attributes["sendspin_group_scope"] == "group"

    # A queued stop must never follow a receiver to a new group.
    async with rt.locks[dev_key]:
        queued = hass.async_create_task(player.async_media_stop())
        await asyncio.sleep(0)
        stream.speakers[SID]["group_id"] = "g2"
        sent.clear()
    await queued
    assert not any(path.endswith("/commands") for _, path, _ in sent)
    stream.speakers[SID]["group_id"] = "g1"

    # Transport control forwarded during Sendspin playback even for group scope.
    await player.async_media_stop()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "stop",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    await player.async_media_pause()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "pause",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    await player.async_media_play()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "play",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    await player.async_media_seek(12.5)
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "seek",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "position_ms": 12500,
            "group_id": "g1",
            "connection_epoch": "epoch-1",
        },
    )
    local_modes = player.playlist.repeat, player.playlist.shuffle
    await player.async_set_repeat("all")
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "repeat_all",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    await player.async_set_shuffle(True)
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "shuffle",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )

    assert (player.playlist.repeat, player.playlist.shuffle) == local_modes

    # Unsupported / inactive controller commands still raise sendspin_use_ma.
    stream.speakers[SID]["controller_active"] = False
    with pytest.raises(BridgeError) as err:
        await player.async_media_stop()
    assert err.value.translation_key == "sendspin_use_ma"
    stream.speakers[SID]["controller_active"] = True

    # Preemption disabled blocks HA play_media.
    with pytest.raises(BridgeError) as err:
        await player.async_play_media("audio/mpeg", "https://ha.example/a.mp3")
    assert err.value.translation_key == "sendspin_active"

    # Announcement blocked when no local mixing or approved MA delegation.
    with pytest.raises(BridgeError) as err:
        await player.async_play_media(
            "audio/mpeg", "https://ha.example/tts.mp3", announce=True
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # Circular delegation to a Bluadio media_player is rejected.
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id=player.entity_id,
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # Non-circular MA delegation works ONLY when group_scope == single and
    # registry platform, unique_id == client_id, server_id, and features match.
    from homeassistant.components.media_player import (
        MediaPlayerEntityFeature as Feature,
    )
    from homeassistant.helpers import entity_registry as er

    ma_entry = MockConfigEntry(
        domain="music_assistant",
        data={"server_id": "ma-1"},
    )
    ma_entry.add_to_hass(hass)
    stream: SendspinStream = ss.streams[BID]
    stream.available = True
    stream.server_id = "ma-1"
    stream.speakers[SID]["client_id"] = "internal-uuid-1"
    stream.speakers[SID]["protocol_client_id"] = "peer-id-1"
    stream.speakers[SID]["connected_to_server"] = True
    reg = er.async_get(hass)
    reg.async_get_or_create(
        "media_player",
        "music_assistant",
        "peer-id-1",
        config_entry=ma_entry,
        suggested_object_id="ma_demo",
    )
    hass.states.async_set(
        "media_player.ma_demo",
        "playing",
        {
            "supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE),
            "group_members": ["media_player.ma_demo"],
        },
    )
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_ha_preempt_sendspin=True,
        ma_announce_entity_id="media_player.ma_demo",
    )
    ma_calls = []

    async def fake_play_media(call):
        ma_calls.append(dict(call.data))

    hass.services.async_register("media_player", "play_media", fake_play_media)
    # MA delegation works even when group_scope == "group".
    await player.async_play_media(
        "audio/mpeg", "https://ha.example/tts.mp3", announce=True
    )
    assert len(ma_calls) == 1
    assert ma_calls[0]["entity_id"] == "media_player.ma_demo"
    assert ma_calls[0]["announce"] is True

    # Diagnostics redact server URL and metadata.
    diag = await async_get_config_entry_diagnostics(hass, entry)
    blob = json.dumps(diag)
    assert "ma.local" not in blob
    assert "Song" not in blob
    assert diag["proxies"][0]["sendspin"]["supported"] is True

    # Individual volume/mute allowed during Sendspin playback.
    await player.async_set_volume_level(0.6)
    await player.async_mute_volume(True)
    assert any(
        p == f"speakers/{SID}/commands" and b["command"] == "volume_set"
        for _, p, b in sent
    )
    assert any(
        p == f"speakers/{SID}/commands" and b["command"] == "mute_set"
        for _, p, b in sent
    )

    # Physical AVRCP transport buttons blocked during Sendspin playback.
    sent_before = len(sent)
    await rt.avrcp.handle(
        BID,
        {
            "stream_id": "s1",
            "device_id": "d1",
            "data": {
                "command": "pause",
                "connection_epoch": "e1",
                "input_attribution": "verified",
            },
        },
    )
    assert len(sent) == sent_before

    # group/update stopped / disconnect clears stale metadata and sets state to None.
    stream.speakers[SID]["state"] = "unknown"
    stream.speakers[SID]["metadata"] = None
    assert player.state is None
    assert player.media_title is None

    # Test signed/tokenised URL rejection on MA announcement delegation.
    with pytest.raises(BridgeError) as err:
        await player.async_play_media(
            "audio/mpeg",
            "https://ha.example/api/tts_proxy/secret.mp3?authSig=tok",
            announce=True,
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # Test blocking group/indirect circular target.
    hass.states.async_set(
        "media_player.group_wrap",
        "playing",
        {"group_members": ["media_player.ma_demo", player.entity_id]},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.group_wrap",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # Test next/previous forwarded during Sendspin; sound_mode/assist remain blocked.
    await player.async_media_next_track()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "next",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    await player.async_media_previous_track()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "previous",
            "group_id": "g1",
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "connection_epoch": "epoch-1",
        },
    )
    with pytest.raises(BridgeError) as err:
        await player.async_select_sound_mode("Voice")
    assert err.value.translation_key == "sendspin_use_ma"
    assert (
        await player.async_play_assist(
            "https://ha.example/a.mp3", BID, ROUTE, lambda: True
        )
        is False
    )

    # Diagnostic sensor reports Sendspin status without leaking URLs or metadata.
    assert ss.speaker_status(SID) == "not_ready"

    # Unapproved server or wrong route start request is rejected.
    await ss.handle_start_requested(
        BID,
        {
            "request_id": "00000000-0000-4000-8000-000000000099",
            "speaker_id": SID,
            "route_id": ROUTE,
            "adapter_id": "adapter-demo",
            "device_key": dev_key,
            "server_id": "evil-server",
        },
    )
    assert any(
        p == "sendspin/requests/00000000-0000-4000-8000-000000000099/reject"
        for _, p, _ in sent
    )

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_bidirectional_preemption_and_handoff_failure(
    hass: HomeAssistant, monkeypatch
):
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    handoff_mode = ["ok_link"]
    active_gen = [1]
    sent = []

    async def request(self, method, path, body=None, *args, **kwargs):
        sent.append((method, path, body))
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path.endswith("/commands"):
            return {"request_id": body["request_id"]}
        if path == "leases":
            active_gen[0] = body["generation"]
            return {
                **body,
                "status": "active",
                "ttl_s": 15,
                "termination_confirmed": False,
            }
        if path.endswith("/handoff"):
            if handoff_mode[0] == "reject_409":
                err = BridgeError("preemption_blocked")
                err.status = 409
                err.code = "preemption_blocked"
                raise err
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": BID,
                "speaker_id": SID,
                "device_key": dev_key,
                "adapter_id": "adapter-demo",
                "route_id": ROUTE,
                "purpose": "playback",
                "generation": body["generation"],
                "request_id": body["request_id"],
                "target_source": body["target_source"],
                "status": "released",
                "termination_confirmed": True,
                "link_preserved": handoff_mode[0] == "ok_link",
                "error_code": None,
            }
        if path.startswith("leases/"):
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": BID,
                "speaker_id": SID,
                "device_key": dev_key,
                "adapter_id": "adapter-demo",
                "route_id": ROUTE,
                "purpose": "playback",
                "generation": active_gen[0],
                "status": "active" if handoff_mode[0] == "reject_409" else "released",
                "ttl_s": 15,
                "termination_confirmed": handoff_mode[0] != "reject_409",
            }
        if path.startswith("sendspin/requests/"):
            return {"status": "rejected"}
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_ha_preempt_sendspin=True,
        allow_sendspin_preempt_ha=True,
    )
    # Start mpv owner, then simulate Sendspin handoff with link_preserved=False.
    owner = await rt.acquire(dev_key, SID, BID, "adapter-demo", ROUTE)
    assert owner.get("source", "mpv") == "mpv"
    player: Player = rt.players[SID]
    player.playlist.receipt = "old-receipt"
    handoff_mode[0] = "link_lost"
    rt.bridges[BID].async_set_updated_data(
        {
            **rt.bridges[BID].data,
            "leases": [
                {
                    **{k: v for k, v in owner.items() if k != "accepted"},
                    "status": "active",
                    "ttl_s": 15,
                }
            ],
        }
    )
    await ss.handle_start_requested(
        BID,
        {
            "request_id": "00000000-0000-4000-8000-0000000000a1",
            "speaker_id": SID,
            "route_id": ROUTE,
            "adapter_id": "adapter-demo",
            "device_key": dev_key,
            "server_id": "ma-1",
            "group_scope": "single",
        },
    )
    # Old queue receipt cleared, rejected, and NEVER auto-resumed mpv.
    assert player.playlist.receipt is None
    assert dev_key not in rt.owners
    assert any(
        p == "sendspin/requests/00000000-0000-4000-8000-0000000000a1/reject"
        for _, p, _ in sent
    )

    # Start Sendspin owner; 409 on handoff restores lease & renewal undisturbed.
    ss_owner = await rt.acquire(
        dev_key,
        SID,
        BID,
        "adapter-demo",
        ROUTE,
        source="sendspin",
        source_request_id="00000000-0000-4000-8000-0000000000a2",
    )
    assert ss_owner["source"] == "sendspin"
    handoff_mode[0] = "reject_409"
    with pytest.raises(BridgeError) as err:
        await ss.preempt_for_ha(SID, dev_key)
    assert err.value.translation_key == "sendspin_preemption_blocked"
    assert rt.owners[dev_key] is ss_owner
    assert dev_key not in rt.uncertain
    assert dev_key in rt.renewals

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_options_flow_shows_proxy_menu_only_when_sendspin_supported(
    hass: HomeAssistant, monkeypatch
):
    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {},
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    assert result["step_id"] == "proxy_menu"
    assert "sendspin" in result["menu_options"]
    form = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "sendspin"}
    )
    assert form["type"] == "form" and form["step_id"] == "sendspin"
    done = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            "enabled": True,
            "server_url": "ws://ma.local:8927/sendspin",
            "server_id": "ma-1",
        },
    )
    assert done["type"] == "create_entry"
    assert entry.runtime_data.sendspin.server_config(BID)["enabled"] is True
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_adopt_preserves_sendspin_source_fields(hass: HomeAssistant, monkeypatch):
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["leases"] = [
                {
                    "controller_id": "00000000-0000-4000-8000-000000000002",
                    "bridge_id": BID,
                    "adapter_id": "adapter-demo",
                    "device_key": dev_key,
                    "speaker_id": SID,
                    "lease_id": "00000000-0000-4000-8000-0000000000b1",
                    "purpose": "playback",
                    "generation": 9,
                    "route_id": ROUTE,
                    "source": "sendspin",
                    "source_request_id": "00000000-0000-4000-8000-0000000000b2",
                    "status": "active",
                    "ttl_s": 15,
                    "termination_confirmed": False,
                }
            ]
            return state
        return {
            "status": "released",
            "termination_confirmed": True,
            "lease_id": "00000000-0000-4000-8000-0000000000b1",
            "bridge_id": BID,
            "device_key": dev_key,
            "generation": 9,
            "speaker_id": SID,
            "adapter_id": "adapter-demo",
            "route_id": ROUTE,
            "purpose": "playback",
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "source": "sendspin",
            "source_request_id": "00000000-0000-4000-8000-0000000000b2",
        }

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.seen.clear()
    rt.unchecked.add(BID)
    assert rt.adopt() is True
    assert rt.owners[dev_key]["source"] == "sendspin"
    assert (
        rt.owners[dev_key]["source_request_id"]
        == "00000000-0000-4000-8000-0000000000b2"
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stop_race_with_sendspin_start_does_not_release_sendspin(
    hass: HomeAssistant, monkeypatch
):
    """H-R1: async_media_stop rechecks owner/lease/generation under lock."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    released = []

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path == "leases":
            return {**body, "status": "active", "ttl_s": 15}
        if method == "DELETE" and path.startswith("leases/"):
            released.append(path)
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": BID,
                "device_key": dev_key,
                "generation": 1,
                "status": "released",
                "termination_confirmed": True,
            }
        if path.startswith("sendspin/speakers/"):
            released.append(f"{method} {path} {body}")
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    player: Player = rt.players[SID]
    # Simulate an existing mpv lease when async_media_stop starts waiting for the lock.
    mpv_owner = {
        "lease_id": "00000000-0000-4000-8000-0000000000c1",
        "generation": 1,
        "bridge_id": BID,
        "speaker_id": SID,
        "device_key": dev_key,
        "adapter_id": "adapter-demo",
        "route_id": ROUTE,
        "purpose": "playback",
        "source": "mpv",
        "controller_id": "00000000-0000-4000-8000-000000000002",
    }
    ss_owner = {
        **mpv_owner,
        "lease_id": "00000000-0000-4000-8000-0000000000c2",
        "generation": 2,
        "source": "sendspin",
        "source_request_id": "00000000-0000-4000-8000-0000000000c3",
    }
    # An idle stop must also leave a newly acquired session alone.
    await rt.locks[dev_key].acquire()
    stop_task = hass.async_create_task(player.async_media_stop())
    await asyncio.sleep(0)
    rt.owners[dev_key] = ss_owner
    rt.locks[dev_key].release()
    await stop_task
    assert released == []
    assert rt.owners[dev_key] is ss_owner

    rt.owners[dev_key] = mpv_owner
    await rt.locks[dev_key].acquire()
    stop_task = hass.async_create_task(player.async_media_stop())
    await asyncio.sleep(0)
    # While stop is waiting on the lock, Sendspin takes over.
    rt.owners[dev_key] = ss_owner
    rt.locks[dev_key].release()
    await stop_task
    assert released == []
    assert rt.owners[dev_key] is ss_owner
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_ma_announce_target_validation_strict(hass: HomeAssistant, monkeypatch):
    """H-R2: Reject non-MA, mismatched unique_id, replaced entity, missing features."""
    from homeassistant.components.media_player import (
        MediaPlayerEntityFeature as Feature,
    )
    from homeassistant.helpers import entity_registry as er

    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    stream: SendspinStream = ss.streams[BID]
    stream.available = True
    stream.server_id = "ma-1"
    stream.speakers[SID] = {
        "speaker_id": SID,
        "client_id": "sqlite-uuid-123",
        "protocol_client_id": "peer-123",
        "connected_to_server": True,
        "state": "playing",
        "group_scope": "single",
    }
    reg = er.async_get(hass)
    # 1. Non-MA platform rejected.
    other_entry = MockConfigEntry(domain="dlna_dmr", data={})
    other_entry.add_to_hass(hass)
    reg.async_get_or_create(
        "media_player",
        "dlna_dmr",
        "peer-123",
        config_entry=other_entry,
        suggested_object_id="other",
    )
    hass.states.async_set(
        "media_player.other",
        "playing",
        {"supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE)},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.other",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # 2. MA entity matching internal SQLite UUID (instead of protocol_client_id) rejected.
    ma_entry = MockConfigEntry(domain="music_assistant", data={"server_id": "ma-1"})
    ma_entry.add_to_hass(hass)
    reg.async_get_or_create(
        "media_player",
        "music_assistant",
        "sqlite-uuid-123",
        config_entry=ma_entry,
        suggested_object_id="wrong_id",
    )
    hass.states.async_set(
        "media_player.wrong_id",
        "playing",
        {"supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE)},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.wrong_id",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # 3. Missing server_id proof rejected.
    ma_no_srv = MockConfigEntry(domain="music_assistant", data={})
    ma_no_srv.add_to_hass(hass)
    reg.async_get_or_create(
        "media_player",
        "music_assistant",
        "peer-123",
        config_entry=ma_no_srv,
        suggested_object_id="no_srv",
    )
    hass.states.async_set(
        "media_player.no_srv",
        "playing",
        {"supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE)},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.no_srv",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # 4. MA entity with mismatched unique_id rejected.
    reg.async_get_or_create(
        "media_player",
        "music_assistant",
        "different-player",
        config_entry=ma_entry,
        suggested_object_id="wrong_room",
    )
    hass.states.async_set(
        "media_player.wrong_room",
        "playing",
        {"supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE)},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.wrong_room",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # 5. Missing supported_features rejected.
    reg.async_get_or_create(
        "media_player",
        "music_assistant",
        "prefix_peer-123",
        config_entry=ma_entry,
        suggested_object_id="right_room",
    )
    hass.states.async_set("media_player.right_room", "playing", {})
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.right_room",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"

    # 6. Disconnected / missing protocol_client_id rejected.
    stream.speakers[SID]["connected_to_server"] = False
    hass.states.async_set(
        "media_player.right_room",
        "playing",
        {"supported_features": int(Feature.PLAY_MEDIA | Feature.MEDIA_ANNOUNCE)},
    )
    with pytest.raises(BridgeError) as err:
        await ss.set_speaker_config(
            SID,
            enabled=True,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.right_room",
        )
    assert err.value.translation_key == "sendspin_announce_blocked"
    stream.speakers[SID]["connected_to_server"] = True

    # 7. Valid binding succeeds, then replacing entity unique_id blocks announce.
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        ma_announce_entity_id="media_player.right_room",
    )
    rt.owners[dev_key] = {
        "lease_id": "00000000-0000-4000-8000-0000000000d1",
        "generation": 1,
        "bridge_id": BID,
        "speaker_id": SID,
        "device_key": dev_key,
        "adapter_id": "adapter-demo",
        "route_id": ROUTE,
        "purpose": "playback",
        "source": "sendspin",
        "controller_id": "00000000-0000-4000-8000-000000000002",
    }
    approval = ss.speaker_config(SID)["ma_announce_binding"]
    for enabled in (False, True):
        await ss.set_speaker_config(
            SID,
            enabled=enabled,
            bridge_id=BID,
            route_id=ROUTE,
            ma_announce_entity_id="media_player.right_room",
        )
        assert ss.speaker_config(SID)["ma_announce_binding"] == approval
    reg.async_update_entity("media_player.right_room", new_unique_id="replaced-id")
    with pytest.raises(BridgeError) as err:
        await ss.handle_announce(
            SID, dev_key, "audio/mpeg", "https://ha.example/tts.mp3", {}
        )
    assert err.value.translation_key == "sendspin_announce_blocked"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_ha_preempt_validates_url_before_handoff_and_pins_exact_proxy(
    hass: HomeAssistant, monkeypatch
):
    """H-R3: Invalid URL never preempts; valid preempt plays only on preempted proxy."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    handoff_calls = []
    acquire_bridges = []
    active_gen = [1]

    async def request(self, method, path, body=None, *args, **kwargs):
        is_b2 = "bridge2" in self.base
        cur_bid = bid2 if is_b2 else BID
        cur_route = route2 if is_b2 else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path.endswith("/handoff"):
            handoff_calls.append(cur_bid)
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": cur_bid,
                "speaker_id": SID,
                "device_key": dev_key,
                "adapter_id": "adapter-demo",
                "route_id": cur_route,
                "purpose": "playback",
                "generation": body["generation"],
                "request_id": body["request_id"],
                "target_source": body["target_source"],
                "status": "released",
                "termination_confirmed": True,
                "link_preserved": True,
                "error_code": None,
            }
        if path == "leases":
            acquire_bridges.append(cur_bid)
            active_gen[0] = body["generation"]
            return {**body, "status": "active", "ttl_s": 15}
        if path.endswith("/commands"):
            return {"request_id": body["request_id"]}
        if path.startswith("leases/"):
            return {
                "lease_id": path.split("/")[1],
                "controller_id": "00000000-0000-4000-8000-000000000002",
                "bridge_id": cur_bid,
                "speaker_id": SID,
                "device_key": dev_key,
                "adapter_id": "adapter-demo",
                "route_id": cur_route,
                "purpose": "playback",
                "generation": active_gen[0],
                "status": "released",
                "termination_confirmed": True,
            }
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "preferred": bid2,  # Different from the preempted proxy BID!
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_ha_preempt_sendspin=True,
    )
    ss_owner = await rt.acquire(
        dev_key,
        SID,
        BID,
        "adapter-demo",
        ROUTE,
        source="sendspin",
        source_request_id="00000000-0000-4000-8000-0000000000e1",
    )
    acquire_bridges.clear()
    rt.bridges[BID].async_set_updated_data(
        {
            **rt.bridges[BID].data,
            "leases": [
                {
                    **{k: v for k, v in ss_owner.items() if k != "accepted"},
                    "status": "active",
                    "ttl_s": 15,
                }
            ],
        }
    )
    player: Player = rt.players[SID]

    # Invalid URL fails BEFORE calling handoff; Sendspin stays active.
    with pytest.raises(BridgeError):
        await player.async_play_media("audio/mpeg", "ftp://invalid.example/a.mp3")
    assert handoff_calls == []
    assert rt.owners[dev_key] is ss_owner

    # Valid URL preempts BID and acquires on BID ONLY (never switches to preferred bid2).
    await player.async_play_media("audio/mpeg", "https://ha.example/valid.mp3")
    assert handoff_calls == [BID]
    assert acquire_bridges == [BID]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_set_speaker_config_atomic_migration_and_rollback(
    hass: HomeAssistant, monkeypatch
):
    """H-R4: Disable old proxy before enabling new; rollback and report failure."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    push_order = []
    fail_bridge = [None]

    async def request(self, method, path, body=None, *args, **kwargs):
        cur_bid = bid2 if "bridge2" in self.base else BID
        cur_route = route2 if "bridge2" in self.base else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config":
            push_order.append(
                (cur_bid, bool(body.get("speakers", {}).get(SID, {}).get("enabled")))
            )
            if fail_bridge[0] == cur_bid:
                err = BridgeError("apply_failed")
                err.status = 422
                raise err
            return _echo_config(body)
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_server_config(
        bid2, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    push_order.clear()
    # Initial enable failure rolls back and raises instead of reporting saved.
    fail_bridge[0] = BID
    with pytest.raises(BridgeError):
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
    assert ss.speaker_config(SID) == {}

    # Successful enable on BID.
    fail_bridge[0] = None
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is True
    )
    push_order.clear()

    # Migration fails to disable old BID -> bid2 is NEVER enabled, BID stays intact.
    fail_bridge[0] = BID
    with pytest.raises(BridgeError):
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
    assert push_order == [(BID, False)]
    assert ss.speaker_config(SID)["bridge_id"] == BID
    assert ss.speaker_config(SID)["enabled"] is True

    # Migration succeeds: old BID disabled FIRST, then bid2 enabled.
    fail_bridge[0] = None
    push_order.clear()
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
        is True
    )
    assert push_order == [(BID, False), (bid2, True)]

    # Disable failure marks pending_disable and returns False (deferred).
    fail_bridge[0] = bid2
    assert (
        await ss.set_speaker_config(SID, enabled=False, bridge_id=bid2, route_id=route2)
        is False
    )
    assert ss.speaker_status(SID) == "pending_disable"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_sendspin_preempt_ha_allows_unknown_group_scope_when_opted_in(
    hass: HomeAssistant, monkeypatch
):
    """mpv -> Sendspin preemption works for unknown group_scope when opted in."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    rejected = []
    handoffs = []

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path == "leases":
            return {**body, "status": "active", "ttl_s": 15}
        if path.startswith("leases/") and path.endswith("/handoff"):
            handoffs.append((path, dict(body)))
            return {
                "lease_id": path.split("/")[1],
                "request_id": body["request_id"],
                "controller_id": body["controller_id"],
                "bridge_id": BID,
                "speaker_id": SID,
                "adapter_id": "adapter-demo",
                "device_key": body["device_key"],
                "generation": body["generation"],
                "target_source": body["target_source"],
                "status": "released",
                "termination_confirmed": True,
                "link_preserved": True,
                "error_code": None,
            }
        if path.startswith("sendspin/requests/") and path.endswith("/reject"):
            rejected.append((path, body.get("reason")))
            return {"status": "rejected"}
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_sendspin_preempt_ha=False,
    )
    owner = await rt.acquire(dev_key, SID, BID, "adapter-demo", ROUTE)
    await ss.handle_start_requested(
        BID,
        {
            "request_id": "00000000-0000-4000-8000-0000000000g0",
            "speaker_id": SID,
            "route_id": ROUTE,
            "adapter_id": "adapter-demo",
            "device_key": dev_key,
            "server_id": "ma-1",
            "group_scope": "unknown",
        },
    )
    assert rt.owners[dev_key] is owner
    assert any(r == "preemption_disabled" for _, r in rejected)

    rejected.clear()
    await ss.set_speaker_config(
        SID, enabled=True, bridge_id=BID, route_id=ROUTE, allow_sendspin_preempt_ha=True
    )
    await ss.handle_start_requested(
        BID,
        {
            "request_id": "00000000-0000-4000-8000-0000000000g1",
            "speaker_id": SID,
            "route_id": ROUTE,
            "adapter_id": "adapter-demo",
            "device_key": dev_key,
            "server_id": "ma-1",
            "group_scope": "unknown",
        },
    )
    assert len(handoffs) == 1
    assert rt.owners[dev_key]["source"] == "sendspin"
    assert not any(r == "preemption_blocked" for _, r in rejected)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_set_speaker_config_reconciles_lost_response_and_pending_apply(
    hass: HomeAssistant, monkeypatch
):
    """H-R6: Uncertain PUT reconciles via GET instead of blind rollback."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    actual_cfg = {
        BID: {"enabled": False, "server": None, "speakers": {}},
        bid2: {"enabled": False, "server": None, "speakers": {}},
    }
    mode = {}  # cur_bid -> "lost_after_apply" | "lost_and_get_fails"
    put_bids = []

    async def request(self, method, path, body=None, *args, **kwargs):
        cur_bid = bid2 if "bridge2" in self.base else BID
        cur_route = route2 if "bridge2" in self.base else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config" and method == "GET":
            if mode.get(cur_bid) == "lost_and_get_fails":
                raise BridgeError("offline")
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        if path == "sendspin/config" and method == "PUT":
            put_bids.append(cur_bid)
            if mode.get(cur_bid) == "lost_after_apply":
                actual_cfg[cur_bid] = _echo_config(body)
                raise BridgeError("response_lost")
            if mode.get(cur_bid) == "lost_and_get_fails":
                raise BridgeError("response_lost")
            actual_cfg[cur_bid] = _echo_config(body)
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_server_config(
        bid2, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )

    # 1. Service applied PUT, response lost -> GET confirms applied (no mismatch rollback!).
    mode[BID] = "lost_after_apply"
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is True
    )
    assert ss.speaker_config(SID)["enabled"] is True
    assert ss.speaker_config(SID)["bridge_id"] == BID
    assert BID not in ss._config()["pending_apply"]

    # 2. Uncertain old-bridge disable during migration NEVER activates new bridge.
    put_bids.clear()
    mode[BID] = "lost_and_get_fails"
    with pytest.raises(BridgeError):
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
    assert bid2 not in put_bids
    assert ss.speaker_config(SID)["bridge_id"] == BID
    assert ss.speaker_status(SID) == "pending_apply"

    # 3. sync_bridge clears pending_apply once proxy responds again.
    mode[BID] = None
    await ss.sync_bridge(BID)
    assert BID not in ss._config()["pending_apply"]
    assert ss.speaker_status(SID) != "pending_apply"

    # 4. Target enable lost + GET fails -> returns False (deferred) and marks pending_apply.
    mode[bid2] = "lost_and_get_fails"
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
        is False
    )
    assert ss.speaker_status(SID) == "pending_apply"
    mode[bid2] = None
    await ss.sync_bridge(bid2)
    assert bid2 not in ss._config()["pending_apply"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unconfirmed_disable_blocks_enabling_other_proxy_across_steps(
    hass: HomeAssistant, monkeypatch
):
    """H-R7: Unconfirmed disable on proxy A blocks enabling proxy B in a separate step."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    actual_cfg = {
        BID: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
        bid2: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
    }
    offline = set()
    put_bids = []

    async def request(self, method, path, body=None, *args, **kwargs):
        cur_bid = bid2 if "bridge2" in self.base else BID
        cur_route = route2 if "bridge2" in self.base else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config" and method == "GET":
            if cur_bid in offline:
                raise BridgeError("offline")
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        if path == "sendspin/config" and method == "PUT":
            put_bids.append(cur_bid)
            if cur_bid in offline:
                raise BridgeError("offline")
            actual_cfg[cur_bid] = _echo_config(body)
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_server_config(
        bid2, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is True
    )
    # Proxy A goes offline; disabling speaker returns False and records pending_speaker_disable.
    offline.add(BID)
    assert (
        await ss.set_speaker_config(SID, enabled=False, bridge_id=BID, route_id=ROUTE)
        is False
    )
    assert BID in ss._config()["pending_speaker_disable"][SID]
    assert ss.speaker_status(SID) == "pending_disable"

    # Separate attempt to enable proxy B MUST be blocked until proxy A confirms disable!
    put_bids.clear()
    with pytest.raises(BridgeError):
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
    assert bid2 not in put_bids
    assert ss.speaker_config(SID)["enabled"] is False
    assert BID in ss._config()["pending_speaker_disable"][SID]

    # Once proxy A recovers and sync_bridge confirms disable, enabling proxy B succeeds.
    offline.discard(BID)
    await ss.sync_bridge(BID)
    assert SID not in ss._config()["pending_speaker_disable"]
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
        is True
    )
    assert ss.speaker_config(SID)["bridge_id"] == bid2
    assert ss.speaker_config(SID)["enabled"] is True
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_url_only_server_update_lost_response_not_falsely_confirmed(
    hass: HomeAssistant, monkeypatch
):
    """H-R8 / S-R10: URL-only update with same server_id relies on config_revision."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    actual_cfg = {
        "enabled": False,
        "server": None,
        "config_revision": None,
        "requested_revision": None,
        "config_status": "applied",
        "speakers": {},
    }
    mode = [None]  # None | "drop_before_apply" | "drop_and_offline"
    seen_urls = []

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            return state
        if path == "sendspin/config" and method == "GET":
            if mode[0] == "drop_and_offline":
                raise BridgeError("offline")
            return json.loads(json.dumps(actual_cfg))
        if path == "sendspin/config" and method == "PUT":
            if body.get("server"):
                seen_urls.append(body["server"]["url"])
            if mode[0] in ("drop_before_apply", "drop_and_offline"):
                raise BridgeError("response_lost")
            actual_cfg.update(_echo_config(body))
            return json.loads(json.dumps(actual_cfg))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://old.local:8927/sendspin", server_id="ma-1"
    )
    rev1 = actual_cfg["config_revision"]
    assert rev1 is not None

    # URL-only change dropped before reaching service -> GET returns rev1 != rev2 -> NOT confirmed!
    mode[0] = "drop_before_apply"
    with pytest.raises(BridgeError):
        await ss.set_server_config(
            BID, enabled=True, url="ws://new.local:8927/sendspin", server_id="ma-1"
        )
    assert ss.server_config(BID)["url"] == "ws://old.local:8927/sendspin"
    assert actual_cfg["config_revision"] == rev1

    # URL-only change with both PUT and GET failing -> stays pending_apply until sync_bridge!
    mode[0] = "drop_and_offline"
    with pytest.raises(BridgeError):
        await ss.set_server_config(
            BID, enabled=True, url="ws://new.local:8927/sendspin", server_id="ma-1"
        )
    assert BID in ss._config()["pending_apply"]
    rev3 = ss._config()["revisions"][BID]
    assert rev3 != rev1

    # When service comes back, sync_bridge sees rev1 != rev3 and pushes ws://new.local!
    mode[0] = None
    seen_urls.clear()
    await ss.sync_bridge(BID)
    assert BID not in ss._config()["pending_apply"]
    assert actual_cfg["config_revision"] == rev3
    assert seen_urls == ["ws://new.local:8927/sendspin"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_sync_bridge_race_cannot_reenable_disabled_proxy(
    hass: HomeAssistant, monkeypatch
):
    """H-R9: Serialized config_lock & epoch prevent stale sync_bridge from re-enabling A."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    actual_cfg = {
        BID: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
        bid2: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
    }
    offline = set()
    gate = asyncio.Event()
    entered_sync_get = asyncio.Event()
    gate_next_get = [False]
    put_log = []

    async def request(self, method, path, body=None, *args, **kwargs):
        cur_bid = bid2 if "bridge2" in self.base else BID
        cur_route = route2 if "bridge2" in self.base else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config" and method == "GET":
            if cur_bid == BID and gate_next_get[0]:
                gate_next_get[0] = False
                entered_sync_get.set()
                await gate.wait()
            if cur_bid in offline:
                raise BridgeError("offline")
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        if path == "sendspin/config" and method == "PUT":
            spk_enabled = bool(body.get("speakers", {}).get(SID, {}).get("enabled"))
            put_log.append((cur_bid, spk_enabled))
            if cur_bid in offline:
                raise BridgeError("offline")
            actual_cfg[cur_bid] = {
                "enabled": bool(body.get("enabled")),
                "server": {"server_id": body["server"]["server_id"], "configured": True}
                if body.get("server")
                else None,
                "config_revision": body.get("config_revision"),
                "requested_revision": body.get("config_revision"),
                "config_status": "applied",
                "speakers": json.loads(json.dumps(body.get("speakers", {}))),
            }
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_server_config(
        bid2, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )

    # Enable A fails while offline -> pending_apply[A].
    offline.add(BID)
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is False
    )
    assert BID in ss._config()["pending_apply"]

    # A recovers, background sync_bridge(A) starts and blocks inside GET.
    offline.discard(BID)
    gate_next_get[0] = True
    sync_task = hass.async_create_task(ss.sync_bridge(BID))
    await entered_sync_get.wait()

    # While sync_bridge(A) is in flight, user disables A and enables B.
    disable_task = hass.async_create_task(
        ss.set_speaker_config(SID, enabled=False, bridge_id=BID, route_id=ROUTE)
    )
    await asyncio.sleep(0)
    gate.set()
    await sync_task
    assert await disable_task is True
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
        is True
    )
    # Final remote state MUST have A disabled and B enabled, with zero pending items.
    assert actual_cfg[BID]["speakers"].get(SID, {}).get("enabled") is False
    assert actual_cfg[bid2]["speakers"].get(SID, {}).get("enabled") is True
    assert ss._config()["pending_apply"] == {}
    assert ss._config()["pending_disable"] == {}
    assert ss._config()["pending_speaker_disable"] == {}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reconcile_rejects_draining_status_during_teardown(
    hass: HomeAssistant, monkeypatch
):
    """S-R12 (HA side): draining/incomplete revision never satisfies disable confirmation."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    bid2 = "00000000-0000-4000-8000-0000000000f2"
    route2 = "00000000-0000-4000-8000-0000000000f4"
    actual_cfg = {
        BID: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
        bid2: {
            "enabled": False,
            "server": None,
            "config_revision": None,
            "requested_revision": None,
            "config_status": "applied",
            "speakers": {},
        },
    }
    draining_a = [False]
    put_bids = []

    async def request(self, method, path, body=None, *args, **kwargs):
        cur_bid = bid2 if "bridge2" in self.base else BID
        cur_route = route2 if "bridge2" in self.base else ROUTE
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["bridge_id"] = cur_bid
            state["capabilities"] = ["self_update", "sendspin"]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(
                route_id=cur_route, connection="connected", keep_connected=True
            )
            return state
        if path == "sendspin/config" and method == "GET":
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        if path == "sendspin/config" and method == "PUT":
            put_bids.append(cur_bid)
            if cur_bid == BID and draining_a[0]:
                # Service accepted requested_revision but teardown is still draining.
                actual_cfg[BID]["requested_revision"] = body.get("config_revision")
                actual_cfg[BID]["config_status"] = "draining"
                raise BridgeError("response_lost")
            actual_cfg[cur_bid] = {
                "enabled": bool(body.get("enabled")),
                "server": {"server_id": body["server"]["server_id"], "configured": True}
                if body.get("server")
                else None,
                "config_revision": body.get("config_revision"),
                "requested_revision": body.get("config_revision"),
                "config_status": "applied",
                "speakers": json.loads(json.dumps(body.get("speakers", {}))),
            }
            return json.loads(json.dumps(actual_cfg[cur_bid]))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge1",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                },
                bid2: {
                    "address": "https://bridge2",
                    "fingerprint": "cd" * 32,
                    "token": "t",
                },
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE, bid2: route2},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"], bid2: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_server_config(
        bid2, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is True
    )
    # Disable A while A reports draining -> NOT confirmed!
    draining_a[0] = True
    assert (
        await ss.set_speaker_config(SID, enabled=False, bridge_id=BID, route_id=ROUTE)
        is False
    )
    assert BID in ss._config()["pending_speaker_disable"][SID]
    # Enabling B while A is still draining MUST be blocked!
    put_bids.clear()
    with pytest.raises(BridgeError):
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
    assert bid2 not in put_bids
    # Once A finishes draining and reports applied, enabling B succeeds!
    draining_a[0] = False
    await ss.sync_bridge(BID)
    assert SID not in ss._config()["pending_speaker_disable"]
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=bid2, route_id=route2)
        is True
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_incomplete_put_and_get_config_responses_rejected(
    hass: HomeAssistant, monkeypatch
):
    """H-R10: Empty PUT {} and GET missing config_status are never treated as applied."""
    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    get_reply = [{}]
    put_reply = [{}]

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = ["self_update", "sendspin"]
            return state
        if path == "sendspin/config" and method == "GET":
            return json.loads(json.dumps(get_reply[0]))
        if path == "sendspin/config" and method == "PUT":
            if put_reply[0] == "echo":
                return _echo_config(body)
            return json.loads(json.dumps(put_reply[0]))
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ss: SendspinManager = entry.runtime_data.sendspin

    # Enable server with valid response first.
    put_reply[0] = "echo"
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )

    # Empty {} PUT + {} GET MUST stay pending_apply (not confirmed).
    put_reply[0] = {}
    get_reply[0] = {}
    assert (
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        is False
    )
    assert BID in ss._config()["pending_apply"]

    # GET missing config_status MUST return "unknown" even when revision matches.
    expected = ss._build_proxy_payload(
        BID, config_revision=ss._config()["revisions"][BID]
    )
    get_reply[0] = {
        "enabled": expected["enabled"],
        "server": {"server_id": "ma-1", "configured": True},
        "config_revision": expected["config_revision"],
        "speakers": expected["speakers"],
    }
    assert await ss._reconcile_bridge_config(BID, expected) == "unknown"

    # Once config_status == "applied" is included, reconcile returns "applied".
    get_reply[0]["config_status"] = "applied"
    assert await ss._reconcile_bridge_config(BID, expected) == "applied"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("offline", [False, True])
async def test_sendspin_pairing_flow_and_disable(hass, monkeypatch, offline):
    """An output without a Bluetooth registration gets a one-click token and can disable offline."""
    from custom_components.bluadio.device_flow import AudioFlow

    monkeypatch.setattr(AudioFlow, "sendspin_pair_poll", 0)
    state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
    state["capabilities"] = ["sendspin", "sendspin_pairing"]
    posted = []
    actions = []
    token = "SP:0DEMO1234567890"
    start_reply = {"status": "token", "token": token, "expires_in": 300}
    start_error = None
    status_seq = []
    status_gate = asyncio.Event()

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            return state
        if path == "sendspin/config":
            if method == "PUT":
                posted.append(body)
                return _echo_config(body)
            return _echo_config(posted[-1] if posted else {})
        if path.endswith("/pairing"):
            actions.append(body["action"])
            assert body["config_revision"] == posted[-1]["config_revision"]
            assert body["route_id"] == ROUTE and body["server_id"] == "ma-1"
            if body["action"] == "start":
                if start_error is not None:
                    raise start_error
                return dict(start_reply)
            if body["action"] == "cancel":
                return {"status": "cancelled"}
            await status_gate.wait()
            if status_seq:
                return status_seq.pop(0)
            return {"status": "paired"}
        return {}

    async def empty(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty)
    monkeypatch.setattr(Client, "sendspin_events", empty)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": state["speakers"][0]["device_key"],
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss = rt.sendspin
    try:
        await ss.set_server_config(
            BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
        )
        await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
        flow = hass.config_entries.subentries
        sub = next(x for x in entry.subentries.values() if x.unique_id == "group:audio")

        async def menu():
            first = await flow.async_init(
                (entry.entry_id, "audio"),
                context={"source": "reconfigure", "subentry_id": sub.subentry_id},
            )
            return await flow.async_configure(first["flow_id"], {"device": SID})

        # 1. Direct menu opens progress step with token; closing does NOT revoke it.
        result = await menu()
        fid = result["flow_id"]
        assert "sendspin_pair" in result["menu_options"]
        prog = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert prog["type"] == "progress"
        assert prog["step_id"] == "sendspin_pair"
        assert prog["progress_action"] == "sendspin_pair"
        assert prog["description_placeholders"]["code"] == token
        assert token not in str(rt.data)
        flow.async_abort(fid)
        await hass.async_block_till_done()
        assert actions == ["start"]

        async def wait_progress_done(flow_id):
            async with asyncio.timeout(2):
                while True:
                    cur = flow._progress[flow_id].cur_step
                    if cur and cur["type"] == "progress_done":
                        return
                    await asyncio.sleep(0.01)

        # 2. Auto-advance on pairing success without any user form submit.
        actions.clear()
        status_seq[:] = [{"status": "token", "token": token, "expires_in": 300}]
        status_gate.clear()
        result = await menu()
        fid = result["flow_id"]
        prog = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert prog["type"] == "progress"
        assert prog["step_id"] == "sendspin_pair"
        status_gate.set()
        await wait_progress_done(fid)
        done = await flow.async_configure(fid, None)
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_paired"
        assert actions == ["start", "status", "status"]

        # 3. Auto-advance on expiry.
        actions.clear()
        status_seq[:] = [{"status": "expired"}]
        status_gate.set()
        result = await menu()
        fid = result["flow_id"]
        prog = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert prog["type"] == "progress"
        await wait_progress_done(fid)
        done = await flow.async_configure(fid, None)
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_pair_failed"
        assert actions == ["start", "status"]

        # 4. Enabling Sendspin from device_settings immediately enters token pairing
        #    when unpaired, and auto-advances on pairing success.
        actions.clear()
        status_seq.clear()
        status_gate.clear()
        rt.data["sendspin"]["speakers"][SID]["enabled"] = False
        result = await menu()
        fid = result["flow_id"]
        assert result["step_id"] == "device_settings"
        prog = await flow.async_configure(
            fid,
            {
                "output": {},
                "connection": {},
                "sendspin": {"route": BID, "enabled": True},
            },
        )
        assert prog["type"] == "progress"
        assert prog["step_id"] == "sendspin_pair"
        assert prog["description_placeholders"]["code"] == token
        status_gate.set()
        await wait_progress_done(fid)
        done = await flow.async_configure(fid, None)
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_paired"
        assert actions == ["start", "status"]

        # 5. Already paired returns settings_saved immediately.
        actions.clear()
        start_reply = {"status": "paired"}
        rt.data["sendspin"]["speakers"][SID]["enabled"] = False
        result = await menu()
        fid = result["flow_id"]
        done = await flow.async_configure(
            fid,
            {
                "output": {},
                "connection": {},
                "sendspin": {"route": BID, "enabled": True},
            },
        )
        assert done["type"] == "abort"
        assert done["reason"] == "settings_saved"
        assert actions == ["start"]

        # 6. Settings saved but pairing start fails -> sendspin_saved_pair_failed.
        actions.clear()
        start_reply = {"status": "token", "token": token, "expires_in": 300}
        start_error = BridgeError("sendspin_not_ready")
        rt.data["sendspin"]["speakers"][SID]["enabled"] = False
        result = await menu()
        fid = result["flow_id"]
        done = await flow.async_configure(
            fid,
            {
                "output": {},
                "connection": {},
                "sendspin": {"route": BID, "enabled": True},
            },
        )
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_saved_pair_failed"
        assert ss.speaker_config(SID)["enabled"] is True
        assert actions == ["start"]

        # 7. Legacy PIN fallback has no cancel checkbox and cancels on dialog close.
        actions.clear()
        start_error = None
        start_reply = {"status": "code", "code": "123456"}
        result = await menu()
        fid = result["flow_id"]
        pin_form = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert pin_form["type"] == "form"
        assert pin_form["step_id"] == "sendspin_code"
        assert pin_form["description_placeholders"]["code"] == "123456"
        assert not pin_form["data_schema"].schema
        flow.async_abort(fid)
        await hass.async_block_till_done()
        assert actions == ["start", "cancel"]

        # 8. Push-driven pairing completion via stream.process(), stale-target guard,
        #    callback cleanup, menu visibility, SendspinStatus paired attr, and diagnostics privacy.
        from custom_components.bluadio.sensor import SendspinStatus

        callbacks_base = len(ss.callbacks)
        stream = ss.streams[BID]
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 1,
                "type": "sendspin.snapshot",
                "data": {
                    "enabled": True,
                    "server_id": "ma-old",
                    "speakers": [
                        {
                            "speaker_id": SID,
                            "route_id": ROUTE,
                            "connected_to_server": False,
                            "paired": False,
                            "state": "idle",
                            "ready": True,
                        }
                    ],
                },
            }
        )
        status_sensor = SendspinStatus(rt, SID)
        assert "paired" not in status_sensor.extra_state_attributes
        monkeypatch.setattr(AudioFlow, "sendspin_pair_poll", 60)
        actions.clear()
        start_error = None
        start_reply = {"status": "token", "token": token, "expires_in": 300}
        result = await menu()
        assert "sendspin_pair" in result["menu_options"]
        fid = result["flow_id"]
        prog = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert prog["type"] == "progress"
        assert actions == ["start"]
        await asyncio.sleep(0)
        assert len(ss.callbacks) == callbacks_base + 1

        # Stale server_id with connected_to_server=False must NOT abort pairing early.
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 2,
                "type": "sendspin.state_changed",
                "data": {
                    "speaker_id": SID,
                    "route_id": ROUTE,
                    "connected_to_server": False,
                    "paired": False,
                    "state": "idle",
                    "ready": True,
                },
            }
        )
        await asyncio.sleep(0.05)
        assert flow._progress[fid].cur_step["type"] == "progress"

        # Matching server_id snapshot with paired=False surfaces paired attr;
        # state_changed with paired=True finishes immediately with zero status polls.
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 3,
                "type": "sendspin.snapshot",
                "data": {
                    "enabled": True,
                    "server_id": "ma-1",
                    "speakers": [
                        {
                            "speaker_id": SID,
                            "route_id": ROUTE,
                            "connected_to_server": True,
                            "paired": False,
                            "state": "idle",
                            "ready": True,
                        }
                    ],
                },
            }
        )
        assert status_sensor.extra_state_attributes["paired"] is False
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 4,
                "type": "sendspin.state_changed",
                "data": {
                    "speaker_id": SID,
                    "route_id": ROUTE,
                    "connected_to_server": True,
                    "paired": True,
                    "state": "idle",
                    "ready": True,
                },
            }
        )
        await wait_progress_done(fid)
        done = await flow.async_configure(fid, None)
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_paired"
        assert actions == ["start"]
        assert len(ss.callbacks) == callbacks_base
        assert status_sensor.extra_state_attributes["paired"] is True
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert token not in json.dumps(diag)
        result = await menu()
        assert result["type"] == "form"
        assert result["step_id"] == "device_settings"
        flow.async_abort(result["flow_id"])

        # Matching server_id disconnecting during wait aborts early.
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 5,
                "type": "sendspin.state_changed",
                "data": {
                    "speaker_id": SID,
                    "route_id": ROUTE,
                    "connected_to_server": True,
                    "paired": False,
                    "state": "idle",
                    "ready": True,
                },
            }
        )
        result = await menu()
        fid = result["flow_id"]
        prog = await flow.async_configure(fid, {"next_step_id": "sendspin_pair"})
        assert prog["type"] == "progress"
        assert await stream.process(
            {
                "epoch": "e-push",
                "sequence": 6,
                "type": "sendspin.state_changed",
                "data": {
                    "speaker_id": SID,
                    "route_id": ROUTE,
                    "connected_to_server": False,
                    "paired": None,
                    "state": "idle",
                    "ready": False,
                },
            }
        )
        await wait_progress_done(fid)
        done = await flow.async_configure(fid, None)
        assert done["type"] == "abort"
        assert done["reason"] == "sendspin_pair_failed"
        assert len(ss.callbacks) == callbacks_base
        assert "paired" not in status_sensor.extra_state_attributes

        # Dialog closed while set_speaker_config is in flight must NOT call pairing.
        from contextlib import suppress

        from homeassistant.data_entry_flow import UnknownFlow

        actions.clear()
        orig_set_spk = ss.set_speaker_config
        cfg_started = asyncio.Event()
        cfg_release = asyncio.Event()

        async def slow_set_speaker_config(*args, **kwargs):
            cfg_started.set()
            await cfg_release.wait()
            return await orig_set_spk(*args, **kwargs)

        ss.set_speaker_config = slow_set_speaker_config
        try:
            rt.data["sendspin"]["speakers"][SID]["enabled"] = False
            result = await menu()
            fid = result["flow_id"]
            submit_task = asyncio.create_task(
                flow.async_configure(
                    fid,
                    {
                        "output": {},
                        "connection": {},
                        "sendspin": {"route": BID, "enabled": True},
                    },
                )
            )
            await asyncio.wait_for(cfg_started.wait(), 2)
            flow.async_abort(fid)
            cfg_release.set()
            with suppress(UnknownFlow):
                await submit_task
            await hass.async_block_till_done()
            assert actions == []
            assert len(ss.callbacks) == callbacks_base
        finally:
            ss.set_speaker_config = orig_set_spk

        # 9. Disabling does NOT call pairing (online or offline).
        actions.clear()
        rt.data["sendspin"]["speakers"][SID]["ma_announce_entity_id"] = (
            "media_player.removed"
        )
        rt.bridges[BID].last_update_success = not offline
        before = len(posted)
        result = await menu()
        if not offline:
            assert result["type"] == "menu"
            assert "sendspin_pair" in result["menu_options"]
            fid = result["flow_id"]
            await flow.async_configure(fid, {"next_step_id": "device_settings"})
        else:
            assert result["step_id"] == "device_settings"
            fid = result["flow_id"]
        done = await flow.async_configure(
            fid,
            {
                "output": {},
                "connection": {},
                "sendspin": {
                    "route": BID,
                    "enabled": False,
                    "ma_announce_entity_id": "media_player.removed",
                },
            },
        )
        assert done["reason"] == ("deferred" if offline else "settings_saved")
        assert actions == []
        assert not ss.speaker_config(SID)["enabled"]
        assert ss.speaker_config(SID)["ma_announce_entity_id"] is None
        if offline:
            options = hass.config_entries.options
            init = await options.async_init(entry.entry_id)
            fid = init["flow_id"]
            disable = await options.async_configure(fid, {"next_step_id": "sendspin"})
            assert disable["step_id"] == "sendspin_disable"
            done = await options.async_configure(fid, {})
            assert done["reason"] == "sendspin_disable_saved"
            assert len(posted) == before
            assert not ss.server_config(BID)["enabled"]
            assert ss.server_config(BID)["server_id"] == "ma-1"
            assert BID in rt.data["sendspin"]["pending_disable"]
            rt.bridges[BID].last_update_success = True
            await ss.sync_bridge(BID)
            assert posted[-1]["enabled"] is False
            assert BID not in rt.data["sendspin"]["pending_disable"]
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


async def test_sendspin_options_discovery_and_probe(hass, monkeypatch):
    """Options flow supports mDNS server selection, rescan, URL probe+confirm, and fallback."""
    state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
    state["capabilities"] = ["sendspin", "sendspin_discovery", "sendspin_pairing"]
    posted = []
    discover_calls = 0
    probe_calls = []
    fail_probe = False
    discovered = [
        {
            "server_id": "ma-peer-1",
            "url": "ws://192.0.2.10:8927/sendspin",
            "name": "Music Assistant",
            "host": "192.0.2.10",
            "port": 8927,
            "path": "/sendspin",
        }
    ]

    async def request(self, method, path, body=None, *args, **kwargs):
        nonlocal discover_calls
        if path == "state":
            return state
        if path == "sendspin/discover":
            discover_calls += 1
            return {"servers": discovered}
        if path == "sendspin/probe":
            probe_calls.append(body["url"])
            if fail_probe:
                raise BridgeError("sendspin_probe_failed")
            return {
                "server_id": "probed-peer-id",
                "url": body["url"],
                "name": "Probed MA",
            }
        if path == "sendspin/config":
            if method == "PUT":
                posted.append(body)
                return _echo_config(body)
            return _echo_config(posted[-1] if posted else {})
        return {}

    async def empty(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty)
    monkeypatch.setattr(Client, "sendspin_events", empty)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {},
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    options = hass.config_entries.options
    try:
        # 1. Pick auto-discovered server in one submit without typing URL or ID.
        init = await options.async_init(entry.entry_id)
        form = await options.async_configure(
            init["flow_id"], {"next_step_id": "sendspin"}
        )
        assert form["step_id"] == "sendspin"
        assert discover_calls == 1
        assert "server" in {str(k) for k in form["data_schema"].schema}
        rescan = await options.async_configure(
            init["flow_id"], {"enabled": True, "server": "0", "rescan": True}
        )
        assert rescan["step_id"] == "sendspin"
        assert discover_calls == 2
        assert not posted
        done = await options.async_configure(
            init["flow_id"], {"enabled": True, "server": "0", "rescan": False}
        )
        assert done["type"] == "create_entry"
        assert posted[-1]["server"] == {
            "url": "ws://192.0.2.10:8927/sendspin",
            "server_id": "ma-peer-1",
        }

        # 2. Manual URL with empty server_id probes, shows confirmation, then saves.
        init = await options.async_init(entry.entry_id)
        await options.async_configure(init["flow_id"], {"next_step_id": "sendspin"})
        confirm = await options.async_configure(
            init["flow_id"],
            {
                "enabled": True,
                "server": "__manual__",
                "server_url": "ws://192.0.2.20:8929/sendspin",
                "server_id": "",
            },
        )
        assert confirm["step_id"] == "sendspin_confirm"
        assert confirm["description_placeholders"] == {
            "name": "Probed MA",
            "url": "ws://192.0.2.20:8929/sendspin",
            "server_id": "probed-peer-id",
        }
        assert probe_calls == ["ws://192.0.2.20:8929/sendspin"]
        done = await options.async_configure(init["flow_id"], {})
        assert done["type"] == "create_entry"
        assert posted[-1]["server"] == {
            "url": "ws://192.0.2.20:8929/sendspin",
            "server_id": "probed-peer-id",
        }

        # 3. Probe failure surfaces sendspin_probe_failed without saving.
        fail_probe = True
        before = len(posted)
        init = await options.async_init(entry.entry_id)
        await options.async_configure(init["flow_id"], {"next_step_id": "sendspin"})
        err_form = await options.async_configure(
            init["flow_id"],
            {
                "enabled": True,
                "server": "__manual__",
                "server_url": "ws://192.0.2.99:8927/sendspin",
                "server_id": "",
            },
        )
        assert err_form["step_id"] == "sendspin"
        assert err_form["errors"]["base"] == "sendspin_probe_failed"
        assert len(posted) == before

        # 4. Older proxy without sendspin_discovery never calls discover/probe.
        state["capabilities"] = ["sendspin", "sendspin_pairing"]
        disc_before, probe_before = discover_calls, len(probe_calls)
        init = await options.async_init(entry.entry_id)
        old_form = await options.async_configure(
            init["flow_id"], {"next_step_id": "sendspin"}
        )
        assert discover_calls == disc_before
        assert "server" not in {str(k) for k in old_form["data_schema"].schema}
        invalid = await options.async_configure(
            init["flow_id"],
            {
                "enabled": True,
                "server_url": "ws://192.0.2.20:8927/sendspin",
                "server_id": "",
            },
        )
        assert invalid["errors"]["base"] == "sendspin_invalid"
        assert len(probe_calls) == probe_before
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


async def test_sendspin_local_announce_artwork_and_delay_sensor(hass):
    """Test MEDIA_ANNOUNCE, album artwork, delay attributes, and hidden UI fields."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature

    from custom_components.bluadio.sensor import SendspinStatus

    entry = MockConfigEntry(
        domain="bluadio",
        data={
            "controller_id": CONTROLLER,
            "secret": "00" * 32,
            "bridges": {
                BID: {"address": "https://proxy.local", "fingerprint": "aa" * 32}
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": KEY,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
        },
    )
    entry.add_to_hass(hass)
    requests = []
    art_bytes = b"\xff\xd8\xff\xe0" + b"\x11" * 16

    class FakeClient:
        base = "https://proxy.local/v1/"

        async def request(self, method, path, body=None, **_kw):
            requests.append((method, path, body))
            return {"status": "finished", "result": {}}

        async def get_bytes(self, path, **_kw):
            requests.append(("GET_BYTES", path, None))
            return art_bytes, "image/jpeg"

    bridge = SimpleNamespace(
        client=FakeClient(),
        last_update_success=True,
        data={
            "capabilities": ["sendspin", "sendspin_local_announce", "sendspin_artwork"],
            "speakers": [
                {
                    "speaker_id": SID,
                    "route_id": ROUTE,
                    "device_key": KEY,
                    "adapter_id": ADAPTER,
                    "connection": "connected",
                    "playback": "playing",
                }
            ],
        },
        async_add_listener=lambda _cb: lambda: None,
    )
    sessions = Sessions(hass, entry, {BID: bridge})
    sessions.data = {
        "owners": {
            KEY: {
                "bridge_id": BID,
                "route_id": ROUTE,
                "lease_id": str(uuid4()),
                "generation": 2,
                "purpose": "playback",
                "source": "sendspin",
            }
        },
        "pending": {},
        "levels": {},
        "history": {},
        "generations": {},
        "ignored": {},
        "updates": {},
        "sendspin": {
            "servers": {},
            "speakers": {
                SID: {
                    "enabled": True,
                    "bridge_id": BID,
                    "route_id": ROUTE,
                }
            },
            "revisions": {},
        },
    }
    sessions.owners = sessions.data["owners"]
    sessions.levels = sessions.data["levels"]
    sessions.ignored = sessions.data["ignored"]
    sessions.updates = sessions.data["updates"]
    sessions.sendspin_config = sessions.data["sendspin"]
    sessions.reconcile = AsyncMock()
    sessions.proxy_name = lambda _bid: "Demo proxy"
    ss = SendspinManager(sessions)
    sessions.sendspin = ss
    stream = SendspinStream(bridge, lambda: None, lambda _e: None)
    stream.available = True
    stream.speakers[SID] = {
        "speaker_id": SID,
        "state": "playing",
        "lease_id": sessions.owners[KEY]["lease_id"],
        "lease_generation": 2,
        "stream_generation": 8,
        "announce_epoch": 1,
        "ready": True,
        "group_scope": "unknown",
        "artwork_hash": "0123456789abcdef",
        "output_delay_ms": 205.0,
        "output_delay_source": "a2dp_reported",
    }
    ss.streams[BID] = stream

    player = Player(SID, sessions)
    player.hass = hass
    player._resolve = lambda _mid: asyncio.sleep(0, result="https://ha.example/tts.mp3")

    assert player.supported_features & MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    assert player.media_image_hash == "0123456789abcdef"
    assert await player.async_get_media_image() == (art_bytes, "image/jpeg")

    # Default local announce uses duck mode (duck_ratio=0.2).
    await player.async_play_media(
        "audio/mpeg", "https://ha.example/tts.mp3", announce=True
    )
    assert requests[-1][2] == {
        "command": "announce",
        "lease_id": sessions.owners[KEY]["lease_id"],
        "generation": 2,
        "stream_generation": 8,
        "announce_epoch": 1,
        "url": "https://ha.example/tts.mp3",
        "duck_ratio": 0.2,
        "fade_ms": 300,
    }

    # Explicit pause mode sends duck_ratio=0.0.
    await player.async_play_media(
        "audio/mpeg",
        "https://ha.example/tts.mp3",
        announce=True,
        extra={
            "announcement_mode": "pause",
            "announcement_volume": 80,
            "fade_ms": 100,
        },
    )
    assert requests[-1][2]["duck_ratio"] == 0.0
    assert requests[-1][2]["announcement_volume"] == 0.8
    assert requests[-1][2]["fade_ms"] == 100

    # A slow HTTP overlay must never serialize a user's mute behind playback.
    started, release = asyncio.Event(), asyncio.Event()

    async def blocked(*args, **kwargs):
        started.set()
        await release.wait()

    bridge.client.request = AsyncMock(side_effect=blocked)
    sessions.command = AsyncMock()
    player.async_write_ha_state = MagicMock()
    task = asyncio.create_task(
        player.async_play_media("audio/mpeg", "tts", announce=True)
    )
    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(player.async_mute_volume(True), 1)
        sessions.command.assert_awaited_once_with(KEY, "mute_set", {"muted": True})
    finally:
        release.set()
        await task

    # Never retarget media resolved across a lease, stream or clear boundary.
    for field in (
        "stream_generation",
        "announce_epoch",
        "lease_generation",
        "lease_id",
    ):
        previous = stream.speakers[SID][field]

        async def changed(_mid, field=field):
            stream.speakers[SID][field] = 99
            return "https://ha.example/old.mp3"

        player._resolve = changed
        with pytest.raises(BridgeError):
            await player.async_play_media("audio/mpeg", "tts", announce=True)
        stream.speakers[SID][field] = previous
    bridge.client.request.assert_awaited_once()

    async def replace_stream(_key):
        stream.speakers[SID]["stream_generation"] += 1

    sessions.reconcile = replace_stream
    player._resolve = AsyncMock()
    with pytest.raises(BridgeError):
        await player.async_play_media("audio/mpeg", "tts", announce=True)
    player._resolve.assert_not_awaited()
    bridge.client.request.assert_awaited_once()

    # Diagnostic sensor exposes output_delay_ms and output_delay_source.
    sensor = SendspinStatus(sessions, SID)
    attrs = sensor.extra_state_attributes
    assert attrs["output_delay_ms"] == 205.0
    assert attrs["output_delay_source"] == "a2dp_reported"

    # When sendspin_local_announce is NOT advertised, MEDIA_ANNOUNCE is hidden.
    bridge.data["capabilities"] = ["sendspin"]
    assert not (player.supported_features & MediaPlayerEntityFeature.MEDIA_ANNOUNCE)


async def test_sendspin_settings_shows_preemption_options_by_default(hass, monkeypatch):
    """Preemption options are shown in Sendspin settings even when unset."""
    state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
    state["capabilities"] = ["sendspin", "sendspin_local_announce"]

    async def request(self, method, path, body=None, *args, **kwargs):
        if path == "state":
            return state
        if path == "sendspin/config":
            return _echo_config(body if method == "PUT" else {})
        return {}

    async def empty(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty)
    monkeypatch.setattr(Client, "sendspin_events", empty)
    entry = MockConfigEntry(
        domain="bluadio",
        data={
            "controller_id": CONTROLLER,
            "secret": "00" * 32,
            "bridges": {
                BID: {"address": "https://proxy.local", "fingerprint": "aa" * 32}
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": state["speakers"][0]["device_key"],
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        sub = next(x for x in entry.subentries.values() if x.unique_id == "group:audio")
        flow = hass.config_entries.subentries
        first = await flow.async_init(
            (entry.entry_id, "audio"),
            context={"source": "reconfigure", "subentry_id": sub.subentry_id},
        )
        form = await flow.async_configure(first["flow_id"], {"device": SID})
        if form["type"] == "menu":
            form = await flow.async_configure(
                form["flow_id"], {"next_step_id": "device_settings"}
            )
        assert form["step_id"] == "device_settings"
        sendspin_section = next(
            v for k, v in form["data_schema"].schema.items() if str(k) == "sendspin"
        )
        keys = {str(k) for k in sendspin_section.schema.schema}
        assert keys == {
            "enabled",
            "route",
            "allow_ha_preempt_sendspin",
            "allow_sendspin_preempt_ha",
        }
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


async def test_client_get_bytes_guards():
    """get_bytes rejects non-image types, SVG, empty 200, oversized, and errors."""
    session = MagicMock()
    client = Client(session, "https://bridge", "ab" * 32, "test")
    resp = session.get.return_value.__aenter__.return_value

    async def _feed(data):
        async def _gen(_size):
            if data:
                yield data

        resp.content.iter_chunked = _gen

    # Non-allowed image/svg+xml rejected.
    resp.status = 200
    resp.content_type = "image/svg+xml"
    resp.content_length = 10
    await _feed(b"<svg></svg>")
    assert await client.get_bytes("x") == (None, None)

    # Empty 200 rejected.
    resp.content_type = "image/png"
    resp.content_length = 0
    await _feed(b"")
    assert await client.get_bytes("x") == (None, None)

    # Oversized Content-Length rejected.
    resp.content_length = 2 * 1024 * 1024
    await _feed(b"\x89PNG\r\n\x1a\n")
    assert await client.get_bytes("x", max_bytes=1024 * 1024) == (None, None)

    # Non-200 rejected.
    resp.status = 404
    resp.content_length = 10
    assert await client.get_bytes("x") == (None, None)

    # Valid PNG accepted.
    png = b"\x89PNG\r\n\x1a\n" + b"\x01" * 8
    resp.status = 200
    resp.content_type = "image/png"
    resp.content_length = len(png)
    await _feed(png)
    assert await client.get_bytes("x") == (png, "image/png")


async def test_sendspin_group_controls_and_idle_avrcp(hass: HomeAssistant, monkeypatch):
    """Controller features, active AVRCP buttons, and idle Sendspin play/skip work."""
    from homeassistant.components.media_player import (
        MediaPlayerEntityFeature as Feature,
    )

    dev_key = V1["http"]["GET /v1/state"]["response"]["speakers"][0]["device_key"]
    sent = []

    async def request(self, method, path, body=None, *args, **kwargs):
        sent.append((method, path, body))
        if path == "state":
            state = json.loads(json.dumps(V1["http"]["GET /v1/state"]["response"]))
            state["capabilities"] = [
                "self_update",
                "sendspin",
                "bluetooth_devices",
                "avrcp",
            ]
            state["adapters"][0]["available"] = True
            state["speakers"][0].update(connection="connected", keep_connected=True)
            return state
        if path == "sendspin/config":
            return _echo_config(body)
        if path == "leases":
            return {**body, "status": "active", "ttl_s": 15}
        return {}

    async def empty_events(self):
        yield V1["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", empty_events)
    monkeypatch.setattr(Client, "sendspin_events", empty_events)
    entry = MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "controller_id": "00000000-0000-4000-8000-000000000002",
            "bridges": {
                BID: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "t",
                }
            },
            "speakers": {
                SID: {
                    "name": "Demo",
                    "device_key": dev_key,
                    "revision": 1,
                    "routes": {BID: ROUTE},
                    "keep_connected": True,
                }
            },
            "scopes": {BID: ["control", "update"]},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    ss: SendspinManager = rt.sendspin
    await ss.set_server_config(
        BID, enabled=True, url="ws://ma.local:8927/sendspin", server_id="ma-1"
    )
    await ss.set_speaker_config(SID, enabled=True, bridge_id=BID, route_id=ROUTE)
    stream: SendspinStream = ss.streams[BID]
    stream.available = True
    player: Player = rt.players[SID]

    # Configure verified AVRCP device in control mode.
    did = "d1"
    key = f"{BID}/{did}"
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": BID,
        "device_id": did,
        "device_key": dev_key,
        "adapter_id": "adapter-demo",
        "speaker_id": SID,
    }
    rt.data.setdefault("avrcp_modes", {})[key] = "control"
    dev_stream = rt.device_streams[BID]
    dev_stream.available = True
    dev_stream.stream_id = "s1"
    dev_stream.devices[did] = {
        "device_id": did,
        "device_key": dev_key,
        "adapter_id": "adapter-demo",
        "connected": True,
        "connection_epoch": "e1",
        "input_attribution": "verified",
        "media_input_source": "avrcp",
        "capabilities": ["avrcp"],
        "enabled_features": ["avrcp"],
    }

    # Idle Sendspin: play and AVRCP play/play_pause/next/previous use idle=True.
    stream.speakers[SID] = {
        "speaker_id": SID,
        "state": "idle",
        "group_id": "g1",
        "route_id": ROUTE,
        "ready": True,
        "connected_to_server": True,
        "connection_epoch": "epoch-1",
        "volume_revision": 0,
        "mute_revision": 0,
        "controller_active": True,
        "supported_commands": ["play", "pause", "stop", "next", "previous"],
    }
    await player.async_media_play()
    assert sent[-1] == (
        "POST",
        f"sendspin/speakers/{SID}/commands",
        {
            "command": "play",
            "idle": True,
            "group_id": "g1",
            "route_id": ROUTE,
            "connection_epoch": "epoch-1",
        },
    )
    for btn, expected in (
        ("play", "play"),
        ("play_pause", "play"),
        ("next", "next"),
        ("previous", "previous"),
    ):
        sent.clear()
        await rt.avrcp.handle(
            BID,
            {
                "stream_id": "s1",
                "device_id": did,
                "data": {
                    "command": btn,
                    "connection_epoch": "e1",
                    "input_attribution": "verified",
                },
            },
        )
        await hass.async_block_till_done()
        assert sent[-1] == (
            "POST",
            f"sendspin/speakers/{SID}/commands",
            {
                "command": expected,
                "idle": True,
                "group_id": "g1",
                "route_id": ROUTE,
                "connection_epoch": "epoch-1",
            },
        )

    # Active Sendspin (group_scope="group"): supported_features + AVRCP buttons.
    owner = await rt.acquire(
        dev_key,
        SID,
        BID,
        "adapter-demo",
        ROUTE,
        source="sendspin",
        source_request_id="00000000-0000-4000-8000-0000000000d1",
    )
    rt.bridges[BID].data["leases"] = [{**owner, "status": "active", "ttl_s": 15}]
    stream.speakers[SID] = {
        "speaker_id": SID,
        "state": "playing",
        "group_scope": "group",
        "group_id": "g1",
        "connection_epoch": "epoch-1",
        "controller_active": True,
        "supported_commands": [
            "play",
            "pause",
            "stop",
            "next",
            "previous",
            "seek",
            "repeat_off",
            "repeat_one",
            "repeat_all",
            "shuffle",
            "unshuffle",
        ],
    }
    feats = player.supported_features
    for flag in (
        Feature.PLAY,
        Feature.PAUSE,
        Feature.STOP,
        Feature.NEXT_TRACK,
        Feature.PREVIOUS_TRACK,
        Feature.SEEK,
        Feature.REPEAT_SET,
        Feature.SHUFFLE_SET,
    ):
        assert feats & flag

    for btn, expected in (
        ("play", "play"),
        ("pause", "pause"),
        ("play_pause", "pause"),
        ("stop", "stop"),
        ("next", "next"),
        ("previous", "previous"),
    ):
        sent.clear()
        await rt.avrcp.handle(
            BID,
            {
                "stream_id": "s1",
                "device_id": did,
                "data": {
                    "command": btn,
                    "connection_epoch": "e1",
                    "input_attribution": "verified",
                },
            },
        )
        await hass.async_block_till_done()
        assert sent[-1] == (
            "POST",
            f"sendspin/speakers/{SID}/commands",
            {
                "command": expected,
                "group_id": "g1",
                "lease_id": owner["lease_id"],
                "generation": owner["generation"],
                "connection_epoch": "epoch-1",
            },
        )

    assert await hass.config_entries.async_unload(entry.entry_id)
