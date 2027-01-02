"""Diagnostics from the services' own reports. Nothing here sends a request."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN
from .error_sensor import LastErrorTime
from .registry import (
    AUDIO,
    PROXY,
    SPEAKER,
    device_subentry,
    device_uses_speaker,
    group,
    proxy_label,
    speaker_device,
)
from .volume import physical_volume_state, valid_volume, volume_observation_allowed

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
        if speaker and not speaker.get("deleting") and (sub := group(entry, AUDIO)):
            kind = speaker.get("output_type")
            entities = [
                LastError(sessions, sid),
                OutputAudio(sessions, sid, kind),
                OutputComparison(sessions, sid, kind),
            ]
            if sid not in sessions.error_listeners:
                entities.append(LastErrorTime(sessions, sid, SPEAKER))
            if not kind:
                entities.extend(
                    [DelayReporting(sessions, sid), BluetoothDelay(sessions, sid)]
                )
            entities.append(SendspinStatus(sessions, sid))
            entities.extend(
                PlaybackMetric(sessions, sid, name)
                for name in ("buffer_ms", "late_chunks", "cache_pauses")
            )
            async_add_entities(
                entities,
                config_subentry_id=sub.subentry_id,
            )

    def add_proxy(bid):
        if sub := group(entry, PROXY):
            async_add_entities(
                [
                    Address(sessions, bid),
                    Adapter(sessions, bid),
                    ActiveSpeaker(sessions, bid),
                    BleProxyStatus(sessions, bid),
                    LastErrorTime(sessions, bid, PROXY),
                ],
                config_subentry_id=sub.subentry_id,
            )

    sessions.adders[SPEAKER].append(add_speaker)
    sessions.adders[PROXY].append(add_proxy)
    for sid in entry.data["speakers"]:
        add_speaker(sid)
    for bid in sessions.bridges:
        add_proxy(bid)

    added_devices = set()
    added_volumes = set()
    added_errors = set()

    def discover_batteries():
        for key, record in sessions.data.get("bluetooth_devices", {}).items():
            if key not in added_errors and not device_uses_speaker(sessions, record):
                added_errors.add(key)
                async_add_entities(
                    [LastErrorTime(sessions, key, "bluetooth")],
                    config_subentry_id=device_subentry(sessions, record),
                )
            stream = sessions.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                key not in added_devices
                and device
                and "battery" in stream.bridge.data.get("capabilities", [])
                and supports_device_battery(device)
            ):
                added_devices.add(key)
                async_add_entities(
                    [DeviceBattery(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )
            if (
                key not in added_volumes
                and physical_volume_state(sessions, key) is not None
            ):
                added_volumes.add(key)
                async_add_entities(
                    [PhysicalVolume(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset_batteries():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added_devices.intersection_update(
            key
            for key in added_devices
            if registry.async_get_entity_id("sensor", DOMAIN, key + "-battery")
        )
        added_errors.intersection_update(
            key
            for key in added_errors
            if registry.async_get_entity_id("sensor", DOMAIN, key + "-last-error-at")
        )
        added_volumes.intersection_update(
            key
            for key in added_volumes
            if registry.async_get_entity_id("sensor", DOMAIN, key + "-physical-volume")
        )

    sessions.device_callbacks.append(discover_batteries)
    sessions.device_reset_callbacks.append(reset_batteries)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_batteries))
    entry.async_on_unload(
        lambda: sessions.device_reset_callbacks.remove(reset_batteries)
    )
    discover_batteries()


def supports_device_battery(device):
    """Missing or malformed capability data is unconfirmed."""
    capabilities = device.get("capabilities")
    enabled = device.get("enabled_features")
    return (
        isinstance(capabilities, list)
        and "battery" in capabilities
        and isinstance(enabled, list)
        and "battery" in enabled
    )


class SendspinStatus(SensorEntity):
    """Read-only diagnostic status for optional Sendspin automatic switching."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "sendspin"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_options = [
            "disabled",
            "pending_apply",
            "pending_disable",
            "not_ready",
            "ready",
            "awaiting_approval",
            "starting",
            "playing",
            "error",
        ]
        self._attr_unique_id = sid + "-sendspin"
        self._attr_device_info = speaker_device(sessions, sid)

    async def async_added_to_hass(self):
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))
        if sendspin := getattr(self.sessions, "sendspin", None):
            sendspin.callbacks.append(self.async_write_ha_state)
            self.async_on_remove(
                lambda: sendspin.callbacks.remove(self.async_write_ha_state)
            )

    @property
    def native_value(self):
        sendspin = getattr(self.sessions, "sendspin", None)
        return sendspin.speaker_status(self.sid) if sendspin else "disabled"

    @property
    def extra_state_attributes(self):
        sendspin = getattr(self.sessions, "sendspin", None)
        if not sendspin:
            return {}
        cfg = sendspin.speaker_config(self.sid)
        state = sendspin.speaker_stream_state(self.sid) or {}
        bid = cfg.get("bridge_id")
        attrs = {
            "group_scope": sendspin.group_scope(self.sid),
            "failure_reason": state.get("failure_reason"),
            "approved_proxy": self.sessions.proxy_name(bid)
            if bid and bid in self.sessions.bridges
            else None,
        }
        delay_ms = state.get("output_delay_ms")
        if type(delay_ms) in (int, float) and 0 <= delay_ms <= 5000:
            attrs["output_delay_ms"] = delay_ms
        delay_source = state.get("output_delay_source")
        if delay_source in (
            "a2dp_reported",
            "pipewire_estimated",
            "default_fallback",
        ):
            attrs["output_delay_source"] = delay_source
        if (paired := sendspin.speaker_paired(self.sid)) is not None:
            attrs["paired"] = paired
        return attrs


