"""Exercise HA options and service actions against a stateful bridge."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from custom_components.bluadio.api import BridgeError, Client

from .peer import delete, edit, finish, search, settled
from .test_speaker_proxy import choose, output


@pytest.fixture
async def rig(hass, contract, mock_config_entry, monkeypatch, request):
    via_service = getattr(request, "param", False)
    http = contract["http"]
    state = http["GET /v1/state"]["response"]
    speaker = state["speakers"].pop()
    candidate = http["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    state["candidates"] = [candidate]
    calls = []
    active = {}

    async def request(self, method, path, body=None, **kw):
        calls.append((method, path, body))
        if path == "update":
            return http["GET /v1/update"]["response"]
        if path == "state":
            return deepcopy(state)
        if path == "leases":
            active.update(body, status="active")
            return dict(active)
        if path.startswith("leases/"):
            assert kw["params"]["generation"] == str(active["generation"])
            return dict(active, status="released", termination_confirmed=True)
        if path == "pairings":
            speaker["speaker_id"] = body["speaker_id"]
            return {"job_id": "job"}
        if path == "pairings/job":
            state["speakers"] = [speaker]
            return {
                "status": "succeeded",
                "speaker_id": speaker["speaker_id"],
                "route_id": speaker["route_id"],
            }
        if path.endswith("/commands"):
            if body["command"] == "pause":
                raise BridgeError("timeout")
            return {"request_id": body["request_id"]}
        if path.startswith("requests/"):
            return {"status": "unknown"}
        if path.startswith("speakers/"):
            assert kw["route"] == speaker["route_id"]
            return {}
        if path == "scans":
            return {"scan_id": "scan"}
        if path == "scans/scan":
            return {"status": "completed", "candidates": [candidate]}
        raise AssertionError(path)

    monkeypatch.setattr(Client, "request", request)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "controller_id": "controller"}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert all(method == "GET" for method, _, _ in calls)
    if via_service:
        return entry, calls, None
    fid, _ = await search(hass, entry)
    pick = "/".join(
        (state["bridge_id"], candidate["adapter_id"], candidate["device_key"])
    )
    flow = hass.config_entries.subentries
    result = await finish(
        hass, fid, await flow.async_configure(fid, {"candidate": pick})
    )
    assert result["reason"] == "added", result
    await hass.async_block_till_done()
    (player,) = hass.states.async_all("media_player")
    return entry, calls, player.entity_id


async def test_play_and_lost_response(hass, rig):
    entry, calls, entity = rig

    async def action(name, **kwargs):
        await hass.services.async_call(
            "media_player", name, dict(entity_id=entity, **kwargs), blocking=True
        )

    calls.clear()
    await action("volume_set", volume_level=0.3)
    assert not calls
    await action(
        "play_media",
        media_content_type="music",
        media_content_id="https://ha.example/a.wav",
    )
    assert calls[-1][2]["args"]["volume"] == 0.3
    assert hass.states.get(entity).state != "playing"
    with pytest.raises(HomeAssistantError):
        await action("media_pause")
    assert calls[-1][1].startswith("requests/")
    with pytest.raises(HomeAssistantError):
        await action("media_play")
    assert len([c for c in calls if c[1].endswith("/commands")]) == 2
    await action("media_stop")
    assert not entry.runtime_data.owners


async def test_edit_and_delete(hass, rig):
    entry, calls, entity = rig
    (sid,) = entry.data["speakers"]
    groups = dict(entry.subentries)
    result = await edit(hass, entry, sid, name="Room")
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data["speakers"][sid]["name"] == "Room"
    assert entry.subentries == groups
    assert hass.states.get(entity)
    delete(hass, entry, sid)
    await settled(hass, entry)
    assert not hass.states.get(entity) and not entry.data["speakers"]
    assert any(m == "DELETE" and p == "speakers/" + sid for m, p, _ in calls)


async def test_unconfirmed_restart(hass, rig, monkeypatch):
    entry, _, _ = rig
    runtime = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    await runtime.acquire(key, sid, bid, "hci0", route)
    monkeypatch.setattr(
        Client, "request", AsyncMock(side_effect=BridgeError("offline"))
    )
    await hass.config_entries.async_reload(entry.entry_id)
    assert key in entry.runtime_data.uncertain
    with pytest.raises(BridgeError):
        await entry.runtime_data.acquire(key, sid, bid, "hci0", route)


async def test_cancelled_command(hass, rig, monkeypatch):

    entry, _, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    await rt.acquire(key, sid, bid, "adapter-demo", route)
    client = rt.bridges[bid].client
    with monkeypatch.context() as patch:
        post = AsyncMock(side_effect=asyncio.CancelledError)
        patch.setattr(client, "request", post)
        with pytest.raises(asyncio.CancelledError):
            await rt.command(key, "play_url", {})
        with pytest.raises(BridgeError):
            await rt.command(key, "resume", {})
        post.assert_awaited_once()
    await rt.release(key)


async def test_pending_recovery(hass, rig, monkeypatch):
    entry, _, _ = rig
    rt = entry.runtime_data
    bid = next(iter(rt.bridges))
    rt.data["pending"]["other"] = {
        "bridge_id": bid,
        "speaker_id": "other",
        "submitted": True,
        "job_id": "job",
        "name": "Other",
    }
    await rt.save()
    read = AsyncMock(return_value={"status": "cancelled"})
    monkeypatch.setattr(rt.bridges[bid].client, "request", read)
    await rt.recover_pair("other")
    read.assert_awaited_once_with("GET", "pairings/job")
    assert not rt.data["pending"]


async def test_stale_approval(hass, rig):
    from unittest.mock import PropertyMock, patch

    from custom_components.bluadio.speaker_flow import SpeakerFlow

    entry, calls, _ = rig
    flow = SpeakerFlow()
    flow.prior = {}
    calls.clear()
    with (
        patch.object(
            SpeakerFlow, "entry", new_callable=PropertyMock, return_value=entry
        ),
        pytest.raises(BridgeError, match="Registration changed"),
    ):
        await flow.pair(
            "other",
            {"device_key": next(iter(entry.data["speakers"].values()))["device_key"]},
            "Room",
        )
    assert not calls


async def test_lost_update_receipt(hass, rig, monkeypatch):
    from custom_components.bluadio.update import Service

    entry, _, _ = rig
    rt = entry.runtime_data
    b = next(iter(rt.bridges.values()))
    b.data["update"]["latest_version"] = "0.1.0"
    service = Service(b, rt)
    request = AsyncMock(side_effect=BridgeError("timeout"))
    monkeypatch.setattr(b.client, "request", request)
    for _ in range(2):
        with pytest.raises(BridgeError):
            await service.async_install(None, False)
    assert [c.args[0] for c in request.await_args_list] == ["POST", "GET"]
    assert request.await_args_list[-1].args[1] == "requests/" + rt.updates[b.bridge_id]


async def test_pair_recovery_never_stops_playback(hass, rig):
    entry, calls, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, route = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    await rt.acquire(key, sid, bid, "adapter-demo", route)
    rt.data["pending"][key] = {"bridge_id": bid, "speaker_id": sid, "lease_id": "old"}
    calls.clear()
    with pytest.raises(BridgeError):
        await rt.recover_pair(key)
    assert not calls and rt.owners[key]["purpose"] == "playback"
    await rt.release(key)


async def test_idle_settings_survive_reload(hass, rig):
    entry, calls, entity = rig
    calls.clear()
    for name, attrs in (
        ("volume_set", {"volume_level": 0.42}),
        ("volume_mute", {"is_volume_muted": True}),
    ):
        await hass.services.async_call(
            "media_player", name, dict(entity_id=entity, **attrs), blocking=True
        )
    assert not calls
    await hass.config_entries.async_reload(entry.entry_id)
    state = hass.states.get(entity)
    assert state.attributes["volume_level"] == 0.42
    assert state.attributes["is_volume_muted"]


@pytest.mark.parametrize("remove", [True, False])
async def test_offline_edits(hass, rig, remove):
    entry, calls, entity = rig
    rt = entry.runtime_data
    (sid,) = entry.data["speakers"]
    (b,) = rt.bridges.values()
    b.last_update_success = False
    calls.clear()
    if remove:
        delete(hass, entry, sid)
        await settled(hass, entry)
        assert entry.data["speakers"][sid]["deleting"]
        assert not hass.states.get(entity)
    else:
        assert (await edit(hass, entry, sid, name="New"))["reason"] == "deferred"
    assert not calls
    await b.async_refresh()
    await settled(hass, entry)
    assert any(m == ("DELETE" if remove else "PATCH") for m, _, _ in calls)
    assert (sid not in entry.data["speakers"]) == remove
    if not remove:
        assert not entry.data["speakers"][sid]["rename_pending"]
        assert hass.states.get(entity)


async def test_same_name_players_isolated(hass, rig):
    entry, _calls, entity = rig
    rt = entry.runtime_data
    (sid,) = entry.data["speakers"]
    other = "other"
    speaker = entry.data["speakers"][sid]
    speakers = {
        **entry.data["speakers"],
        other: dict(speaker, device_key="other", routes={}, subentry_id=None),
    }
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    await hass.async_block_till_done()
    rt.add(other)
    await hass.async_block_till_done()
    states = hass.states.async_all("media_player")
    assert len(states) == 2
    (second,) = [s.entity_id for s in states if s.entity_id != entity]
    delete(hass, entry, sid)
    await settled(hass, entry)
    assert hass.states.get(second) and not hass.states.get(entity)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    found = {value for d in devices for _, value in d.identifiers}
    assert other in found and sid not in found and set(rt.bridges) <= found


async def test_cancel_while_saving_never_posts_pair(hass, rig, monkeypatch, contract):
    from unittest.mock import PropertyMock, patch

    from custom_components.bluadio.speaker_flow import SpeakerFlow

    entry, calls, _ = rig
    rt = entry.runtime_data
    b = next(iter(rt.bridges))
    candidate = dict(
        contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0],
        device_key="another",
    )
    flow = SpeakerFlow()
    flow.prior = {}
    save = rt.save

    async def cancel_during_save():
        await save()
        pending = rt.data["pending"].get("another", {})
        if pending.get("submitted"):
            pending["cancelled"] = True

    monkeypatch.setattr(rt, "save", cancel_during_save)
    calls.clear()
    with (
        patch.object(
            SpeakerFlow, "entry", new_callable=PropertyMock, return_value=entry
        ),
        pytest.raises(BridgeError),
    ):
        await flow.pair(b, candidate, "Room")
    assert not any(path == "pairings" for _, path, _ in calls)
    assert not rt.data["pending"]
    assert not rt.owners


@pytest.mark.parametrize("interrupt", ["close", "reload"])
async def test_interrupt_running_pair(hass, rig, monkeypatch, contract, interrupt):
    """Closing the dialog or reloading ends the job without registering a speaker."""
    entry, calls, _ = rig
    rt = entry.runtime_data
    (bid,) = rt.bridges
    (sid,) = entry.data["speakers"]
    candidate = dict(
        contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0],
        device_key="another",
        expires_in_s=600,
    )
    original = Client.request
    polled = asyncio.Event()

    async def request(self, method, path, body=None, **kw):
        if path == "pairings":
            calls.append((method, path, body))
            return {"job_id": "job"}
        if path == "pairings/job":
            calls.append((method, path, body))
            polled.set()
            ended = any(m == "DELETE" and p.startswith("leases/") for m, p, _ in calls)
            return {"status": "cancelled" if ended else "pending", "speaker_id": None}
        if path == "state":
            return {
                **await original(self, method, path, body, **kw),
                "candidates": [candidate],
            }
        return await original(self, method, path, body, **kw)

    monkeypatch.setattr(Client, "request", request)
    calls.clear()
    flow = hass.config_entries.subentries
    fid, _ = await search(hass, entry)
    pick = "/".join((bid, candidate["adapter_id"], candidate["device_key"]))
    result = await flow.async_configure(fid, {"candidate": pick})
    assert result["type"] == "progress"
    await asyncio.wait_for(polled.wait(), 2)
    async with asyncio.timeout(5):
        if interrupt == "close":
            flow.async_abort(fid)
            while rt.data["pending"]:
                await asyncio.sleep(0.01)
            assert ("DELETE", "pairings/job", None) in calls
        else:
            assert await hass.config_entries.async_reload(entry.entry_id)
            rt = entry.runtime_data
    await hass.async_block_till_done()
    assert not rt.data["pending"]
    assert not rt.owners
    assert list(entry.data["speakers"]) == [sid]
    assert len([c for c in calls if c[1] == "pairings"]) == 1
    assert len(hass.states.async_all("media_player")) == 1


async def test_reload_during_route_edit(hass, rig, monkeypatch):
    entry, _, _ = rig
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid = next(iter(speaker["routes"]))
    updated = dict(speaker, routes={**speaker["routes"], "second": "route2"})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: updated}}
    )
    rt = entry.runtime_data
    rt.bridges["second"] = rt.bridges[bid]
    # The request below awaits the reload, which waits for the request.
    monkeypatch.setattr(rt, "close_timeout", 0.05)

    async def delayed(*args, **kwargs):
        rt.bridges.pop("second", None)
        await hass.config_entries.async_reload(entry.entry_id)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "speakers": {sid: dict(updated, name="Renamed")}}
        )

    monkeypatch.setattr(rt.bridges[bid].client, "request", delayed)
    result = await edit(hass, entry, sid, remove_route="second")
    assert result["errors"]["base"] == "changed"
    assert entry.data["speakers"][sid]["name"] == "Renamed"


async def test_release_waits_for_positive_confirmation(hass, rig, monkeypatch):
    entry, _, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, rid = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    owner = await rt.acquire(key, sid, bid, "adapter-demo", rid)
    draining = dict(owner, status="draining", termination_confirmed=False)
    released = dict(owner, status="released", termination_confirmed=True)
    request = AsyncMock(side_effect=[draining, draining, released])
    monkeypatch.setattr(rt.bridges[bid].client, "request", request)
    await rt.release(key, wait=True)
    assert [c.args[0] for c in request.await_args_list] == ["DELETE", "GET", "GET"]
    assert not rt.owners


@pytest.mark.parametrize("ends", [True, False])
async def test_stop_waits_for_slow_disconnect(hass, rig, monkeypatch, ends):
    entry, _, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, rid = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    owner = await rt.acquire(key, sid, bid, "adapter-demo", rid)
    draining = dict(owner, status="draining", termination_confirmed=False)
    released = dict(owner, status="released", termination_confirmed=True)
    replies = iter([draining, draining])

    async def request(method, path, *args, **kwargs):
        return next(replies, released if ends else draining)

    monkeypatch.setattr(rt.bridges[bid].client, "request", request)
    monkeypatch.setattr(type(rt), "confirm_timeout", 5 if ends else 0.05)
    (entity,) = hass.states.async_entity_ids("media_player")
    stop = hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )
    if ends:
        await stop
        assert not rt.owners and key not in rt.uncertain
    else:
        with pytest.raises(BridgeError) as err:
            await stop
        assert err.value.translation_key == "termination"
        assert key in rt.owners and key in rt.uncertain


async def test_route_priority(hass, rig, monkeypatch):
    from types import SimpleNamespace

    from custom_components.bluadio.media_player import Player

    entry, calls, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, rid = next(iter(speaker["routes"].items()))
    b = rt.bridges[bid]
    player = Player(sid, rt)
    config = dict(speaker, routes={bid: rid, "zzz": "second"})
    monkeypatch.setattr(Player, "speaker", property(lambda self: config))
    data = deepcopy(b.data)
    data["speakers"][0]["route_id"] = "second"
    other = SimpleNamespace(
        data=data, last_update_success=True, observed_at=hass.loop.time()
    )
    monkeypatch.setitem(rt.bridges, "zzz", other)
    calls.clear()
    data["candidates"] = []
    b.data["candidates"] = []
    assert player.route()[0] == bid
    candidate = {
        "scan_id": "scan",
        "candidate_id": "id",
        "capability": "a2dp_sink",
        "expires_in_s": 60,
        "adapter_id": data["speakers"][0]["adapter_id"],
        "device_key": player.key,
        "rssi": -42,
    }
    data["candidates"] = [None, {}, candidate]
    assert player.route()[0] == "zzz"
    candidate["expires_in_s"] = 0
    assert player.route()[0] == bid
    candidate["expires_in_s"] = 60
    rt.data["last_played"] = {sid: [bid, "removed"]}
    assert player.route()[0] == "zzz"
    rt.data["last_played"][sid] = [bid, rid]
    assert player.route()[0] == bid
    config["preferred"] = "zzz"
    assert player.route()[0] == "zzz"
    other.last_update_success = False
    assert player.route()[0] == bid
    config["fixed"] = "zzz"
    assert player.route() is None
    other.last_update_success = True
    monkeypatch.setitem(rt.owners, player.key, {"bridge_id": bid})
    assert player.route()[0] == bid
    assert not calls


async def test_history_requires_confirmed_playback(hass, rig):
    entry, _, entity = rig
    rt = entry.runtime_data
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/song.wav",
        },
        blocking=True,
    )
    (owner,) = rt.owners.values()
    sid = owner["speaker_id"]
    bridge = rt.bridges[owner["bridge_id"]]
    state = bridge.data["speakers"][0]
    state.update(
        playback="playing",
        generation=owner["generation"],
        lease_id=owner["lease_id"],
        command_seq=owner["command_seq"] - 1,
    )
    bridge.async_update_listeners()
    assert sid not in rt.data.get("last_played", {})
    state["command_seq"] = owner["command_seq"]
    bridge.async_update_listeners()
    await hass.async_block_till_done()
    assert (await rt.store.async_load())["last_played"][sid] == [
        owner["bridge_id"],
        owner["route_id"],
    ]
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )


@pytest.mark.parametrize(
    "resolved", ["https://ha.example/tts.wav", "file:///tmp/tts.wav"]
)
async def test_tts_source_before_lease(hass, rig, monkeypatch, resolved):
    from homeassistant.components import media_source
    from homeassistant.components.media_source.models import PlayMedia

    entry, calls, entity = rig
    hass.config.internal_url = "https://ha.example"
    source = "media-source://tts/demo?message=hello"
    resolve = AsyncMock(return_value=PlayMedia(url=resolved, mime_type="audio/wav"))
    monkeypatch.setattr(media_source, "async_resolve_media", resolve)
    calls.clear()
    playback = hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": source,
        },
        blocking=True,
    )
    if resolved.startswith("https"):
        await playback
        commands = [body for _, path, body in calls if path.endswith("/commands")]
        # Home Assistant signs addresses that are its own.
        assert [body["args"]["url"].split("?")[0] for body in commands] == [resolved]
        await hass.services.async_call(
            "media_player", "media_stop", {"entity_id": entity}, blocking=True
        )
    else:
        with pytest.raises(HomeAssistantError):
            await playback
        assert not calls and not entry.runtime_data.owners
    resolve.assert_awaited_once_with(hass, source, entity)


async def test_media_page_offers_the_speaker(hass, hass_ws_client, rig, tmp_path):
    """The media page lists players that browse, and shows what they can play."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature
    from homeassistant.setup import async_setup_component

    _, _, entity = rig
    (tmp_path / "song.mp3").touch()
    (tmp_path / "photo.jpg").touch()
    hass.config.media_dirs = {"local": str(tmp_path)}
    assert await async_setup_component(hass, "media_source", {})
    features = hass.states.get(entity).attributes["supported_features"]
    assert features & MediaPlayerEntityFeature.BROWSE_MEDIA
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "media_player/browse_media",
            "entity_id": entity,
            "media_content_type": "",
            "media_content_id": "media-source://media_source/local/.",
        }
    )
    reply = await client.receive_json()
    assert reply["success"], reply
    assert [item["title"] for item in reply["result"]["children"]] == ["song.mp3"]


