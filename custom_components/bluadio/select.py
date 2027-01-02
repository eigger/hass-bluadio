"""Choose a speaker's preferred output format, and its proxy if it has several."""

import re
from collections import Counter

from homeassistant.components.select import SelectEntity
from homeassistant.const import MAX_LENGTH_STATE_STATE, EntityCategory
from homeassistant.helpers import entity_registry as er

from .api import BridgeError
from .const import DOMAIN
from .registry import AUDIO, change, default_name, group, save_speaker, speaker_device

AUTO = "auto"
CODECS = ("quality", "ldac", "aptx_hd", "aptx", "aac", "sbc_xq", "sbc")
RATES = ("44100", "48000", "88200", "96000", "192000")
FORMATS = {
    "": "",
    "/S16LE": " · 16-bit PCM",
    "/S24LE": " · 24-bit PCM (3 B)",
    "/S24_32LE": " · 24-bit PCM (4 B)",
    "/S32LE": " · 32-bit PCM",
    "/F32LE": " · 32-bit float",
}
WIRED = {
    rate + suffix: f"{int(rate) / 1000:g} kHz{label}"
    for rate in RATES
    for suffix, label in FORMATS.items()
}


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    shown = set()
    outputs = set()

    def refresh():
        """Match the entities to the routes. One proxy leaves nothing to choose."""
        entities = er.async_get(hass)
        for sid, speaker in entry.data["speakers"].items():
            if (
                sid not in outputs
                and not speaker.get("deleting")
                and (sub := group(entry, AUDIO))
            ):
                outputs.add(sid)
                async_add_entities(
                    [OutputChoice(sessions, sid, outputs)],
                    config_subentry_id=sub.subentry_id,
                )
            if len(speaker["routes"]) < 2:
                if entity_id := entities.async_get_entity_id(
                    "select", DOMAIN, sid + "-proxy"
                ):
                    entities.async_remove(entity_id)
                shown.discard(sid)
            elif (
                sid not in shown
                and not speaker.get("deleting")
                and (sub := group(entry, AUDIO))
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
        names = {
            bid: self.sessions.proxy_name(bid, include_adapters=True) for bid in routes
        }
        counts = Counter([AUTO, *names.values()])
        defaults = Counter(default_name(bid) for bid in routes)
        # Reserve historical labels so an automation cannot silently switch
        # proxies after an adapter appears or a second proxy is renamed.
        reserved = {AUTO, *names.values(), *defaults}
        options = {}
        for bid, name in names.items():
            base = name.partition(" - ")[0]
            # A removed route may still be referenced by old automations.
            foreign_label = base != default_name(bid) and (
                base in defaults or re.fullmatch(r"Bluadio [0-9a-fA-F]{8}", base)
            )
            if foreign_label:
                name = f"[{bid[:8]}] {name}"
                if name not in reserved and len(name) <= MAX_LENGTH_STATE_STATE:
                    options[bid] = name
                    reserved.add(name)
                    continue
            if (
                not foreign_label
                and counts[name] == 1
                and len(name) <= MAX_LENGTH_STATE_STATE
            ):
                options[bid] = name
                continue
            # Include a stable identifier even when truncation is necessary.
            ident = bid[:8]
            if defaults[default_name(bid)] > 1:
                ident = bid
            suffix = f" ({ident})"
            index = 1
            while (
                label := name[: MAX_LENGTH_STATE_STATE - len(suffix)] + suffix
            ) in reserved:
                index += 1
                suffix = f" ({ident}-{index})"
            options[bid] = label
            reserved.add(label)
        return options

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

    async def async_handle_select_option(self, option):
        """Accept an unambiguous old default name from existing automations."""
        names = self.names
        if option != AUTO and option not in names.values():
            if any(
                self.sessions.proxy_name(bid, include_adapters=True) == option
                for bid in names
            ):
                raise BridgeError.translated("proxy_changed")
            matches = [
                name
                for bid, name in names.items()
                if default_name(bid) == option
                and name.startswith(option + " - ")
                and self.sessions.proxy_name(bid) == option
            ]
            if len(matches) == 1:
                option = matches[0]
        await super().async_handle_select_option(option)

    async def async_select_option(self, option):
        bid = next((b for b, name in self.names.items() if name == option), None)
        if not self.available:
            return
        if bid is None and option != AUTO:
            raise BridgeError.translated("proxy_changed")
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


class OutputChoice(SelectEntity):
    """The codec or wired format to request from the next playback on."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, sid, shown):
        self.sessions = sessions
        self.sid = sid
        self.shown = shown
        self.reported = {}
        self.wired = bool(self.speaker.get("output_type"))
        self._attr_translation_key = "wired_format" if self.wired else "codec"
        self._attr_unique_id = sid + "-output-preference"
        self._attr_device_info = speaker_device(sessions, sid)

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.sid)

    @property
    def available(self):
        return bool(self.speaker and not self.speaker.get("deleting"))

    def remember(self):
        """Keep the last report, because a disconnected speaker reports nothing."""
        for bid, rid in self.speaker["routes"].items() if self.speaker else ():
            bridge = self.sessions.bridges.get(bid)
            if not bridge or not bridge.last_update_success:
                continue
            for state in bridge.data["speakers"]:
                if state["speaker_id"] != self.sid or state["route_id"] != rid:
                    continue
                if state.get("output_preferences") != 1:
                    self.reported.pop((bid, rid), None)
                elif isinstance(found := state.get("output_options"), list) and found:
                    self.reported[bid, rid] = {x for x in found if isinstance(x, str)}

    @property
    def names(self):
        """Option text by stored value. The stored value is always listed."""
        speaker = self.speaker or {"routes": {}}
        known = {speaker.get("output_preference", AUTO)}
        for bid, rid in speaker["routes"].items():
            if speaker.get("fixed") in (None, bid):
                known |= self.reported.get((bid, rid), set())
        labels = WIRED if self.wired else {codec: codec for codec in CODECS}
        return {AUTO: AUTO} | {k: v for k, v in labels.items() if k in known}

    @property
    def options(self):
        return list(self.names.values())

    @property
    def current_option(self):
        if not self.speaker:
            return None
        return self.names.get(self.speaker.get("output_preference", AUTO))

    def _refresh(self):
        self.remember()
        self.async_write_ha_state()

    async def async_added_to_hass(self):
        self.shown.add(self.sid)  # A new entity ID removes and adds it again.
        self.remember()
        self.async_on_remove(
            self.sessions.entry.add_update_listener(self._entry_updated)
        )
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self._refresh))

    async def async_will_remove_from_hass(self):
        self.shown.discard(self.sid)

    async def _entry_updated(self, hass, entry):
        if self.hass and self.entity_id and self.speaker is not None:
            self._refresh()

    async def async_select_option(self, option):
        value = next((k for k, name in self.names.items() if name == option), None)
        speaker = self.speaker
        if value is None or not speaker or speaker.get("deleting"):
            return
        if speaker["device_key"] in self.sessions.data["pending"]:
            # Pairing holds the lock for up to a minute.
            raise BridgeError.translated("output_pairing")
        async with self.sessions.locks[speaker["device_key"]]:
            current = self.speaker
            if self.sessions.closed or not current or current.get("deleting"):
                raise BridgeError.translated("proxy_changed")
            # Only Home Assistant stores it. The proxy gets it with each playback.
            if current.get("output_preference", AUTO) != value:
                save_speaker(
                    self.sessions, self.sid, {**current, "output_preference": value}
                )
