"""One player for each approved speaker, independent of the current route."""

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerState,
    async_process_play_media_url,
)
from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.network import get_url
from yarl import URL

from .api import BridgeError
from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(key):
        speaker = entry.data["speakers"][key]
        if speaker.get("deleting") or speaker["subentry_id"] not in entry.subentries:
            return  # Deleted while this platform was being set up.
        async_add_entities(
            [Player(key, sessions)],
            config_subentry_id=speaker["subentry_id"],
        )

    sessions.add = add
    for key in entry.data["speakers"]:
        add(key)


class Player(MediaPlayerEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = (
        Feature.PLAY_MEDIA
        | Feature.BROWSE_MEDIA  # The media page only offers players with this.
        | Feature.PLAY
        | Feature.PAUSE
        | Feature.STOP
        | Feature.VOLUME_SET
        | Feature.VOLUME_MUTE
    )
    _attr_volume_level = 0.25
    _attr_is_volume_muted = False

    def __init__(self, key, sessions):
        self.sessions = sessions
        self._attr_unique_id = key
        self.key = self.speaker["device_key"]
        self._attr_volume_level, self._attr_is_volume_muted = sessions.levels.get(
            key, [0.25, False]
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)}, name=self.speaker["name"]
        )

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.unique_id, {})

    async def async_added_to_hass(self):
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self._refresh_state))

    def _refresh_state(self):
        self.async_write_ha_state()
        state = self.state
        if state is not None and self.key in self.sessions.owners:
            history = self.sessions.data.setdefault("last_played", {})
            owner = self.sessions.owners[self.key]
            changed = False
            if (
                state == MediaPlayerState.PLAYING
                and owner["purpose"] == "playback"
                and owner.get("route_id")
            ):
                route = [owner["bridge_id"], owner["route_id"]]
                if history.get(self.unique_id) != route:
                    history[self.unique_id] = route
                    changed = True
            levels = [self.volume_level, self.is_volume_muted]
            if changed or levels != self.sessions.levels.get(self.unique_id):
                self.sessions.levels[self.unique_id] = levels
                self.sessions.entry.async_create_background_task(
                    self.hass, self.sessions.save(), "Bluadio levels"
                )

    def route(self):
        owner = self.sessions.owners.get(self.key)
        fixed = owner["bridge_id"] if owner else self.speaker.get("fixed")
        if self.speaker.get("deleting"):
            return None
        eligible = {}
        for bid, route in self.speaker.get("routes", {}).items():
            b = self.sessions.bridges.get(bid)
            if (
                fixed
                and fixed != bid
                or not b
                or bid in self.sessions.removing
                or not b.last_update_success
                or b.data.get("maintenance", True)
            ):
                continue
            for s in b.data["speakers"]:
                if (
                    s["route_id"] == route
                    and s["speaker_id"] == self.unique_id
                    and s["device_key"] == self.key
                    and s["bond_state"] == "paired"
                    and any(
                        a.get("powered", a.get("available", False))
                        and a.get("available", True)
                        and a["adapter_id"] == s["adapter_id"]
                        and (
                            owner
                            or self.unique_id in a.get("active_speaker_ids", [])
                            or len(a.get("active_speaker_ids", []))
                            < a.get("capacity", 1)
                        )
                        for a in b.data["adapters"]
                    )
                ):
                    eligible[bid] = s
                    break
        if not eligible:
            return None
        if len(eligible) == 1:
            return next(iter(eligible.items()))

        history = self.sessions.data.get("last_played", {}).get(self.unique_id)
        now = self.sessions.hass.loop.time()
        signals = {}
        for bid, speaker in eligible.items():
            bridge = self.sessions.bridges[bid]
            for c in bridge.data.get("candidates", []):
                if not isinstance(c, dict):
                    continue
                strength = c.get("rssi")
                ttl = c.get("expires_in_s")
                if (
                    c.get("capability") == "a2dp_sink"
                    and c.get("device_key") == self.key
                    and c.get("adapter_id") == speaker["adapter_id"]
                    and type(ttl) in (int, float)
                    and ttl > now - bridge.observed_at
                    and type(strength) is int
                    and -127 <= strength <= 20
                ):
                    signals[bid] = max(strength, signals.get(bid, -128))

        def priority(bid):
            return (
                bid != self.speaker.get("preferred"),
                history != [bid, eligible[bid]["route_id"]],
                -signals.get(bid, -128),
                bid,
            )

        bid = min(eligible, key=priority)
        return bid, eligible[bid]

    @property
    def available(self):
        return bool(self.route() or self.key in self.sessions.owners)

    @property
    def extra_state_attributes(self):
        """The connection belongs to a session, so it is state, not a setting."""
        owner = self.sessions.owners.get(self.key)
        return {
            "proxy": self.sessions.proxy_name(owner["bridge_id"]) if owner else None
        }

    @property
    def state(self):
        owner = self.sessions.owners.get(self.key)
        if not owner:
            return MediaPlayerState.IDLE
        if not (route := self.route()) or self.key in self.sessions.uncertain:
            return None
        state = route[1]
        if not all(
            state[k] == owner.get(k) for k in ("lease_id", "generation", "command_seq")
        ):
            return None
        self._attr_volume_level = state["volume"]
        self._attr_is_volume_muted = state["muted"]
        return MediaPlayerState(state["playback"])

    async def async_browse_media(self, media_content_type=None, media_content_id=None):
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )

    async def async_play_media(self, media_type, media_id, **kwargs):
        if source := media_source.is_media_source_id(media_id):
            media_id = (
                await media_source.async_resolve_media(
                    self.hass, media_id, self.entity_id
                )
            ).url
        url = async_process_play_media_url(self.hass, media_id)
        parsed = URL(url)
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.host
            or parsed.user is not None
        ):
            raise BridgeError.translated("media_url")
        # Proxies only fetch from Home Assistant and would end silently.
        if source and parsed.origin() != URL(get_url(self.hass)).origin():
            raise BridgeError.translated("external_media")
        async with self.sessions.locks[self.key]:
            await self.sessions.reconcile(self.key)
            if not (route := self.route()):
                raise BridgeError.translated("route")
            bid, state = route
            if self.key not in self.sessions.owners:
                await self.sessions.acquire(
                    self.key,
                    self.unique_id,
                    bid,
                    state["adapter_id"],
                    state["route_id"],
                )
            await self.sessions.command(
                self.key,
                "play_url",
                {
                    "url": url,
                    "volume": self.volume_level,
                    "muted": self.is_volume_muted,
                },
            )

    async def control(self, command, **args):
        async with self.sessions.locks[self.key]:
            if self.key in self.sessions.owners:
                await self.sessions.command(self.key, command, args)
            elif command == "volume_set":
                self._attr_volume_level = args["volume"]
            elif command == "mute_set":
                self._attr_is_volume_muted = args["muted"]
            else:
                raise BridgeError.translated("resume")
            if self.key not in self.sessions.owners:
                self.sessions.levels[self.unique_id] = [
                    self.volume_level,
                    self.is_volume_muted,
                ]
                await self.sessions.save()
            self.async_write_ha_state()

    async def async_set_volume_level(self, volume):
        await self.control("volume_set", volume=volume)

    async def async_mute_volume(self, mute):
        await self.control("mute_set", muted=mute)

    async def async_media_pause(self):
        await self.control("pause")

    async def async_media_play(self):
        await self.control("resume")

    async def async_media_stop(self):
        async with self.sessions.locks[self.key]:
            await self.sessions.release(self.key)
            self.async_write_ha_state()
