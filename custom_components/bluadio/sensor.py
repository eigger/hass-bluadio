"""Diagnostics from the services' own reports. Nothing here sends a request."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .registry import PROXY, SPEAKER, group, proxy_label, speaker_device

ERRORS = (
    "adapter_unavailable",
    "bond_missing",
    "disconnected",
    "lease_expired",
    "media_unauthorized",
    "origin_denied",
    "playback_failed",
    "sink_missing",
    "timeout",
    "unsupported_media",
    "unsupported_profile",
)


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add_speaker(sid):
        speaker = entry.data["speakers"].get(sid)
        if speaker and not speaker.get("deleting") and (sub := group(entry, SPEAKER)):
            async_add_entities(
                [LastError(sessions, sid)], config_subentry_id=sub.subentry_id
            )

    def add_proxy(bid):
        if sub := group(entry, PROXY):
            async_add_entities(
                [kind(sessions, bid) for kind in (Address, Adapter, ActiveSpeaker)],
                config_subentry_id=sub.subentry_id,
            )

    sessions.adders[SPEAKER].append(add_speaker)
    sessions.adders[PROXY].append(add_proxy)
    for sid in entry.data["speakers"]:
        add_speaker(sid)
    for bid in sessions.bridges:
        add_proxy(bid)


class ProxySensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, bid):
        self.sessions = sessions
        self.bridge = sessions.bridges[bid]
        self._attr_unique_id = f"{bid}-{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bid)})

    @property
    def available(self):
        return self.bridge.last_update_success

    async def async_added_to_hass(self):
        self.async_on_remove(self.bridge.async_add_listener(self.async_write_ha_state))


class Address(ProxySensor):
    """The registered address. It helps most while the proxy does not answer."""

    _attr_translation_key = "address"
    available = True

    @property
    def native_value(self):
        return proxy_label(self.bridge.client.base)


def adapter_state(adapter):
    if adapter.get("available"):
        return "ok"
    off = adapter.get("error_code") == "powered_off"
    return "powered_off" if off else "unavailable"


class Adapter(ProxySensor):
    _attr_translation_key = "adapter"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, sessions, bid):
        super().__init__(sessions, bid)
        self._attr_options = ["ok", "powered_off", "unavailable"]

    @property
    def native_value(self):
        """One usable adapter is enough to play."""
        states = {
            adapter_state(a)
            for a in self.bridge.data["adapters"]
            if not a.get("output_type")
        }
        return next((s for s in self._attr_options if s in states), "unavailable")

    @property
    def extra_state_attributes(self):
        if not self.available:
            return None
        return {
            "adapters": [
                {
                    "name": a.get("name"),
                    "transport": a.get("transport"),
                    "state": adapter_state(a),
                }
                for a in self.bridge.data["adapters"]
                if not a.get("output_type")
            ]
        }


class ActiveSpeaker(ProxySensor):
    """Who holds the adapter. Explains why another speaker is refused as busy."""

    _attr_translation_key = "active"

    @property
    def native_value(self):
        speakers = self.sessions.entry.data["speakers"]
        names = [
            speakers[sid]["name"] if sid in speakers else sid[:8]
            for a in self.bridge.data["adapters"]
            for sid in a.get("active_speaker_ids", [])
        ]
        return ", ".join(names)[:255] or "none"


class LastError(SensorEntity):
    """The service keeps the reason until the speaker plays again."""

    _attr_has_entity_name = True
    _attr_translation_key = "error"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_unique_id = sid + "-error"
        self._attr_options = ["none", *ERRORS, "other"]
        self._attr_device_info = speaker_device(sessions, sid)

    def reports(self):
        """Each answering proxy's error code for this speaker."""
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        found = {}
        for bid, rid in speaker.get("routes", {}).items():
            bridge = self.sessions.bridges.get(bid)
            if bridge and bridge.last_update_success:
                for s in bridge.data["speakers"]:
                    if s["speaker_id"] == self.sid and s["route_id"] == rid:
                        found[bid] = s.get("error_code")
        return found

    def latest(self):
        """The proxy tried last decides. Otherwise any that has an error."""
        reports = self.reports()
        tried = self.sessions.data.get("last_tried", {}).get(self.sid)
        if tried in reports:
            return tried, reports[tried]
        return next(((b, code) for b, code in reports.items() if code), (None, None))

    @property
    def available(self):
        return bool(self.reports())

    @property
    def native_value(self):
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        tried = self.sessions.data.get("last_tried", {}).get(self.sid)
        if tried in speaker.get("routes", {}) and tried not in self.reports():
            return None  # Only that proxy knows how the last attempt ended.
        _, code = self.latest()
        return "none" if not code else code if code in ERRORS else "other"

    @property
    def extra_state_attributes(self):
        bid, code = self.latest() if self.native_value else (None, None)
        return {
            "code": code or None,
            "proxy": self.sessions.proxy_name(bid) if code else None,
        }

    async def async_added_to_hass(self):
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))
