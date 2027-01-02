"""Upgrades, lost records and isolation between proxies."""

import asyncio
import json
import time
from copy import deepcopy
from pathlib import Path

import pytest
from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.sessions import Sessions

from .peer import Peer, missing, until

CONTROLLER = "controller"


class Proxy(Peer):
    """One registered speaker with playback, renewal and a generation floor."""

    def __init__(self, contract, index):
        super().__init__(contract)
        self.id = f"bridge-{index}"
        self.sid = f"speaker-{index}"
        self.key = str(index) * 64
        self.high = 0
        self.state.update(bridge_id=self.id, candidates=[], leases=[])
        self.speaker = dict(
            self.template, speaker_id=self.sid, device_key=self.key, playback="idle"
        )
        self.state["speakers"] = [self.speaker]
        self.route = self.speaker["route_id"]
        self.params = None
        self.past = {}

    async def request(self, client, method, path, body=None, *, params=None, **kw):
        self.params = params
        return await super().request(client, method, path, body, **kw)

    def grant(self, **changes):
        """A live lease that Home Assistant may not remember."""
        lease = {
            "controller_id": CONTROLLER,
            "bridge_id": self.id,
            "speaker_id": self.sid,
            "device_key": self.key,
            "adapter_id": self.speaker["adapter_id"],
            "lease_id": "forgotten",
            "generation": 40,
            "purpose": "playback",
            "route_id": self.route,
            "status": "active",
            **changes,
        }
        self.high = max(self.high, lease["generation"])
        self.lease = lease
        self.state["leases"].append(lease)
        return lease

    def ended(self, path):
        known = self.past.get(path, {})
        return {
            "bridge_id": self.id,
            "lease_id": path.removeprefix("leases/"),
            "device_key": self.params["device_key"],
            "generation": int(self.params["generation"]),
            **known,
            "status": "released",
            "termination_confirmed": True,
        }

    def respond(self, method, path, body, route):
        for (m, prefix), err in self.fault.items():
            if m == method and path.startswith(prefix):
                return err
        if path == "leases":
            if body["generation"] <= self.high:
                return missing(409)
            return self.grant(**{"route_id": None, **body})
        if path.startswith("leases/"):
            if method == "PUT":
                return self.lease
            if method == "DELETE":
                # The service returns every field of a lease it knows.
                for lease in self.state["leases"]:
                    if isinstance(lease, dict):
                        self.past.setdefault("leases/" + lease["lease_id"], lease)
                self.state["leases"] = [
                    l
                    for l in self.state["leases"]
                    if not isinstance(l, dict) or "leases/" + l["lease_id"] != path
                ]
                self.speaker.update(playback="idle", lease_id=None)
                if path != "leases/" + self.lease.get("lease_id", ""):
                    # Like the service, record a cancellation it never saw begin.
                    return self.ended(path)
        if path.endswith("/commands"):
            self.speaker.update(
                playback="playing",
                lease_id=body["lease_id"],
                generation=body["generation"],
                command_seq=body["command_seq"],
            )
            return {"request_id": body["request_id"]}
        return super().respond(method, path, body, route)


@pytest.fixture
def proxies(hass, contract, mock_config_entry, monkeypatch):
    peers = [Proxy(deepcopy(contract), i) for i in (1, 2)]
    by_address = {f"https://{p.id}/v1/": p for p in peers}

    async def request(self, *args, **kwargs):
        return await by_address[self.base].request(self, *args, **kwargs)

    async def events(self):
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", events)
    bridge = next(iter(mock_config_entry.data["bridges"].values()))
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={
            "controller_id": CONTROLLER,
            "bridges": {p.id: dict(bridge, address=f"https://{p.id}") for p in peers},
            "speakers": {
                p.sid: {
                    "name": p.sid,
                    "device_key": p.key,
                    "routes": {p.id: p.route},
                    "revision": 1,
                }
                for p in peers
            },
        },
    )
    return mock_config_entry, *peers


def store(hass_storage, entry, data, **version):
    key = f"bluadio.{entry.entry_id}"
    hass_storage[key] = {"version": 1, "key": key, "data": data, **version}
    return key


def entity(hass, peer):
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", "bluadio", peer.sid
    )
    return hass.states.get(entity_id)


async def play(hass, peer):
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": entity(hass, peer).entity_id,
            "media_content_type": "music",
            "media_content_id": "https://ha.example/a.wav",
        },
        blocking=True,
    )


@pytest.mark.parametrize("arrived", [True, False])
@pytest.mark.parametrize("generation", ["first", "f183f19"])
async def test_upgrade_keeps_ownership_and_settings(
    hass, proxies, hass_storage, generation, arrived
):
    """Records written by earlier builds, including an unfinished session."""
    entry, one, two = proxies
    data = json.loads(
        Path(__file__).with_name("fixtures").joinpath("storage.json").read_text()
    )[generation]
    key = store(hass_storage, entry, deepcopy(data))
    # The bridge is down, so the old session cannot be resolved yet.
    one.fault["GET", "state"] = missing(None)
    if arrived:
        one.past = {"leases/" + o["lease_id"]: o for o in data["owners"].values()}
    else:
        # A lease recorded as granted cannot be unknown to the service.
        for owner in data["owners"].values():
            if "accepted" in owner:
                owner["accepted"] = False
        store(hass_storage, entry, deepcopy(data))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    assert rt.owners[one.key]["lease_id"] == "old-lease"
    assert rt.data["generations"] == data["generations"]
    assert rt.data["pending"]["9" * 64]["lease_id"] == "pair-lease"
    assert hass_storage[key]["minor_version"] == 2
    if generation == "f183f19":
        assert rt.ignored == {"8" * 64: "Neighbour"}
        assert entity(hass, two).attributes["volume_level"] == 0.4
    one.fault.clear()
    await rt.bridges[one.id].async_refresh()
    await until(lambda: not rt.owners and not rt.data["pending"])
    assert one.count("DELETE", "leases/old-lease") == 1
    await play(hass, two)
    assert two.speaker["playback"] == "playing"


