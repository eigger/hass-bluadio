"""Speakers as subentries: upgrade from 0.1.0, deletion, renaming and proxies."""

import asyncio
from types import MappingProxyType, SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import (
    async_get_translations,
    async_load_integrations,
)

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.registry import group

from .peer import (
    Peer,
    approve,
    choices,
    delete,
    edit,
    finish,
    missing,
    search,
    settled,
    until,
)
from .test_pairing import rig  # noqa: F401

SID = "speaker-one"


@pytest.fixture
async def old(hass, contract, mock_config_entry, monkeypatch):
    """An entry, device and entity exactly as 0.1.0 leaves them."""
    peer = Peer(contract)

    async def request(self, *args, **kwargs):
        return await peer.request(self, *args, **kwargs)

    monkeypatch.setattr(Client, "request", request)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    bid = peer.state["bridge_id"]
    key = peer.template["device_key"]
    record = {
        "name": "Room",
        "device_key": key,
        "revision": 1,
        "routes": {bid: peer.template["route_id"]},
    }
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, "controller_id": "me", "speakers": {SID: record}},
    )
    peer.state["speakers"] = [dict(peer.template, speaker_id=SID)]
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluadio", SID)}, name="Room"
    )
    dr.async_get(hass).async_update_device(device.id, name_by_user="My room")
    entity = er.async_get(hass).async_get_or_create(
        "media_player",
        "bluadio",
        SID,
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="my_automation_uses_this",
    )
    return SimpleNamespace(
        entry=entry, peer=peer, record=record, device=device, entity=entity, bid=bid
    )


def check_linked(hass, old):
    entry = old.entry
    subentry = group(entry, "audio")
    assert len(entry.subentries) == 3
    assert subentry.title == "Audio devices"
    assert entry.data["speakers"] == {SID: old.record}
    entity = er.async_get(hass).async_get(old.entity.entity_id)
    assert entity.id == old.entity.id and entity.unique_id == SID
    assert entity.config_subentry_id == subentry.subentry_id
    device = dr.async_get(hass).async_get(old.device.id)
    assert device.name_by_user == "My room"
    if hasattr(device, "config_subentry_id"):
        assert device.config_entry_id == entry.entry_id
        assert device.config_subentry_id == subentry.subentry_id
    else:
        assert device.config_entries_subentries == {
            entry.entry_id: {subentry.subentry_id}
        }
    assert hass.states.get(old.entity.entity_id).state == "idle"
    assert not old.peer.count("DELETE", "")


async def test_upgrade_keeps_everything(hass, old):
    for _ in range(2):  # The second start changes nothing.
        assert await hass.config_entries.async_setup(old.entry.entry_id)
        await settled(hass, old.entry)
        check_linked(hass, old)
        assert await hass.config_entries.async_unload(old.entry.entry_id)


@pytest.mark.parametrize("step", ["subentry", "record", "entity", "device"])
async def test_interrupted_upgrade_resumes(hass, old, step):
    """Home Assistant stopped right after this step was saved."""
    entry = old.entry
    subentry = ConfigSubentry(
        data=MappingProxyType({}),
        subentry_type="speaker",
        title="Room",
        unique_id=SID,
    )
    hass.config_entries.async_add_subentry(entry, subentry)
    target = subentry.subentry_id
    if step != "subentry":
        speakers = {SID: {**old.record, "subentry_id": target}}
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "speakers": speakers}
        )
    if step in ("entity", "device"):
        er.async_get(hass).async_update_entity(
            old.entity.entity_id, config_subentry_id=target
        )
    if step == "device":
        if hasattr(old.device, "config_subentry_id"):
            change = {"new_config_subentry_id": target}
        else:
            # Stopped between adding the new owner and removing the old one.
            change = {
                "add_config_entry_id": entry.entry_id,
                "add_config_subentry_id": target,
            }
        dr.async_get(hass).async_update_device(old.device.id, **change)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    check_linked(hass, old)
    assert target not in entry.subentries


async def test_speaker_added_after_a_downgrade(hass, old):
    """0.1.0 adds and removes records but does not know subentries."""
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    speakers = {"new": {**old.record, "name": "New", "device_key": "cd" * 32}}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert list(entry.data["speakers"]) == ["new"]
    assert not entry.data["speakers"]["new"].get("deleting")
    assert {s.unique_id for s in entry.subentries.values()} == {
        "group:proxy",
        "group:audio",
        "group:input",
    }
    assert not old.peer.count("DELETE", "")


