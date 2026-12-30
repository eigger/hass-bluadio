"""Pairing against a peer that follows the service's documented responses."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.registry import synchronize


def missing(status):
    err = BridgeError(f"Bluadio HTTP {status}.")
    err.status = status
    return err


class Peer:
    """Leases, one pairing job and routes, with injectable pauses and faults."""

    def __init__(self, contract):
        http = contract["http"]
        self.state = http["GET /v1/state"]["response"]
        self.template = self.state["speakers"].pop()
        self.candidate = http["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
        self.state["candidates"] = [self.candidate]
        self.update = http["GET /v1/update"]["response"]
        self.calls = []
        self.lease = {}
        self.job = None
        self.finish = True
        self.fault = {}
        self.drains = 0
        self.gates = {}

    def pause(self, method, prefix):
        gate = self.gates[(method, prefix)] = (asyncio.Event(), asyncio.Event())
        return gate

    def count(self, method, prefix):
        return sum(m == method and p.startswith(prefix) for m, p in self.calls)

    async def request(self, client, method, path, body=None, *, route=None, **kw):
        self.calls.append((method, path))
        result = self.respond(method, path, body, route)
        for (m, prefix), (reached, resume) in list(self.gates.items()):
            if m == method and path.startswith(prefix):
                reached.set()
                await resume.wait()
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)

    def respond(self, method, path, body, route):
        for (m, prefix), err in self.fault.items():
            if m == method and path.startswith(prefix):
                return err
        if path == "state":
            return self.state
        if path == "update":
            return self.update
        if path == "leases":
            self.lease = dict(body, status="active")
            return self.lease
        if path.startswith("leases/"):
            if method == "DELETE" and self.job and self.job["status"] == "pending":
                self.job["status"] = "cancelled"
            if self.drains:
                self.drains -= 1
                return dict(self.lease, status="draining", termination_confirmed=False)
            return dict(self.lease, status="released", termination_confirmed=True)
        if path == "pairings":
            self.job = {"status": "pending", "speaker_id": body["speaker_id"]}
            if self.finish:
                self.succeed()
            return {"job_id": "job"}
        if path == "pairings/job":
            if method == "DELETE" and self.job["status"] == "pending":
                self.job["status"] = "cancelled"
            return self.job
        if path.startswith("requests/"):
            return missing(404)
        if path.startswith("speakers/") and method == "DELETE":
            self.state["speakers"] = []
            return {"unpair_status": "not_requested"}
        if path.startswith("speakers/") and method == "PATCH":
            return {}
        raise AssertionError((method, path))

    def succeed(self):
        sid = self.job["speaker_id"]
        self.job.update(status="succeeded", route_id=self.template["route_id"])
        self.state["speakers"] = [dict(self.template, speaker_id=sid)]


@pytest.fixture
async def rig(hass, contract, mock_config_entry, monkeypatch):
    peer = Peer(contract)

    async def request(self, *args, **kwargs):
        return await peer.request(self, *args, **kwargs)

    monkeypatch.setattr(Client, "request", request)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "controller_id": "controller"}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry, peer


async def approve(hass, entry, peer):
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "approve"})
    c = peer.candidate
    pick = "/".join((peer.state["bridge_id"], c["scan_id"], c["candidate_id"]))
    return fid, await flow.async_configure(fid, {"candidate": pick})


async def finish(hass, fid, result):
    async with asyncio.timeout(5):
        while result["type"] == "progress":
            await asyncio.sleep(0.01)
            result = await hass.config_entries.options.async_configure(fid)
    return result


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("status", [409, 412, None])
async def test_rejected_post_leaves_nothing_pending(hass, rig, status):
    """The service rejects before recording, so its request lookup stays 404."""
    entry, peer = rig
    peer.fault["POST", "pairings"] = missing(status)
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["reason"] == "failed"
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]
    peer.fault.clear()
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["type"] == "create_entry"
    assert len(entry.data["speakers"]) == 1


async def test_missing_request_is_unknown_until_release(hass, rig):
    entry, peer = rig
    peer.fault["POST", "pairings"] = missing(None)
    peer.fault["DELETE", "leases/"] = missing(None)
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["reason"] == "confirming"
    rt = entry.runtime_data
    assert rt.data["pending"] and rt.owners and not peer.count("GET", "requests/")
    # Recovery cannot trust the lookup either while the lease is unconfirmed.
    (key,) = rt.owners
    assert not await rt.settle(key)
    assert rt.data["pending"] and not peer.count("GET", "requests/")
    # A bridge refresh resolves it without opening the menu or posting again.
    peer.fault.clear()
    await next(iter(rt.bridges.values())).async_refresh()
    await until(lambda: not rt.data["pending"])
    assert not rt.owners and not entry.data["speakers"]
    assert peer.count("POST", "pairings") == 1


@pytest.mark.parametrize(
    "point",
    [
        ("POST", "leases"),
        ("POST", "pairings"),
        ("GET", "pairings/"),
        ("DELETE", "leases/"),
    ],
)
async def test_close_dialog_at_every_step(hass, rig, point):
    entry, peer = rig
    reached, resume = peer.pause(*point)
    fid, result = await approve(hass, entry, peer)
    assert result["type"] == "progress"
    await asyncio.wait_for(reached.wait(), 2)
    hass.config_entries.options.async_abort(fid)
    await asyncio.sleep(0)
    resume.set()
    rt = entry.runtime_data
    await until(lambda: not rt.data["pending"])
    await hass.config_entries.options.async_init(entry.entry_id)
    await hass.async_block_till_done()
    assert not entry.data["speakers"] and not rt.owners
    assert not peer.state["speakers"]
    assert peer.count("POST", "pairings") == (point[1] != "leases")
    assert not hass.states.async_all("media_player")


@pytest.mark.parametrize("cancel", [True, False])
async def test_slow_release_resolves_on_refresh(hass, rig, monkeypatch, cancel):
    entry, peer = rig
    rt = entry.runtime_data
    monkeypatch.setattr(type(rt), "confirm_timeout", 0.05, raising=False)
    peer.drains = 1000
    reached, resume = peer.pause("DELETE", "leases/")
    fid, result = await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    if cancel:
        hass.config_entries.options.async_abort(fid)
    resume.set()
    if not cancel:
        assert (await finish(hass, fid, result))["reason"] == "confirming"
    key = peer.candidate["device_key"]
    await until(lambda: not rt.locks[key].locked())
    assert rt.data["pending"] and rt.owners and not entry.data["speakers"]
    peer.drains = 0
    await next(iter(rt.bridges.values())).async_refresh()
    await until(lambda: not rt.data["pending"])
    await hass.async_block_till_done()
    assert len(entry.data["speakers"]) == len(peer.state["speakers"]) == (not cancel)


async def test_reload_keeps_a_remote_success(hass, rig):
    entry, peer = rig
    peer.finish = False
    reached, resume = peer.pause("GET", "pairings/")
    _, result = await approve(hass, entry, peer)
    assert result["type"] == "progress"
    await asyncio.wait_for(reached.wait(), 2)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.01)
    peer.succeed()
    resume.set()
    async with asyncio.timeout(5):
        assert await reload
    await hass.async_block_till_done()
    assert len(entry.data["speakers"]) == 1
    (player,) = hass.states.async_all("media_player")
    assert player.state != "unavailable"
    assert peer.count("POST", "pairings") == 1


async def test_unresponsive_bridge_does_not_hold_unload(hass, rig, monkeypatch):
    entry, peer = rig
    monkeypatch.setattr(type(entry.runtime_data), "close_timeout", 0.1, raising=False)
    reached, _ = peer.pause("GET", "pairings/")
    await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    async with asyncio.timeout(2):
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert not entry.data["speakers"]
    peer.gates.clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not entry.runtime_data.data["pending"] and not entry.runtime_data.owners


async def test_close_then_reload_unresponsive_bridge(hass, rig, monkeypatch):
    """The cancellation survives although the bridge never confirmed anything."""
    entry, peer = rig
    monkeypatch.setattr(type(entry.runtime_data), "close_timeout", 0.05)
    peer.finish = False
    reached, _ = peer.pause("GET", "pairings/")
    fid, _ = await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    hass.config_entries.options.async_abort(fid)
    assert await hass.config_entries.async_unload(entry.entry_id)
    peer.gates.clear()
    peer.succeed()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not entry.runtime_data.data["pending"] and not entry.data["speakers"]
    assert not peer.state["speakers"]
    assert not hass.states.async_all("media_player")


async def test_cancellation_is_saved_at_once(hass, rig, hass_storage):
    entry, peer = rig
    reached, resume = peer.pause("GET", "pairings/")
    fid, _ = await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    hass.config_entries.options.async_abort(fid)

    def saved():
        data = hass_storage[f"bluadio.{entry.entry_id}"]["data"]["pending"]
        return any(p.get("cancelled") for p in data.values())

    await until(saved)
    resume.set()
    await until(lambda: not entry.runtime_data.data["pending"])


async def test_stopping_ha_keeps_the_approval(hass, rig, hass_storage):
    """Home Assistant cancels background tasks on stop. That is not the user."""
    entry, peer = rig
    reached, resume = peer.pause("GET", "pairings/")
    await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    tasks = list(entry._background_tasks)
    for task in tasks:
        task.cancel()
    await asyncio.wait(tasks, timeout=2)
    await hass.async_block_till_done()
    saved = hass_storage[f"bluadio.{entry.entry_id}"]["data"]["pending"]
    assert [p.get("cancelled") for p in saved.values()] == [None]
    resume.set()
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert len(entry.data["speakers"]) == 1
    assert peer.count("POST", "pairings") == 1


async def test_queued_recovery_spares_a_new_session(hass, rig):
    """Recovery that waited for the lock must look at the session again."""
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    ((bid, rid),) = speaker["routes"].items()
    key = speaker["device_key"]
    rt = entry.runtime_data
    peer.calls.clear()
    async with rt.locks[key]:
        queued = hass.async_create_task(rt.settle(key))
        await asyncio.sleep(0)
        await rt.acquire(key, sid, bid, peer.template["adapter_id"], rid)
    assert not await queued
    assert key in rt.owners and not peer.count("DELETE", "")
    await rt.release(key)


async def test_old_request_never_reaches_a_new_route(hass, rig):
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    rt = entry.runtime_data
    (b,) = rt.bridges.values()
    # The proxy now holds a newer registration of the same speaker.
    peer.state["speakers"][0]["route_id"] = "replacement"
    await b.async_refresh()
    for change in ({"deleting": True}, {"rename_pending": speaker["routes"]}):
        record = dict(speaker, name="Old request", **change)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "speakers": {sid: record}}
        )
        peer.calls.clear()
        assert not await synchronize(rt, sid)
        assert not peer.count("DELETE", "") and not peer.count("PATCH", "")


async def test_service_restart_during_pairing(hass, rig):
    """A restarted service marks the job unknown and never revises it."""
    entry, peer = rig
    peer.finish = False
    reached, resume = peer.pause("GET", "pairings/")
    fid, result = await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    peer.job["status"] = "unknown"
    resume.set()
    assert (await finish(hass, fid, result))["reason"] == "failed"
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]


async def test_malformed_reply_still_releases(hass, rig, monkeypatch):
    entry, peer = rig
    original = peer.respond

    def respond(method, path, *args):
        return {} if path == "pairings" else original(method, path, *args)

    monkeypatch.setattr(peer, "respond", respond)
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["reason"] == "failed"
    assert not entry.runtime_data.owners and not entry.runtime_data.data["pending"]


async def test_offline_load_releases_owner_on_return(hass, rig):
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    ((bid, rid),) = speaker["routes"].items()
    key = speaker["device_key"]
    rt = entry.runtime_data
    await rt.acquire(key, sid, bid, peer.template["adapter_id"], rid)
    # An uncertain command keeps its session. Only Stop may end that one.
    rt.uncertain.add(key)
    peer.calls.clear()
    await rt.bridges[bid].async_refresh()
    await hass.async_block_till_done()
    assert key in rt.owners and not peer.count("DELETE", "")
    for path in ("state", "leases/"):
        for method in ("GET", "DELETE"):
            peer.fault[method, path] = missing(None)
    await hass.config_entries.async_reload(entry.entry_id)
    rt = entry.runtime_data
    assert key in rt.owners
    peer.fault.clear()
    await rt.bridges[bid].async_refresh()
    await until(lambda: not rt.owners)
    await hass.async_block_till_done()
    assert hass.states.async_all("media_player")[0].state == "idle"
    assert not peer.count("POST", "speakers/")


def pending(rt, key="other"):
    record = {
        "bridge_id": next(iter(rt.bridges)),
        "speaker_id": "other",
        "name": "Other",
        "request_id": "request",
        "submitted": True,
        "job_id": "job",
    }
    rt.data["pending"][key] = record
    return record


async def test_menu_recovery_and_reload(hass, rig):
    """A reload waits for menu recovery. The old runtime never writes afterwards."""
    entry, peer = rig
    rt = entry.runtime_data
    pending(rt, peer.template["device_key"])
    await rt.save()
    peer.job = {"speaker_id": "other"}
    peer.succeed()
    reached, resume = peer.pause("GET", "pairings/")
    flow = hass.config_entries.options
    menu = hass.async_create_task(flow.async_init(entry.entry_id))
    await asyncio.wait_for(reached.wait(), 2)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.05)
    assert not reload.done() and entry.runtime_data is rt
    resume.set()
    async with asyncio.timeout(5):
        assert await reload
    await asyncio.gather(menu, return_exceptions=True)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert list(entry.data["speakers"]) == ["other"]
    (player,) = hass.states.async_all("media_player")
    assert player.state != "unavailable"
    assert entry.runtime_data is not rt
    with pytest.raises(BridgeError):
        await rt.save()


async def test_menu_during_load(hass, rig):
    entry, peer = rig
    rt = entry.runtime_data
    pending(rt)
    await rt.save()
    peer.job = {"status": "cancelled", "speaker_id": "other"}
    assert await hass.config_entries.async_unload(entry.entry_id)
    reached, resume = peer.pause("GET", "pairings/")
    setup = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
    await asyncio.wait_for(reached.wait(), 2)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["reason"] == "not_loaded"
    resume.set()
    assert await setup
    assert entry.state is ConfigEntryState.LOADED
    assert not entry.runtime_data.data["pending"]


async def test_two_menus_recover_once(hass, rig):
    entry, peer = rig
    rt = entry.runtime_data
    for key in ("one", "two"):
        pending(rt, key)
    peer.job = {"status": "cancelled", "speaker_id": "one"}
    reached, resume = peer.pause("GET", "pairings/")
    flow = hass.config_entries.options
    first = hass.async_create_task(flow.async_init(entry.entry_id))
    await asyncio.wait_for(reached.wait(), 2)
    peer.gates.clear()
    # The second menu resolves the job that the first one has yet to reach.
    assert (await flow.async_init(entry.entry_id))["type"] == "menu"
    assert list(rt.data["pending"]) == ["one"]
    resume.set()
    assert (await first)["type"] == "menu"
    assert not rt.data["pending"]


async def edit(hass, entry, sid, **values):
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "manage"})
    await flow.async_configure(fid, {"speaker": sid})
    return await flow.async_configure(fid, {"name": "Room", "proxy": "auto", **values})


async def test_rename_while_playing(hass, rig):
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    ((bid, rid),) = speaker["routes"].items()
    rt = entry.runtime_data
    key = speaker["device_key"]
    await rt.acquire(key, sid, bid, peer.template["adapter_id"], rid)
    (player,) = hass.states.async_all("media_player")
    peer.calls.clear()
    assert (await edit(hass, entry, sid, remove=True))["reason"] == "busy"
    assert (await edit(hass, entry, sid, proxy=bid))["reason"] == "busy"
    assert (await edit(hass, entry, sid))["type"] == "create_entry"
    assert entry.data["speakers"][sid]["name"] == "Room"
    assert peer.count("PATCH", "speakers/") == 1
    assert not peer.count("DELETE", "") and key in rt.owners
    # A second proxy waits for playback to end, so it can never delay Stop.
    routes = {"other": "second", bid: rid}
    record = dict(entry.data["speakers"][sid], routes=routes, rename_pending=routes)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: record}}
    )
    rt.bridges["other"] = SimpleNamespace(
        last_update_success=True, data={"speakers": []}, client=rt.bridges[bid].client
    )
    peer.calls.clear()
    assert not await synchronize(rt, sid)
    assert entry.data["speakers"][sid]["rename_pending"] == {"other": "second"}
    assert peer.count("PATCH", "speakers/") == 1
    # A deletion saved earlier is not carried out under a running session.
    record = dict(entry.data["speakers"][sid], deleting=True)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: record}}
    )
    del rt.bridges["other"]
    await rt.bridges[bid].async_refresh()
    await hass.async_block_till_done()
    assert not peer.count("DELETE", "speakers/")
    assert hass.states.async_all("media_player")[0].entity_id == player.entity_id
    await rt.release(key)


@pytest.mark.parametrize("remove", [True, False])
async def test_failed_proxy_does_not_block_peer(hass, rig, monkeypatch, remove):
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    ((bid, rid),) = speaker["routes"].items()
    rt = entry.runtime_data
    sent = []

    class Other:
        last_update_success = True

        class client:
            base = "https://other/v1/"

            @staticmethod
            async def request(method, path, body=None, *, route=None):
                sent.append((method, route))
                raise BridgeError("offline")

    Other.data = {"speakers": []}
    # Iterates before the healthy proxy.
    rt.bridges = {"other": Other, **rt.bridges}
    routes = {"other": "second", bid: rid}
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, "speakers": {sid: dict(speaker, routes=routes)}},
    )
    peer.calls.clear()
    assert (await edit(hass, entry, sid, remove=remove))["reason"] == "deferred"
    method = "DELETE" if remove else "PATCH"
    assert sent == [(method, "second")]
    assert peer.count(method, "speakers/") == 1
    saved = entry.data["speakers"][sid]
    left = saved["routes"] if remove else saved["rename_pending"]
    assert left == {"other": "second"}
    del rt.bridges["other"]


async def test_stale_sync_never_overwrites_new_edit(hass, rig):
    entry, peer = rig
    await finish(hass, *await approve(hass, entry, peer))
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    stale = dict(speaker, name="Old", revision=2, rename_pending=speaker["routes"])
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: stale}}
    )
    reached, resume = peer.pause("PATCH", "speakers/")
    sync = hass.async_create_task(synchronize(entry.runtime_data, sid))
    await asyncio.wait_for(reached.wait(), 2)
    newer = dict(stale, name="New", revision=3)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {sid: newer}}
    )
    resume.set()
    assert await sync is False
    assert entry.data["speakers"][sid] == newer
