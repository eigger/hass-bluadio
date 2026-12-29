"""Read-only service version until install permissions are verified."""

from homeassistant.components.update import UpdateEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.device_registry import DeviceInfo
from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    def eligible(b):
        return (
            "update" in entry.data.get("scopes", {}).get(b.bridge_id, [])
            and b.data
            and b.data.get("deployment") == "standalone"
            and "self_update" in b.data.get("capabilities", [])
        )

    async_add_entities(Service(b) for b in entry.runtime_data.values() if eligible(b))


class Service(CoordinatorEntity, UpdateEntity):
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, bridge):
        super().__init__(bridge)
        self._attr_unique_id = bridge.bridge_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, bridge.bridge_id)},
            name="Bluadio " + bridge.bridge_id[:8],
        )

    @property
    def installed_version(self):
        return (self.coordinator.data or {}).get("service_version")

    @property
    def latest_version(self):
        return (self.coordinator.data or {}).get("latest_version")
