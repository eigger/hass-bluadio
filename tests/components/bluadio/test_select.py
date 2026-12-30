"""Choosing the proxy of a speaker."""

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.registry import find_device, group

from .test_pairing import rig  # noqa: F401

# ruff: noqa: F811
from .test_speaker_proxy import choose, only, via
from .test_subentries import SID, edit, old, play, settled, two  # noqa: F401


async def test_choosing_a_proxy(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    state = only(hass, "select")
    record = er.async_get(hass).async_get(state.entity_id)
    assert record.unique_id == SID + "-proxy"
    assert record.entity_category is EntityCategory.CONFIG
    assert record.config_subentry_id == group(entry, "speaker").subentry_id
    first, second = (entry.runtime_data.proxy_name(b) for b in (old.bid, "second"))
    assert state.attributes["options"] == ["auto", first, second]
    assert state.state == "auto" and via(hass, entry) is None

    revision = entry.data["speakers"][SID]["revision"]
    await choose(hass, second)
    await settled(hass, entry)
    speaker = entry.data["speakers"][SID]
    assert speaker["fixed"] == "second" and speaker["revision"] > revision
    assert only(hass, "select").state == second and via(hass, entry) == "second"

    # Speaker settings and the entity show the same choice.
    await edit(hass, entry, SID, proxy=old.bid)
    await settled(hass, entry)
    assert only(hass, "select").state == first and via(hass, entry) == old.bid
    await choose(hass, "auto")
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["fixed"] is None
    assert only(hass, "select").state == "auto" and via(hass, entry) is None


async def test_choice_needs_an_idle_speaker(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    rt = await play(old)
    before = entry.data["speakers"][SID]
    with pytest.raises(HomeAssistantError) as err:
        await choose(hass, rt.proxy_name("second"))
    assert err.value.translation_key == "proxy_in_use"
    assert entry.data["speakers"][SID] == before
    await choose(hass, "auto")  # Already chosen, so nothing is refused.
    await rt.release(old.record["device_key"])


async def test_choice_is_refused_at_once_while_pairing(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    rt, key = entry.runtime_data, old.record["device_key"]
    rt.data["pending"][key] = {"bridge_id": "third"}
    async with rt.locks[key]:  # Pairing holds it, so waiting would hang here.
        with pytest.raises(HomeAssistantError) as err:
            await choose(hass, rt.proxy_name("second"))
    del rt.data["pending"][key]
    assert err.value.translation_key == "proxy_in_use"
    assert not entry.data["speakers"][SID].get("fixed")


async def test_renamed_entity_is_not_added_twice(hass, old, two, caplog):
    entry = old.entry
    await settled(hass, entry)
    er.async_get(hass).async_update_entity(
        only(hass, "select").entity_id, new_entity_id="select.room_source"
    )
    await settled(hass, entry)
    await edit(hass, entry, SID, name="Other")
    await settled(hass, entry)
    assert only(hass, "select").entity_id == "select.room_source"
    assert "does not generate unique IDs" not in caplog.text


async def test_equal_proxy_names_stay_distinct(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    devices = dr.async_get(hass)
    for bid in (old.bid, "second"):
        device = find_device(entry.runtime_data, bid)
        devices.async_update_device(device.id, name_by_user="auto")
    entry.runtime_data.bridges[old.bid].async_update_listeners()
    options = only(hass, "select").attributes["options"]
    assert options == ["auto", f"auto ({old.bid[:8]})", "auto (second)"]
    await choose(hass, "auto (second)")
    assert entry.data["speakers"][SID]["fixed"] == "second"


async def test_choice_follows_the_number_of_routes(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    two_routes = entry.data["speakers"][SID]
    await edit(hass, entry, SID, remove_route="second")
    await settled(hass, entry)
    assert not hass.states.async_all("select") and via(hass, entry) == old.bid
    assert not er.async_get(hass).async_get_entity_id(
        "select", "bluadio", SID + "-proxy"
    )
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {SID: two_routes}}
    )
    await settled(hass, entry)
    assert only(hass, "select").state == "auto" and via(hass, entry) is None
