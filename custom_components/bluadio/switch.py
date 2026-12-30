"""Per-speaker Bluetooth keep-connected switch."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .registry import SPEAKER, group, save_speaker, synchronize


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(sid):
        speaker = entry.data["speakers"].get(sid)
        if not speaker or speaker.get("deleting") or not (sub := group(entry, SPEAKER)):
            return
        async_add_entities(
            [KeepConnected(sessions, sid)],
            config_subentry_id=sub.subentry_id,
        )

    sessions.add_switch = add
    for sid in entry.data["speakers"]:
        add(sid)


class KeepConnected(SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "keep_connected"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        speaker = sessions.entry.data["speakers"][sid]
        self._attr_unique_id = sid + "-keep-connected"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sid)},
            name=speaker["name"],
        )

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
            save_speaker(
                self.sessions,
                self.sid,
                dict(
                    current,
                    keep_connected=enabled,
                    revision=current["revision"] + 1,
                    rename_pending=dict(current["routes"]),
                ),
            )
            await synchronize(self.sessions, self.sid)
            for bid in current["routes"]:
                bridge = self.sessions.bridges.get(bid)
                if bridge and bridge.last_update_success:
                    await bridge.async_refresh()
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
