"""Ask a proxy to look for a new Bluadio service version now."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BridgeError
from .const import DOMAIN
from .registry import PROXY, device_subentry, group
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

    added_devices = set()
    added_assist = set()

    def discover_devices():
        for key in sessions.data.get("bluetooth_devices", {}):
            if key not in added_devices:
                added_devices.add(key)
                target = device_subentry(
                    sessions, sessions.data["bluetooth_devices"][key]
                )
                async_add_entities(
                    [
                        DeviceAction(sessions, key, "connect"),
                        DeviceAction(sessions, key, "disconnect"),
                    ],
                    config_subentry_id=target,
                )
            if key in sessions.data.get("audio_assist", {}) and key not in added_assist:
                added_assist.add(key)
                async_add_entities(
                    [StartAssist(sessions, key)],
                    config_subentry_id=device_subentry(
                        sessions, sessions.data["bluetooth_devices"][key]
                    ),
                )

    def reset_devices():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added_devices.intersection_update(
            key
            for key in added_devices
            if registry.async_get_entity_id("button", DOMAIN, key + "-device-connect")
        )
        added_assist.intersection_update(
            key
            for key in added_assist
            if registry.async_get_entity_id("button", DOMAIN, key + "-assist-start")
        )

    sessions.device_callbacks.append(discover_devices)
    sessions.device_reset_callbacks.append(reset_devices)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_devices))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset_devices))
    discover_devices()


class StartAssist(ButtonEntity):
    """Start one explicitly requested Assist conversation."""

    _attr_has_entity_name = True
    _attr_translation_key = "assist_start"

    def __init__(self, sessions, key):
        from .binary_sensor import DeviceConnection

        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-assist-start"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def available(self):
        entity = self.sessions.assist_entities.get(self.key)
        return bool(
            entity
            and entity.available
            and not (entity.run_task and not entity.run_task.done())
        )

    async def async_press(self):
        entity = self.sessions.assist_entities.get(self.key)
        if not entity:
            raise BridgeError("Assist is not ready. Try again shortly.")
        await entity.start()

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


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


class DeviceAction(ButtonEntity):
    """A single explicit device connection or disconnection request."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, sessions, key, action):
        from .binary_sensor import DeviceConnection

        self.sessions = sessions
        self.key = key
        self.action = action
        self._attr_unique_id = key + "-device-" + action
        self._attr_translation_key = "bluetooth_device_" + action
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if (
            not record
            or self.key in self.sessions.data.get("device_removals", {})
            or self.key in self.sessions.data.get("device_disable", {})
        ):
            return False
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    async def async_press(self):
        await self.sessions.device_registrations.action(self.key, self.action)

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )
