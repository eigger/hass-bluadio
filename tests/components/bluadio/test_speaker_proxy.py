"""Which proxy a speaker belongs to: device link, choice and connection sensor."""

import json
from pathlib import Path

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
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


async def choose(hass, option):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": only(hass, "select").entity_id, "option": option},
        blocking=True,
    )


async def test_single_proxy_is_shown_as_parent(hass, old):
    for _ in range(2):  # An upgrade, then a normal start.
        assert await hass.config_entries.async_setup(old.entry.entry_id)
        await settled(hass, old.entry)
        assert via(hass, old.entry) == old.bid
        assert not hass.states.async_all("select")
        assert await hass.config_entries.async_unload(old.entry.entry_id)


async def test_new_speaker_is_linked(hass, rig):
    entry, peer = rig
    await search(hass, entry)
    assert (await finish(hass, *await approve(hass, entry, peer)))["reason"] == "added"
    await settled(hass, entry)
    (sid,) = entry.data["speakers"]
    assert via(hass, entry, sid) == peer.state["bridge_id"]
    assert bluetooth(hass, sid) and not hass.states.async_all("select")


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


@pytest.mark.parametrize("kind", ["proxy", "speaker"])
async def test_group_removal_restores_link_and_entities(hass, old, two, kind):
    entry = old.entry
    await edit(hass, entry, SID, proxy=old.bid)
    await settled(hass, entry)
    hass.config_entries.async_remove_subentry(entry, group(entry, kind).subentry_id)
    await settled(hass, entry)
    assert via(hass, entry) == old.bid
    assert only(hass, "select").state == entry.runtime_data.proxy_name(old.bid)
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


async def test_connection_sensor(hass, old, two):
    entry, rt = old.entry, old.entry.runtime_data
    await settled(hass, entry)
    first, second = rt.bridges[old.bid], two
    remote = {"speaker_id": SID, "route_id": "route2", "connection": "disconnected"}
    second.data["speakers"] = [remote]

    def check(state, proxy=None):
        first.async_update_listeners()
        sensor = bluetooth(hass)
        assert (sensor.state, sensor.attributes.get("proxy")) == (state, proxy)

    record = er.async_get(hass).async_get(bluetooth(hass).entity_id)
    assert record.entity_category is EntityCategory.DIAGNOSTIC
    check("off")
    first.data["speakers"][0]["connection"] = "connected"  # Kept while idle.
    check("on", rt.proxy_name(old.bid))
    first.data["speakers"][0]["connection"] = "disconnected"
    remote["connection"] = "connected"
    check("on", rt.proxy_name("second"))
    remote["route_id"] = "replaced"
    check("off")
    second.last_update_success = False
    check("unknown")
    first.last_update_success = False
    check("unavailable")


async def test_proxy_sensors(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    onboard = {"name": "hci", "transport": "onboard", "available": True}

    def check(status, adapter, active):
        bridge.async_update_listeners()
        assert state_of(hass, "binary_sensor", old.bid + "-status").state == status
        assert state_of(hass, "sensor", old.bid + "-address").state == "bridge:443"
        assert state_of(hass, "sensor", old.bid + "-adapter").state == adapter
        assert state_of(hass, "sensor", old.bid + "-active").state == active

    bridge.data["adapters"] = [dict(onboard, active_speaker_ids=[])]
    check("on", "ok", "none")
    bridge.data["adapters"] = [dict(onboard, active_speaker_ids=[SID, "unknown-one"])]
    check("on", "ok", "Room, unknown-")
    off = dict(onboard, available=False, error_code="powered_off")
    bridge.data["adapters"] = [off]
    check("on", "powered_off", "none")
    bridge.data["adapters"] = [off, onboard]  # The other one still plays.
    check("on", "ok", "none")
    adapter = state_of(hass, "sensor", old.bid + "-adapter")
    assert [a["state"] for a in adapter.attributes["adapters"]] == ["powered_off", "ok"]
    bridge.data["adapters"] = []
    check("on", "unavailable", "none")
    bridge.last_update_success = False
    check("off", "unavailable", "unavailable")


async def test_proxy_that_never_answered(hass, old, monkeypatch):
    """Its status and address must exist exactly when they are needed."""
    from custom_components.bluadio.api import BridgeError, Client

    async def down(self, *args, **kwargs):
        raise BridgeError("down")

    monkeypatch.setattr(Client, "request", down)
    assert await hass.config_entries.async_setup(old.entry.entry_id)
    await hass.async_block_till_done()
    assert state_of(hass, "binary_sensor", old.bid + "-status").state == "off"
    assert state_of(hass, "sensor", old.bid + "-address").state == "bridge:443"
    assert state_of(hass, "sensor", old.bid + "-adapter").state == "unavailable"
    assert state_of(hass, "sensor", SID + "-error").state == "unavailable"
    assert bluetooth(hass).state == "unavailable"


async def test_last_error(hass, old, two):
    entry, rt = old.entry, old.entry.runtime_data
    await settled(hass, entry)
    first = rt.bridges[old.bid]
    remote = {"speaker_id": SID, "route_id": "route2", "error_code": None}
    remote["connection"] = "disconnected"
    two.data["speakers"] = [remote]

    def check(state, code, proxy):
        first.async_update_listeners()
        sensor = state_of(hass, "sensor", SID + "-error")
        assert sensor.state == state
        assert sensor.attributes["code"] == code
        assert sensor.attributes["proxy"] == proxy

    check("none", None, None)
    first.data["speakers"][0]["error_code"] = "sink_missing"
    check("sink_missing", "sink_missing", rt.proxy_name(old.bid))
    # An old error on another proxy does not hide a later success.
    rt.data["last_tried"] = {SID: "second"}
    check("none", None, None)
    # The other proxy played last, but the newest attempt failed before any sound.
    rt.data["last_played"] = {SID: ["second", "route2"]}
    first.data["speakers"][0]["error_code"] = None
    await play(old)
    await rt.release(old.record["device_key"])
    assert (await rt.store.async_load())["last_tried"] == {SID: old.bid}
    for code in ("timeout", "unsupported_media"):
        first.data["speakers"][0]["error_code"] = code
        check(code, code, rt.proxy_name(old.bid))
    rt.data["last_tried"][SID] = "second"
    remote["error_code"] = "from_a_newer_service"
    check("other", "from_a_newer_service", rt.proxy_name("second"))
    two.last_update_success = False  # Another proxy cannot answer for it.
    check("unknown", None, None)


def test_icons_match_translations():
    """A renamed key would silently lose its icon or its name."""
    root = Path(__file__).parents[3] / "custom_components/bluadio"
    icons = json.loads((root / "icons.json").read_text())["entity"]
    for name in ("strings.json", "translations/en.json", "translations/ko.json"):
        texts = json.loads((root / name).read_text())["entity"]
        assert {d: set(v) for d, v in icons.items()} == {
            d: set(v) for d, v in texts.items()
        }
