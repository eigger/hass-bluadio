"""Ask a proxy to look for a new Bluadio service version now."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BridgeError
from .const import DOMAIN
from .registry import PROXY, group
from .update import eligible


def checkable(bridge):
    """Services up to 0.5.0 cannot check on request and do not report checked_at."""
    return eligible(bridge) and "checked_at" in (bridge.data.get("update") or {})


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    added = set()

    def add(bid):
        if checkable(sessions.bridges[bid]) and (sub := group(entry, PROXY)):
            added.add(bid)
            async_add_entities(
                [CheckUpdate(sessions.bridges[bid])],
                config_subentry_id=sub.subentry_id,
            )

    def discover():
        for bid in sessions.bridges:
            if bid not in added:
                add(bid)

    sessions.adders[PROXY].append(add)
    for bridge in sessions.bridges.values():
        entry.async_on_unload(bridge.async_add_listener(discover))
    discover()


class CheckUpdate(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "check_update"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, bridge):
        super().__init__(bridge)
        self._attr_unique_id = bridge.bridge_id + "-check-update"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bridge.bridge_id)})

    @property
    def available(self):
        return checkable(self.coordinator)

    async def async_press(self):
        await self.coordinator.check_release()
        if (
            not self.coordinator.last_update_success
            or self.coordinator.check_status != "ok"
        ):
            raise BridgeError.translated("check_failed")
