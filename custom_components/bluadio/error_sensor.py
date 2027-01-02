"""Per-device error timestamps with a small, safe diagnostic snapshot."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .api import BridgeError
from .const import DOMAIN
from .registry import PROXY, SPEAKER, device_uses_speaker, speaker_device
from .update_issues import ERRORS as UPDATE_ERRORS

CODES = {
    *UPDATE_ERRORS,
    "adapter_unavailable",
    "avrcp_unavailable",
    "audio_input_failed",
    "bond_missing",
    "buffer_overflow",
    "busy",
    "connect_failed",
    "device_in_use",
    "disconnected",
    "invalid_argument",
    "invalid_state",
    "lease_expired",
    "media_unauthorized",
    "origin_denied",
    "outcome_unknown",
    "paused_flapping",
    "permission_denied",
    "playback_failed",
    "preemption_blocked",
    "proxy_unavailable",
    "restore_failed",
    "sendspin_lead_time_insufficient",
    "sendspin_request_expired",
    "server_connect_failed",
    "server_disconnected",
    "route_missing",
    "no_controller",
    "sendspin_not_ready",
    "rejected",
    "sink_missing",
    "source_mismatch",
    "stale_revision",
    "state_report_failed",
    "timeout",
    "unsupported_feature",
    "unsupported_media",
    "unsupported_profile",
    "volume_axis_locked",
    "volume_changed",
}
OPERATIONS = {
    "command",
    "playback",
    "sendspin",
    "reconnect",
    "avrcp",
    "connect",
    "disconnect",
    "restore-output",
    "settings",
    "volume_sync",
    "audio_input",
    "hid",
    "update",
    "proxy",
}


def safe(value, allowed):
    return value if isinstance(value, str) and value in allowed else "other"


@asynccontextmanager
async def observe_failure(sessions, key, operation):
    """Report failed local requests without exposing response bodies or retrying."""
    try:
        yield
    except BridgeError as err:
        record = sessions.data.get("bluetooth_devices", {}).get(key)
        if record and getattr(sessions, "error_listeners", None):
            target = (
                record["speaker_id"] if device_uses_speaker(sessions, record) else key
            )
            listener = sessions.error_listeners.get(target)
            if listener:
                listener.record_request(
                    operation,
                    err.code or err.translation_key or "outcome_unknown",
                    err.status,
                )
        raise


class LastErrorTime(SensorEntity, RestoreEntity):
    """Retain the last failure across recovery and coordinator refreshes."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_error_at"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False
    _attr_native_value = None

    def __init__(self, sessions, key, kind):
        self.sessions = sessions
        self.key = key
        self.kind = kind
        self._attr_unique_id = key + "-last-error-at"
        self._attr_extra_state_attributes = {}
        self.active = set()
        self._update_attempt = None
        if kind == SPEAKER:
            self._attr_device_info = speaker_device(sessions, key)
        elif kind == PROXY:
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, key)})
        else:
            from .binary_sensor import DeviceConnection

            self._attr_device_info = DeviceConnection(sessions, key).device_info

    def _record(self, at, operation, code, origin, status=None):
        if self._attr_native_value and at <= self._attr_native_value:
            return
        self._attr_native_value = at
        self._attr_extra_state_attributes = {
            "operation": safe(operation, OPERATIONS),
            "error_code": safe(code, CODES),
            "time_source": origin,
            "http_status": status
            if type(status) is int and 400 <= status <= 599
            else None,
        }

    def record_request(self, operation, code, status):
        self._record(dt_util.utcnow(), operation, code, "home_assistant", status)
        self.async_write_ha_state()

    def _reported(self, row):
        error = row.get("last_error")
        if not isinstance(error, dict):
            return False
        at = error.get("at")
        if (
            type(at) not in (int, float)
            or not 0 < at <= dt_util.utcnow().timestamp() + 60
        ):
            return False
        self._record(
            datetime.fromtimestamp(at, UTC),
            error.get("operation"),
            error.get("code"),
            "proxy",
        )
        return True

    def _errors(self):
        rt = self.sessions
        if self.kind == PROXY:
            bridge = rt.bridges.get(self.key)
            if not bridge:
                return
            if not bridge.last_update_success:
                yield "proxy", "proxy_unavailable"
                return
            report = bridge.data.get("update") or {}
            if report.get("error_code") and report.get("status") in (
                "failed",
                "rolled_back",
                "idle",
            ):
                if self._reported(report):
                    return
                attempt = (report.get("request_id"), safe(report["error_code"], CODES))
                if self._update_attempt != attempt:
                    self._update_attempt = attempt
                    if report.get("status") != "idle":
                        self._record(dt_util.utcnow(), "update", attempt[1], "observed")
            return
        if self.kind == SPEAKER:
            speaker = rt.entry.data["speakers"].get(self.key, {})
            for bid, route in speaker.get("routes", {}).items():
                bridge = rt.bridges.get(bid)
                if not bridge or not bridge.last_update_success:
                    continue
                for row in bridge.data.get("speakers", []):
                    if (
                        row.get("speaker_id") == self.key
                        and row.get("route_id") == route
                        and not self._reported(row)
                        and row.get("error_code")
                    ):
                        yield "playback", safe(row["error_code"], CODES)
            if manager := getattr(rt, "sendspin", None):
                state = manager.speaker_stream_state(self.key) or {}
                if not self._reported(state) and state.get("failure_reason"):
                    yield "sendspin", safe(state["failure_reason"], CODES)
        for key, record in rt.data.get("bluetooth_devices", {}).items():
            if key != self.key and not (
                self.kind == SPEAKER
                and record.get("speaker_id") == self.key
                and device_uses_speaker(rt, record)
            ):
                continue
            stream = rt.device_streams.get(record["bridge_id"])
            if not stream or not stream.available:
                continue
            device = stream.devices.get(record["device_id"]) or {}
            if (
                device.get("device_key") != record["device_key"]
                or device.get("adapter_id") != record["adapter_id"]
            ):
                continue
            self._reported(device)
            if device.get("profile_transition") == "restore_failed":
                yield "restore-output", "restore_failed"
            if device.get("reconnect_state") == "paused_flapping":
                yield "reconnect", "paused_flapping"
            hid = device.get("hid")
            if isinstance(hid, dict) and hid.get("state") == "permission_denied":
                yield "hid", "permission_denied"
            if stream.capture_states.get(record["device_id"], (False, None))[0] is None:
                yield "audio_input", "audio_input_failed"

    def _refresh(self, initial=False):
        before = self._attr_native_value
        active = set(self._errors())
        for operation, code in sorted(active - self.active):
            if (
                initial
                and self._attr_extra_state_attributes.get("operation") == operation
                and self._attr_extra_state_attributes.get("error_code") == code
            ):
                continue
            self._record(dt_util.utcnow(), operation, code, "observed")
        self.active = active
        if not initial and before != self._attr_native_value:
            self.async_write_ha_state()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if previous := await self.async_get_last_state():
            at = dt_util.parse_datetime(previous.state)
            attrs = previous.attributes
            if at and at.tzinfo and at <= dt_util.utcnow() + timedelta(minutes=1):
                self._record(
                    at,
                    attrs.get("operation"),
                    attrs.get("error_code"),
                    safe(
                        attrs.get("time_source"),
                        {"proxy", "home_assistant", "observed"},
                    ),
                    attrs.get("http_status"),
                )
        rt = self.sessions
        rt.error_listeners[self.key] = self
        self.async_on_remove(lambda: rt.error_listeners.pop(self.key, None))
        if self.kind != PROXY:
            rt.device_callbacks.append(self._refresh)
            self.async_on_remove(lambda: rt.device_callbacks.remove(self._refresh))
        self._listen()
        self._refresh(initial=True)

    def promote(self, sid):
        """Keep the device's timestamp and entity when adding speaker output."""
        self.sessions.error_listeners.pop(self.key, None)
        self.key = sid
        self.kind = SPEAKER
        self._attr_unique_id = sid + "-last-error-at"
        self.sessions.error_listeners[sid] = self
        self._listen()

    def _listen(self):
        rt = self.sessions
        if self.kind == SPEAKER and (manager := getattr(rt, "sendspin", None)):
            manager.callbacks.append(self._refresh)
            self.async_on_remove(lambda: manager.callbacks.remove(self._refresh))
        if self.kind in (PROXY, SPEAKER):
            for bid, bridge in rt.bridges.items():
                if self.kind == SPEAKER or bid == self.key:
                    self.async_on_remove(bridge.async_add_listener(self._refresh))