async def test_upgrade_keeps_pairing_finished_before_the_restart(
    hass, proxies, hass_storage
):
    """The first builds did not record whether the job had been sent."""
    entry, one, _ = proxies
    data = json.loads(
        Path(__file__).with_name("fixtures").joinpath("storage.json").read_text()
    )["first"]
    one.past = {"leases/" + o["lease_id"]: o for o in data["owners"].values()}
    one.fault["GET", "requests/pair-job"] = {"job_id": "job"}
    one.job = {"status": "succeeded", "speaker_id": "new", "route_id": "new-route"}
    store(hass_storage, entry, data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data["speakers"]["new"]["routes"] == {one.id: "new-route"}
    assert not entry.runtime_data.data["pending"]
    assert not one.count("POST", "")


@pytest.mark.parametrize(("major", "minor"), [(2, 1), (1, 3)])
async def test_newer_storage_is_left_untouched(
    hass, proxies, hass_storage, major, minor
):
    entry, one, _ = proxies
    key = store(
        hass_storage, entry, {"future": True}, version=major, minor_version=minor
    )
    before = deepcopy(hass_storage[key])
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "newer" in entry.reason
    assert hass_storage[key] == before
    assert not one.count("POST", "") and not one.count("DELETE", "")


@pytest.mark.parametrize("stored", [None, {"generations": {"1" * 64: 3}}])
async def test_lost_or_restored_records_still_play(hass, proxies, hass_storage, stored):
    """The service never accepts a generation below the highest it has seen."""
    entry, one, _ = proxies
    one.high = 5000
    if stored:
        store(hass_storage, entry, {"owners": {}, "pending": {}, **stored})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await play(hass, one)
    assert one.speaker["playback"] == "playing"
    first = one.lease["generation"]
    assert first >= int(time.time()) - 60
    await entry.runtime_data.release(one.key)
    await play(hass, one)
    assert one.lease["generation"] > first


async def test_lost_records_release_forgotten_session(hass, proxies):
    entry, one, two = proxies
    one.grant()
    two.grant(controller_id="someone else", lease_id="foreign")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert one.count("DELETE", "leases/forgotten") == 1
    assert not two.count("DELETE", "")
    assert not entry.runtime_data.owners
    await play(hass, one)
    assert one.speaker["playback"] == "playing"


async def test_lost_records_hold_speakers_of_offline_proxy(hass, proxies):
    """A second route must not start while an unseen proxy may still play."""
    entry, one, two = proxies
    speakers = deepcopy(dict(entry.data["speakers"]))
    speakers[one.sid]["routes"][two.id] = "second-route"
    two.state["speakers"].append(dict(one.speaker, route_id="second-route"))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    one.grant()
    one.fault["GET", "state"] = missing(None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    with pytest.raises(BridgeError, match="Reconnect"):
        await play(hass, one)
    assert not two.count("POST", "leases") and not rt.owners
    # The other speaker has no route on the unseen proxy.
    await play(hass, two)
    await rt.release(two.key)
    # The hold survives a reload and ends when the proxy has been checked.
    assert await hass.config_entries.async_reload(entry.entry_id)
    rt = entry.runtime_data
    with pytest.raises(BridgeError, match="Reconnect"):
        await play(hass, one)
    one.fault.clear()
    await rt.bridges[one.id].async_refresh()
    await until(lambda: not rt.owners and not one.state["leases"])
    await hass.async_block_till_done()
    assert one.count("DELETE", "leases/forgotten") == 1
    await play(hass, one)


async def test_adoption_never_repeats_or_replaces_a_session(
    hass, proxies, hass_storage
):
    """A lease that must wait keeps the same snapshot in use for a while."""
    entry, one, two = proxies
    owner = dict(two.grant(lease_id="recorded"), accepted=True)
    store(
        hass_storage,
        entry,
        {"generations": {}, "owners": {two.key: owner}, "pending": {}},
    )
    two.fault["GET", "state"] = missing(None)
    one.grant()
    waiting = dict(
        two.lease, bridge_id=one.id, lease_id="waiting", route_id="other-route"
    )
    one.state["leases"].append(waiting)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    for _ in range(3):
        rt.bridges[one.id].async_update_listeners()
        await hass.async_block_till_done()
    assert one.count("DELETE", "leases/forgotten") == 1
    assert rt.owners.keys() == {two.key}
    assert rt.owners[two.key]["lease_id"] == "recorded"
    await play(hass, one)
    await rt.bridges[one.id].async_refresh()
    await rt.release(one.key)
    rt.bridges[one.id].async_update_listeners()
    await hass.async_block_till_done()
    assert rt.owners.keys() == {two.key}
    assert one.count("DELETE", "leases/" + one.lease["lease_id"]) == 1
    two.fault.clear()
    await rt.bridges[two.id].async_refresh()
    await until(lambda: two.count("DELETE", "leases/recorded"))
    await hass.async_block_till_done()
    await rt.bridges[one.id].async_refresh()
    await until(lambda: one.count("DELETE", "leases/waiting") and not rt.owners)


async def test_malformed_leases_are_ignored(hass, proxies):
    entry, one, _ = proxies
    lease = one.grant()
    one.state["leases"] = ["text", {}, {"controller_id": CONTROLLER}]
    one.state["leases"] += [
        {k: v for k, v in lease.items() if k != "bridge_id"},
        dict(lease, generation="40"),
        dict(lease, bridge_id="bridge-2", lease_id="elsewhere"),
    ]
    for bad in one.state["leases"][1:]:
        if isinstance(bad, dict):
            bad.setdefault("lease_id", "bad")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not entry.runtime_data.owners
    await play(hass, one)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_old_backup_releases_session_of_returning_proxy(
    hass, proxies, hass_storage
):
    """Existing records may predate a session, but they do not block speakers."""
    entry, one, two = proxies
    store(hass_storage, entry, {"generations": {}, "owners": {}, "pending": {}})
    one.grant()
    one.fault["GET", "state"] = missing(None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    assert not rt.data["held"]
    await play(hass, two)
    one.fault.clear()
    await rt.bridges[one.id].async_refresh()
    await until(lambda: not one.state["leases"] and one.key not in rt.owners)
    assert one.count("DELETE", "leases/forgotten") == 1
    assert two.key in rt.owners and not two.count("DELETE", "")


@pytest.mark.parametrize("failure", ["error", "hang"])
async def test_failed_proxy_never_disturbs_another(hass, proxies, monkeypatch, failure):
    entry, one, two = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    monkeypatch.setattr(type(rt), "renew_interval", 0.02, raising=False)
    await play(hass, one)
    await play(hass, two)
    for peer in (one, two):
        await rt.bridges[peer.id].async_refresh()
        assert entity(hass, peer).state == "playing"
    if failure == "error":
        for method in ("GET", "PUT", "POST", "DELETE"):
            two.fault[method, ""] = missing(None)
        await rt.bridges[two.id].async_refresh()
        assert entity(hass, two).state in ("unknown", "unavailable")
    else:
        two.pause("GET", "")
        two.pause("PUT", "")
        hass.async_create_background_task(
            rt.bridges[two.id].async_refresh(), "hanging refresh"
        )
    one.calls.clear()
    async with asyncio.timeout(1):
        await until(lambda: one.count("PUT", "leases/") >= 3)
        await rt.bridges[one.id].async_refresh()
        assert entity(hass, one).state == "playing"
        await hass.services.async_call(
            "media_player",
            "volume_set",
            {"entity_id": entity(hass, one).entity_id, "volume_level": 0.2},
            blocking=True,
        )
    assert not one.count("DELETE", "") and rt.owners[one.key]["accepted"]
    assert one.count("POST", "leases") == 0
    async with asyncio.timeout(1):
        await hass.services.async_call(
            "media_player",
            "media_stop",
            {"entity_id": entity(hass, one).entity_id},
            blocking=True,
        )
    assert one.key not in rt.owners
    two.gates.clear()


async def test_reload_with_failed_proxy_keeps_entities(hass, proxies):
    entry, one, two = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    before = {p.sid: entity(hass, p).entity_id for p in (one, two)}
    two.fault["GET", "state"] = missing(None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entity(hass, two).state == "unavailable"
    await play(hass, one)
    assert one.speaker["playback"] == "playing"
    two.fault.clear()
    await entry.runtime_data.bridges[two.id].async_refresh()
    await hass.async_block_till_done()
    assert entity(hass, two).state == "idle"
    assert {p.sid: entity(hass, p).entity_id for p in (one, two)} == before


async def test_default_renewal_and_stop(hass, proxies):
    """Exercise the production interval without accelerating the clock."""
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    assert rt.renew_interval == 5
    reached, resume = one.pause("PUT", "leases/")
    start = hass.loop.time()
    await play(hass, one)
    task = rt.renewals[one.key]
    try:
        await asyncio.wait_for(reached.wait(), 10)
        assert hass.loop.time() - start >= 4.9
        assert one.count("PUT", "leases/") == 1
        assert one.count("POST", "speakers/") == 1
        await hass.services.async_call(
            "media_player",
            "media_stop",
            {"entity_id": entity(hass, one).entity_id},
            blocking=True,
        )
    finally:
        resume.set()
    await hass.async_block_till_done()
    assert task.cancelled()
    assert one.key not in rt.owners and one.key not in rt.renewals
    assert one.count("DELETE", "leases/") == 1


@pytest.fixture
def fast(monkeypatch):
    """The production proportions at a fiftieth of the time."""
    for name, value in (
        ("renew_interval", 0.1),
        ("renew_timeout", 0.06),
        ("renew_retry", 0.02),
        ("lease_time", 0.3),
    ):
        monkeypatch.setattr(Sessions, name, value)


@pytest.mark.parametrize("failure", ["lost", "server", "hang"])
async def test_renewal_survives_a_short_outage(hass, proxies, fast, failure):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    if failure == "hang":
        one.pause("PUT", "leases/")
    else:
        one.fault["PUT", "leases/"] = missing(503 if failure == "server" else None)
    await play(hass, one)
    owner = rt.owners[one.key]
    # A lost reply costs more of the lease than a failed connection.
    failed = 1 if failure == "hang" else 2
    await until(lambda: one.count("PUT", "leases/") >= failed)
    one.fault.clear()
    one.gates.clear()
    start = hass.loop.time()
    # Well past the end of the first lease.
    await until(lambda: hass.loop.time() > start + 2 * rt.lease_time)
    assert rt.owners[one.key] is owner and one.key in rt.renewals
    assert one.key not in rt.uncertain
    assert not one.count("DELETE", "leases/") and one.count("POST", "leases") == 1


async def test_renewal_gives_up_when_the_lease_ends(hass, proxies, fast):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    one.fault["PUT", "leases/"] = missing(None)
    one.fault["DELETE", "leases/"] = missing(None)
    start = hass.loop.time()
    await play(hass, one)
    await until(lambda: one.count("DELETE", "leases/"))
    assert hass.loop.time() - start >= rt.lease_time
    # About one attempt each retry interval, also in the last seconds.
    assert 2 < one.count("PUT", "leases/") <= 11
    await until(lambda: one.key not in rt.renewals)
    # Nobody knows whether the speaker stopped, so it stays reserved.
    assert one.key in rt.owners and one.key in rt.uncertain
    assert one.count("POST", "leases") == 1


@pytest.mark.parametrize("status", [404, 409])
async def test_refused_renewal_is_not_repeated(hass, proxies, fast, status):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    one.fault["PUT", "leases/"] = missing(status)
    await play(hass, one)
    await until(lambda: one.key not in entry.runtime_data.owners)
    assert one.count("PUT", "leases/") == 1
    assert one.count("DELETE", "leases/") == 1


async def test_pairing_survives_a_lost_renewal(hass, proxies, fast):
    """A cancelled pairing makes the proxy forget the speaker."""
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    rt.data["pending"][one.key] = {"bridge_id": one.id, "speaker_id": one.sid}
    one.fault["PUT", "leases/"] = missing(None)
    await rt.acquire(one.key, one.sid, one.id, one.speaker["adapter_id"])
    await until(lambda: one.count("PUT", "leases/") >= 2)
    one.fault.clear()
    start = hass.loop.time()
    await until(lambda: hass.loop.time() > start + 2 * rt.lease_time)
    assert rt.owners[one.key]["purpose"] == "pair"
    assert not one.count("DELETE", "leases/")
    await rt.release(one.key)


async def test_replies_that_are_always_slow(hass, proxies, fast, monkeypatch):
    """Every renewal arrives, but its reply takes longer than one attempt."""
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    request = Client.request

    async def slow(self, method, path, *args, **kwargs):
        if method == "PUT" and path.startswith("leases/"):
            await asyncio.sleep(rt.renew_timeout * 4 / 3)
        return await request(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", slow)
    await play(hass, one)
    start = hass.loop.time()
    await until(lambda: hass.loop.time() > start + 4 * rt.lease_time)
    assert one.key in rt.renewals and not one.count("DELETE", "leases/")


async def test_slow_grant_is_still_renewed(hass, proxies, fast, monkeypatch):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    request = Client.request

    async def slow(self, method, path, *args, **kwargs):
        if method == "POST" and path == "leases":
            await asyncio.sleep(rt.lease_time * 2 / 3)
        return await request(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", slow)
    await play(hass, one)
    start = hass.loop.time()
    await until(lambda: hass.loop.time() > start + 2 * rt.lease_time)
    assert one.key in rt.renewals and not one.count("DELETE", "leases/")


async def test_commands_and_track_end_never_show_unknown(hass, proxies, monkeypatch):
    """The last report holds until the proxy confirms, then the end is idle."""
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    bridge = rt.bridges[one.id]
    seen = []
    hass.bus.async_listen(
        "state_changed", lambda e: seen.append(e.data["new_state"].state)
    )

    async def call(name, **data):
        await hass.services.async_call(
            "media_player",
            name,
            {"entity_id": entity(hass, one).entity_id, **data},
            blocking=True,
        )

    # The proxy reports the lease before Home Assistant has sent the command.
    reached, resume = one.pause("POST", "speakers/")
    task = hass.async_create_task(play(hass, one))
    await reached.wait()
    await bridge.async_refresh()
    assert entity(hass, one).state == "buffering"
    one.gates.clear()
    resume.set()
    await task
    assert entity(hass, one).state == "playing"
    # A new track is not reported yet, so the old state must not stand for it.
    await play(hass, one)
    assert entity(hass, one).state == "buffering"
    await bridge.async_refresh()
    assert entity(hass, one).state == "playing"
    await call("volume_set", volume_level=0.2)
    assert entity(hass, one).state == "playing"
    await bridge.async_refresh()

    # The track ends on the proxy. Its lease is gone before the next renewal.
    before = list(one.state["leases"])
    one.state["leases"] = []
    one.speaker.update(playback="idle", lease_id=None)
    await bridge.async_refresh()
    assert entity(hass, one).state == "idle"
    one.state["leases"] = before

    await play(hass, one)
    await bridge.async_refresh()
    reached, resume = one.pause("DELETE", "leases/")
    task = hass.async_create_task(call("media_stop"))
    await reached.wait()
    bridge.async_update_listeners()
    one.gates.clear()
    resume.set()
    await task
    await hass.async_block_till_done()
    assert entity(hass, one).state == "idle"
    assert "unknown" not in seen, seen


async def test_unanswered_command_stays_unknown(hass, proxies):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    one.fault["POST", "speakers/"] = missing(None)
    with pytest.raises(BridgeError):
        await play(hass, one)
    await entry.runtime_data.bridges[one.id].async_refresh()
    assert entity(hass, one).state == "unknown"


async def test_progress(hass, proxies):
    entry, one, two = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    bridges = entry.runtime_data.bridges

    async def report(**values):
        one.speaker.update(values)
        await bridges[one.id].async_refresh()
        return entity(hass, one).attributes

    await play(hass, one)
    # Services before 0.3.0 do not report progress.
    one.speaker.pop("position", None)
    one.speaker.pop("duration", None)
    assert "media_position" not in await report()
    first = await report(position=10, duration=180.5)
    assert (first["media_position"], first["media_duration"]) == (10, 180.5)
    # A regular refresh within a second of the expected position changes nothing.
    again = await report(position=10.4)
    assert again["media_position"] == 10
    await bridges[two.id].async_refresh()
    assert entity(hass, one).attributes["media_position"] == 10
    later = await report(position=60)
    assert later["media_position"] == 60
    assert later["media_position_updated_at"] > first["media_position_updated_at"]
    paused = await report(position=60.5, playback="paused")
    assert paused["media_position"] == 60.5
    resumed = await report(playback="playing")
    assert resumed["media_position_updated_at"] > paused["media_position_updated_at"]
    await hass.services.async_call(
        "media_player",
        "media_stop",
        {"entity_id": entity(hass, one).entity_id},
        blocking=True,
    )
    assert "media_position" not in entity(hass, one).attributes


async def test_seek(hass, proxies):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    bridge = entry.runtime_data.bridges[one.id]
    sent = []
    respond = one.respond
    outcomes = ["pending", "succeeded", "failed", "failed"]
    receipts = []

    def record(method, path, body, route):
        if path.startswith("requests/"):
            assert path == "requests/" + receipts[-1]
            if len(sent) == 5:
                return BridgeError("Disconnected")
            return {
                "kind": "command",
                "lease_id": one.lease["lease_id"],
                "status": outcomes.pop(0),
                "error_code": "seek_range" if outcomes else "seek_failed",
            }
        if path.endswith("/commands"):
            sent.append((body["command"], body["args"]))
            receipts.append(body["request_id"])
            if len(sent) in (4, 5):
                return BridgeError("Lost receipt")
        return respond(method, path, body, route)

    one.respond = record

    def supports(feature):
        return bool(entity(hass, one).attributes["supported_features"] & feature)

    async def call(name, **data):
        await hass.services.async_call(
            "media_player",
            name,
            {"entity_id": entity(hass, one).entity_id, **data},
            blocking=True,
        )

    assert not supports(Feature.SEEK)
    await play(hass, one)
    # Services before 0.4.0 cannot seek.
    one.speaker.pop("seekable", None)
    await bridge.async_refresh()
    assert not supports(Feature.SEEK)
    one.speaker.update(position=10, duration=180, seekable=[0, 60])
    await bridge.async_refresh()
    assert supports(Feature.SEEK)
    # More has arrived since the last report.
    one.speaker["seekable"] = [0, 120]
    await call("media_seek", seek_position=100)
    assert sent[-1] == ("seek", {"position": 100})
    with pytest.raises(BridgeError) as err:
        await call("media_seek", seek_position=150)
    assert err.value.translation_key == "seek_range" and len(sent) == 2
    for key in ("seek_range", "seek_failed", "seek_failed"):
        with pytest.raises(BridgeError) as err:
            await call("media_seek", seek_position=80)
        assert err.value.translation_key == key
    assert len(sent) == 5 and not outcomes
    assert one.key not in entry.runtime_data.uncertain
    await bridge.async_refresh()
    await call("media_stop")
    assert entity(hass, one).state == "idle" and not supports(Feature.SEEK)


async def test_seek_does_not_follow_a_replacement_track(hass, proxies, monkeypatch):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await play(hass, one)
    rt = entry.runtime_data
    bridge = rt.bridges[one.id]
    one.speaker.update(position=10, duration=180, seekable=[0, 120])
    await bridge.async_refresh()
    reached, resume = one.pause("POST", "speakers/")
    replacement = asyncio.create_task(play(hass, one))
    await asyncio.wait_for(reached.wait(), 5)
    waiting = asyncio.Event()
    lock = rt.locks[one.key]
    acquire = lock.acquire

    async def enter():
        waiting.set()
        return await acquire()

    monkeypatch.setattr(lock, "acquire", enter)
    seek = asyncio.create_task(
        hass.services.async_call(
            "media_player",
            "media_seek",
            {"entity_id": entity(hass, one).entity_id, "seek_position": 50},
            blocking=True,
        )
    )
    try:
        await asyncio.wait_for(waiting.wait(), 5)
    finally:
        resume.set()
    await replacement
    with pytest.raises(BridgeError) as err:
        await seek
    assert err.value.translation_key == "seek_changed"
    assert one.count("POST", "speakers/") == 2


async def test_track_change_while_waiting_for_seek_result(hass, proxies):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await play(hass, one)
    one.speaker.update(position=10, duration=180, seekable=[0, 120])
    await entry.runtime_data.bridges[one.id].async_refresh()
    respond = one.respond
    requests = []

    def record(method, path, body, route):
        if path.startswith("requests/"):
            requests.append(path)
            return {
                "kind": "command",
                "lease_id": one.lease["lease_id"],
                "status": "pending" if len(requests) == 1 else "cancelled",
            }
        return respond(method, path, body, route)

    one.respond = record
    reached, resume = one.pause("GET", "requests/")
    seek = asyncio.create_task(
        hass.services.async_call(
            "media_player",
            "media_seek",
            {"entity_id": entity(hass, one).entity_id, "seek_position": 50},
            blocking=True,
        )
    )
    try:
        await asyncio.wait_for(reached.wait(), 5)
        await asyncio.wait_for(play(hass, one), 5)
    finally:
        resume.set()
    with pytest.raises(BridgeError) as err:
        await seek
    assert err.value.translation_key == "seek_changed"
    assert len(requests) == 2 and requests[0] == requests[1]
    assert one.count("POST", "speakers/") == 3


async def test_seek_rechecks_owner_after_refresh(hass, proxies, monkeypatch):
    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await play(hass, one)
    rt = entry.runtime_data
    bridge = rt.bridges[one.id]
    one.speaker.update(position=10, duration=180, seekable=[0, 120])
    await bridge.async_refresh()
    refresh = bridge.async_refresh

    async def replace_owner():
        await refresh()
        rt.owners[one.key] = {**rt.owners[one.key], "lease_id": "replacement"}

    monkeypatch.setattr(bridge, "async_refresh", replace_owner)
    with pytest.raises(BridgeError) as err:
        await hass.services.async_call(
            "media_player",
            "media_seek",
            {"entity_id": entity(hass, one).entity_id, "seek_position": 50},
            blocking=True,
        )
    assert err.value.translation_key == "seek_changed"
    assert one.count("POST", "speakers/") == 1


@pytest.mark.parametrize("extended", [True, False])
async def test_queue_controls(hass, proxies, extended):
    entry, one, _ = proxies
    if extended:
        one.speaker["player_extensions"] = 1
    sent = []
    respond = one.respond

    def capture(method, path, body, route):
        if path.endswith("/commands"):
            sent.append(body)
        return respond(method, path, body, route)

    one.respond = capture
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    bridge = entry.runtime_data.bridges[one.id]

    async def call(name, **data):
        await hass.services.async_call(
            "media_player",
            name,
            {"entity_id": entity(hass, one).entity_id, **data},
            blocking=True,
        )
        await bridge.async_refresh()

    await call("volume_up")
    assert not sent
    await play(hass, one)
    await bridge.async_refresh()
    second = {
        "media_content_type": "music",
        "media_content_id": "https://ha.example/b.wav",
        "extra": {"title": "Track B", "artist": "Band"},
    }
    assert sent[0]["args"]["volume"] == 0.30
    if extended:
        await call("play_media", enqueue="add", **second)
        assert len(sent) == 1
        await call("media_next_track")
    else:
        with pytest.raises(BridgeError):
            await call("play_media", enqueue="add", **second)
        await call("play_media", enqueue="play", **second)
    assert sent[-1]["args"]["url"].endswith("b.wav")
    assert entity(hass, one).attributes["media_title"] == "Track B"
    await call("media_previous_track")
    assert sent[-1]["args"]["url"].endswith("a.wav")
    if extended:
        await call("repeat_set", repeat="all")
        await call("shuffle_set", shuffle=True)
        rid = sent[-1]["request_id"]
        await call("select_sound_mode", sound_mode="Voice")
        assert sent[-1]["command"] == "sound_mode"
        await call("play_media", announce=True, **second)
        assert sent[-1]["command"] == "announce"
        group_id = next(
            sub.subentry_id
            for sub in entry.subentries.values()
            if sub.subentry_type == "audio"
        )
        hass.config_entries.async_remove_subentry(entry, group_id)
        await hass.async_block_till_done()
        assert entity(hass, one).attributes["shuffle"]
        assert entity(hass, one).attributes["repeat"] == "all"
        assert entity(hass, one).attributes["sound_mode"] == "Voice"
        one.speaker.update(playback="idle", completed_request_id=rid)
        await bridge.async_refresh()
        await until(lambda: len(sent) == 6)
        assert sent[-1]["args"]["url"].endswith("b.wav")
        await bridge.async_refresh()
        assert len(sent) == 6
    else:
        assert "hold_at_end" not in sent[0]["args"]
        with pytest.raises(BridgeError):
            await call("play_media", announce=True, **second)
    await call("clear_playlist")
    await call("media_next_track")
    assert len(sent) == (6 if extended else 3)
    await call("media_stop")


async def test_audio_search(hass, proxies, monkeypatch):
    from homeassistant.components import media_source
    from homeassistant.components.media_player.browse_media import (
        BrowseMedia,
        SearchMedia,
    )

    entry, one, _ = proxies
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def search(hass, source, query):
        assert source == "media-source://media_source" and query.search_query == "test"
        return SearchMedia(
            result=[
                BrowseMedia(
                    title=kind,
                    media_class="music",
                    media_content_id=kind,
                    media_content_type=kind,
                    can_play=True,
                    can_expand=False,
                )
                for kind in ("audio/mpeg", "video/mp4")
            ]
        )

    monkeypatch.setattr(media_source, "async_search_media", search)
    eid = entity(hass, one).entity_id
    result = await hass.services.async_call(
        "media_player",
        "search_media",
        {"entity_id": eid, "search_query": "test"},
        blocking=True,
        return_response=True,
    )
    assert [item.title for item in result[eid].result] == ["audio/mpeg"]


async def test_queue_end_waits_for_slow_disconnect(hass, proxies):
    entry, one, _ = proxies
    one.speaker["player_extensions"] = 1
    sent = []
    respond = one.respond

    def capture(method, path, body, route):
        if path.endswith("/commands"):
            sent.append(body)
        return respond(method, path, body, route)

    one.respond = capture
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rt = entry.runtime_data
    await play(hass, one)
    await rt.bridges[one.id].async_refresh()
    states = []
    hass.bus.async_listen(
        "state_changed",
        lambda e: states.append((e.data["entity_id"], e.data["new_state"].state)),
    )
    one.drains = 3
    one.speaker.update(playback="idle", completed_request_id=sent[-1]["request_id"])
    await rt.bridges[one.id].async_refresh()
    await until(lambda: not rt.locks[one.key].locked() and not rt.owners)
    await hass.async_block_till_done()
    assert not rt.uncertain
    player = entity(hass, one)
    assert player.state == "idle"
    assert (player.entity_id, "unknown") not in states


@pytest.mark.parametrize("supported", [True, False])
async def test_play_media_announcement_extras(hass, proxies, supported):
    entry, one, _ = proxies
    one.speaker.update(player_extensions=1, announcement_options=int(supported))
    sent = []
    respond = one.respond

    def capture(method, path, body, route):
        if path.endswith("/commands"):
            sent.append(body)
        return respond(method, path, body, route)

    one.respond = capture
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await play(hass, one)
    await entry.runtime_data.bridges[one.id].async_refresh()
    url = "https://ha.example/announce.wav"
    media = {"media_content_id": url, "media_content_type": "music"}
    assert not hass.services.has_service("bluadio", "announce")

    async def announce(extra):
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": entity(hass, one).entity_id,
                **media,
                "announce": True,
                "extra": extra,
            },
            blocking=True,
        )

    options = {
        "announcement_mode": "duck",
        "announcement_volume": 75.0,
        "duck_percent": 30,
        "fade_ms": 100,
    }
    await announce(options)
    expected = {"url": url}
    if supported:
        expected.update(
            mode="duck", announcement_volume=0.75, duck_ratio=0.3, fade_ms=100
        )
    assert sent[-1]["command"] == "announce" and sent[-1]["args"] == expected
    await announce({})
    assert sent[-1]["args"] == {"url": url}

    await announce({"announcement_mode": "duck"})
    assert sent[-1]["args"] == (
        {"url": url, "mode": "duck", "duck_ratio": 0.2, "fade_ms": 300}
        if supported
        else {"url": url}
    )
    count = len(sent)
    for invalid in (
        {"announcement_mode": "invalid"},
        {"announcement_volume": 101},
        {"duck_percent": False},
        {"fade_ms": -1},
    ):
        with pytest.raises(BridgeError):
            await announce(invalid)
    assert len(sent) == count
