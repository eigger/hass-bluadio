"""One player for each approved speaker, independent of the current route."""

import asyncio
import logging
import math
import random
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerState,
    async_process_play_media_url,
)
from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
from homeassistant.components.media_player.browse_media import SearchMedia
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.network import get_url
from homeassistant.util import dt as dt_util
from yarl import URL

from .announcement import announcement_args
from .api import BridgeError
from .registry import AUDIO, group, speaker_device

_LOGGER = logging.getLogger(__name__)


@dataclass
class Playlist:
    """Keep the current session when HA rebuilds a deleted group."""

    items: list = field(default_factory=list, repr=False)
    index: int = 0
    next_items: int = 0
    intent: int = 0
    play: tuple | None = None
    receipt: str | None = None
    accepted_at: float = 0.0
    repeat: str = "off"
    shuffle: bool = False
    sound_mode: str = "Flat"


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(key):
        speaker = entry.data["speakers"][key]
        if speaker.get("deleting") or not (sub := group(entry, AUDIO)):
            return  # Deleted while this platform was being set up.
        async_add_entities(
            [Player(key, sessions)],
            config_subentry_id=sub.subentry_id,
        )

    sessions.add = add
    for key in entry.data["speakers"]:
        add(key)


class Player(MediaPlayerEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    _base_features = (
        Feature.PLAY_MEDIA
        | Feature.BROWSE_MEDIA  # The media page only offers players with this.
        | Feature.PLAY
        | Feature.PAUSE
        | Feature.STOP
        | Feature.VOLUME_SET
        | Feature.VOLUME_MUTE
        | Feature.VOLUME_STEP
        | Feature.SEARCH_MEDIA
        | Feature.PREVIOUS_TRACK
        | Feature.NEXT_TRACK
        | Feature.CLEAR_PLAYLIST
    )
    _attr_volume_step = 0.05
    _attr_volume_level = 0.25
    _attr_is_volume_muted = False

    def __init__(self, key, sessions):
        self._attr_sound_mode_list = ["Flat", "Voice", "Bass"]
        self.sessions = sessions
        self._attr_unique_id = key
        self.key = self.speaker["device_key"]
        self._held = None  # Shown while a play or stop request is under way.
        self.playlist = sessions.playlists.setdefault(key, Playlist())
        self._attr_repeat = self.playlist.repeat
        self._attr_shuffle = self.playlist.shuffle
        self._attr_sound_mode = self.playlist.sound_mode
        self._sendspin_sample = None
        self._idle_level_markers = {}
        self._progress_from = None
        self._attr_volume_level, self._attr_is_volume_muted = sessions.levels.get(
            key, [0.25, False]
        )
        self._attr_device_info = speaker_device(sessions, key)

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.unique_id, {})

    async def async_added_to_hass(self):
        self.sessions.players[self.unique_id] = self
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )
        if sendspin := getattr(self.sessions, "sendspin", None):
            sendspin.callbacks.append(self._sendspin_updated)
            self.async_on_remove(
                lambda: sendspin.callbacks.remove(self._sendspin_updated)
            )
        self.async_on_remove(lambda: self._unregister_player())
        if self.playlist.items and self.key in self.sessions.owners:
            self._metadata(self.playlist.items[self.playlist.index])
            self._update_progress()
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self._refresh_state))

    def _sendspin_updated(self):
        # Never copy an initial server default over a saved local playback level.
        target = self.sessions.sendspin.idle_levels(self.unique_id)
        if target:
            bid, state = target
            changed = False
            for level_key, revision in (
                ("volume", "volume_revision"),
                ("muted", "mute_revision"),
            ):
                value = state.get(level_key)
                marker = (bid, state["connection_epoch"], state[revision])
                if self._idle_level_markers.get(level_key) == marker:
                    continue
                self._idle_level_markers[level_key] = marker
                if (
                    self.key in self.sessions.owners
                    or type(state[revision]) is not int
                    or state[revision] <= 0
                ):
                    continue
                if (
                    level_key == "volume"
                    and type(value) in (int, float)
                    and 0 <= value <= 1
                ):
                    self._attr_volume_level = value
                    changed = True
                elif level_key == "muted" and type(value) is bool:
                    self._attr_is_volume_muted = value
                    changed = True
            if changed:
                self.sessions.levels[self.unique_id] = [
                    self._attr_volume_level,
                    self._attr_is_volume_muted,
                ]
                self.sessions.entry.async_create_background_task(
                    self.hass, self.sessions.save(), "Bluadio idle levels"
                )
        if vs := getattr(self.sessions, "volume_sync", None):
            vs.schedule()
        self.async_write_ha_state()

    def _unregister_player(self):
        if self.sessions.players.get(self.unique_id) is self:
            self.sessions.players.pop(self.unique_id, None)

    def _refresh_state(self):
        self._update_progress()
        state = self.state
        speaker = self._reported()
        if (
            self.playlist.receipt
            and speaker
            and state == MediaPlayerState.IDLE
            and speaker.get("completed_request_id") == self.playlist.receipt
        ):
            receipt = self.playlist.receipt
            self.playlist.receipt = None
            self.sessions.entry.async_create_background_task(
                self.hass, self._continue_queue(receipt), "Bluadio next track"
            )
        elif state == MediaPlayerState.IDLE and not self._held:
            self._metadata(None)
        if vs := getattr(self.sessions, "volume_sync", None):
            vs.schedule()
        self.async_write_ha_state()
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
            levels = [self._attr_volume_level, self.is_volume_muted]
            if changed or levels != self.sessions.levels.get(self.unique_id):
                self.sessions.levels[self.unique_id] = levels
                self.sessions.entry.async_create_background_task(
                    self.hass, self.sessions.save(), "Bluadio levels"
                )

    def _sendspin_owner(self):
        owner = self.sessions.owners.get(self.key)
        return owner if owner and owner.get("source") == "sendspin" else None

    def _controller_target(self):
        """Snapshot the receiver before waiting for the playback lock."""
        manager = getattr(self.sessions, "sendspin", None)
        if not manager:
            return None
        owner = self.sessions.owners.get(self.key) or {}
        if owner and owner.get("source") != "sendspin":
            return (owner.get("lease_id"), owner.get("generation"))
        state = manager.speaker_stream_state(self.unique_id) or {}
        return (
            owner.get("lease_id"),
            owner.get("generation"),
            state.get("connection_epoch"),
            state.get("group_id"),
        )

    def _sendspin_state(self):
        sendspin = getattr(self.sessions, "sendspin", None)
        if not sendspin or not self._sendspin_owner():
            return None
        return sendspin.speaker_stream_state(self.unique_id)

    @property
    def supported_features(self):
        if owner := self._sendspin_owner():
            flags = (
                Feature.PLAY_MEDIA
                | Feature.BROWSE_MEDIA
                | Feature.VOLUME_SET
                | Feature.VOLUME_MUTE
                | Feature.VOLUME_STEP
            )
            sendspin = getattr(self.sessions, "sendspin", None)
            if sendspin and sendspin.can_local_announce(owner["bridge_id"]):
                flags |= Feature.MEDIA_ANNOUNCE
            ss = self._sendspin_state()
            if (
                isinstance(ss, dict)
                and ss.get("controller_active") is True
                and ss.get("group_id")
                and ss.get("connection_epoch")
            ):
                cmds = set(ss.get("supported_commands") or [])
                if "play" in cmds:
                    flags |= Feature.PLAY
                if "pause" in cmds:
                    flags |= Feature.PAUSE
                if "stop" in cmds:
                    flags |= Feature.STOP
                if "next" in cmds:
                    flags |= Feature.NEXT_TRACK
                if "previous" in cmds:
                    flags |= Feature.PREVIOUS_TRACK
                if "seek" in cmds:
                    flags |= Feature.SEEK
                if {"repeat_off", "repeat_one", "repeat_all"} & cmds:
                    flags |= Feature.REPEAT_SET
                if {"shuffle", "unshuffle"} & cmds:
                    flags |= Feature.SHUFFLE_SET
            return flags
        flags = self._base_features
        if self._seekable():
            flags |= Feature.SEEK
        if self._extended():
            flags |= (
                Feature.MEDIA_ENQUEUE
                | Feature.MEDIA_ANNOUNCE
                | Feature.SELECT_SOUND_MODE
                | Feature.REPEAT_SET
                | Feature.SHUFFLE_SET
            )
        return flags

    def _extended(self):
        route = self.route() or self.route(free=False)
        return bool(route and route[1].get("player_extensions") == 1)

    def _seekable(self):
        """The part of the track that the proxy still holds, in seconds."""
        speaker = self._reported()
        span = speaker.get("seekable") if speaker else None
        return span if isinstance(span, list) and len(span) == 2 else None

    def _reported(self):
        """This session as its proxy reports it, or None."""
        owner = self.sessions.owners.get(self.key)
        route = self.route() if owner else None
        if route and all(route[1][k] == owner[k] for k in ("lease_id", "generation")):
            return route[1]
        return None

    def _update_progress(self):
        """Home Assistant counts on from the last position while playing.

        Older services do not report progress. A new anchor is only set when the
        position is off, so the regular refresh does not rewrite the state.
        """
        if self._sendspin_owner():
            return
        speaker = self._reported()
        owner = self.sessions.owners.get(self.key)
        if not speaker or speaker.get("position") is None:
            self._clear_progress()
            return
        bridge = self.sessions.bridges[owner["bridge_id"]]
        if self._progress_from is bridge.data:
            return  # Another proxy reported. This position is no newer.
        self._progress_from = bridge.data
        self._attr_media_duration = speaker.get("duration")
        position = speaker["position"]
        age = self.hass.loop.time() - bridge.observed_at
        measured = dt_util.utcnow() - timedelta(seconds=age)
        expected = self._attr_media_position
        if expected is not None and self._progress_state == speaker["playback"]:
            if speaker["playback"] == MediaPlayerState.PLAYING:
                expected += (
                    measured - self._attr_media_position_updated_at
                ).total_seconds()
            if abs(position - expected) < 1:
                return
        self._progress_state = speaker["playback"]
        self._attr_media_position = position
        self._attr_media_position_updated_at = measured

    def route(self, *, free=True):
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
                    and s["bond_state"]
                    == ("local" if self.speaker.get("output_type") else "paired")
                    and any(
                        a.get("powered", a.get("available", False))
                        and a.get("available", True)
                        and a["adapter_id"] == s["adapter_id"]
                        and (
                            not free
                            or owner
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

    def _pinned_route(self, bridge_id, route_id, *, free=True):
        """Return only the exact (bridge_id, route_id) path; never fall back."""
        if self.speaker.get("deleting"):
            return None
        if self.speaker.get("routes", {}).get(bridge_id) != route_id:
            return None
        b = self.sessions.bridges.get(bridge_id)
        if (
            not b
            or bridge_id in self.sessions.removing
            or not b.last_update_success
            or b.data.get("maintenance", True)
        ):
            return None
        owner = self.sessions.owners.get(self.key)
        bond = "local" if self.speaker.get("output_type") else "paired"
        for s in b.data["speakers"]:
            if (
                s["route_id"] == route_id
                and s["speaker_id"] == self.unique_id
                and s["device_key"] == self.key
                and s["bond_state"] == bond
                and any(
                    a.get("powered", a.get("available", False))
                    and a.get("available", True)
                    and a["adapter_id"] == s["adapter_id"]
                    and (
                        not free
                        or owner
                        or self.unique_id in a.get("active_speaker_ids", [])
                        or len(a.get("active_speaker_ids", [])) < a.get("capacity", 1)
                    )
                    for a in b.data["adapters"]
                )
            ):
                return bridge_id, s
        return None

    def _volume_sync(self):
        for key, saved in self.sessions.data.get("volume_sync", {}).items():
            record = self.sessions.data.get("bluetooth_devices", {}).get(key, {})
            owner = self.sessions.owners.get(self.key)
            if (
                record.get("speaker_id") == self.unique_id
                and owner
                and saved.get("lease_id") == owner.get("lease_id")
            ):
                return key, saved
        return None, None

    @property
    def volume_level(self):
        from .volume import sync_target

        key, saved = self._volume_sync()
        if key and saved.get("status") == "active":
            target = sync_target(self.sessions, key)
            if (
                target
                and target[3].get("connection_epoch") == saved.get("epoch")
                and target[3].get("volume_axis") == "device"
            ):
                return target[3]["volume"]
        return self._attr_volume_level

    @property
    def available(self):
        return bool(self.route(free=False) or self.key in self.sessions.owners)

    @property
    def media_image_hash(self):
        if self._sendspin_owner():
            state = self._sendspin_state()
            return state.get("artwork_hash") if isinstance(state, dict) else None
        return super().media_image_hash

    async def async_get_media_image(self):
        if self._sendspin_owner():
            sendspin = getattr(self.sessions, "sendspin", None)
            if not sendspin:
                return None, None
            return await sendspin.get_artwork(self.unique_id, self.key)
        return await super().async_get_media_image()

    @property
    def extra_state_attributes(self):
        """The connection belongs to a session, so it is state, not a setting."""
        owner = self.sessions.owners.get(self.key)
        attrs = {
            "proxy": self.sessions.proxy_name(owner["bridge_id"]) if owner else None,
            "busy": bool(not owner and not self.route() and self.route(free=False)),
        }
        if owner:
            attrs["playback_source"] = owner.get("source", "mpv")
            if owner.get("source") == "sendspin":
                sendspin = getattr(self.sessions, "sendspin", None)
                attrs["sendspin_group_scope"] = (
                    sendspin.group_scope(self.unique_id) if sendspin else "unknown"
                )
        return attrs

    @property
    def state(self):
        owner = self.sessions.owners.get(self.key)
        if self._sendspin_sample is not None and not self._sendspin_owner():
            self._metadata(None)
        if not owner:
            return MediaPlayerState.IDLE
        if self._held:
            return self._held
        if owner.get("source") == "sendspin":
            ss = self._sendspin_state()
            if self.key in self.sessions.uncertain or not ss:
                self._apply_sendspin_metadata(None)
                return None
            pb = ss.get("state")
            if pb == "playing":
                if isinstance(ss.get("volume"), (int, float)):
                    self._attr_volume_level = ss.get("pcm_volume", ss["volume"])
                if isinstance(ss.get("muted"), bool):
                    self._attr_is_volume_muted = ss["muted"]
                self._apply_sendspin_metadata(ss.get("metadata"))
                return MediaPlayerState.PLAYING
            self._apply_sendspin_metadata(None)
            if pb in ("awaiting_approval", "starting"):
                return MediaPlayerState.BUFFERING
            if pb == "idle":
                return MediaPlayerState.IDLE
            # Never guess paused vs stopped from server group/update 'stopped' alone.
            return None
        if not self.route():
            return None
        bridge = self.sessions.bridges[owner["bridge_id"]]
        if (
            owner.get("accepted")
            and bridge.observed_at > self.playlist.accepted_at
            and all(
                lease["lease_id"] != owner["lease_id"]
                for lease in bridge.data["leases"]
            )
        ):
            return MediaPlayerState.IDLE  # The proxy has already ended it.
        if self.key in self.sessions.uncertain:
            return None
        sequence = owner.get("command_seq")
        state = self._reported()
        if not state or state["command_seq"] != sequence:
            if (
                self.playlist.play
                and self.playlist.play[0] == owner["lease_id"]
                and (
                    self.playlist.play[1] == sequence
                    or (not state and (sequence or 0) >= self.playlist.play[1])
                )
            ):
                return MediaPlayerState.BUFFERING
            if state and (state["command_seq"] or 0) < (sequence or 0):
                # Until the proxy confirms a command, its last report holds.
                return MediaPlayerState(state["playback"])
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

    async def async_search_media(self, query):
        results = await media_source.async_search_media(
            self.hass, query.media_content_id or "media-source://media_source", query
        )
        return SearchMedia(
            result=[
                item
                for item in results.result
                if item.can_play and item.media_content_type.startswith("audio/")
            ]
        )

    def _apply_sendspin_metadata(self, meta):
        if not isinstance(meta, dict):
            self._metadata(None)
            self._clear_progress()
            return
        # Group and volume events repeat the same sample. HA extrapolates
        # position from the original observation until a newer sample arrives.
        if meta == self._sendspin_sample:
            return
        self._sendspin_sample = meta
        self._attr_media_content_type = None
        self._attr_media_title = (
            meta.get("title") if isinstance(meta.get("title"), str) else None
        )
        self._attr_media_artist = (
            meta.get("artist") if isinstance(meta.get("artist"), str) else None
        )
        self._attr_media_album_name = (
            meta.get("album") if isinstance(meta.get("album"), str) else None
        )
        self._attr_media_playlist = None
        self._attr_media_track = None
        self._attr_media_image_url = None
        progress = meta.get("progress")
        if isinstance(progress, dict):
            dur_ms = progress.get("track_duration")
            pos_ms = progress.get("track_progress")
            self._attr_media_duration = (
                round(dur_ms / 1000, 3)
                if type(dur_ms) in (int, float) and dur_ms > 0
                else None
            )
            self._attr_media_position = (
                round(pos_ms / 1000, 3)
                if type(pos_ms) in (int, float) and pos_ms >= 0
                else None
            )
            self._attr_media_position_updated_at = (
                dt_util.utcnow() if self._attr_media_position is not None else None
            )
        else:
            self._clear_progress()

    def _clear_progress(self):
        self._progress_from = None
        self._attr_media_duration = None
        self._attr_media_position = None
        self._attr_media_position_updated_at = None

    def _metadata(self, item):
        if self._sendspin_sample is not None:
            self._sendspin_sample = None
            self._clear_progress()
        kind, _, extra = item or (None, None, {})
        self._attr_media_content_type = kind
        for attr in ("title", "artist", "album_name", "playlist"):
            value = extra.get(attr)
            setattr(
                self, "_attr_media_" + attr, value if isinstance(value, str) else None
            )
        self._attr_media_track = self.playlist.index + 1 if item else None
        art = extra.get("thumb")
        self._attr_media_image_url = None
        if (
            isinstance(art, str)
            and art.startswith("/local/")
            and "?" not in art
            and "#" not in art
        ):
            self._attr_media_image_url = async_process_play_media_url(self.hass, art)

    async def _resolve(self, media_id):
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
        return url

    async def async_play_media(self, media_type, media_id, **kwargs):
        supplied = kwargs.get("extra") or {}
        announcement = announcement_args(supplied) if kwargs.get("announce") else None
        if announcement is not None:
            owner = self.sessions.owners.get(self.key)
            sendspin = getattr(self.sessions, "sendspin", None)
            if (
                owner
                and owner.get("source") == "sendspin"
                and sendspin
                and sendspin.can_local_announce(owner["bridge_id"])
            ):
                # Pin before waiting for another command or reconciling ownership.
                target = sendspin.announcement_target(self.unique_id, self.key)
                async with self.sessions.locks[self.key]:
                    await self.sessions.reconcile(self.key)
                    if target != sendspin.announcement_target(self.unique_id, self.key):
                        raise BridgeError.translated("sendspin_announce_blocked")
                # Resolution and playback must not block mute or volume controls.
                if supplied.get("announcement_mode") == "pause":
                    announcement["mode"] = "pause"
                await sendspin.local_announce(
                    self.unique_id,
                    self.key,
                    self._resolve,
                    media_id,
                    announcement,
                    target,
                )
                return
        extra = {
            key: supplied.get(key)
            for key in ("title", "artist", "album_name", "playlist", "thumb")
        }
        item = (media_type, media_id, extra)
        mode = kwargs.get("enqueue") or "replace"
        if mode not in ("add", "next") and not kwargs.get("announce"):
            self.playlist.intent += 1
        async with self.sessions.locks[self.key]:
            await self.sessions.reconcile(self.key)
            owner = self.sessions.owners.get(self.key)
            pinned_route = None
            resolved_url = None
            if owner and owner.get("source") == "sendspin":
                sendspin = getattr(self.sessions, "sendspin", None)
                if announcement is not None:
                    if not sendspin:
                        raise BridgeError.translated("sendspin_announce_blocked")
                    await sendspin.handle_announce(
                        self.unique_id, self.key, media_type, media_id, supplied
                    )
                    return
                if mode in ("add", "next"):
                    raise BridgeError.translated("sendspin_use_ma")
                if not sendspin:
                    raise BridgeError.translated("sendspin_active")
                sendspin.check_preempt_allowed(self.unique_id, self.key)
                preempt_bid = owner["bridge_id"]
                preempt_rid = owner["route_id"]
                preempt_id = (owner["lease_id"], owner["generation"], "sendspin")
                # Validate media URL and pinned route BEFORE interrupting Sendspin.
                resolved_url = await self._resolve(media_id)
                current = self.sessions.owners.get(self.key)
                if (
                    not current
                    or (
                        current["lease_id"],
                        current["generation"],
                        current.get("source", "mpv"),
                    )
                    != preempt_id
                ):
                    raise BridgeError.translated("sendspin_active")
                if not self._pinned_route(preempt_bid, preempt_rid, free=False):
                    raise BridgeError.translated("route")
                await sendspin.preempt_for_ha(self.unique_id, self.key)
                pinned_route = (preempt_bid, preempt_rid)
                self.playlist.receipt = None
                self.playlist.intent += 1
            active = self.key in self.sessions.owners
            if announcement is not None and active:
                if not self._extended():
                    raise BridgeError.translated("player_extension")
                args = {"url": await self._resolve(media_id)}
                route = self.route() or self.route(free=False)
                if route and route[1].get("announcement_options") == 1:
                    args.update(announcement)
                await self.sessions.command(self.key, "announce", args)
                return
            if mode in ("add", "next") and not self._extended():
                raise BridgeError.translated("player_extension")
            if active and self.playlist.items and mode in ("add", "next"):
                at = (
                    len(self.playlist.items)
                    if mode == "add"
                    else self.playlist.index + 1
                )
                self.playlist.items.insert(at, item)
                if mode == "next":
                    self.playlist.next_items += 1
                return
            keep = active and self.playlist.items and mode == "play"
            queue = list(self.playlist.items) if keep else []
            index = self.playlist.index + 1 if keep else 0
            queue.insert(index, item)
            await self._start(
                queue,
                index,
                announcement=announcement,
                pinned_route=pinned_route,
                resolved_url=resolved_url,
            )
            if not keep:
                self.playlist.next_items = 0

    async def async_play_assist(
        self, media_id, bridge_id, route_id, guard, *, require_idle=False
    ):
        """Play one response only on the explicitly pinned, unchanged route."""
        intent = self.playlist.intent
        async with self.sessions.locks[self.key]:
            await self.sessions.reconcile(self.key)
            expected_owner = self.sessions.owners.get(self.key)
            if expected_owner and expected_owner.get("source") == "sendspin":
                return False
            if require_idle and expected_owner is not None:
                return False
            acquiring = False

            def valid():
                route = self.route()
                return bool(
                    guard()
                    and intent == self.playlist.intent
                    and (
                        acquiring
                        or self.sessions.owners.get(self.key) is expected_owner
                    )
                    and self.speaker.get("fixed") == bridge_id
                    and self.speaker.get("routes", {}).get(bridge_id) == route_id
                    and route
                    and route[0] == bridge_id
                    and route[1].get("route_id") == route_id
                )

            if not valid():
                return False
            url = await self._resolve(media_id)
            if not valid():
                return False
            owner = self.sessions.owners.get(self.key)
            if owner:
                if not self._extended():
                    raise BridgeError.translated("player_extension")
                sent = await self.sessions.command(
                    self.key, "announce", {"url": url}, guard=valid
                )
                return (owner, owner.get("command_id"), True, intent) if sent else False
            bid, state = self.route()
            acquiring = True
            owner = None
            try:
                owner = await self.sessions.acquire(
                    self.key,
                    self.unique_id,
                    bid,
                    state["adapter_id"],
                    route_id,
                    guard=valid,
                )
                acquiring = False
                expected_owner = owner
                if not owner:
                    return False
                if not valid():
                    if self.sessions.owners.get(self.key) is owner:
                        await self.sessions.release(self.key)
                    return False
                args = {
                    "url": url,
                    "volume": self._attr_volume_level,
                    "muted": self.is_volume_muted,
                }
                if state.get("player_extensions") == 1:
                    args.update(hold_at_end=False, sound_mode=self.sound_mode)
                sent = await self.sessions.command(
                    self.key, "play_url", args, guard=valid
                )
                if not sent:
                    if self.sessions.owners.get(self.key) is owner:
                        await self.sessions.release(self.key)
                    return False
            except BaseException:
                # acquire records the new owner before its first await.
                candidate = owner or self.sessions.owners.get(self.key)
                if candidate and self.sessions.owners.get(self.key) is candidate:
                    try:
                        await self.sessions.release(self.key)
                    except Exception:  # noqa: BLE001
                        _LOGGER.warning(
                            "Assist output cleanup is pending. Reconnect the proxy to recover."
                        )
                raise
            self.playlist.play = owner["lease_id"], owner["command_seq"]
            self.playlist.receipt = owner.get("command_id")
            self.playlist.items.clear()
            self.playlist.index = 0
            return (owner, owner.get("command_id"), False, intent)

    async def async_wait_assist(self, receipt, guard):
        """Wait outside the output lock until the specific response ends."""
        owner, request_id, announce, intent = receipt
        client = self.sessions.client(owner)
        while guard() and self.playlist.intent == intent:
            if self.sessions.owners.get(self.key) is not owner:
                return
            try:
                if announce:
                    result = await client.lookup(request_id)
                    if (
                        result
                        and result.get("kind") == "command"
                        and result.get("lease_id") == owner["lease_id"]
                        and result.get("status") in ("succeeded", "failed", "cancelled")
                    ):
                        return
                else:
                    result = await client.request("GET", "leases/" + owner["lease_id"])
                    if (
                        self.sessions.confirmed(owner, result)
                        and result.get("status") == "released"
                        and result.get("termination_confirmed") is True
                    ):
                        return
            except BridgeError:
                pass  # Keep the satellite busy until completion can be confirmed.
            await asyncio.sleep(1)

    def _finite_headset_approved(self, bridge_id, route):
        bridge = self.sessions.bridges.get(bridge_id)
        audio = getattr(self.sessions, "audio_input", None)
        if not (
            bridge
            and audio
            and "finite_headset_resume" in bridge.data.get("capabilities", [])
        ):
            return False
        for key, config in self.sessions.data.get("audio_assist", {}).items():
            record = self.sessions.data.get("bluetooth_devices", {}).get(key, {})
            if (
                isinstance(config, dict)
                and config.get("same_headset") is True
                and config.get("output_id") == self.unique_id
                and config.get("output_key") == self.key
                and config.get("bridge_id") == bridge_id
                and config.get("route_id") == route.get("route_id")
                and record.get("speaker_id") == self.unique_id
                and record.get("adapter_id") == route.get("adapter_id")
                and record.get("device_key") == self.key
                and audio.valid(key, self.unique_id)
            ):
                stream = self.sessions.device_streams.get(bridge_id)
                device = stream.devices.get(record.get("device_id")) if stream else None
                return bool(
                    device
                    and device.get("profile_transition") == "idle"
                    and device.get("output_ready") is True
                )
        return False

    async def _start(
        self,
        queue,
        index,
        *,
        announcement=None,
        completed=None,
        guard=None,
        pinned_route=None,
        resolved_url=None,
    ):
        intent = self.playlist.intent
        if completed:
            async with asyncio.timeout(10):
                url = await self._resolve(queue[index][1])
            speaker = self._reported()
            if (
                not speaker
                or speaker.get("completed_request_id") != completed
                or self.sessions.closed
                or self.key in self.sessions.uncertain
                or intent != self.playlist.intent
            ):
                return
        elif resolved_url is not None:
            url = resolved_url
            if intent != self.playlist.intent:
                return
        else:
            url = await self._resolve(queue[index][1])
            if intent != self.playlist.intent:
                return
        if guard is not None and (not guard() or self.key not in self.sessions.owners):
            return False
        if pinned_route is not None:
            route = self._pinned_route(pinned_route[0], pinned_route[1])
            if not route:
                raise BridgeError.translated(
                    "adapter_busy"
                    if self._pinned_route(pinned_route[0], pinned_route[1], free=False)
                    else "route"
                )
        elif not (route := self.route()):
            raise BridgeError.translated(
                "adapter_busy" if self.route(free=False) else "route"
            )
        bid, state = route
        self._held = MediaPlayerState.BUFFERING
        try:
            if self.key not in self.sessions.owners:
                if guard is not None:
                    return False
                await self.sessions.acquire(
                    self.key,
                    self.unique_id,
                    bid,
                    state["adapter_id"],
                    state["route_id"],
                )
                self.playlist.accepted_at = self.hass.loop.time()
            args = {
                "url": url,
                "volume": self._attr_volume_level,
                "muted": self.is_volume_muted,
            }
            if (
                announcement
                and state.get("announcement_options") == 1
                and "announcement_volume" in announcement
            ):
                args["announcement_volume"] = announcement["announcement_volume"]
            if self._finite_headset_approved(bid, state):
                args["finite_headset"] = True
            preference = self.speaker.get("output_preference", "auto")
            if (
                state.get("output_preferences") == 1
                and preference != "auto"
                and ("/" not in preference or "output_options" in state)
            ):
                args["output_preference"] = preference
            if state.get("player_extensions") == 1:
                args.update(
                    hold_at_end=announcement is None, sound_mode=self.sound_mode
                )
            if guard is not None:
                if not guard() or not await self.sessions.command(
                    self.key, "play_url", args, guard=lambda: guard(reserved=True)
                ):
                    return False
            else:
                await self.sessions.command(self.key, "play_url", args)
            owner = self.sessions.owners.get(self.key)
            if owner:
                self.playlist.play = owner["lease_id"], owner["command_seq"]
                self.playlist.receipt = owner.get("command_id")
                self.playlist.items, self.playlist.index = queue, index
                self._metadata(queue[index])
            return True
        finally:
            self._held = None
            # A short track may have finished before the POST response arrived.
            self._refresh_state()

    async def _continue_queue(self, receipt):
        try:
            await self._advance(1, receipt)
        except (HomeAssistantError, ValueError, TimeoutError):
            # Never log signed URLs or retry an uncertain command.
            _LOGGER.warning(
                "Queue stopped. Check the next media item and proxy status before playing again."
            )

    async def _reconcile_ended(self):
        owner = self.sessions.owners.get(self.key)
        if (
            owner
            and owner.get("accepted")
            and (bridge := self.sessions.bridges.get(owner["bridge_id"]))
            and bridge.observed_at > self.playlist.accepted_at
        ):
            await self.sessions.reconcile(self.key)

    async def _advance(self, step, completed=None, guard=None):
        if guard is not None and not guard():
            return
        target = self._controller_target()
        async with self.sessions.locks[self.key]:
            if target != self._controller_target() and not completed:
                return
            owner = getattr(self.sessions, "owners", {}).get(self.key)
            if owner and owner.get("source") == "sendspin":
                if completed:
                    return
                if guard is not None and not guard():
                    return
                sendspin = getattr(self.sessions, "sendspin", None)
                if not sendspin:
                    raise BridgeError.translated("sendspin_use_ma")
                await sendspin.send_command(
                    self.unique_id, self.key, "next" if step > 0 else "previous"
                )
                return
            if not self.playlist.items:
                return
            if guard is not None and not guard():
                return
            if not completed:
                await self._reconcile_ended()
            if guard is not None and not guard():
                return
            if completed:
                speaker = self._reported()
                if (
                    not speaker
                    or speaker.get("completed_request_id") != completed
                    or self.playlist.receipt
                    or self.state != MediaPlayerState.IDLE
                    or self.key in self.sessions.uncertain
                    or self.sessions.closed
                ):
                    return
            queue = list(self.playlist.items)
            index = self.playlist.index + step
            if completed and self.repeat == "one":
                index = self.playlist.index
            elif not 0 <= index < len(queue):
                if self.repeat == "all":
                    index %= len(queue)
                else:
                    if completed:
                        self._held = self.state
                        try:
                            await self.sessions.release(self.key, wait=True)
                        finally:
                            self._held = None
                        self._metadata(None)
                        self.async_write_ha_state()
                    return
            pinned = (
                step > 0
                and index != self.playlist.index
                and self.playlist.next_items > 0
            )
            if (
                self.shuffle
                and step > 0
                and index != self.playlist.index
                and not pinned
            ):
                pick = random.randrange(index, len(queue))
                queue[index], queue[pick] = queue[pick], queue[index]
            started = await self._start(queue, index, completed=completed, guard=guard)
            if guard is not None and not started:
                return
            if pinned:
                self.playlist.next_items -= 1
            elif step < 0:
                self.playlist.next_items = 0

    async def async_media_previous_track(self):
        await self._advance(-1)

    async def async_media_next_track(self):
        await self._advance(1)

    async def async_clear_playlist(self):
        async with self.sessions.locks[self.key]:
            if self._sendspin_owner():
                raise BridgeError.translated("sendspin_use_ma")
            self.playlist.items = self.playlist.items[
                self.playlist.index : self.playlist.index + 1
            ]
            self.playlist.index = 0
            self.playlist.next_items = 0
            self._attr_repeat = self.playlist.repeat = "off"
            if self.playlist.items and self.media_track:
                self._attr_media_track = 1
            self.async_write_ha_state()

    async def async_set_repeat(self, repeat):
        if self._sendspin_owner():
            target = self._controller_target()
            async with self.sessions.locks[self.key]:
                if not self._sendspin_owner() or target != self._controller_target():
                    return
                cmd = {
                    "off": "repeat_off",
                    "one": "repeat_one",
                    "all": "repeat_all",
                }.get(str(repeat))
                sendspin = getattr(self.sessions, "sendspin", None)
                if not cmd or not sendspin:
                    raise BridgeError.translated("sendspin_use_ma")
                await sendspin.send_command(self.unique_id, self.key, cmd)
                return
        self._attr_repeat = self.playlist.repeat = repeat
        self.async_write_ha_state()

    async def async_set_shuffle(self, shuffle):
        if self._sendspin_owner():
            target = self._controller_target()
            async with self.sessions.locks[self.key]:
                if not self._sendspin_owner() or target != self._controller_target():
                    return
                sendspin = getattr(self.sessions, "sendspin", None)
                if not sendspin:
                    raise BridgeError.translated("sendspin_use_ma")
                await sendspin.send_command(
                    self.unique_id,
                    self.key,
                    "shuffle" if shuffle else "unshuffle",
                )
                return
        self._attr_shuffle = self.playlist.shuffle = shuffle
        self.async_write_ha_state()

    async def async_select_sound_mode(self, sound_mode):
        async with self.sessions.locks[self.key]:
            if self._sendspin_owner():
                raise BridgeError.translated("sendspin_use_ma")
            await self._reconcile_ended()
            if not self._extended() or sound_mode not in self.sound_mode_list:
                raise BridgeError.translated("player_extension")
            if self.key in self.sessions.owners:
                await self.sessions.command(
                    self.key, "sound_mode", {"sound_mode": sound_mode}
                )
            self._attr_sound_mode = self.playlist.sound_mode = sound_mode
            self.async_write_ha_state()

    async def control(self, command, **args):
        transport = command in ("pause", "resume")
        target = self._controller_target() if transport else None
        async with self.sessions.locks[self.key]:
            await self._reconcile_ended()
            if transport and target != self._controller_target():
                return
            if self.key in self.sessions.owners:
                owner = self.sessions.owners[self.key]
                if owner.get("source") == "sendspin":
                    if command in ("pause", "resume"):
                        sendspin = getattr(self.sessions, "sendspin", None)
                        if not sendspin:
                            raise BridgeError.translated("sendspin_use_ma")
                        await sendspin.send_command(
                            self.unique_id,
                            self.key,
                            "pause" if command == "pause" else "play",
                        )
                        self.async_write_ha_state()
                        return
                    if command not in ("volume_set", "mute_set"):
                        raise BridgeError.translated("sendspin_use_ma")
                key, saved = self._volume_sync()
                if command == "volume_set" and key:
                    await self._set_physical_volume(key, saved, args["volume"])
                else:
                    await self.sessions.command(self.key, command, args)
            elif command in ("volume_set", "mute_set"):
                if sendspin := getattr(self.sessions, "sendspin", None):
                    await sendspin.set_idle_level(self.unique_id, command, args)
                if command == "volume_set":
                    self._attr_volume_level = args["volume"]
                else:
                    self._attr_is_volume_muted = args["muted"]
            elif (
                command == "resume"
                and (sendspin := getattr(self.sessions, "sendspin", None))
                and await sendspin.send_idle_command(self.unique_id, "play")
            ):
                self.async_write_ha_state()
                return
            else:
                raise BridgeError.translated("resume")
            if self.key not in self.sessions.owners:
                self.sessions.levels[self.unique_id] = [
                    self._attr_volume_level,
                    self.is_volume_muted,
                ]
                await self.sessions.save()
            self.async_write_ha_state()

    async def _set_physical_volume(self, key, saved, volume):
        from urllib.parse import quote

        from .volume import sync_target, valid_volume

        target = sync_target(self.sessions, key)
        if (
            not valid_volume(volume)
            or saved.get("status") != "active"
            or not target
            or target[3].get("connection_epoch") != saved.get("epoch")
            or target[3].get("volume_axis") != "device"
        ):
            raise BridgeError(
                "Physical volume is unconfirmed. Stop playback before trying again."
            )
        record, _, owner, report = target
        epoch = report["connection_epoch"]
        saved["status"] = "pending"
        await self.sessions.save()

        def valid():
            current = sync_target(self.sessions, key)
            return bool(
                current
                and current[2] is owner
                and current[3].get("connection_epoch") == epoch
            )

        sent = await self.sessions.command(
            self.key,
            "volume_set",
            {"volume": volume, "volume_axis": "device", "connection_epoch": epoch},
            guard=valid,
        )
        if not sent:
            raise BridgeError("Output changed. Stop playback before trying again.")
        await self.sessions.seek_result(
            self.sessions.client(owner), owner["lease_id"], owner["command_id"]
        )
        stream = self.sessions.device_streams.get(record["bridge_id"])
        if not valid() or not stream or record["device_id"] not in stream.devices:
            raise BridgeError("Output changed. Stop playback before trying again.")
        before = stream.devices[record["device_id"]].get("avrcp_volume")
        device = await self.sessions.client(owner).request(
            "GET", "devices/" + quote(record["device_id"], safe="")
        )
        observed = device.get("avrcp_volume")
        if (
            not valid()
            or self.sessions.device_streams.get(record["bridge_id"]) is not stream
            or device.get("device_key") != record["device_key"]
            or device.get("connection_epoch") != epoch
            or not isinstance(observed, dict)
            or observed.get("connection_epoch") != epoch
            or observed.get("volume_axis") != "device"
            or not valid_volume(observed.get("volume"))
        ):
            raise BridgeError(
                "Physical volume is unconfirmed. Stop playback before trying again."
            )
        from .volume import apply_volume_readback

        apply_volume_readback(stream, record, before, observed)
        saved["status"] = "active"
        try:
            await self.sessions.save()
        except BaseException:
            saved["status"] = "pending"
            raise
        self.sessions.device_changed()

    async def async_set_volume_level(self, volume):
        await self.control("volume_set", volume=volume)

    async def async_mute_volume(self, mute):
        await self.control("mute_set", muted=mute)

    async def async_media_pause(self):
        await self.control("pause")

    async def async_media_play(self):
        await self.control("resume")

    async def async_media_seek(self, position):
        sessions = self.sessions
        owner = sessions.owners.get(self.key)
        if not owner:
            raise BridgeError.translated("seek_changed")
        if owner.get("source") == "sendspin":
            target = self._controller_target()
            async with sessions.locks[self.key]:
                if (
                    target != self._controller_target()
                    or sessions.owners.get(self.key) is not owner
                    or owner.get("source") != "sendspin"
                ):
                    raise BridgeError.translated("seek_changed")
                if (
                    not isinstance(position, (int, float))
                    or isinstance(position, bool)
                    or not math.isfinite(position)
                    or position < 0
                ):
                    raise BridgeError.translated("seek_range")
                sendspin = getattr(sessions, "sendspin", None)
                if not sendspin:
                    raise BridgeError.translated("sendspin_use_ma")
                await sendspin.send_command(
                    self.unique_id,
                    self.key,
                    "seek",
                    position_ms=round(position * 1000),
                )
                self.async_write_ha_state()
                return
        lease, track = owner["lease_id"], self.playlist.play

        def check_track():
            if (
                sessions.owners.get(self.key) is not owner
                or owner["lease_id"] != lease
                or self.playlist.play != track
            ):
                raise BridgeError.translated("seek_changed")

        async with sessions.locks[self.key]:
            check_track()
            await sessions.bridges[owner["bridge_id"]].async_refresh()
            check_track()
            speaker = self._reported()
            if not speaker or (
                track and track[0] == lease and (speaker["command_seq"] or 0) < track[1]
            ):
                raise BridgeError.translated("seek_changed")
            span = self._seekable()
            if not span or not span[0] <= position <= span[1]:
                raise BridgeError.translated("seek_range")
            await sessions.command(self.key, "seek", {"position": position})
            client, request_id = sessions.client(owner), owner["command_id"]
            self.async_write_ha_state()
        # A slow decoder must not prevent Stop or a replacement track.
        await sessions.seek_result(client, lease, request_id)

    async def avrcp_command(self, command, guard):
        """Execute at most one verified button action under the playback lock."""
        owner = getattr(self.sessions, "owners", {}).get(self.key)
        if owner and owner.get("source") == "sendspin":
            async with self.sessions.locks[self.key]:
                owner = getattr(self.sessions, "owners", {}).get(self.key)
                if not owner or owner.get("source") != "sendspin" or not guard():
                    return
                sendspin = getattr(self.sessions, "sendspin", None)
                ss = self._sendspin_state()
                if (
                    not sendspin
                    or not isinstance(ss, dict)
                    or not ss.get("controller_active")
                ):
                    return
                supported = ss.get("supported_commands") or []
                if command == "play_pause":
                    playing = (
                        ss.get("state") == "playing"
                        or ss.get("server_playback_state") == "playing"
                    )
                    target_cmd = "pause" if playing else "play"
                else:
                    target_cmd = command
                if target_cmd not in supported:
                    return
                await sendspin.send_command(self.unique_id, self.key, target_cmd)
                self.async_write_ha_state()
                return
        if (
            owner is None
            and command in ("play", "play_pause", "next", "previous")
            and (sendspin := getattr(self.sessions, "sendspin", None))
            and sendspin.idle_controller(self.unique_id)
        ):
            async with self.sessions.locks[self.key]:
                if (
                    getattr(self.sessions, "owners", {}).get(self.key) is not None
                    or not guard()
                ):
                    return
                target_cmd = "play" if command in ("play", "play_pause") else command
                await sendspin.send_idle_command(self.unique_id, target_cmd)
                return
        if command in ("next", "previous"):
            await self._advance(1 if command == "next" else -1, guard=guard)
            return
        async with self.sessions.locks[self.key]:
            owner = getattr(self.sessions, "owners", {}).get(self.key)
            if owner and owner.get("source") == "sendspin":
                return
            if not guard():
                return
            report = self._reported()
            state = report.get("playback") if report else None
            if state not in ("playing", "paused"):
                return
            if command == "stop":
                self.playlist.intent += 1
                self.playlist.receipt = None
                self.playlist.next_items = 0
                self.playlist.items.clear()
                self._metadata(None)
                self._held = self.state
                try:
                    await self.sessions.release(self.key, wait=True)
                finally:
                    self._held = None
                    self._update_progress()
                    self.async_write_ha_state()
                return
            if command == "play_pause":
                command = "pause" if state == "playing" else "play"
            if (command, state) not in (("play", "paused"), ("pause", "playing")):
                return
            await self.sessions.command(
                self.key,
                "resume" if command == "play" else "pause",
                {},
                guard=lambda: guard(reserved=True),
            )
            self.async_write_ha_state()

    async def async_media_stop(self):
        initial_owner = self.sessions.owners.get(self.key)
        target = self._controller_target()
        initial_id = (
            (
                initial_owner["lease_id"],
                initial_owner["generation"],
                initial_owner.get("source", "mpv"),
            )
            if initial_owner
            else None
        )
        initial_sendspin = bool(
            initial_owner
            and initial_owner.get("source") == "sendspin"
            and self.key not in self.sessions.uncertain
        )
        if not initial_sendspin:
            self.playlist.intent += 1
        async with self.sessions.locks[self.key]:
            current_owner = self.sessions.owners.get(self.key)
            if initial_id is None and current_owner is not None:
                return
            if initial_sendspin and target != self._controller_target():
                return
            if initial_id is not None:
                if current_owner is None:
                    if not initial_sendspin:
                        self.playlist.receipt = None
                        self.playlist.next_items = 0
                        self.playlist.items.clear()
                        self._metadata(None)
                        self._update_progress()
                        self.async_write_ha_state()
                    return
                current_id = (
                    current_owner["lease_id"],
                    current_owner["generation"],
                    current_owner.get("source", "mpv"),
                )
                if current_id != initial_id:
                    return
            if (
                current_owner
                and current_owner.get("source") == "sendspin"
                and self.key not in self.sessions.uncertain
            ):
                sendspin = getattr(self.sessions, "sendspin", None)
                if not sendspin:
                    raise BridgeError.translated("sendspin_use_ma")
                await sendspin.send_command(self.unique_id, self.key, "stop")
                self.async_write_ha_state()
                return
            self.playlist.receipt = None
            self.playlist.next_items = 0
            self.playlist.items.clear()
            self._metadata(None)
            self._held = self.state
            try:
                # Disconnecting a speaker may take the service several seconds.
                await self.sessions.release(self.key, wait=True)
            except BridgeError as err:
                if err.translation_key == "switch_timeout":
                    raise BridgeError.translated("termination") from None
                raise
            finally:
                self._held = None
                self._update_progress()
                self.async_write_ha_state()
