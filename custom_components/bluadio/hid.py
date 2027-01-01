"""Approved HID events without input capture or replay."""

import math
import re

from homeassistant.helpers.recorder import DATA_INSTANCE

from .hid_keys import KEY_NAMES

HID_EVENT = "bluadio_hid_input"


def detail_events_allowed(hass):
    """Never publish raw controls to a Recorder that would persist this event."""
    recorder = hass.data.get(DATA_INSTANCE)
    if recorder is None:
        return True
    excluded = getattr(recorder, "exclude_event_types", None)
    return isinstance(excluded, (set, frozenset)) and HID_EVENT in excluded


LEGACY_CONTROLS = (
    "key_esc",
    "key_backspace",
    "key_tab",
    "key_q",
    "key_w",
    "key_e",
    "key_r",
    "key_t",
    "key_y",
    "key_u",
    "key_i",
    "key_o",
    "key_p",
    "key_enter",
    "key_a",
    "key_s",
    "key_d",
    "key_f",
    "key_g",
    "key_h",
    "key_j",
    "key_k",
    "key_l",
    "key_z",
    "key_x",
    "key_c",
    "key_v",
    "key_b",
    "key_n",
    "key_m",
    "key_space",
    "key_f1",
    "key_f2",
    "key_f3",
    "key_f4",
    "key_f5",
    "key_f6",
    "key_f7",
    "key_f8",
    "key_f9",
    "key_f10",
    "key_f11",
    "key_f12",
    "key_home",
    "key_up",
    "key_pageup",
    "key_left",
    "key_right",
    "key_end",
    "key_down",
    "key_pagedown",
    "key_delete",
    "key_mute",
    "key_volumedown",
    "key_volumeup",
    "key_pause",
    "key_stop",
    "key_nextsong",
    "key_playpause",
    "key_previoussong",
    "key_stopcd",
    "key_playcd",
    "key_pausecd",
    "key_play",
    "btn_left",
    "btn_right",
    "btn_middle",
    "btn_side",
    "btn_extra",
    "btn_south",
    "btn_east",
    "btn_north",
    "btn_west",
    "btn_tl",
    "btn_tr",
    "btn_select",
    "btn_start",
    "btn_mode",
    "btn_thumbl",
    "btn_thumbr",
    "btn_dpad_up",
    "btn_dpad_down",
    "btn_dpad_left",
    "btn_dpad_right",
    "abs_x",
    "abs_y",
    "abs_z",
    "abs_rx",
    "abs_ry",
    "abs_rz",
    "abs_hat0x",
    "abs_hat0y",
    "rel_wheel",
    "rel_motion",
)


HID_CONTROLS = (
    *KEY_NAMES.values(),
    *(k for k in LEGACY_CONTROLS if k.startswith(("rel_", "abs_"))),
)


def supported_controls(device):
    return HID_CONTROLS if device.get("standard_hid_keys") is True else LEGACY_CONTROLS


def input_profile(device):
    """Use names only for editable suggestions when disabled HID has no subtype."""
    hid = device.get("hid")
    subtype = hid.get("subtype") if isinstance(hid, dict) else None
    if subtype is None:
        name = device.get("device_name") or device.get("name")
        if isinstance(name, str):
            if re.search(r"\b(?:mouse|trackball)\b|마우스|트랙볼", name, re.IGNORECASE):
                subtype = "mouse"
            elif re.search(r"\bgamepad\b|게임패드", name, re.IGNORECASE):
                subtype = "gamepad"
            elif re.search(
                r"\b(keyboard|keypad|remote)\b|키보드|키패드|리모컨",
                name,
                re.IGNORECASE,
            ):
                subtype = "keyboard"
    return subtype


def default_controls(device, profile=None):
    """Keep requests compatible with older proxies."""
    if device.get("standard_hid_keys") is True:
        # The proxy may identify the gamepad only after HID is enabled.
        # Both endpoints gate actual axis events on verified gamepad status.
        return [*KEY_NAMES.values(), "rel_wheel", "abs_hat0x", "abs_hat0y"]
    subtype = profile or input_profile(device)
    mouse = ("btn_left", "btn_right", "btn_middle", "btn_side", "btn_extra")
    if subtype == "mouse":
        return [*mouse, "rel_wheel"]
    if subtype == "gamepad":
        return [
            item
            for item in LEGACY_CONTROLS
            if item.startswith(("btn_", "abs_hat")) and item not in mouse
        ]
    return [item for item in LEGACY_CONTROLS if item.startswith("key_")]


MEDIA_CONTROLS = frozenset(
    {
        "key_playpause",
        "key_play",
        "key_playcd",
        "key_pause",
        "key_pausecd",
        "key_stop",
        "key_stopcd",
        "key_nextsong",
        "key_previoussong",
    }
)
HID_ACTIONS = (
    "press",
    "release",
    "repeat",
    "scroll_up",
    "scroll_down",
    "axis",
    "move",
    "short_press",
    "long_press",
    "double_press",
)


class HidInputManager:
    """Dispatch only controls independently approved here and by the proxy."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.listeners = {}
        self.ptt_listeners = {}
        hass = getattr(sessions, "hass", None)
        entry = getattr(sessions, "entry", None)
        if hass is not None and getattr(entry, "entry_id", None):
            self.trigger_listeners = hass.data.setdefault(
                "bluadio_hid_triggers", {}
            ).setdefault(entry.entry_id, {})
        else:
            self.trigger_listeners = {}
        self.revoking = set()
        self.learning_pending = set()

    async def handle(self, bridge_id, event):
        sessions = self.sessions
        if sessions.closed:
            return
        stream = sessions.device_streams.get(bridge_id)
        bridge = sessions.bridges.get(bridge_id)
        did = event.get("device_id")
        data = event.get("data")
        key = f"{bridge_id}/{did}"
        record = sessions.data.get("bluetooth_devices", {}).get(key)
        if (
            not record
            or not isinstance(data, dict)
            or not stream
            or not bridge
            or not stream.available
            or not stream.supported()
            or "hid_input" not in bridge.data.get("capabilities", [])
            or event.get("stream_id") != stream.stream_id
            or key in sessions.data.get("device_disable", {})
            or key in sessions.data.get("device_removals", {})
            or sessions.data.get("hid_enabled", {}).get(key) is not True
            or key in self.revoking
            or key in self.learning_pending
        ):
            return
        device = stream.devices.get(did)
        if (
            not isinstance(device, dict)
            or device.get("device_id") != did
            or device.get("device_key") != record.get("device_key")
            or device.get("adapter_id") != record.get("adapter_id")
            or device.get("connected") is not True
            or not isinstance(device.get("connection_epoch"), str)
            or not device["connection_epoch"]
            or data.get("connection_epoch") != device["connection_epoch"]
            or data.get("source") != "hid"
            or not isinstance(device.get("capabilities"), list)
            or "hid_input" not in device["capabilities"]
            or not isinstance(device.get("enabled_features"), list)
            or "hid_input" not in device["enabled_features"]
            or not isinstance(device.get("input_allowlist"), list)
        ):
            return
        status = device.get("hid")
        if not isinstance(status, dict) or status.get("state") != "connected":
            return
        control, action, value = (
            data.get("control"),
            data.get("action"),
            data.get("value"),
        )
        approved = sessions.data.get("hid_controls", {}).get(key, [])
        if (
            control not in HID_CONTROLS
            or not isinstance(approved, list)
            or control not in approved
            or control not in device["input_allowlist"]
            or action not in HID_ACTIONS
        ):
            return
        if (
            control in MEDIA_CONTROLS
            and device.get("media_input_source") == "avrcp"
            and "avrcp" in device["enabled_features"]
        ):
            return
        if control == "rel_motion":
            interval = device.get("pointer_interval_ms")
            if (
                status.get("subtype") != "mouse"
                or type(interval) is not int
                or not 100 <= interval <= 5000
                or action != "move"
                or not isinstance(value, dict)
                or set(value) != {"dx", "dy"}
                or any(
                    type(v) is not int or not -(2**53) < v < 2**53
                    for v in value.values()
                )
                or not any(value.values())
            ):
                return
        elif control == "rel_wheel":
            if (action, value) not in (("scroll_up", 1), ("scroll_down", -1)) or type(
                value
            ) is not int:
                return
        elif control.startswith("abs_"):
            if (
                status.get("subtype") != "gamepad"
                or action != "axis"
                or type(value) not in (int, float)
                or not -1 <= value <= 1
                or not math.isfinite(value)
            ):
                return
        elif (
            action
            not in (
                "press",
                "release",
                "repeat",
                "short_press",
                "long_press",
                "double_press",
            )
            or value is not None
        ):
            return
        if callback := self.listeners.get(key):
            callback(action, control, value)
        if action in ("press", "release"):
            for callback in tuple(self.ptt_listeners.get(key, ())):
                callback(action, control)
        gestures = device.get("gesture_controls")
        if isinstance(gestures, list) and control in gestures:
            for callback in tuple(self.trigger_listeners.get(key, ())):
                callback(action, control, sessions)
