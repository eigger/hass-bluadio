"""Connection of each proxy, and of each speaker's Bluetooth."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .registry import PROXY, SPEAKER, group, speaker_device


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
