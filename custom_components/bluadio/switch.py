"""Automatic scanning, stored by each proxy."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        AutomaticScan(bridge) for bridge in entry.runtime_data.bridges.values()
    )


class AutomaticScan(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "automatic_scan"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, bridge):
        super().__init__(bridge)
        self._attr_unique_id = bridge.bridge_id + "-automatic-scan"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bridge.bridge_id)})

    @property
    def is_on(self):
        return (self.coordinator.data or {}).get("discovery_enabled")

    async def switch(self, enabled):
        await self.coordinator.client.request("PUT", "discovery", {"enabled": enabled})
        await self.coordinator.async_refresh()

    async def async_turn_on(self, **kwargs):
        await self.switch(True)

    async def async_turn_off(self, **kwargs):
        await self.switch(False)