class DeviceBattery(SensorEntity):
    """Passive, connection-scoped Battery1 observation."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_should_poll = False

    def __init__(self, sessions, key):
        from .binary_sensor import DeviceConnection

        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-battery"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    _last_percentage = None

    @property
    def native_value(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if (
            not record
            or self.key in self.sessions.data.get("device_removals", {})
            or self.sessions.data.get("device_disable", {})
            .get(self.key, {})
            .get("battery", False)
        ):
            self._last_percentage = None
            return None
        stream = self.sessions.device_streams.get(record["bridge_id"])
        if not stream or not stream.available or not stream.bridge.last_update_success:
            return self._last_percentage
        device = stream.devices.get(record["device_id"])
        if (
            not stream.supported()
            or "battery" not in stream.bridge.data.get("capabilities", [])
            or not isinstance(device, dict)
            or not supports_device_battery(device)
        ):
            self._last_percentage = None
            return None
        if device.get("connected") is not True:
            return self._last_percentage
        battery = device.get("battery")
        epoch = device.get("connection_epoch")
        if (
            not isinstance(battery, dict)
            or not isinstance(epoch, str)
            or not epoch
            or battery.get("connection_epoch") != epoch
            or battery.get("available") is not True
        ):
            return self._last_percentage
        value = battery.get("percentage")
        if type(value) is int and 0 <= value <= 100:
            self._last_percentage = value
        return self._last_percentage

    @property
    def available(self):
        return self.native_value is not None

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


class PhysicalVolume(SensorEntity):
    """Physical device volume only; never adjust the media player or device."""

    _attr_has_entity_name = True
    _attr_translation_key = "physical_volume"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_should_poll = False

    def __init__(self, sessions, key):
        from .binary_sensor import DeviceConnection

        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-physical-volume"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    _last_value = None

    @property
    def native_value(self):
        report = physical_volume_state(self.sessions, self.key)
        value = report.get("volume") if report else None
        if valid_volume(value):
            self._last_value = round(value * 100, 1)
        elif not volume_observation_allowed(self.sessions, self.key):
            self._last_value = None
        return self._last_value

    @property
    def available(self):
        return self.native_value is not None

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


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


class BleProxyStatus(ProxySensor):
    """Sanitized BLE proxy diagnostics without addresses, raw ads, or secrets."""

    _attr_translation_key = "ble_proxy"
    _attr_device_class = SensorDeviceClass.ENUM
    available = True

    def __init__(self, sessions, bid):
        super().__init__(sessions, bid)
        self._attr_unique_id = f"{bid}-ble-proxy"
        self._attr_options = [
            "off",
            "scanning",
            "connected",
            "pending_disable",
            "unsupported",
            "error",
        ]

    def _info(self):
        ble = getattr(self.sessions, "ble", None)
        if ble is None:
            return {"status": "off"}
        return ble.diagnostics(self.bridge.bridge_id)

    @property
    def native_value(self):
        return self._info().get("status", "off")

    @property
    def extra_state_attributes(self):
        info = self._info()
        return {k: v for k, v in info.items() if k != "status"}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        ble = getattr(self.sessions, "ble", None)
        if ble is not None:
            self.async_on_remove(ble.add_listener(self.async_write_ha_state))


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


class OutputAudio(SensorEntity):
    """Only the active route can report a negotiated output format."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, sid, kind):
        self.sessions = sessions
        self.sid = sid
        self.kind = kind
        self._attr_translation_key = "wired_rate" if kind else "bt_codec"
        self._attr_native_unit_of_measurement = "Hz" if kind else None
        self._attr_unique_id = sid + "-output-audio"
        self._attr_device_info = speaker_device(sessions, sid)

    def output(self):
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        reports = [
            state.get("output_audio") or {}
            for bid, rid in speaker.get("routes", {}).items()
            if (bridge := self.sessions.bridges.get(bid)) and bridge.last_update_success
            for state in bridge.data["speakers"]
            if state["speaker_id"] == self.sid
            and state["route_id"] == rid
            and state.get("playback") in ("playing", "paused")
        ]
        return reports[0] if len(reports) == 1 and isinstance(reports[0], dict) else {}

    @property
    def native_value(self):
        return self.output().get("rate" if self.kind else "codec")

    @property
    def extra_state_attributes(self):
        audio = self.output()
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        configured = speaker.get("output_preference", "auto")
        requested = audio.get("requested")
        return {
            "output_type": self.kind or "Bluetooth",
            "configured": configured,
            "requested": requested,
            "comparison": compare_output(audio, self.kind),
            "configured_comparison": compare_output(
                {**audio, "requested": configured}, self.kind
            )
            if audio
            else "unknown",
            "fallback": audio.get("fallback"),
            **{
                k: audio[k]
                for k in ("rate", "channels", "format", "codec")
                if k in audio and not (self.kind and k == "codec")
            },
        }

    async def _settings_updated(self, hass, entry):
        if self.sid in entry.data["speakers"]:
            self.async_write_ha_state()

    async def async_added_to_hass(self):
        self.async_on_remove(
            self.sessions.entry.add_update_listener(self._settings_updated)
        )
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))


