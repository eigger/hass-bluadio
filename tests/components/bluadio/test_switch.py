"""Per-speaker keep-connected switch behavior and legacy cleanup."""

from homeassistant.const import EntityCategory
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.registry import group

from .test_pairing import rig  # noqa: F401
from .test_subentries import SID, edit, old, settled  # noqa: F401


async def test_keep_connected_switch_on_speaker_and_sync(hass, old, monkeypatch):  # noqa: F811
    entry, peer = old.entry, old.peer
    patches = []
    respond = peer.respond

    def capture(method, path, body, route):
        if method == "PATCH" and path == "speakers/" + SID:
            patches.append(dict(body))
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", capture)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)

    (switch,) = hass.states.async_all("switch")
    assert switch.state == "on"
    entities = er.async_get(hass)
    record = entities.async_get(switch.entity_id)
    assert record.unique_id == SID + "-keep-connected"
    assert record.entity_category is EntityCategory.CONFIG
    assert record.config_subentry_id == group(entry, "speaker").subentry_id
    assert dr.async_get(hass).async_get(record.device_id).identifiers == {
        ("bluadio", SID)
    }

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch.entity_id}, blocking=True
    )
    await settled(hass, entry)
    assert hass.states.get(switch.entity_id).state == "off"
    assert entry.data["speakers"][SID]["keep_connected"] is False
    assert patches and patches[-1]["keep_connected"] is False

    # Speaker settings no longer hold it, and saving them keeps the switch as it is.
    peer.state["speakers"][0]["keep_connected"] = False
    peer.state["speakers"][0]["name_revision"] = patches[-1]["name_revision"]
    result = await edit(hass, entry, SID, name="New room")
    assert result["reason"] == "reconfigure_successful"
    await settled(hass, entry)
    assert hass.states.get(switch.entity_id).state == "off"
    assert patches[-1]["keep_connected"] is False

    # Turning off via switch and then back on via service call.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch.entity_id}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch.entity_id}, blocking=True
    )
    await settled(hass, entry)
    assert hass.states.get(switch.entity_id).state == "on"
    assert patches[-1]["keep_connected"] is True


async def test_keep_connected_switch_removed_with_speaker(hass, old, remove):  # noqa: F811
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    assert len(hass.states.async_all("switch")) == 1
    assert (await remove(hass, entry, SID))["success"]
    await settled(hass, entry)
    assert not hass.states.async_all("switch")
    entities = er.async_get(hass)
    assert not entities.async_get_entity_id(
        "switch", "bluadio", SID + "-keep-connected"
    )


async def test_no_proxy_switch_created(hass, rig):  # noqa: F811
    assert not hass.states.async_all("switch")
