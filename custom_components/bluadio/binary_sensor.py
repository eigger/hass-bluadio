"""Connection of each proxy, and of each speaker's Bluetooth."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .hid import detail_events_allowed
from .registry import (
    AUDIO,
    INPUT,
    PROXY,
    SPEAKER,
    device_subentry,
    group,
    speaker_device,
)
from .volume import physical_volume_state, volume_observation_allowed


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(sid):
        speaker = entry.data["speakers"].get(sid)
        if (
            not speaker
            or speaker.get("output_type")
            or speaker.get("deleting")
            or not (sub := group(entry, AUDIO))
        ):
            return
        async_add_entities(
            [Connection(sessions, sid)], config_subentry_id=sub.subentry_id
        )

    def add_proxy(bid):
        if sub := group(entry, PROXY):
            async_add_entities(
                [Status(sessions.bridges[bid])], config_subentry_id=sub.subentry_id
            )

    sessions.adders[SPEAKER].append(add)
    sessions.adders[PROXY].append(add_proxy)
    for sid in entry.data["speakers"]:
        add(sid)
    for bid in sessions.bridges:
        add_proxy(bid)

    added_devices = set()
    added_mutes = set()
    added_captures = set()

    def discover_devices():
        for key in sessions.data.get("bluetooth_devices", {}):
            if key not in added_devices:
                added_devices.add(key)
                target = device_subentry(
                    sessions, sessions.data["bluetooth_devices"][key]
                )
                async_add_entities(
                    [DeviceConnection(sessions, key)], config_subentry_id=target
                )
            report = physical_volume_state(sessions, key)
            if key not in added_mutes and report and type(report.get("muted")) is bool:
                added_mutes.add(key)
                target = device_subentry(
                    sessions, sessions.data["bluetooth_devices"][key]
                )
                async_add_entities(
                    [PhysicalMute(sessions, key)], config_subentry_id=target
                )
            record = sessions.data["bluetooth_devices"][key]
            stream = sessions.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                key not in added_captures
                and record.get("group") != INPUT
                and isinstance(device, dict)
                and "audio_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "audio_input" in device["capabilities"]
            ):
                added_captures.add(key)
                async_add_entities(
                    [MicrophoneCapturing(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset_devices():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added_devices.intersection_update(
            key
            for key in added_devices
            if registry.async_get_entity_id(
                "binary_sensor", DOMAIN, key + "-device-connection"
            )
        )
        added_mutes.intersection_update(
            key
            for key in added_mutes
            if registry.async_get_entity_id(
                "binary_sensor", DOMAIN, key + "-physical-mute"
            )
        )
        added_captures.intersection_update(
            key
            for key in added_captures
            if registry.async_get_entity_id(
                "binary_sensor", DOMAIN, key + "-microphone-capturing"
            )
        )

    sessions.device_callbacks.append(discover_devices)
    sessions.device_reset_callbacks.append(reset_devices)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_devices))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset_devices))
    discover_devices()


class MicrophoneCapturing(BinarySensorEntity):
    """Actual capture only after the proxy reports the source has opened."""

    _attr_has_entity_name = True
    _attr_translation_key = "microphone_capturing"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-microphone-capturing"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        stream = (
            self.sessions.device_streams.get(record["bridge_id"]) if record else None
        )
        if not stream or not stream.available or not stream.supported():
            return None
        return stream.capture_states.get(record["device_id"], (None, None))[0]

    @property
    def available(self):
        return self.is_on is not None

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


class PhysicalMute(BinarySensorEntity):
    """Report physical mute separately from HA's playback gain."""

    _attr_has_entity_name = True
    _attr_translation_key = "physical_mute"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-physical-mute"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    _last_value = None

    @property
    def is_on(self):
        report = physical_volume_state(self.sessions, self.key)
        muted = report.get("muted") if report else None
        if type(muted) is bool:
            self._last_value = muted
        elif not volume_observation_allowed(self.sessions, self.key):
            self._last_value = None
        return self._last_value

    @property
    def available(self):
        return self.is_on is not None

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


class Status(BinarySensorEntity):
    """Always available, because an unreachable proxy is what it reports."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, bridge):
        self.bridge = bridge
        self._attr_unique_id = bridge.bridge_id + "-status"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bridge.bridge_id)})

    @property
    def is_on(self):
        return self.bridge.last_update_success

    async def async_added_to_hass(self):
        self.async_on_remove(self.bridge.async_add_listener(self.async_write_ha_state))


class Connection(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "bluetooth"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_unique_id = sid + "-bluetooth"
        self._attr_device_info = speaker_device(sessions, sid)

    def links(self):
        """Connected or not by proxy. None while that proxy does not answer."""
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        links = {}
        for bid, rid in speaker.get("routes", {}).items():
            bridge = self.sessions.bridges.get(bid)
            if not bridge or not bridge.last_update_success:
                links[bid] = None
                continue
            links[bid] = any(
                s["speaker_id"] == self.sid
                and s["route_id"] == rid
                and s["connection"] == "connected"
                for s in bridge.data["speakers"]
            )
        return links

    @property
    def available(self):
        return any(link is not None for link in self.links().values())

    @property
    def is_on(self):
        links = self.links().values()
        if any(links):
            return True
        # A proxy that does not answer may still hold the connection.
        return None if None in links else False

    @property
    def extra_state_attributes(self):
        names = [self.sessions.proxy_name(b) for b, on in self.links().items() if on]
        return {"proxy": ", ".join(names) or None}

    async def async_added_to_hass(self):
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))


class DeviceConnection(BinarySensorEntity):
    """Report a registered device's connection without changing its link."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False
    _attr_translation_key = "bluetooth_device_connection"

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        record = sessions.data["bluetooth_devices"][key]
        self._attr_unique_id = key + "-device-connection"
        sid = record.get("speaker_id")
        speaker = sessions.entry.data.get("speakers", {}).get(sid, {})
        if speaker.get("device_key") == record["device_key"] and record[
            "bridge_id"
        ] in speaker.get("routes", {}):
            self._attr_device_info = speaker_device(sessions, sid)
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, "bluetooth:" + key)},
                name=record.get("name") or "Bluetooth device",
                model="Bluetooth device",
            )

    def device_state(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record:
            return None
        stream = self.sessions.device_streams.get(record["bridge_id"])
        if not stream or not stream.available or not stream.supported():
            return None
        return stream.devices.get(record["device_id"])

    @property
    def available(self):
        return self.device_state() is not None

    @property
    def is_on(self):
        device = self.device_state()
        value = device.get("connected") if device else None
        return value if type(value) is bool else None

    @property
    def extra_state_attributes(self):
        device = self.device_state() or {}
        hid = device.get("hid") if isinstance(device.get("hid"), dict) else {}
        return {
            "reconnect_policy": device.get("reconnect_policy")
            if device.get("reconnect_policy") in ("auto", "off")
            else None,
            "reconnect_state": device.get("reconnect_state")
            if device.get("reconnect_state")
            in ("idle", "scheduled", "deferred_busy", "paused_flapping")
            else None,
            "hid_state": hid.get("state")
            if hid.get("state")
            in ("connected", "disabled", "unavailable", "permission_denied")
            else None,
            "hid_permission": hid.get("permission_state")
            if hid.get("state") != "disabled"
            and hid.get("permission_state") in ("ok", "permission_denied")
            else None,
            "hid_detail_events_blocked": not detail_events_allowed(self.hass),
            "media_button_mode": self.sessions.data.get("avrcp_modes", {}).get(
                self.key, "off"
            ),
            "media_button_attribution": device.get("input_attribution"),
            "media_button_reason": device.get("input_attribution_reason"),
            "cleanup_pending": self.key in self.sessions.data.get("device_disable", {}),
            "removal_pending": self.key
            in self.sessions.data.get("device_removals", {}),
            "action_pending": self.key in self.sessions.data.get("device_actions", {}),
            "cleanup_error": self.sessions.data.get("device_disable", {})
            .get(self.key, {})
            .get("rejected"),
            "removal_error": self.sessions.data.get("device_removals", {})
            .get(self.key, {})
            .get("rejected"),
        }

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )
