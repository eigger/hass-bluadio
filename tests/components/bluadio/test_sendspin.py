"""Home Assistant Sendspin automatic switching tests (H-SS1..H-SS4)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.diagnostics import async_get_config_entry_diagnostics
from custom_components.bluadio.media_player import Player
from custom_components.bluadio.sendspin_manager import SendspinManager, SendspinStream

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())
BID = V1["http"]["GET /v1/state"]["response"]["bridge_id"]
SID = "00000000-0000-4000-8000-000000000003"
ROUTE = "00000000-0000-4000-8000-000000000004"
KEY = "ab" * 32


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
            return {
                "enabled": bool(body.get("enabled")),
                "server": None,
                "speakers": {},
            }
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
        "volume": 0.4,
        "muted": False,
        "metadata": {"title": "Song", "artist": "Artist"},
    }
    player: Player = rt.players[SID]
    assert player.state == MediaPlayerState.PLAYING
    assert player.media_title == "Song"
    assert player.extra_state_attributes["playback_source"] == "sendspin"
    assert player.extra_state_attributes["sendspin_group_scope"] == "group"

    # Transport control blocked during Sendspin playback.
    with pytest.raises(BridgeError) as err:
        await player.async_media_stop()
    assert err.value.translation_key == "sendspin_use_ma"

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

    # Non-circular MA delegation works ONLY when group_scope == single.
    hass.states.async_set("media_player.ma_demo", "playing")
    await ss.set_speaker_config(
        SID,
        enabled=True,
        bridge_id=BID,
        route_id=ROUTE,
        allow_ha_preempt_sendspin=True,
        ma_announce_entity_id="media_player.ma_demo",
    )
    with pytest.raises(BridgeError):
        await player.async_play_media(
            "audio/mpeg", "https://ha.example/tts.mp3", announce=True
        )
    stream.speakers[SID]["group_scope"] = "single"
    ma_calls = []

    async def fake_play_media(call):
        ma_calls.append(dict(call.data))

    hass.services.async_register("media_player", "play_media", fake_play_media)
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

    # Test blocking next/previous/sound_mode/assist while Sendspin owns lease.
    with pytest.raises(BridgeError) as err:
        await player.async_media_next_track()
    assert err.value.translation_key == "sendspin_use_ma"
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
            return {
                "enabled": bool(body.get("enabled")),
                "server": None,
                "speakers": {},
            }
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
            return {
                "enabled": bool(body.get("enabled")) if body else False,
                "server": None,
                "speakers": {},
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
