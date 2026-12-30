"""Choose the proxy of a speaker that is registered on more than one."""

from collections import Counter

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er

from .api import BridgeError
from .const import DOMAIN
from .registry import SPEAKER, change, group, speaker_device

AUTO = "auto"


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    shown = set()

    def refresh():
        """Match the entities to the routes. One proxy leaves nothing to choose."""
        entities = er.async_get(hass)
        for sid, speaker in entry.data["speakers"].items():
            if len(speaker["routes"]) < 2:
                if entity_id := entities.async_get_entity_id(
                    "select", DOMAIN, sid + "-proxy"
                ):
                    entities.async_remove(entity_id)
                shown.discard(sid)
            elif (
                sid not in shown
                and not speaker.get("deleting")
                and (sub := group(entry, SPEAKER))
            ):
                shown.add(sid)
                async_add_entities(
                    [ProxyChoice(sessions, sid, shown)],
                    config_subentry_id=sub.subentry_id,
                )

    sessions.refresh_selects = refresh
    refresh()


class ProxyChoice(SelectEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "proxy"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, sid, shown):
        self.sessions = sessions
        self.sid = sid
        self.shown = shown
        self._attr_unique_id = sid + "-proxy"
        self._attr_device_info = speaker_device(sessions, sid)

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.sid)

    @property
    def available(self):
        return bool(self.speaker and not self.speaker.get("deleting"))

    @property
    def names(self):
        """Option text by proxy. Equal names are told apart by the proxy's ID."""
        routes = self.speaker["routes"] if self.speaker else ()
        names = {bid: self.sessions.proxy_name(bid) for bid in routes}
        counts = Counter([AUTO, *names.values()])
        return {
            bid: name if counts[name] == 1 else f"{name} ({bid[:8]})"
            for bid, name in names.items()
        }

    @property
    def options(self):
        return [AUTO, *self.names.values()]

    @property
    def current_option(self):
        fixed = self.speaker.get("fixed") if self.speaker else None
        return self.names.get(fixed, AUTO)

    async def async_added_to_hass(self):
        self.shown.add(self.sid)  # A new entity ID removes and adds it again.
        self.async_on_remove(
            self.sessions.entry.add_update_listener(self._entry_updated)
        )
        # A proxy renamed in Home Assistant shows up with the next report.
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))

    async def async_will_remove_from_hass(self):
        self.shown.discard(self.sid)

    async def _entry_updated(self, hass, entry):
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def async_select_option(self, option):
        bid = next((b for b, name in self.names.items() if name == option), None)
        if not self.available:
            return
        key = self.speaker["device_key"]

        def refuse_busy():
            if key in self.sessions.owners or key in self.sessions.data["pending"]:
                raise BridgeError.translated("proxy_in_use")

        if self.speaker.get("fixed") != bid:
            refuse_busy()  # Pairing holds the lock for up to a minute.
        async with self.sessions.locks[key]:
            current = self.speaker
            if (
                self.sessions.closed
                or not current
                or current.get("deleting")
                or (bid and bid not in current["routes"])
            ):
                raise BridgeError.translated("proxy_changed")
            if current.get("fixed") == bid:
                return
            refuse_busy()
            await change(self.sessions, self.sid, fixed=bid)