async def test_external_source_is_explained(hass, rig, monkeypatch):
    from homeassistant.components import media_source
    from homeassistant.components.media_source.models import PlayMedia

    entry, calls, entity = rig
    radio = PlayMedia(url="https://radio.example/live", mime_type="audio/mpeg")
    monkeypatch.setattr(
        media_source, "async_resolve_media", AsyncMock(return_value=radio)
    )
    calls.clear()
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": entity,
                "media_content_type": "audio/mpeg",
                "media_content_id": "media-source://radio_browser/x",
            },
            blocking=True,
        )
    assert error.value.translation_key == "external_media"
    assert not calls and not entry.runtime_data.owners


@pytest.mark.parametrize("kind", ["command", "update", None])
async def test_lost_play_receipt_never_repeats(hass, rig, monkeypatch, kind):
    entry, _, entity = rig
    rt = entry.runtime_data
    (bridge,) = rt.bridges.values()
    request = bridge.client.request
    posts = []

    async def lose(method, path, body=None, **kwargs):
        if path.endswith("/commands"):
            posts.append(body)
            raise BridgeError("lost")
        if path.startswith("requests/"):
            assert path == "requests/" + posts[0]["request_id"]
            if kind is None:
                return None
            return {
                "kind": kind,
                "lease_id": posts[0]["lease_id"],
                "status": "succeeded",
            }
        return await request(method, path, body, **kwargs)

    monkeypatch.setattr(bridge.client, "request", lose)
    call = hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/tts.mp3",
        },
        blocking=True,
    )
    if kind == "command":
        await call
        assert not rt.uncertain
    else:
        with pytest.raises(BridgeError) as err:
            await call
        assert err.value.translation_key == "unknown_command"
        assert rt.uncertain
    assert len(posts) == 1
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )


async def test_volume_set_reconciles_ended_lease(hass, rig, monkeypatch):
    """Volume change after a fresher empty snapshot updates idle level cleanly."""
    entry, calls, entity = rig
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    rt = entry.runtime_data
    (key,) = rt.owners
    owner = dict(rt.owners[key])
    (bridge,) = rt.bridges.values()
    # Proxy already ended the lease and a fresher snapshot shows no active leases.
    bridge.data = dict(bridge.data, leases=[])
    bridge.observed_at = hass.loop.time() + 10
    original = bridge.client.request

    async def released_get(method, path, body=None, **kwargs):
        if method == "GET" and path == "leases/" + owner["lease_id"]:
            return dict(owner, status="released", termination_confirmed=True)
        return await original(method, path, body, **kwargs)

    monkeypatch.setattr(bridge.client, "request", released_get)
    calls.clear()
    await hass.services.async_call(
        "media_player",
        "volume_set",
        {"entity_id": entity, "volume_level": 0.4},
        blocking=True,
    )
    assert not rt.owners and not rt.uncertain
    assert not any(p.endswith("/commands") for _, p, _ in calls)
    assert hass.states.get(entity).state == "idle"
    assert hass.states.get(entity).attributes["volume_level"] == 0.4


async def test_volume_set_during_buffering_keeps_buffering_state(hass, rig):
    """Changing volume before the first proxy report must not flip state to unknown."""
    _, _, entity = rig
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    assert hass.states.get(entity).state == "buffering"
    await hass.services.async_call(
        "media_player",
        "volume_set",
        {"entity_id": entity, "volume_level": 0.6},
        blocking=True,
    )
    assert hass.states.get(entity).state == "buffering"
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )


async def test_busy_adapter_keeps_player_idle_and_reports_busy(hass, rig):
    """Another speaker using the adapter keeps this player idle with busy=True."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature

    entry, calls, entity = rig
    rt = entry.runtime_data
    (bridge,) = rt.bridges.values()
    bridge.data["speakers"][0]["player_extensions"] = 1
    bridge.data["adapters"][0]["active_speaker_ids"] = ["other-speaker"]
    bridge.data["adapters"][0]["capacity"] = 1
    bridge.async_update_listeners()
    await hass.async_block_till_done()

    state = hass.states.get(entity)
    assert state.state == "idle"
    assert state.attributes["busy"] is True
    extended = (
        MediaPlayerEntityFeature.MEDIA_ENQUEUE
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.SELECT_SOUND_MODE
        | MediaPlayerEntityFeature.REPEAT_SET
        | MediaPlayerEntityFeature.SHUFFLE_SET
    )
    assert state.attributes["supported_features"] & extended == extended

    calls.clear()
    with pytest.raises(BridgeError) as err:
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": entity,
                "media_content_type": "music",
                "media_content_id": "https://ha.example/a.wav",
            },
            blocking=True,
        )
    assert err.value.translation_key == "adapter_busy"
    assert not any(m == "POST" and p == "leases" for m, p, _ in calls)
    assert not rt.owners and not rt.uncertain


async def test_busy_adapter_routes_to_free_proxy_or_honors_pin(hass, rig, monkeypatch):
    """A free proxy is used automatically; a pin to a busy proxy reports adapter_busy."""
    from types import SimpleNamespace

    entry, calls, entity = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    busy_bid, rid = next(iter(speaker["routes"].items()))
    free_bid = "free-bridge"
    busy_bridge = rt.bridges[busy_bid]
    busy_bridge.data["adapters"][0]["active_speaker_ids"] = ["other-speaker"]
    busy_bridge.data["adapters"][0]["capacity"] = 1

    free_data = deepcopy(busy_bridge.data)
    free_data["bridge_id"] = free_bid
    free_data["speakers"][0]["route_id"] = "free-route"
    free_data["adapters"][0]["active_speaker_ids"] = []
    free_data["capabilities"] = []
    free_calls = []

    async def free_request(method, path, body=None, **kw):
        free_calls.append((method, path, body))
        if path == "leases":
            return dict(body, status="active")
        if path.startswith("leases/"):
            return dict(body or {}, status="released", termination_confirmed=True)
        if path.endswith("/commands"):
            return {"request_id": body["request_id"]}
        return deepcopy(free_data)

    free_bridge = SimpleNamespace(
        bridge_id=free_bid,
        data=free_data,
        last_update_success=True,
        observed_at=hass.loop.time(),
        client=SimpleNamespace(
            base="https://free-bridge:8787/v1/", request=free_request
        ),
        async_add_listener=lambda cb: lambda: None,
        async_update_listeners=lambda: None,
    )
    monkeypatch.setitem(rt.bridges, free_bid, free_bridge)
    speakers = dict(entry.data["speakers"])
    speakers[sid] = dict(speaker, routes={busy_bid: rid, free_bid: "free-route"})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    busy_bridge.async_update_listeners()
    await hass.async_block_till_done()

    assert hass.states.get(entity).state == "idle"
    assert hass.states.get(entity).attributes["busy"] is False
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    (owner,) = rt.owners.values()
    assert owner["bridge_id"] == free_bid
    rt.renewals.pop(owner["device_key"]).cancel()
    rt.owners.clear()
    rt.uncertain.clear()

    speakers[sid] = dict(speakers[sid], fixed=busy_bid)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    busy_bridge.async_update_listeners()
    await hass.async_block_till_done()

    state = hass.states.get(entity)
    assert state.state == "idle"
    assert state.attributes["busy"] is True
    calls.clear()
    free_calls.clear()
    with pytest.raises(BridgeError) as err:
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": entity,
                "media_content_type": "music",
                "media_content_id": "https://ha.example/b.wav",
            },
            blocking=True,
        )
    assert err.value.translation_key == "adapter_busy"
    assert not any(m == "POST" and p == "leases" for m, p, _ in calls)
    assert not free_calls


@pytest.mark.parametrize("reason", ["offline", "adapter_off", "maintenance"])
async def test_unavailable_proxy_stays_unavailable_and_raises_route(hass, rig, reason):
    """Offline proxy, disabled adapter, or maintenance still marks entity unavailable."""
    entry, _, entity = rig
    rt = entry.runtime_data
    (bridge,) = rt.bridges.values()
    if reason == "offline":
        bridge.last_update_success = False
    elif reason == "adapter_off":
        bridge.data["adapters"][0]["available"] = False
        bridge.data["adapters"][0]["powered"] = False
    else:
        bridge.data["maintenance"] = True
    bridge.async_update_listeners()
    await hass.async_block_till_done()

    assert hass.states.get(entity).state == "unavailable"
    from custom_components.bluadio.media_player import Player

    sid = next(iter(entry.data["speakers"]))
    player = Player(sid, rt)
    player.hass = hass
    player.entity_id = entity
    with pytest.raises(BridgeError) as err:
        await player._start([("music", "https://ha.example/a.wav", {})], 0)
    assert err.value.translation_key == "route"


async def test_renew_release_updates_listeners_immediately(hass, rig, monkeypatch):
    """When renew() ends and releases a lease cleanly, state updates without polling."""
    entry, _, entity = rig
    rt = entry.runtime_data
    monkeypatch.setattr(type(rt), "renew_interval", 0.02, raising=False)
    (bridge,) = rt.bridges.values()
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    (key,) = rt.owners
    owner = dict(rt.owners[key])
    assert hass.states.get(entity).state == "buffering"

    original = bridge.client.request

    async def refuse_renew(method, path, body=None, **kw):
        if method == "PUT" and path == "leases/" + owner["lease_id"]:
            err = BridgeError("expired")
            err.status = 409
            raise err
        return await original(method, path, body, **kw)

    monkeypatch.setattr(bridge.client, "request", refuse_renew)
    async with asyncio.timeout(1):
        while key in rt.owners:
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()
    assert not rt.owners and not rt.uncertain
    assert hass.states.get(entity).state == "idle"


async def test_reload_waits_for_slow_disconnect(hass, rig, monkeypatch):
    """Graceful HA reload waits for draining disconnects instead of leaving owners."""
    entry, _, entity = rig
    rt = entry.runtime_data
    (bridge,) = rt.bridges.values()
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    (key,) = rt.owners
    owner = dict(rt.owners[key])
    original = bridge.client.request
    drains = 2

    async def slow_release(method, path, body=None, **kw):
        nonlocal drains
        if path == "leases/" + owner["lease_id"] and method in ("DELETE", "GET"):
            if drains:
                drains -= 1
                return dict(owner, status="draining", termination_confirmed=False)
            return dict(owner, status="released", termination_confirmed=True)
        return await original(method, path, body, **kw)

    monkeypatch.setattr(bridge.client, "request", slow_release)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert drains == 0
    assert not entry.runtime_data.owners and not entry.runtime_data.uncertain
    assert hass.states.get(entity).state == "idle"


async def test_service_restart_reconciles_sound_mode_and_next_track(
    hass, rig, monkeypatch
):
    """After a service restart clears leases, sound mode and next track recover cleanly."""
    entry, calls, entity = rig
    rt = entry.runtime_data
    (bridge,) = rt.bridges.values()
    bridge.data["speakers"][0]["player_extensions"] = 1
    bridge.async_update_listeners()
    original = bridge.client.request
    ended_leases = {}

    async def mock_request(method, path, body=None, **kw):
        if method == "GET" and path.startswith("leases/"):
            lid = path.split("/", 1)[1]
            if lid in ended_leases:
                return dict(
                    ended_leases[lid], status="released", termination_confirmed=True
                )
            (owner,) = rt.owners.values()
            return dict(owner, status="active", termination_confirmed=False)
        return await original(method, path, body, **kw)

    monkeypatch.setattr(bridge.client, "request", mock_request)
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/1.wav",
        },
        blocking=True,
    )
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/2.wav",
            "enqueue": "add",
        },
        blocking=True,
    )
    (key,) = rt.owners
    owner = dict(rt.owners[key])
    ended_leases[owner["lease_id"]] = owner
    bridge.data = dict(bridge.data, leases=[])
    bridge.observed_at = hass.loop.time() + 10
    calls.clear()
    await hass.services.async_call(
        "media_player",
        "select_sound_mode",
        {"entity_id": entity, "sound_mode": "Voice"},
        blocking=True,
    )
    assert not rt.owners and not rt.uncertain
    assert not any(p.endswith("/commands") for _, p, _ in calls)
    assert hass.states.get(entity).attributes["sound_mode"] == "Voice"

    # Restart scenario again: next track reconciles ended lease and acquires a new one.
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/1.wav",
        },
        blocking=True,
    )
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/2.wav",
            "enqueue": "add",
        },
        blocking=True,
    )
    old_owner = dict(rt.owners[key])
    ended_leases[old_owner["lease_id"]] = old_owner
    bridge.data = dict(bridge.data, leases=[])
    bridge.observed_at = hass.loop.time() + 20
    await hass.services.async_call(
        "media_player",
        "media_next_track",
        {"entity_id": entity},
        blocking=True,
    )
    assert not rt.uncertain
    assert rt.owners[key]["lease_id"] != old_owner["lease_id"]
    assert rt.owners[key]["generation"] > old_owner["generation"]
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )


async def test_long_service_reboot_recovers_on_refresh(hass, rig, monkeypatch):
    """After renewal fails during a reboot, the next successful refresh settles the lease."""
    entry, _, entity = rig
    rt = entry.runtime_data
    monkeypatch.setattr(type(rt), "renew_interval", 0.02, raising=False)
    monkeypatch.setattr(type(rt), "renew_retry", 0.02, raising=False)
    monkeypatch.setattr(type(rt), "lease_time", 0.08, raising=False)
    (bridge,) = rt.bridges.values()
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    (key,) = rt.owners
    original = bridge.client.request
    down = True

    async def outage(method, path, body=None, **kw):
        if down:
            raise BridgeError.translated("connection")
        return await original(method, path, body, **kw)

    monkeypatch.setattr(bridge.client, "request", outage)
    async with asyncio.timeout(1):
        while key in rt.renewals:
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()
    assert key in rt.owners and rt.abandoned(key)
    await bridge.async_refresh()
    assert not bridge.last_update_success

    down = False
    await bridge.async_refresh()
    async with asyncio.timeout(1):
        while key in rt.owners:
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()
    assert not rt.owners and not rt.uncertain
    assert hass.states.get(entity).state == "idle"


@pytest.mark.parametrize("rig", [True], indirect=True)
async def test_device_actions(hass, rig):
    from custom_components.bluadio.registry import find_device

    entry, calls, _ = rig
    rt = entry.runtime_data
    proxy = find_device(rt, next(iter(rt.bridges)))
    assert proxy.model == "Proxy"

    async def run(action, device=proxy, **fields):
        return await hass.services.async_call(
            "bluadio",
            action,
            {"device_id": device.id, **fields},
            blocking=True,
            return_response=action in ("diagnose", "scan", "list_speakers"),
        )

    assert (await run("diagnose"))["online"]
    assert await run("list_speakers") == {"speakers": []}
    with pytest.raises(HomeAssistantError):
        await run("remove")
    with pytest.raises(HomeAssistantError):
        await run("pair", candidate_id="expired")
    (candidate,) = (await run("scan"))["candidates"]
    assert "device_key" not in candidate
    assert not any(m == "POST" and p == "pairings" for m, p, _ in calls)
    await run("pair", candidate_id=candidate["candidate_id"])
    await hass.async_block_till_done()
    (sid,) = entry.data["speakers"]
    speaker = find_device(rt, sid)
    assert speaker.model == "Speaker"
    assert (await run("list_speakers"))["speakers"][0]["device_id"] == speaker.id
    with pytest.raises(HomeAssistantError):
        await run("scan", speaker)
    hass.config.internal_url = "https://ha.example"
    await run("test", speaker)
    command = next(body for _, p, body in calls if p.endswith("/commands"))
    assert "/api/bluadio/test.wav" in command["args"]["url"]
    await run("remove", speaker)
    await settled(hass, entry)
    assert not entry.data["speakers"]


async def test_action_access_and_selectors(hass, rig, hass_read_only_user, hass_client):
    from pathlib import Path

    import yaml
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized
    from homeassistant.helpers.selector import selector

    descriptions = yaml.safe_load(
        await hass.async_add_executor_job(
            Path("custom_components/bluadio/services.yaml").read_text
        )
    )
    for action in ("scan", "list_speakers", "pair", "diagnose", "remove", "test"):
        field = descriptions[action]["fields"]["device_id"]
        selector(field["selector"])
        expected = "Speaker" if action in ("test", "remove") else "Proxy"
        assert field["selector"]["device"]["filter"]["model"] == expected
        data = {"device_id": "invalid"}
        if action == "pair":
            data["candidate_id"] = "invalid"
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "bluadio",
                action,
                data,
                blocking=True,
                context=Context(user_id=hass_read_only_user.id),
                return_response=action in ("scan", "list_speakers", "diagnose"),
            )
    client = await hass_client()
    response = await client.get("/api/bluadio/test.wav")
    assert response.status == 200
    assert (await response.read()).startswith(b"RIFF")


@pytest.mark.parametrize("supported", [True, False])
async def test_preference_only_on_capable_proxy(hass, rig, supported):
    entry, calls, entity = rig
    (bridge,) = entry.runtime_data.bridges.values()
    bridge.data["speakers"][0].update(output_preferences=1, output_options=["ldac"])
    bridge.async_update_listeners()
    await choose(hass, "ldac", output)
    await settled(hass, entry)
    (bridge,) = entry.runtime_data.bridges.values()
    bridge.data["speakers"][0]["output_preferences"] = int(supported)
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )
    args = next(
        body["args"]
        for _, path, body in calls
        if path.endswith("/commands") and body["command"] == "play_url"
    )
    assert args.get("output_preference") == ("ldac" if supported else None)
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": entity}, blocking=True
    )
