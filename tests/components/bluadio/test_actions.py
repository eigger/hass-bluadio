"""Exercise HA options and service actions against a stateful bridge."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from custom_components.bluadio.api import BridgeError, Client


@pytest.fixture
async def rig(hass, contract, mock_config_entry, monkeypatch):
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
        raise AssertionError(path)

    monkeypatch.setattr(Client, "request", request)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "controller_id": "controller"}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert all(method == "GET" for method, _, _ in calls)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    fid = result["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "approve"})
    result = await flow.async_configure(
        fid,
        {
            "candidate": "/".join(
                (state["bridge_id"], candidate["adapter_id"], candidate["device_key"])
            )
        },
    )
    async with asyncio.timeout(10):
        while result["type"] == "progress":
            await asyncio.sleep(0.01)
            result = await flow.async_configure(fid)
    assert result["type"] == "create_entry", result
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


async def test_manage(hass, rig):
    entry, _, entity = rig
    flow = hass.config_entries.options
    (sid,) = entry.data["speakers"]
    for remove in (False, True):
        fid = (await flow.async_init(entry.entry_id))["flow_id"]
        await flow.async_configure(fid, {"next_step_id": "manage"})
        form = await flow.async_configure(fid, {"speaker": sid})
        (bid,) = entry.runtime_data.bridges
        labels = form["data_schema"].schema["proxy"].container
        assert labels == {"auto": "auto", bid: "https://bridge"}
        result = await flow.async_configure(
            fid,
            {
                "name": "Room",
                "proxy": "auto",
                "preferred": next(iter(entry.runtime_data.bridges)),
                "remove": remove,
            },
        )
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        assert (hass.states.get(entity) is None) == remove
        if not remove:
            assert (
                entry.data["speakers"][sid]["preferred"] in entry.runtime_data.bridges
            )
    assert not entry.data["speakers"]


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

    from custom_components.bluadio.options import Options

    entry, calls, _ = rig
    flow = Options()
    flow.prior = {}
    calls.clear()
    with (
        patch.object(
            Options, "config_entry", new_callable=PropertyMock, return_value=entry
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
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "manage"})
    await flow.async_configure(fid, {"speaker": sid})
    calls.clear()
    result = await flow.async_configure(
        fid, {"name": "New", "remove": remove, "proxy": "auto"}
    )
    assert result["reason"] == "deferred" and not calls
    await b.async_refresh()
    for _ in range(5):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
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
        other: dict(speaker, device_key="other", routes={}),
    }
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    rt.add(other)
    await hass.async_block_till_done()
    states = hass.states.async_all("media_player")
    assert len(states) == 2
    (second,) = [s.entity_id for s in states if s.entity_id != entity]
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "manage"})
    await flow.async_configure(fid, {"speaker": sid})
    await flow.async_configure(fid, {"name": "Room", "remove": True, "proxy": "auto"})
    await hass.async_block_till_done()
    assert hass.states.get(second) and not hass.states.get(entity)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    found = {value for d in devices for _, value in d.identifiers}
    assert other in found and sid not in found and set(rt.bridges) <= found


async def test_switch_requires_confirmed_release(hass, rig, monkeypatch):
    entry, _, _ = rig
    rt = entry.runtime_data
    sid, speaker = next(iter(entry.data["speakers"].items()))
    bid, rid = next(iter(speaker["routes"].items()))
    key = speaker["device_key"]
    b = rt.bridges[bid]
    original = b.data["speakers"][0]
    adapter = original["adapter_id"]
    target = dict(speaker, device_key="other", routes={bid: "next"})
    speakers = {**entry.data["speakers"], "other": target}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    b.data["speakers"].append(
        dict(original, device_key="other", speaker_id="other", route_id="next")
    )
    monkeypatch.setattr(b, "async_refresh", AsyncMock())
    owner = await rt.acquire(key, sid, bid, adapter, rid)
    calls = []

    async def request(method, path, body=None, **kwargs):
        calls.append((method, path))
        if method == "POST" and path.endswith("/commands"):
            assert body["command"] == "switch_to"
            return {"request_id": body["request_id"]}
        return dict(owner, status="draining", termination_confirmed=False)

    with monkeypatch.context() as patch:
        patch.setattr(rt, "confirm_timeout", 0.3)
        patch.setattr(b.client, "request", request)
        with pytest.raises(BridgeError):
            await rt.switch(key, owner["lease_id"], "other")
    assert ("POST", "leases") not in calls
    assert key in rt.owners and "other" not in rt.owners
    await rt.release(key)
    owner = await rt.acquire(key, sid, bid, adapter, rid)
    await rt.switch(key, owner["lease_id"], "other")
    assert list(rt.owners) == ["other"]
    await rt.release("other")


async def test_cancel_while_saving_never_posts_pair(hass, rig, monkeypatch, contract):
    from unittest.mock import PropertyMock, patch

    from custom_components.bluadio.options import Options

    entry, calls, _ = rig
    rt = entry.runtime_data
    b = next(iter(rt.bridges))
    candidate = dict(
        contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0],
        device_key="another",
    )
    flow = Options()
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
            Options, "config_entry", new_callable=PropertyMock, return_value=entry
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
    )
    rt.bridges[bid].data["candidates"] = [candidate]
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
        return await original(self, method, path, body, **kw)

    monkeypatch.setattr(Client, "request", request)
    calls.clear()
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "approve"})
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
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    rt = entry.runtime_data
    rt.bridges["second"] = rt.bridges[bid]
    # The request below awaits the reload, which waits for the request.
    monkeypatch.setattr(rt, "close_timeout", 0.05)
    await flow.async_configure(fid, {"next_step_id": "remove_route"})

    async def delayed(*args, **kwargs):
        del rt.bridges["second"]
        await hass.config_entries.async_reload(entry.entry_id)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "speakers": {sid: dict(updated, name="Renamed")}}
        )

    monkeypatch.setattr(rt.bridges[bid].client, "request", delayed)
    result = await flow.async_configure(fid, {"route": "route2"})
    assert result["reason"] == "expired"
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
        assert [body["args"]["url"] for body in commands] == [resolved]
        await hass.services.async_call(
            "media_player", "media_stop", {"entity_id": entity}, blocking=True
        )
    else:
        with pytest.raises(HomeAssistantError):
            await playback
        assert not calls and not entry.runtime_data.owners
    resolve.assert_awaited_once_with(hass, source, entity)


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
