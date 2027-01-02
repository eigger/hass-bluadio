"""Device link of a speaker, and the entities that come and go with it."""

import json
from pathlib import Path

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.registry import find_device, group

from .peer import approve, delete, finish, search
from .test_pairing import rig  # noqa: F401
from .test_subentries import SID, edit, old, play, settled, two  # noqa: F401

# ruff: noqa: F811


def via(hass, entry, sid=SID):
    """The proxy shown on the speaker's device page."""
    device = find_device(entry.runtime_data, sid)
    if device.via_device_id is None:
        return None
    ((_, bid),) = dr.async_get(hass).async_get(device.via_device_id).identifiers
    return bid


def only(hass, domain):
    (state,) = hass.states.async_all(domain)
    return state


def state_of(hass, domain, uid):
    return hass.states.get(
        er.async_get(hass).async_get_entity_id(domain, "bluadio", uid)
    )


def bluetooth(hass, sid=SID):
    return state_of(hass, "binary_sensor", sid + "-bluetooth")


def selects(hass, suffix):
    """States of the selects with this unique ID ending."""
    entities = er.async_get(hass)
    return [
        state
        for state in hass.states.async_all("select")
        if entities.async_get(state.entity_id).unique_id.endswith(suffix)
    ]


def source(hass):
    (state,) = selects(hass, "-proxy")
    return state


def output(hass):
    (state,) = selects(hass, "-output-preference")
    return state


async def choose(hass, option, find=source):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": find(hass).entity_id, "option": option},
        blocking=True,
    )


async def test_single_proxy_is_shown_as_parent(hass, old):
    for _ in range(2):  # An upgrade, then a normal start.
        assert await hass.config_entries.async_setup(old.entry.entry_id)
        await settled(hass, old.entry)
        assert via(hass, old.entry) == old.bid
        assert not selects(hass, "-proxy")
        assert await hass.config_entries.async_unload(old.entry.entry_id)


async def test_new_speaker_is_linked(hass, rig):
    entry, peer = rig
    await search(hass, entry)
    assert (await finish(hass, *await approve(hass, entry, peer)))["reason"] == "added"
    await settled(hass, entry)
    (sid,) = entry.data["speakers"]
    assert via(hass, entry, sid) == peer.state["bridge_id"]
    assert bluetooth(hass, sid) and not selects(hass, "-proxy")


@pytest.mark.parametrize("kind", ["proxy", "audio"])
async def test_group_removal_restores_link_and_entities(hass, old, two, kind):
    entry = old.entry
    await edit(hass, entry, SID, proxy=old.bid)
    await settled(hass, entry)
    hass.config_entries.async_remove_subentry(entry, group(entry, kind).subentry_id)
    await settled(hass, entry)
    assert via(hass, entry) == old.bid
    assert source(hass).state == entry.runtime_data.proxy_name(
        old.bid, include_adapters=True
    )
    assert bluetooth(hass)
    assert state_of(hass, "binary_sensor", old.bid + "-status").state == "on"
    assert state_of(hass, "sensor", old.bid + "-address").state == "bridge:443"
    assert state_of(hass, "sensor", SID + "-error").state == "none"


async def test_deleting_removes_every_entity(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    delete(hass, entry, SID)
    await settled(hass, entry)
    left = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert left and all(record.unique_id.startswith(old.bid) for record in left)


def test_icons_match_translations():
    """A renamed key would silently lose its icon or its name."""
    root = Path(__file__).parents[3] / "custom_components/bluadio"
    icons = json.loads((root / "icons.json").read_text())["entity"]
    for name in ("strings.json", "translations/en.json", "translations/ko.json"):
        texts = json.loads((root / name).read_text())["entity"]
        assert {d: set(v) for d, v in icons.items()} == {
            d: set(v) for d, v in texts.items()
        }
