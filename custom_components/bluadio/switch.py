"""Per-speaker Bluetooth keep-connected switch."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .api import BridgeError
from .binary_sensor import DeviceConnection
from .const import DOMAIN
from .registry import SPEAKER, change, device_subentry, group, speaker_device


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(sid):
        speaker = entry.data["speakers"].get(sid)
        if (
            not speaker
            or speaker.get("output_type")
            or speaker.get("deleting")
            or not (sub := group(entry, SPEAKER))
        ):
            return
        async_add_entities(
            [KeepConnected(sessions, sid)],
            config_subentry_id=sub.subentry_id,
        )

    sessions.add_switch = add
    for sid in entry.data["speakers"]:
        add(sid)
    added_hid = set()
    added_audio = set()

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
            if (
                key not in added_audio
                and isinstance(device, dict)
                and "audio_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "audio_input" in device["capabilities"]
            ):
                added_audio.add(key)
                async_add_entities(
                    [MicrophoneEnabled(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset_hid():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added_hid.intersection_update(
            key
            for key in added_hid
            if registry.async_get_entity_id("switch", DOMAIN, key + "-hid")
        )
        added_audio.intersection_update(
            key
            for key in added_audio
            if registry.async_get_entity_id("switch", DOMAIN, key + "-microphone")
        )

    sessions.device_callbacks.append(discover_hid)
    sessions.device_reset_callbacks.append(reset_hid)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_hid))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset_hid))
    discover_hid()


class MicrophoneEnabled(SwitchEntity):
    """Explicit device-specific permission; enabling never starts capture."""

    _attr_has_entity_name = True
    _attr_translation_key = "microphone"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-microphone"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        return (
            self.sessions.data.get("audio_input_enabled", {}).get(self.key) is True
            and self.key not in self.sessions.audio_input.revoking
        )

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record or self.key in self.sessions.data.get("device_removals", {}):
            return False
        if self.is_on:
            return True
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    async def async_turn_on(self, **kwargs):
        if self.key in self.sessions.audio_input.revoking:
            raise BridgeError("Microphone disable is pending. Restore the proxy.")
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        stream = (
            self.sessions.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        if (
            not isinstance(device, dict)
            or type(device.get("config_revision")) is not int
            or not isinstance(device.get("enabled_features"), list)
        ):
            raise BridgeError.translated("connection")
        await self.sessions.device_registrations.configure(
            self.key,
            device["config_revision"],
            "battery" in device["enabled_features"],
            device.get("reconnect_policy") == "auto",
            audio_input_enabled=True,
        )

    async def async_turn_off(self, **kwargs):
        await self.sessions.device_registrations.queue_disable(
            self.key, False, False, audio_input=True
        )

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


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


class KeepConnected(SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "keep_connected"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_unique_id = sid + "-keep-connected"
        self._attr_device_info = speaker_device(sessions, sid)

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.sid)

    @property
    def available(self):
        return bool(self.speaker and not self.speaker.get("deleting"))

    @property
    def is_on(self):
        return bool(self.speaker and self.speaker.get("keep_connected", True))

    async def async_added_to_hass(self):
        self.async_on_remove(
            self.sessions.entry.add_update_listener(self._entry_updated)
        )

    async def _entry_updated(self, hass, entry):
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def _set(self, enabled):
        speaker = self.speaker
        if not speaker or speaker.get("deleting"):
            return
        key = speaker["device_key"]
        async with self.sessions.locks[key]:
            current = self.speaker
            if (
                self.sessions.closed
                or self.sessions.entry.runtime_data is not self.sessions
                or not current
                or current.get("deleting")
            ):
                return
            if current.get("keep_connected", True) == enabled:
                if self.hass and self.entity_id and self.speaker is not None:
                    self.async_write_ha_state()
                return
            await change(self.sessions, self.sid, keep_connected=enabled)
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