def compare_output(audio, kind):
    """Compare the request for this playback, even after a settings edit."""
    wanted = audio.get("requested")
    if not isinstance(wanted, str) or not wanted:
        return "unknown"
    if wanted == "auto":
        return "automatic"
    if wanted == "quality":
        return "policy"
    if kind:
        rate, _, fmt = wanted.partition("/")
        comparisons = [(rate, str(audio["rate"]) if audio.get("rate") else None)]
        if fmt:
            comparisons.append((fmt, audio.get("format")))
    else:
        codec = audio.get("codec")
        comparisons = [
            (
                wanted,
                codec.lower().replace("-", "_").replace(" ", "_")
                if isinstance(codec, str)
                else None,
            )
        ]
    if any(actual and expected != actual for expected, actual in comparisons):
        return "mismatch"
    return "match" if all(actual for _, actual in comparisons) else "unknown"


class OutputComparison(OutputAudio):
    """Show the comparison directly on the device page."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, sessions, sid, kind):
        super().__init__(sessions, sid, kind)
        self._attr_options = [
            "automatic",
            "policy",
            "match",
            "mismatch",
            "fallback",
            "restore_failed",
        ]
        self._attr_translation_key = "output_comparison"
        self._attr_unique_id = sid + "-output-comparison"
        self._attr_native_unit_of_measurement = None

    @property
    def native_value(self):
        audio = self.output()
        verdict = compare_output(audio, self.kind)
        if audio.get("fallback") == "restore_failed":
            return "restore_failed"
        if audio.get("fallback") and verdict != "mismatch":
            return "fallback"
        return None if verdict == "unknown" else verdict


class DelaySensor(SensorEntity):
    """Only expose the current transport of one unambiguous speaker route."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_unique_id = f"{sid}-{self._attr_translation_key}"
        self._attr_device_info = speaker_device(sessions, sid)

    async def async_added_to_hass(self):
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))

    def active_route(self):
        speaker = self.sessions.entry.data["speakers"].get(self.sid, {})
        owner = self.sessions.owners.get(speaker.get("device_key"))
        rows = [
            row
            for bid, rid in speaker.get("routes", {}).items()
            if (not owner or owner["bridge_id"] == bid)
            and (bridge := self.sessions.bridges.get(bid))
            and bridge.last_update_success
            for row in bridge.data["speakers"]
            if row.get("speaker_id") == self.sid
            and row.get("route_id") == rid
            and row.get("device_key") == speaker.get("device_key")
            and row.get("connection") == "connected"
        ]
        playing = [r for r in rows if r.get("playback") in ("playing", "paused")]
        rows = playing or rows
        return rows[0] if len(rows) == 1 else {}

    def report(self):
        report = self.active_route().get("a2dp_delay")
        return (
            report
            if isinstance(report, dict) and report.get("reporting") == "available"
            else {}
        )


class PlaybackMetric(DelaySensor):
    """Show only measurements for the current playback source."""

    def __init__(self, sessions, sid, name):
        self._attr_translation_key = name
        super().__init__(sessions, sid)
        if name == "buffer_ms":
            self._attr_native_unit_of_measurement = "ms"
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_device_class = SensorDeviceClass.DURATION

    @property
    def native_value(self):
        row = self.active_route()
        source = row.get("source")
        metrics = row.get("playback_metrics")
        if (
            row.get("playback") not in ("playing", "buffering", "paused")
            or source not in ("sendspin", "mpv")
            or not isinstance(metrics, dict)
            or (self.translation_key == "late_chunks" and source != "sendspin")
            or (self.translation_key == "cache_pauses" and source != "mpv")
        ):
            return None
        value = metrics.get(self.translation_key)
        return value if type(value) is int and value >= 0 else None


class DelayReporting(DelaySensor):
    _attr_translation_key = "delay_reporting"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, sessions, sid):
        super().__init__(sessions, sid)
        self._attr_options = ["confirmed", "unconfirmed"]

    @property
    def native_value(self):
        return "confirmed" if self.report() else "unconfirmed"


class BluetoothDelay(DelaySensor):
    _attr_translation_key = "bluetooth_delay"
    _attr_native_unit_of_measurement = "ms"

    @property
    def native_value(self):
        value = self.report().get("current_ms")
        return value if type(value) in (int, float) and 0 <= value <= 6553.5 else None