async def test_replaced_subentry_is_linked_again(hass, old):
    """The recorded ID is unknown, but the speaker's own subentry exists."""
    entry = old.entry
    speakers = {SID: {**old.record, "subentry_id": "from another backup"}}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    hass.config_entries.async_add_subentry(
        entry,
        ConfigSubentry(
            data=MappingProxyType({}),
            subentry_type="speaker",
            title="Room",
            unique_id=SID,
        ),
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    check_linked(hass, old)


async def test_deletion_begun_by_an_older_version(hass, old):
    entry = old.entry
    speakers = {SID: {**old.record, "deleting": True}}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert not entry.data["speakers"] and len(entry.subentries) == 3
    assert not old.peer.state["speakers"]
    assert not er.async_get(hass).async_get(old.entity.entity_id)


def left(hass, entry, peer):
    rt = entry.runtime_data
    return (
        entry.data["speakers"],
        rt.owners,
        rt.data["pending"],
        peer.state["speakers"],
        hass.states.async_all("media_player"),
        [
            d
            for d in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
            if ("bluadio", peer.state["bridge_id"]) not in d.identifiers
        ],
    )


async def play(old):
    rt = old.entry.runtime_data
    key = old.record["device_key"]
    route = old.record["routes"][old.bid]
    await rt.acquire(key, SID, old.bid, old.peer.template["adapter_id"], route)
    return rt


async def test_deleting_a_playing_speaker_stops_it(hass, old):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    await play(old)
    peer.calls.clear()
    delete(hass, entry, SID)
    await settled(hass, entry)
    assert not any(left(hass, entry, peer))
    sent = [p.split("/")[0] for m, p in peer.calls if m == "DELETE"]
    assert sent == ["leases", "speakers"]
    assert any(
        m == "DELETE" and p.startswith("leases/") and q.get("disconnect") == "true"
        for m, p, q in peer.requests
    )


@pytest.mark.parametrize("restart", [True, False])
async def test_deleting_while_the_proxy_is_offline(hass, old, restart):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    rt = await play(old)
    for method in ("GET", "PUT", "POST", "DELETE"):
        peer.fault[method, ""] = missing(None)
    await rt.bridges[old.bid].async_refresh()
    delete(hass, entry, SID)
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["deleting"]
    assert old.record["device_key"] in rt.owners
    # It cannot be registered again around the unfinished removal.
    if restart:
        rt.close_timeout = 0.1
        assert await hass.config_entries.async_reload(entry.entry_id)
        await settled(hass, entry)
        assert entry.data["speakers"][SID]["deleting"]
        assert not hass.states.async_all("media_player")
    peer.fault.clear()
    await entry.runtime_data.bridges[old.bid].async_refresh()
    await until(lambda: not entry.data["speakers"])
    await settled(hass, entry)
    assert not any(left(hass, entry, peer))


async def test_deleted_speaker_is_refused_until_cleaned(hass, old):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    peer.fault["DELETE", "speakers/"] = missing(None)
    delete(hass, entry, SID)
    await settled(hass, entry)
    fid, _ = await search(hass, entry)
    label = next(iter(choices(hass, fid).values()))
    assert label.endswith("still being deleted on Bluadio 00000000")
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["errors"]["base"] == "cleaning"
    assert not peer.count("POST", "pairings")


async def test_deleting_while_another_route_is_pairing(hass, old):
    entry, peer = old.entry, old.peer
    record = {**old.record, "routes": {}}
    peer.state["speakers"] = []
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {SID: record}}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    reached, resume = peer.pause("GET", "pairings/")
    fid, result = await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    delete(hass, entry, SID)
    await hass.async_block_till_done()
    peer.gates.clear()
    resume.set()
    await finish(hass, fid, result)
    await until(lambda: not entry.data["speakers"])
    await settled(hass, entry)
    assert not any(left(hass, entry, peer))
    assert len(entry.subentries) == 3


async def test_deleting_from_the_device_page(hass, old, remove):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert (await remove(hass, entry, SID))["success"]
    await settled(hass, entry)
    assert not any(left(hass, entry, peer)) and len(entry.subentries) == 3


async def test_renaming_on_the_integration_page(hass, old):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    subentry = group(entry, "audio")
    hass.config_entries.async_update_subentry(entry, subentry, title="Rooms")
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["name"] == "Room"
    assert peer.count("PATCH", "speakers/") == 0
    await edit(hass, entry, SID, name="Studio")
    assert subentry.title == "Rooms"
    assert entry.data["speakers"][SID]["revision"] == 2
    assert peer.count("PATCH", "speakers/") == 1
    assert hass.states.get(old.entity.entity_id)


async def test_pairing_confirmed_after_closing_adds_one_subentry(hass, rig):  # noqa: F811
    """A restart resolves the job the dialog left behind."""
    entry, peer = rig
    peer.finish = False
    reached, resume = peer.pause("GET", "pairings/")
    await approve(hass, entry, peer)
    await asyncio.wait_for(reached.wait(), 2)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.01)
    peer.succeed()
    resume.set()
    assert await reload
    await settled(hass, entry)
    (sid,) = entry.data["speakers"]
    subentry = group(entry, "audio")
    assert subentry.unique_id == "group:audio" and sid in entry.data["speakers"]
    assert len(hass.states.async_all("media_player")) == 1


class Second:
    """A second proxy that only needs to answer deletions."""

    last_update_success = True

    def __init__(self, bid):
        self.sent = []
        self.error = None
        self.bridge_id = bid
        self.data = {"speakers": [], "candidates": [], "adapters": [], "leases": []}
        self.client = SimpleNamespace(
            base="https://second.local:8787/v1/", request=self.request
        )

    async def request(self, method, path, body=None, *, route=None, params=None):
        self.sent.append((method, path, route, params))
        if self.error:
            raise self.error

    async def async_refresh(self):
        pass

    def async_add_listener(self, update):
        return lambda: None


@pytest.fixture
async def two(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    second = Second("second")
    entry.runtime_data.bridges["second"] = second
    config = dict(entry.data["bridges"][old.bid], address="https://second.local:8787")
    record = dict(entry.data["speakers"][SID])
    record["routes"] = {**record["routes"], "second": "route2"}
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            "bridges": {**entry.data["bridges"], "second": config},
            "speakers": {SID: record},
        },
    )
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluadio", "second")}
    )
    yield second
    entry.runtime_data.bridges.pop("second", None)


async def test_proxy_settings_show_adapter_names(hass, old, two):
    entry = old.entry
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    radio = dict(bridge.data["adapters"][0], name="pi")
    bridge.async_set_updated_data(dict(bridge.data, adapters=[radio]))
    second = dr.async_get(hass).async_get_device_by_identifier(
        ("bluadio", "second"), entry.entry_id
    )
    dr.async_get(hass).async_update_device(
        second.id, name="Bluadio second - homeassistant"
    )
    options = hass.config_entries.options
    groups = hass.config_entries.subentries
    for flow, form in (
        (options, await options.async_init(entry.entry_id)),
        (
            groups,
            await groups.async_init(
                (entry.entry_id, "proxy"),
                context={
                    "source": "reconfigure",
                    "subentry_id": group(entry, "proxy").subentry_id,
                },
            ),
        ),
    ):
        names = form["data_schema"].schema["bridge"].container
        assert " - pi (" in names[old.bid]
        assert names["second"] == "Bluadio second - homeassistant (second.local)"
        flow.async_abort(form["flow_id"])


async def test_routes_in_the_speaker_settings(hass, old, two):
    entry = old.entry
    result = await edit(hass, entry, SID, proxy="second", remove_route="second")
    assert result["errors"]["base"] == "pinned" and not two.sent
    result = await edit(hass, entry, SID, proxy=old.bid, preferred="second")
    assert result["reason"] == "reconfigure_successful"
    record = entry.data["speakers"][SID]
    assert (record["fixed"], record["preferred"]) == (old.bid, "second")
    two.error = missing(None)
    result = await edit(hass, entry, SID, remove_route="second")
    assert result["errors"]["base"] == "failed"
    assert "second" in entry.data["speakers"][SID]["routes"]
    two.error = None
    result = await edit(hass, entry, SID, remove_route="second")
    assert result["reason"] == "reconfigure_successful"
    record = entry.data["speakers"][SID]
    assert list(record["routes"]) == [old.bid] and record["preferred"] is None
    assert two.sent[-1] == ("DELETE", "speakers/" + SID, "route2", {"unpair": "true"})


async def test_removing_a_proxy_keeps_the_speaker(hass, old, two, remove):
    entry = old.entry
    rt = await play(old)
    result = await remove(hass, entry, "second")
    assert result["error"]["translation_key"] == "proxy_busy"
    await rt.release(old.record["device_key"])
    await edit(hass, entry, SID, proxy="second")
    result = await remove(hass, entry, "second")
    assert result["error"]["translation_key"] == "proxy_pinned"
    await edit(hass, entry, SID, proxy="auto")
    two.sent.clear()
    two.error = missing(None)
    result = await remove(hass, entry, "second")
    assert result["error"]["translation_key"] == "proxy_offline"
    assert "second" in entry.data["speakers"][SID]["routes"] and not two.sent[1:]
    two.error = None
    assert (await remove(hass, entry, "second"))["success"]
    await hass.async_block_till_done()
    assert [p for _, p, _, _ in two.sent] == ["speakers/" + SID] * 2 + ["session"]
    assert two.sent[-2][3] == {"unpair": "true"}
    assert list(entry.data["bridges"]) == [old.bid]
    assert list(entry.data["speakers"][SID]["routes"]) == [old.bid]
    assert hass.states.get(old.entity.entity_id).state == "idle"
    result = await remove(hass, entry, old.bid)
    assert result["error"]["translation_key"] == "last_proxy"


async def test_speaker_without_a_route_stays_and_reconnects(hass, old, two, remove):
    entry, peer = old.entry, old.peer
    record = {**entry.data["speakers"][SID], "routes": {"second": "route2"}}
    record["fixed"] = "second"
    peer.state["speakers"] = []
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {SID: record}}
    )
    # A revoked proxy no longer accepts the token, so nothing is left to remove.
    two.error = missing(401)
    assert (await remove(hass, entry, "second"))["success"]
    await hass.async_block_till_done()
    record = entry.data["speakers"][SID]
    assert record["routes"] == {} and record["fixed"] is None
    assert hass.states.get(old.entity.entity_id).state == "unavailable"
    fid, _ = await search(hass, entry)
    label = next(iter(choices(hass, fid).values()))
    assert label.endswith("also connect Room through this proxy")
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    assert list(entry.data["speakers"]) == [SID] and len(entry.subentries) == 3
    assert hass.states.get(old.entity.entity_id).state == "idle"


async def test_current_proxy_is_state(hass, old):
    assert await hass.config_entries.async_setup(old.entry.entry_id)
    entity = old.entity.entity_id
    assert hass.states.get(entity).attributes["proxy"] is None
    rt = await play(old)
    rt.bridges[old.bid].async_update_listeners()
    assert hass.states.get(entity).attributes["proxy"] == "Bluadio 00000000"
    await rt.release(old.record["device_key"])


async def test_refusals_are_sentences(hass, old, remove):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await async_load_integrations(hass, {"bluadio"})
    for language in ("en", "ko"):
        texts = await async_get_translations(hass, language, "exceptions", {"bluadio"})
        for key in (
            "proxy_busy",
            "last_proxy",
            "proxy_pinned",
            "proxy_offline",
            "proxy_refused",
            "not_loaded",
        ):
            assert " " in texts[f"component.bluadio.exceptions.{key}.message"]
    result = await remove(hass, entry, old.bid)
    assert "only proxy" in result["error"]["message"]


async def test_nothing_starts_on_a_proxy_being_removed(hass, old, two, remove):
    entry, peer = old.entry, old.peer
    rt = entry.runtime_data
    reached, resume = asyncio.Event(), asyncio.Event()
    request = two.request

    async def slow(method, path, body=None, *, route=None, params=None):
        result = await request(method, path, body, route=route, params=params)
        if path == "session":
            reached.set()
            await resume.wait()
        return result

    two.client.request = slow
    two.data["candidates"] = [dict(peer.candidate, device_key="cd" * 32)]
    two.observed_at = hass.loop.time()
    assert any(k.startswith("second/") for k in rt.candidates())
    removal = hass.async_create_task(remove(hass, entry, "second"))
    await asyncio.wait_for(reached.wait(), 2)
    assert not any(k.startswith("second/") for k in rt.candidates())
    with pytest.raises(BridgeError):
        await rt.acquire("cd" * 32, "new", "second", "adapter")
    assert not rt.owners and not rt.data["pending"]
    resume.set()
    assert (await removal)["success"]
    await hass.async_block_till_done()
    assert "second" not in entry.data["bridges"]


async def test_refused_removal_keeps_the_proxy_usable(hass, old, two, remove):
    two.error = missing(409)
    result = await remove(hass, old.entry, "second")
    assert result["error"]["translation_key"] == "proxy_refused"
    assert not old.entry.runtime_data.removing


async def test_deleted_while_not_loaded_with_an_open_pairing(hass, old):
    """The pairing succeeded on the proxy, but the user deleted the speaker."""
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    rt = entry.runtime_data
    key = old.record["device_key"]
    rt.data["pending"][key] = {
        "bridge_id": old.bid,
        "speaker_id": SID,
        "name": "Room",
        "request_id": "request",
        "submitted": True,
        "job_id": "job",
    }
    peer.job = {"speaker_id": SID}
    peer.succeed()
    await rt.save()
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Legacy HA deleted this speaker's personal subentry while unloaded.
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            "speakers": {SID: {**old.record, "subentry_id": "missing-legacy"}},
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert len(entry.subentries) == 3
    assert not any(left(hass, entry, peer))


async def test_deleted_during_setup(hass, old, monkeypatch):
    entry, peer = old.entry, old.peer
    forward = hass.config_entries.async_forward_entry_setups

    async def interrupted(*args):
        delete(hass, entry, SID)
        await forward(*args)

    monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", interrupted)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert not any(left(hass, entry, peer))


async def test_route_the_proxy_no_longer_knows(hass, old, two):
    entry, peer = old.entry, old.peer
    two.error = missing(404)
    result = await edit(hass, entry, SID, remove_route="second")
    assert result["reason"] == "reconfigure_successful"
    peer.fault["DELETE", "speakers/"] = missing(404)
    delete(hass, entry, SID)
    await settled(hass, entry)
    assert not entry.data["speakers"]
    assert peer.count("DELETE", "speakers/") == 1


async def test_deleting_during_a_retried_rename(hass, old):
    entry, peer = old.entry, old.peer
    assert await hass.config_entries.async_setup(entry.entry_id)
    peer.fault["PATCH", "speakers/"] = missing(None)
    assert (await edit(hass, entry, SID, name="New"))["reason"] == "deferred"
    peer.fault.clear()
    rt = await play(old)
    reached, resume = peer.pause("PATCH", "speakers/")
    await rt.bridges[old.bid].async_refresh()
    await asyncio.wait_for(reached.wait(), 2)
    delete(hass, entry, SID)
    await hass.async_block_till_done()
    resume.set()
    await settled(hass, entry)
    assert not any(left(hass, entry, peer))


async def test_settings_open_while_the_speaker_is_deleted(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    subentry = group(entry, "audio")
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )
    form = await flow.async_configure(form["flow_id"], {"device": SID})
    delete(hass, entry, SID)
    await settled(hass, entry)
    payload = {str(k): {} for k in form["data_schema"].schema}
    payload["output"] = {"name": "Late"}
    result = await flow.async_configure(form["flow_id"], payload)
    assert result["reason"] == "gone"


async def test_registry_entries_moved_back_by_a_downgrade(hass, old):
    """0.1.0 registers the device and entity without a subentry again."""
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    devices, entities = dr.async_get(hass), er.async_get(hass)
    devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluadio", SID)}
    )
    entities.async_update_entity(old.entity.entity_id, config_subentry_id=None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    check_linked(hass, old)


@pytest.mark.parametrize("kind", ["proxy", "audio", "input"])
async def test_group_removal_keeps_registration(hass, old, kind, monkeypatch):
    from unittest.mock import Mock

    from homeassistant.components import persistent_notification

    notify = Mock()
    monkeypatch.setattr(persistent_notification, "async_create", notify)
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    cfg = entry.data
    old.peer.calls.clear()
    hass.config_entries.async_remove_subentry(entry, group(entry, kind).subentry_id)
    await hass.async_block_till_done()
    assert entry.data == cfg
    assert any(
        "individually" in c.kwargs.get("title", "") for c in notify.call_args_list
    )
    assert not old.peer.count("DELETE", "")
    assert len(entry.subentries) == 3
    assert len(hass.states.async_all("media_player")) == 1
    assert not hass.states.async_all("switch")
    assert hass.states.get(old.entity.entity_id)
    assert dr.async_get(hass).async_get(old.device.id).name_by_user == "My room"
    assert er.async_get(hass).async_get(old.entity.entity_id).id == old.entity.id


async def test_three_groups_and_individual_removal(hass, old, remove):
    entry = old.entry
    second = dict(old.record, name="Second", device_key="bc" * 32, routes={})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {SID: old.record, "other": second}}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    ids = {kind: group(entry, kind).subentry_id for kind in ("proxy", "audio", "input")}
    assert len(entry.subentries) == 3
    members = er.async_entries_for_config_entry(entities, entry.entry_id)
    assert {x.domain for x in members} == {
        "binary_sensor",
        "button",
        "media_player",
        "select",
        "sensor",
        "update",
    }
    for record in members:
        proxy = record.unique_id.startswith(old.bid)
        target = ids["proxy" if proxy else "audio"]
        assert record.config_subentry_id == target
        assert devices.async_get(record.device_id).config_subentry_id == target
    assert not hass.states.async_all("switch")
    assert (await remove(hass, entry, SID))["success"]
    await settled(hass, entry)
    assert list(entry.data["speakers"]) == ["other"]
    assert len(hass.states.async_all("media_player")) == 1
    assert not hass.states.async_all("switch")
    assert all(group(entry, kind).subentry_id == value for kind, value in ids.items())
    assert old.peer.count("DELETE", "speakers/") == 1
    assert any(
        m == "DELETE" and p == "speakers/" + SID and q == {"unpair": "true"}
        for m, p, q in old.peer.requests
    )


async def test_proxy_group_flow(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    flow = hass.config_entries.subentries
    for source in ("user", "reconfigure"):
        form = await flow.async_init(
            (entry.entry_id, "proxy"),
            context={
                "source": source,
                "subentry_id": group(entry, "proxy").subentry_id,
            },
        )
        assert form["step_id"] == "user"
        flow.async_abort(form["flow_id"])


@pytest.mark.parametrize("kind", ["audio", "proxy"])
async def test_group_recovery_preserves_active_lease(hass, old, kind):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    rt = await play(old)
    key = old.record["device_key"]
    lease = rt.owners[key]["lease_id"]
    old.peer.calls.clear()
    hass.config_entries.async_remove_subentry(entry, group(entry, kind).subentry_id)
    await settled(hass, entry)
    assert len(entry.subentries) == 3 and entry.runtime_data is rt
    assert rt.owners[key]["lease_id"] == lease
    assert not old.peer.count("DELETE", "")
    assert hass.states.get(old.entity.entity_id)
    assert len(hass.states.async_all("update")) == 1
    assert not hass.states.async_all("switch")
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": old.entity.entity_id}, blocking=True
    )
    assert not rt.owners


async def test_migrate_ungrouped_proxy(hass, old):
    entry = old.entry
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("bluadio", old.bid)}
    )
    devices.async_update_device(device.id, name_by_user="Kitchen")
    legacy_switch = entities.async_get_or_create(
        "switch",
        "bluadio",
        old.bid + "-automatic-scan",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="kitchen",
    )
    update_entity = entities.async_get_or_create(
        "update",
        "bluadio",
        old.bid,
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="kitchen",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    target = group(entry, "proxy").subentry_id
    assert devices.async_get(device.id).name_by_user == "Kitchen"
    assert devices.async_get(device.id).config_subentry_id == target
    assert entities.async_get(legacy_switch.entity_id) is None
    current = entities.async_get(update_entity.entity_id)
    assert current.id == update_entity.id and current.device_id == device.id
    assert current.config_subentry_id == target


async def test_pairing_sends_keep_connected_true(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    sent = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "POST" and path == "pairings":
            sent.append(body)
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["reason"] == "added"
    assert len(sent) == 1 and sent[0]["keep_connected"] is True
    (speaker,) = entry.data["speakers"].values()
    assert speaker["keep_connected"] is True


async def test_keep_connected_toggle_and_auto_sync(hass, old, monkeypatch):
    entry, peer = old.entry, old.peer
    peer.state["speakers"][0]["keep_connected"] = False
    patches = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "PATCH" and path == "speakers/" + SID:
            patches.append(dict(body))
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    # Existing single-proxy speaker auto-syncs keep_connected=True.
    assert patches and patches[-1]["keep_connected"] is True
    synced_rev = patches[-1]["name_revision"]
    assert entry.data["speakers"][SID]["revision"] == synced_rev

    # Toggling keep_connected off bumps revision and sends False.
    peer.state["speakers"][0]["keep_connected"] = True
    peer.state["speakers"][0]["name_revision"] = synced_rev
    result = await edit(hass, entry, SID, name="Room", keep_connected=False)
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["speakers"][SID]["keep_connected"] is False
    assert patches[-1]["keep_connected"] is False
    assert patches[-1]["name_revision"] == synced_rev + 1


async def test_multi_proxy_keep_connected_only_when_pinned(hass, old, two, monkeypatch):
    from custom_components.bluadio.registry import keep_connected

    entry, peer = old.entry, old.peer
    speaker = entry.data["speakers"][SID]
    # Unpinned multi-proxy speaker disables keep_connected on both proxies.
    assert keep_connected(speaker, old.bid) is False
    assert keep_connected(speaker, "second") is False
    # Pairing a second route onto an existing single-route speaker disables it.
    single = dict(speaker, routes={old.bid: speaker["routes"][old.bid]})
    assert keep_connected(single, old.bid) is True
    assert keep_connected(single, "second") is False
    # Pinning enables keep_connected only for the pinned proxy.
    pinned = dict(speaker, fixed=old.bid)
    assert keep_connected(pinned, old.bid) is True
    assert keep_connected(pinned, "second") is False
    # Explicit False always wins even when pinned.
    off = dict(pinned, keep_connected=False)
    assert keep_connected(off, old.bid) is False
    assert keep_connected(off, "second") is False
    patches = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "PATCH" and path == "speakers/" + SID:
            patches.append(dict(body))
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    peer.state["speakers"][0]["keep_connected"] = True
    await edit(hass, entry, SID, proxy=old.bid)
    assert patches[-1]["keep_connected"] is True
    await edit(hass, entry, SID, proxy="auto")
    assert patches[-1]["keep_connected"] is False


async def test_keep_connected_legacy_remote_no_patch(hass, old, monkeypatch):
    entry, peer = old.entry, old.peer
    peer.state["speakers"][0].pop("keep_connected", None)
    patches = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "PATCH" and path == "speakers/" + SID:
            patches.append(dict(body))
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert not patches


async def test_keep_connected_skips_newer_remote_revision(hass, old, monkeypatch):
    entry, peer = old.entry, old.peer
    peer.state["speakers"][0]["keep_connected"] = False
    peer.state["speakers"][0]["name_revision"] = 99
    peer.state["speakers"][0]["display_name"] = "Newer"
    patches = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "PATCH" and path == "speakers/" + SID:
            patches.append(dict(body))
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert not patches
    assert peer.state["speakers"][0]["display_name"] == "Newer"


@pytest.mark.parametrize(
    "kind,label,choice,expected",
    [(None, "ldac", "ldac", "sbc"), ("USB DAC", "96 kHz", "96000", "48000")],
)
async def test_output_preference_and_report(hass, old, kind, label, choice, expected):
    from .test_speaker_proxy import choose, output  # It imports this module.

    entry = old.entry
    if kind:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, "speakers": {SID: {**old.record, "output_type": kind}}},
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    state = old.peer.state["speakers"][0]
    if kind:
        for suffix in ("delay_reporting", "bluetooth_delay"):
            assert (
                er.async_get(hass).async_get_entity_id(
                    "sensor", "bluadio", f"{SID}-{suffix}"
                )
                is None
            )
    state.update(output_preferences=1, output_options=[choice])
    await entry.runtime_data.bridges[old.bid].async_refresh()
    await choose(hass, label, output)
    assert entry.data["speakers"][SID]["output_preference"] == choice
    entity = er.async_get(hass).async_get_entity_id(
        "sensor", "bluadio", SID + "-output-audio"
    )
    state = old.peer.state["speakers"][0]
    state.update(
        playback="playing",
        output_audio={
            "requested": choice,
            "rate": 48000,
            "channels": 2,
            "codec": "sbc",
        },
    )
    await entry.runtime_data.bridges[old.bid].async_refresh()
    assert hass.states.get(entity).state == expected
    assert hass.states.get(entity).attributes["channels"] == 2
    comparison = er.async_get(hass).async_get_entity_id(
        "sensor", "bluadio", SID + "-output-comparison"
    )
    assert hass.states.get(comparison).state == "mismatch"
    assert hass.states.get(entity).attributes["comparison"] == "mismatch"
    assert hass.states.get(entity).attributes["configured"] == choice
    state["output_audio"].update(rate=96000, codec="ldac")
    await entry.runtime_data.bridges[old.bid].async_refresh()
    assert hass.states.get(comparison).state == "match"
    assert hass.states.get(entity).attributes["comparison"] == "match"
    await choose(hass, "auto", output)
    await settled(hass, entry)
    attrs = hass.states.get(entity).attributes
    assert attrs["configured"] == "auto" and attrs["requested"] == choice
    assert (
        attrs["configured_comparison"] == "automatic" and attrs["comparison"] == "match"
    )
    state.update(playback="idle")
    await entry.runtime_data.bridges[old.bid].async_refresh()
    assert hass.states.get(entity).state == "unknown"


def test_compare_pcm():
    from custom_components.bluadio.sensor import compare_output

    audio = {"requested": "96000/S32LE", "rate": 96000}
    assert compare_output(audio, "HDMI") == "unknown"
    assert compare_output({**audio, "format": "S16LE"}, "HDMI") == "mismatch"
    assert compare_output({**audio, "format": "S32LE"}, "HDMI") == "match"


@pytest.mark.parametrize("fmt", ["S24LE", "S24_32LE"])
def test_compare_24bit_packing(fmt):
    from custom_components.bluadio.sensor import compare_output

    audio = {"requested": "48000/" + fmt, "rate": 48000}
    assert compare_output({**audio, "format": fmt}, "USB DAC") == "match"
    assert compare_output({**audio, "format": "S32LE"}, "USB DAC") == "mismatch"


async def test_last_error_time_and_device_diagnostics(hass, old, contract):
    from copy import deepcopy
    from datetime import datetime

    from custom_components.bluadio.error_sensor import observe_failure

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    state = old.peer.state["speakers"][0]
    registry = er.async_get(hass)

    def reading(uid):
        entity = registry.async_get_entity_id(
            "sensor", "bluadio", uid + "-last-error-at"
        )
        return hass.states.get(entity)

    assert reading(SID).state == "unknown"
    assert reading(old.bid).state == "unknown"
    state["last_error"] = {"code": "timeout", "operation": "command", "at": 1700000000}
    await bridge.async_refresh()
    assert datetime.fromisoformat(reading(SID).state).timestamp() == 1700000000
    assert reading(SID).attributes["error_code"] == "timeout"
    del state["last_error"]
    await bridge.async_refresh()
    assert datetime.fromisoformat(reading(SID).state).timestamp() == 1700000000

    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    key = old.bid + "/" + device["device_id"]
    record = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    rt.data.setdefault("bluetooth_devices", {})[key] = record
    device["last_error"] = {
        "code": "private-detail",
        "operation": "private-detail",
        "at": 1700000001,
    }
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    await hass.async_block_till_done()
    assert reading(key).attributes["error_code"] == "other"
    assert "private-detail" not in str(reading(key).attributes)
    with pytest.raises(BridgeError):
        async with observe_failure(rt, key, "settings"):
            err = BridgeError("private-detail")
            err.status = 409
            err.code = "stale_revision"
            raise err
    assert reading(key).attributes["http_status"] == 409
    assert reading(key).attributes["operation"] == "settings"
    assert reading(key).attributes["error_code"] == "stale_revision"
    rt.device_changed()
    assert reading(key).attributes["operation"] == "settings"

    from custom_components.bluadio.registry import SPEAKER, link

    previous_id = reading(key).entity_id
    promoted = "new-output"
    record["speaker_id"] = promoted
    speakers = dict(entry.data["speakers"])
    speakers[promoted] = {**speakers[SID], "device_key": record["device_key"]}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )
    link(rt, promoted)
    for add in rt.adders[SPEAKER]:
        add(promoted)
    await hass.async_block_till_done()
    assert reading(promoted).entity_id == previous_id
    assert reading(promoted).attributes["operation"] == "settings"
    assert not registry.async_get_entity_id("sensor", "bluadio", key + "-last-error-at")


