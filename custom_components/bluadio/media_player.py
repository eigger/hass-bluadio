"""Only expose centrally registered speakers."""

from homeassistant.components.media_player import MediaPlayerEntity
from homeassistant.helpers.device_registry import DeviceInfo
from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        Player(key, speaker, entry.runtime_data)
        for key, speaker in entry.data["speakers"].items()
    )


class Player(MediaPlayerEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, key, speaker, bridges):
        self._attr_unique_id = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)}, name=speaker["name"]
        )
        self.bridges = bridges
        self.speaker = speaker

    async def async_added_to_hass(self):
        for bridge in self.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))

    @property
    def available(self):
        return any(
            b.last_update_success
            and any(
                s["route_id"] == route
                and s["speaker_id"] == self.unique_id
                and s["bond_state"] == "paired"
                for s in b.data["speakers"]
            )
            for key, route in self.speaker["routes"].items()
            if (b := self.bridges.get(key))
        )
