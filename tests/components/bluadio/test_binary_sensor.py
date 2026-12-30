"""Bluetooth connection of a speaker."""

from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er

from .test_pairing import rig  # noqa: F401

# ruff: noqa: F811
from .test_speaker_proxy import bluetooth
from .test_subentries import SID, edit, old, play, settled, two  # noqa: F401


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