async def test_playback_metrics_follow_source(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    state = old.peer.state["speakers"][0]
    registry = er.async_get(hass)

    def readings():
        return [
            hass.states.get(
                registry.async_get_entity_id("sensor", "bluadio", SID + "-" + name)
            ).state
            for name in ("buffer_ms", "late_chunks", "cache_pauses")
        ]

    assert readings() == ["unknown"] * 3
    state.update(
        connection="connected",
        playback="playing",
        source="sendspin",
        playback_metrics={"buffer_ms": 725, "late_chunks": 3},
    )
    await bridge.async_refresh()
    assert readings() == ["725", "3", "unknown"]
    state.update(
        playback="buffering",
        source="mpv",
        playback_metrics={"buffer_ms": 0, "cache_pauses": 1},
    )
    await bridge.async_refresh()
    assert readings() == ["0", "unknown", "1"]
    state.update(playback="idle")
    await bridge.async_refresh()
    assert readings() == ["unknown"] * 3


async def test_delay_reports(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    state = old.peer.state["speakers"][0]
    registry = er.async_get(hass)
    support = registry.async_get_entity_id(
        "sensor", "bluadio", SID + "-delay_reporting"
    )
    delay = registry.async_get_entity_id("sensor", "bluadio", SID + "-bluetooth_delay")
    assert hass.states.get(support).state == "unconfirmed"
    assert hass.states.get(delay).state == "unknown"
    state.update(
        connection="connected", a2dp_delay={"reporting": "available", "current_ms": 0}
    )
    await bridge.async_refresh()
    assert hass.states.get(support).state == "confirmed"
    assert float(hass.states.get(delay).state) == 0
    assert hass.states.get(delay).attributes["unit_of_measurement"] == "ms"
    state["a2dp_delay"]["current_ms"] = 125.3
    await bridge.async_refresh()
    assert float(hass.states.get(delay).state) == 125.3
    state["a2dp_delay"]["current_ms"] = None
    await bridge.async_refresh()
    assert hass.states.get(support).state == "confirmed"
    assert hass.states.get(delay).state == "unknown"
    state.update(connection="disconnected")
    await bridge.async_refresh()
    assert hass.states.get(support).state == "unconfirmed"


async def test_upgrade_from_012_groups_preserves_devices_and_entities(hass, old):
    """0.12.x group:speaker and group:bluetooth_device migrate cleanly to audio/input."""
    from custom_components.bluadio.sessions import Records

    entry = old.entry
    devices = dr.async_get(hass)
    entities = er.async_get(hass)

    def add_group(kind):
        sub = ConfigSubentry(
            data=MappingProxyType({}),
            subentry_type=kind,
            title=kind,
            unique_id="group:" + kind,
        )
        hass.config_entries.async_add_subentry(entry, sub)
        return sub.subentry_id

    speaker_sub = add_group("speaker")
    bt_sub = add_group("bluetooth_device")

    headset_key = f"{old.bid}/headset"
    mic_key = f"{old.bid}/mic"
    hid_key = f"{old.bid}/hid"

    def move_dev(device_id, sub_id):
        device = devices.async_get(device_id)
        if hasattr(device, "config_subentry_id"):
            devices.async_update_device(device_id, new_config_subentry_id=sub_id)
        else:
            devices.async_update_device(
                device_id,
                add_config_entry_id=entry.entry_id,
                add_config_subentry_id=sub_id,
            )

    def create_ent(platform, uid, dev_id, sub_id):
        return entities.async_get_or_create(
            platform,
            "bluadio",
            uid,
            config_entry=entry,
            config_subentry_id=sub_id,
            device_id=dev_id,
        )

    # Speaker + linked headset entities under legacy group:speaker.
    # Move entities before the device, matching HA's subentry ownership rules.
    entities.async_update_entity(old.entity.entity_id, config_subentry_id=speaker_sub)
    move_dev(old.device.id, speaker_sub)
    speaker_ents = [old.entity]
    for platform, suffix in (
        ("sensor", "-output-audio"),
        ("sensor", "-output-comparison"),
        ("sensor", "-delay_reporting"),
        ("sensor", "-bluetooth_delay"),
    ):
        speaker_ents.append(
            create_ent(platform, SID + suffix, old.device.id, speaker_sub)
        )
    for platform, suffix in (
        ("binary_sensor", "-device-connection"),
        ("sensor", "-battery"),
        ("assist_satellite", "-assist"),
        ("button", "-device-restore-output"),
    ):
        speaker_ents.append(
            create_ent(platform, headset_key + suffix, old.device.id, speaker_sub)
        )

    # Standalone legacy microphone (no group field, audio_input_enabled=True) -> audio.
    mic_dev = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=bt_sub,
        identifiers={("bluadio", "bluetooth:" + mic_key)},
        name="Mic",
    )
    devices.async_update_device(mic_dev.id, name_by_user="Desk mic")
    mic_ents = [
        create_ent("binary_sensor", mic_key + "-device-connection", mic_dev.id, bt_sub),
    ]
    retired_mic = create_ent("switch", mic_key + "-microphone", mic_dev.id, bt_sub)

    # Standalone HID device (no group field, no audio markers) -> input.
    hid_dev = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=bt_sub,
        identifiers={("bluadio", "bluetooth:" + hid_key)},
        name="Remote",
    )
    devices.async_update_device(hid_dev.id, name_by_user="Living remote")
    retired = create_ent("switch", hid_key + "-hid", hid_dev.id, bt_sub)
    hid_ents = [
        create_ent("binary_sensor", hid_key + "-device-connection", hid_dev.id, bt_sub),
        create_ent("event", hid_key + "-hid", hid_dev.id, bt_sub),
        create_ent("button", hid_key + "-device-connect", hid_dev.id, bt_sub),
    ]

    store = Records(hass, f"bluadio.{entry.entry_id}")
    await store.async_save(
        {
            "generations": {},
            "owners": {},
            "pending": {},
            "bluetooth_devices": {
                headset_key: {
                    "bridge_id": old.bid,
                    "device_id": "headset",
                    "adapter_id": "adapter-demo",
                    "device_key": old.record["device_key"],
                    "speaker_id": SID,
                    "name": "Room",
                },
                mic_key: {
                    "bridge_id": old.bid,
                    "device_id": "mic",
                    "adapter_id": "adapter-demo",
                    "device_key": "ab" * 32,
                    "speaker_id": None,
                    "name": "Mic",
                },
                hid_key: {
                    "bridge_id": old.bid,
                    "device_id": "hid",
                    "adapter_id": "adapter-demo",
                    "device_key": "cd" * 32,
                    "speaker_id": None,
                    "name": "Remote",
                },
            },
            "audio_input_enabled": {mic_key: True},
        }
    )

    for _ in range(2):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await settled(hass, entry)
        assert {s.unique_id for s in entry.subentries.values()} == {
            "group:proxy",
            "group:audio",
            "group:input",
        }
        audio_sub = group(entry, "audio").subentry_id
        input_sub = group(entry, "input").subentry_id

        for dev, expected_name, expected_sub in (
            (old.device, "My room", audio_sub),
            (mic_dev, "Desk mic", audio_sub),
            (hid_dev, "Living remote", input_sub),
        ):
            current = devices.async_get(dev.id)
            assert current is not None and current.name_by_user == expected_name
            if hasattr(current, "config_subentry_id"):
                assert current.config_subentry_id == expected_sub
            else:
                assert current.config_entries_subentries == {
                    entry.entry_id: {expected_sub}
                }

        assert entities.async_get(retired.entity_id) is None
        assert entities.async_get(retired_mic.entity_id) is None
        for ents, expected_sub in (
            (speaker_ents, audio_sub),
            (mic_ents, audio_sub),
            (hid_ents, input_sub),
        ):
            for ent in ents:
                current = entities.async_get(ent.entity_id)
                assert current is not None and current.id == ent.id
                assert current.unique_id == ent.unique_id
                assert current.config_subentry_id == expected_sub

        assert not old.peer.count("DELETE", "")
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_device_removal_cleans_all_device_member_entities(hass, old, monkeypatch):
    """process_device_removal removes every entity suffix defined in DEVICE_MEMBERS."""
    from custom_components.bluadio.registry import DEVICE_MEMBERS

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    key = f"{old.bid}/combo"
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    input_sub = group(entry, "audio").subentry_id
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        config_subentry_id=input_sub,
        identifiers={("bluadio", "bluetooth:" + key)},
        name="Combo",
    )
    created = [
        entities.async_get_or_create(
            platform,
            "bluadio",
            key + suffix,
            config_entry=entry,
            config_subentry_id=input_sub,
            device_id=device.id,
        )
        for platform, suffix in DEVICE_MEMBERS
    ]

    async def removed(target):
        return target == key

    monkeypatch.setattr(rt.device_registrations, "process_remove", removed)
    await rt.process_device_removal(key)
    for ent in created:
        assert entities.async_get(ent.entity_id) is None
    assert devices.async_get(device.id) is None


async def test_input_device_excludes_restore_output_button(hass, old):
    """Input-group devices never get a headset output-recovery button."""
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = [
        "bluetooth_devices",
        "output_recovery",
        "audio_input",
    ]
    key = f"{old.bid}/pad"
    rt.data["bluetooth_devices"] = {
        key: {
            "bridge_id": old.bid,
            "device_id": "pad",
            "adapter_id": "adapter-demo",
            "device_key": "ef" * 32,
            "speaker_id": None,
            "name": "Gamepad",
            "group": "input",
        }
    }
    rt.device_streams[old.bid].snapshot(
        {
            "devices": [
                {
                    "device_id": "pad",
                    "device_key": "ef" * 32,
                    "adapter_id": "adapter-demo",
                    "capabilities": ["hid_input", "audio_input"],
                    "enabled_features": [],
                    "connected": True,
                    "connection_epoch": "e1",
                }
            ]
        }
    )
    rt.device_changed()
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    assert entities.async_get_entity_id("button", "bluadio", key + "-device-connect")
    assert not entities.async_get_entity_id(
        "button", "bluadio", key + "-device-restore-output"
    )
    assert not entities.async_get_entity_id("switch", "bluadio", key + "-microphone")
    assert not entities.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-microphone-capturing"
    )
