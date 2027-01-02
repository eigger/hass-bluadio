"""Choosing the proxy of a speaker."""

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.registry import find_device, group

from .test_pairing import rig  # noqa: F401

# ruff: noqa: F811
from .test_speaker_proxy import choose, output, selects, source, via
from .test_subentries import SID, edit, old, play, settled, two  # noqa: F401


async def test_choosing_a_proxy(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    state = source(hass)
    record = er.async_get(hass).async_get(state.entity_id)
    assert record.unique_id == SID + "-proxy"
    assert record.entity_category is EntityCategory.CONFIG
    assert record.config_subentry_id == group(entry, "audio").subentry_id
    first, second = (
        entry.runtime_data.proxy_name(b, include_adapters=True)
        for b in (old.bid, "second")
    )
    assert state.attributes["options"] == ["auto", first, second]
    assert state.state == "auto" and via(hass, entry) is None

    revision = entry.data["speakers"][SID]["revision"]
    await choose(hass, second)
    await settled(hass, entry)
    speaker = entry.data["speakers"][SID]
    assert speaker["fixed"] == "second" and speaker["revision"] > revision
    assert source(hass).state == second and via(hass, entry) == "second"

    # Speaker settings and the entity show the same choice.
    await edit(hass, entry, SID, proxy=old.bid)
    await settled(hass, entry)
    assert source(hass).state == first and via(hass, entry) == old.bid
    await choose(hass, "auto")
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["fixed"] is None
    assert source(hass).state == "auto" and via(hass, entry) is None


async def test_proxy_adapter_labels_and_legacy_selection(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    base = f"Bluadio {old.bid[:8]}"
    radio = bridge.data["adapters"][0]
    old.peer.state["adapters"] = [dict(radio, name="pi")]
    bridge.async_set_updated_data(dict(bridge.data, adapters=[dict(radio, name="pi")]))
    assert source(hass).attributes["options"] == [
        "auto",
        base + " - pi",
        "Bluadio second",
    ]
    await choose(hass, base)
    await settled(hass, entry)
    assert source(hass).state == base + " - pi"
    old.peer.state["adapters"] = [dict(radio, name="homeassistant")]
    bridge.async_set_updated_data(
        dict(bridge.data, adapters=[dict(radio, name="homeassistant")])
    )
    assert source(hass).state == base + " - homeassistant"
    with pytest.raises(HomeAssistantError):
        await choose(hass, base + " - pi")
    assert entry.data["speakers"][SID]["fixed"] == old.bid
    await choose(hass, "auto")
    await choose(hass, base + " - homeassistant")
    assert entry.data["speakers"][SID]["fixed"] == old.bid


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
        source(hass).entity_id, new_entity_id="select.room_source"
    )
    await settled(hass, entry)
    await edit(hass, entry, SID, name="Other")
    await settled(hass, entry)
    assert source(hass).entity_id == "select.room_source"
    assert "does not generate unique IDs" not in caplog.text


async def test_equal_proxy_names_stay_distinct(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    devices = dr.async_get(hass)
    for bid in (old.bid, "second"):
        device = find_device(entry.runtime_data, bid)
        devices.async_update_device(device.id, name_by_user="auto")
    entry.runtime_data.bridges[old.bid].async_update_listeners()
    options = source(hass).attributes["options"]
    assert options == ["auto", f"auto ({old.bid[:8]})", "auto (second)"]
    await choose(hass, "auto (second)")
    assert entry.data["speakers"][SID]["fixed"] == "second"


async def test_choice_follows_the_number_of_routes(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    two_routes = entry.data["speakers"][SID]
    await edit(hass, entry, SID, remove_route="second")
    await settled(hass, entry)
    assert not selects(hass, "-proxy") and via(hass, entry) == old.bid
    assert not er.async_get(hass).async_get_entity_id(
        "select", "bluadio", SID + "-proxy"
    )
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": {SID: two_routes}}
    )
    await settled(hass, entry)
    assert source(hass).state == "auto" and via(hass, entry) is None


async def report(old, **state):
    old.peer.state["speakers"][0].update(output_preferences=1, **state)
    await old.entry.runtime_data.bridges[old.bid].async_refresh()


async def test_codec_choice_survives_a_disconnected_speaker(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    record = er.async_get(hass).async_get(output(hass).entity_id)
    assert record.entity_category is EntityCategory.CONFIG
    assert record.translation_key == "codec"
    assert output(hass).attributes["options"] == ["auto"]

    await report(old, output_options=["sbc", "ldac", "48000", "unknown"])
    assert output(hass).attributes["options"] == ["auto", "ldac", "sbc"]
    # A disconnected speaker reports nothing, but its codecs are still known.
    await report(old, output_options=[])
    before = entry.data["speakers"][SID]
    await choose(hass, "ldac", output)
    assert output(hass).state == "ldac"
    # Stored in Home Assistant only, so no new revision goes to the proxy.
    assert entry.data["speakers"][SID] == {**before, "output_preference": "ldac"}
    await edit(hass, entry, SID, name="New room")
    assert entry.data["speakers"][SID]["output_preference"] == "ldac"

    # After a restart only the stored choice is known until the next report.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settled(hass, entry)
    assert output(hass).state == "ldac"
    assert output(hass).attributes["options"] == ["auto", "ldac"]
    await choose(hass, "auto", output)
    assert entry.data["speakers"][SID]["output_preference"] == "auto"


async def test_wired_format_choice(hass, old):
    entry = old.entry
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, "speakers": {SID: {**old.record, "output_type": "HDMI"}}},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    await report(old, output_options=["sbc", "48000", "48000/S24LE", "48000/S24_32LE"])
    options = output(hass).attributes["options"]
    assert options == [
        "auto",
        "48 kHz",
        "48 kHz · 24-bit PCM (3 B)",
        "48 kHz · 24-bit PCM (4 B)",
    ]
    await choose(hass, options[2], output)
    assert entry.data["speakers"][SID]["output_preference"] == "48000/S24LE"
    assert output(hass).state == options[2]


async def test_codecs_follow_the_pinned_proxy(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    await report(old, output_options=["ldac"])
    assert output(hass).attributes["options"] == ["auto", "ldac"]
    await choose(hass, entry.runtime_data.proxy_name("second"))
    await settled(hass, entry)
    assert output(hass).attributes["options"] == ["auto"]


async def test_codec_choice_is_refused_at_once_while_pairing(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    await report(old, output_options=["ldac"])
    rt, key = entry.runtime_data, old.record["device_key"]
    rt.data["pending"][key] = {"bridge_id": "third"}
    async with rt.locks[key]:  # Pairing holds it, so waiting would hang here.
        with pytest.raises(HomeAssistantError) as err:
            await choose(hass, "ldac", output)
    del rt.data["pending"][key]
    assert err.value.translation_key == "output_pairing"
    assert entry.data["speakers"][SID].get("output_preference", "auto") == "auto"


@pytest.mark.parametrize("suffix", ["", " - old-adapter"])
async def test_previous_name_cannot_route_to_another_proxy(hass, old, two, suffix):
    entry = old.entry
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    base = f"Bluadio {old.bid[:8]}{suffix}"
    other = find_device(entry.runtime_data, "second")
    dr.async_get(hass).async_update_device(other.id, name_by_user=base)
    radio = bridge.data["adapters"][0]
    bridge.async_set_updated_data(dict(bridge.data, adapters=[dict(radio, name="pi")]))
    assert base not in source(hass).attributes["options"]
    with pytest.raises(HomeAssistantError):
        await choose(hass, base)
    assert entry.data["speakers"][SID].get("fixed") is None
    await choose(hass, "[second] " + base)
    assert entry.data["speakers"][SID]["fixed"] == "second"


async def test_removed_proxy_label_is_reserved(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    other = find_device(entry.runtime_data, "second")
    stale = "Bluadio deadbeef - previous"
    dr.async_get(hass).async_update_device(other.id, name_by_user=stale)
    entry.runtime_data.bridges[old.bid].async_update_listeners()
    assert stale not in source(hass).attributes["options"]
    with pytest.raises(HomeAssistantError):
        await choose(hass, stale)
    assert entry.data["speakers"][SID].get("fixed") is None


async def test_long_adapter_names_fit_state(hass, old, two):
    entry = old.entry
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    radio = bridge.data["adapters"][0]
    radios = [dict(radio, adapter_id=c, name=c * 120) for c in "xy"]
    old.peer.state["adapters"] = radios
    bridge.async_set_updated_data(dict(bridge.data, adapters=radios))
    option = source(hass).attributes["options"][1]
    assert len(option) == 255
    await choose(hass, option)
    await settled(hass, entry)
    assert source(hass).state == option
