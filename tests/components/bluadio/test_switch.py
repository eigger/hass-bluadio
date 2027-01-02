"""Removed switches stay absent, legacy entities clean up, and keep_connected works in output settings."""

from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.registry import group

from .test_pairing import rig  # noqa: F401
from .test_subentries import SID, edit, old, settled  # noqa: F401


async def test_keep_connected_configured_in_output_settings_and_no_switches(
    hass,
    old,  # noqa: F811
    monkeypatch,
):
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

    # No keep_connected, microphone, or physical_volume_sync switch entities are created.
    assert not hass.states.async_all("switch")
    entities = er.async_get(hass)
    assert not entities.async_get_entity_id(
        "switch", "bluadio", SID + "-keep-connected"
    )

    result = await edit(hass, entry, SID, name="Room", keep_connected=False)
    assert result["reason"] == "reconfigure_successful"
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["keep_connected"] is False
    assert patches and patches[-1]["keep_connected"] is False

    # Renaming without touching keep_connected preserves False.
    peer.state["speakers"][0]["keep_connected"] = False
    peer.state["speakers"][0]["name_revision"] = patches[-1]["name_revision"]
    result = await edit(hass, entry, SID, name="New room")
    assert result["reason"] == "reconfigure_successful"
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["keep_connected"] is False
    assert patches[-1]["keep_connected"] is False

    # Re-enabling keep_connected via output settings syncs True.
    peer.state["speakers"][0]["name_revision"] = patches[-1]["name_revision"]
    result = await edit(hass, entry, SID, name="New room", keep_connected=True)
    assert result["reason"] == "reconfigure_successful"
    await settled(hass, entry)
    assert entry.data["speakers"][SID]["keep_connected"] is True
    assert patches[-1]["keep_connected"] is True


async def test_legacy_removed_switches_are_cleaned_up_on_setup(hass, old):  # noqa: F811
    entry = old.entry
    entities = er.async_get(hass)
    key = old.bid + "/dev-1"
    removed = [
        entities.async_get_or_create(
            "switch", "bluadio", SID + "-keep-connected", config_entry=entry
        ),
        entities.async_get_or_create(
            "switch", "bluadio", key + "-microphone", config_entry=entry
        ),
        entities.async_get_or_create(
            "switch", "bluadio", key + "-physical-volume-sync", config_entry=entry
        ),
        entities.async_get_or_create(
            "switch", "bluadio", key + "-physical-volume-verified", config_entry=entry
        ),
    ]
    kept = entities.async_get_or_create(
        "switch", "bluadio", key + "-hid", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    for item in removed:
        assert entities.async_get(item.entity_id) is None
    assert entities.async_get(kept.entity_id) is not None
    assert group(entry, "audio") is not None


async def test_no_proxy_switch_created(hass, rig):  # noqa: F811
    assert not hass.states.async_all("switch")
