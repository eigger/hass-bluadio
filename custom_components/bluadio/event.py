"""Device media-button events, delivered only after source verification."""

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.components.logbook import async_log_entry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import slugify

from .avrcp import COMMANDS
from .binary_sensor import DeviceConnection
from .const import DOMAIN
from .hid import HID_ACTIONS, HID_EVENT, detail_events_allowed
from .registry import device_subentry


def migrate_input_id(hass, key):
    """Rename only the former default ID, leaving custom IDs and collisions alone."""
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("event", DOMAIN, key + "-hid")
    if (
        not old
        or not (item := registry.async_get(old))
        or item.name
        or not item.device_id
    ):
        return
    device = dr.async_get(hass).async_get(item.device_id)
    if not device or not (name := device.name_by_user or device.name):
        return
    prefix = "event." + slugify(name) + "_"
    if old not in {
        prefix + slugify(label) for label in ("Approved input", "승인된 입력")
    }:
        return
    new = prefix + "input_event"
    if not registry.async_get(new) and not hass.states.get(new):
        registry.async_update_entity(old, new_entity_id=new)


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    added = set()
    added_hid = set()
    for key in sessions.data.get("bluetooth_devices", {}):
        migrate_input_id(hass, key)

    def discover():
        for key, record in sessions.data.get("bluetooth_devices", {}).items():
            stream = sessions.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                key not in added
                and isinstance(device, dict)
                and "avrcp" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "avrcp" in device["capabilities"]
                and isinstance(device.get("enabled_features"), list)
                and "avrcp" in device["enabled_features"]
                and sessions.data.get("avrcp_modes", {}).get(key)
                in ("event", "control")
            ):
                added.add(key)
                async_add_entities(
                    [MediaButtons(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )
            if (
                key not in added_hid
                and isinstance(device, dict)
                and "hid_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "hid_input" in device["capabilities"]
                and isinstance(device.get("enabled_features"), list)
                and "hid_input" in device["enabled_features"]
                and sessions.data.get("hid_enabled", {}).get(key) is True
            ):
                added_hid.add(key)
                async_add_entities(
                    [HidEvents(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added.intersection_update(
            key
            for key in added
            if registry.async_get_entity_id("event", DOMAIN, key + "-avrcp")
        )
        added_hid.intersection_update(
            key
            for key in added_hid
            if registry.async_get_entity_id("event", DOMAIN, key + "-hid")
        )

    sessions.device_callbacks.append(discover)
    sessions.device_reset_callbacks.append(reset)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset))
    discover()


class MediaButtons(EventEntity):
    """One event entity per approved device, with no input replay."""

    _attr_has_entity_name = True
    _attr_translation_key = "media_buttons"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self._attr_event_types = list(COMMANDS)
        self.key = key
        self._attr_unique_id = key + "-avrcp"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record or self.sessions.data.get("avrcp_modes", {}).get(
            self.key
        ) not in ("event", "control"):
            return False
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    def emit(self, command):
        self._trigger_event(command)
        self.async_write_ha_state()

    async def async_added_to_hass(self):
        self.sessions.avrcp.listeners[self.key] = self.emit
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(self._remove_listener)

    def _remove_listener(self):
        if self.sessions.avrcp.listeners.get(self.key) == self.emit:
            self.sessions.avrcp.listeners.pop(self.key, None)
        self.sessions.device_callbacks.remove(self.async_write_ha_state)


class HidEvents(EventEntity):
    """Expose only controls approved both locally and on the current connection."""

    _attr_has_entity_name = True
    _attr_translation_key = "hid_events"
    suggested_object_id = "input_event"
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"event_type", "control", "value"})

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-hid"
        self._attr_event_types = list(HID_ACTIONS)
        self._details = {}
        self._detail_epoch = None
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if (
            not record
            or self.key in self.sessions.hid.revoking
            or self.key in self.sessions.data.get("device_disable", {})
            or self.key in self.sessions.data.get("device_removals", {})
            or self.sessions.data.get("hid_enabled", {}).get(self.key) is not True
        ):
            return False
        stream = self.sessions.device_streams.get(record["bridge_id"])
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        status = device.get("hid") if isinstance(device, dict) else None
        return bool(
            isinstance(status, dict)
            and status.get("state") == "connected"
            and device.get("connected") is True
            and "hid_input" in stream.bridge.data.get("capabilities", [])
            and isinstance(device.get("capabilities"), list)
            and "hid_input" in device["capabilities"]
            and isinstance(device.get("enabled_features"), list)
            and "hid_input" in device["enabled_features"]
        )

    @property
    def extra_restore_state_data(self):
        # Do not restore event details. HA can still snapshot the current state.
        return None

    async def async_get_last_event_data(self):
        return None

    def _visible_epoch(self, control):
        data = self.sessions.data
        record = data.get("bluetooth_devices", {}).get(self.key, {})
        stream = self.sessions.device_streams.get(record.get("bridge_id"))
        device = stream.devices.get(record.get("device_id")) if stream else None
        if (
            not isinstance(device, dict)
            or control not in data.get("hid_controls", {}).get(self.key, [])
            or not isinstance(device.get("input_allowlist"), list)
            or control not in device["input_allowlist"]
        ):
            return None
        return device.get("connection_epoch")

    @property
    def extra_state_attributes(self):
        return self._details

    def _refresh(self):
        if self._details and (
            not self.available
            or self._detail_epoch != self._visible_epoch(self._details["control"])
        ):
            self._details = {}
        self.async_write_ha_state()

    def emit(self, action, control, value):
        self._details = {}
        self._detail_epoch = self._visible_epoch(control)
        if self._detail_epoch:
            self._details = {"control": control}
            if value is not None:
                self._details["value"] = value
        self._trigger_event(action)
        self.async_write_ha_state()
        if (
            self._detail_epoch
            and action == "press"
            and control.startswith(("key_", "btn_"))
        ):
            label = self._labels.get(
                f"component.bluadio.selector.hid_control.options.{control}", control
            )
            message = (
                f"{label} 누름"
                if self.hass.config.language == "ko"
                else f"pressed {label}"
            )
            async_log_entry(
                self.hass,
                self.hass.states.get(self.entity_id).name,
                message,
                DOMAIN,
                self.entity_id,
            )
        if detail_events_allowed(self.hass):
            self.hass.bus.async_fire(
                HID_EVENT,
                {
                    "entity_id": self.entity_id,
                    "action": action,
                    "control": control,
                    "value": value,
                },
            )

    async def async_added_to_hass(self):
        self._labels = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        self.sessions.hid.listeners[self.key] = self.emit
        self.sessions.device_callbacks.append(self._refresh)
        self.async_on_remove(self._remove_listener)

    def _remove_listener(self):
        if self.sessions.hid.listeners.get(self.key) == self.emit:
            self.sessions.hid.listeners.pop(self.key, None)
        self.sessions.device_callbacks.remove(self._refresh)
