"""Per-device Bluetooth HID input permission switch and legacy cleanup."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .api import BridgeError
from .binary_sensor import DeviceConnection
from .const import DOMAIN
from .registry import (
    AUDIO,
    INPUT,
    device_group,
    device_subentry,
)

REMOVED_SUFFIXES = (
    "-keep-connected",
    "-microphone",
    "-physical-volume-sync",
    "-physical-volume-verified",
)


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    issue_registry = ir.async_get(hass)
    for issue_id in [
        iid
        for domain, iid in list(issue_registry.issues)
        if domain == DOMAIN and iid.startswith("volume_consent_")
    ]:
        ir.async_delete_issue(hass, DOMAIN, issue_id)

    added_hid = set()

    registry = er.async_get(hass)
    for entity in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        if entity.domain == "switch" and entity.unique_id.endswith(REMOVED_SUFFIXES):
            registry.async_remove(entity.entity_id)
    for key, record in sessions.data.get("bluetooth_devices", {}).items():
        if device_group(sessions, record) == INPUT and (
            entity_id := registry.async_get_entity_id("switch", DOMAIN, key + "-hid")
        ):
            registry.async_remove(entity_id)

    def discover_hid():
        for key, record in sessions.data.get("bluetooth_devices", {}).items():
            stream = sessions.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                key not in added_hid
                and device_group(sessions, record) == AUDIO
                and isinstance(device, dict)
                and "hid_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "hid_input" in device["capabilities"]
            ):
                added_hid.add(key)
                async_add_entities(
                    [HidEnabled(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset_hid():
        added_hid.intersection_update(
            key
            for key in added_hid
            if registry.async_get_entity_id("switch", DOMAIN, key + "-hid")
        )

    for bridge in sessions.bridges.values():
        entry.async_on_unload(bridge.async_add_listener(discover_hid))
    sessions.device_callbacks.append(discover_hid)
    sessions.device_reset_callbacks.append(reset_hid)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_hid))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset_hid))
    discover_hid()


class HidEnabled(SwitchEntity):
    """A device-specific, default-off input permission."""

    _attr_has_entity_name = True
    _attr_translation_key = "hid_input"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-hid"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        return (
            self.sessions.data.get("hid_enabled", {}).get(self.key) is True
            and self.key not in self.sessions.hid.revoking
        )

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record or self.key in self.sessions.data.get("device_removals", {}):
            return False
        if self.is_on:
            return True  # Revocation remains available while the proxy is offline.
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    async def async_turn_on(self, **kwargs):
        if self.key in self.sessions.hid.revoking:
            raise BridgeError.translated("hid_disable_pending")
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record:
            raise BridgeError.translated("not_loaded")
        stream = self.sessions.device_streams.get(record["bridge_id"])
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        if (
            not isinstance(device, dict)
            or type(device.get("config_revision")) is not int
        ):
            raise BridgeError.translated("connection")
        features = device.get("enabled_features")
        if not isinstance(features, list):
            raise BridgeError.translated("connection")
        await self.sessions.device_registrations.configure(
            self.key,
            device["config_revision"],
            "battery" in features,
            device.get("reconnect_policy") == "auto",
            hid_enabled=True,
        )

    async def async_turn_off(self, **kwargs):
        self.sessions.hid.revoking.add(self.key)
        # Keep suppression in memory if saving the revocation fails.
        await self.sessions.device_registrations.queue_disable(
            self.key, False, False, hid=True
        )
        self.sessions.hid.revoking.discard(self.key)

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )
