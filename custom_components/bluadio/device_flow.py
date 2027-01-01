"""Explicit scan and approval for registering a Bluetooth device."""

from urllib.parse import quote

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import BridgeError
from .device_manager import DeviceStream
from .hid import HID_CONTROLS


class DeviceFlow(config_entries.ConfigSubentryFlow):
    """No registration is submitted until the user selects a candidate."""

    def __init__(self):
        self.bridge_id = None
        self.adapter_id = None
        self.scan_id = None
        self.request_id = None
        self.candidates = {}
        self.remove_key = None
        self.remove_label = None
        self.settings_key = None
        self.settings_revision = None
        self.hid_label = None
        self.rt = None

    @property
    def runtime(self):
        return self.rt if self.rt is not None else self._get_entry().runtime_data

    @property
    def current(self):
        entry = self._get_entry()
        return (
            entry.state is config_entries.ConfigEntryState.LOADED
            and self.rt is not None
            and entry.runtime_data is self.rt
            and not self.rt.closed
        )

    def available_bridges(self):
        return {
            bid: self.runtime.proxy_choice(bid)
            for bid, bridge in self.runtime.bridges.items()
            if DeviceStream(bridge, lambda: None).supported()
        }

    async def async_step_user(self, user_input=None):
        entry = self._get_entry()
        if (
            entry.state is not config_entries.ConfigEntryState.LOADED
            or self.runtime.closed
        ):
            return self.async_abort(reason="not_loaded")
        if self.rt is None:
            self.rt = entry.runtime_data
        if not self.current:
            return self.async_abort(reason="not_loaded")
        pending = self.runtime.data.get("device_registrations", {})
        actions = {
            "add": "Add",
            "settings": "Settings",
            "hid_controls": "Approved HID controls",
            "remove": "Remove",
        }
        if self.hass.config.language == "ko":
            actions["hid_controls"] = "HID 입력 승인"
        if pending:
            actions["resume"] = "Check previous registration"
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Required("action"): vol.In(actions)}),
            )
        action = user_input.get("action")
        if action == "resume":
            return await self.async_step_resume()
        if action == "remove":
            return await self.async_step_remove()
        if action == "settings":
            return await self.async_step_choose_settings()
        if action == "hid_controls":
            return await self.async_step_hid_device()
        if action != "add":
            return self.async_abort(reason="not_loaded")
        return await self.async_step_proxy()

    async def async_step_proxy(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        bridges = self.available_bridges()
        if not bridges:
            return self.async_abort(reason="unsupported")
        if user_input is None:
            return self.async_show_form(
                step_id="proxy",
                data_schema=vol.Schema({vol.Required("bridge"): vol.In(bridges)}),
            )
        if user_input.get("bridge") not in bridges:
            return self.async_abort(reason="unsupported")
        self.bridge_id = user_input["bridge"]
        return await self.async_step_adapter()

    async def async_step_resume(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        pending = self.runtime.data.get("device_registrations", {})
        options = {
            rid: self.runtime.proxy_choice(op["bridge_id"])
            for rid, op in pending.items()
            if op["bridge_id"] in self.runtime.bridges
        }
        if not options:
            return self.async_abort(reason="pending_unavailable")
        if user_input is None:
            return self.async_show_form(
                step_id="resume",
                data_schema=vol.Schema({vol.Required("request_id"): vol.In(options)}),
            )
        if user_input.get("request_id") not in options:
            return self.async_abort(reason="registration_unknown")
        self.request_id = user_input["request_id"]
        return await self.async_step_wait()

    async def async_step_adapter(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        bridge = self.runtime.bridges[self.bridge_id]
        if not DeviceStream(bridge, lambda: None).supported():
            return self.async_abort(reason="unsupported")
        adapters = {
            a["adapter_id"]: a.get("name") or a["adapter_id"]
            for a in bridge.data.get("adapters", [])
            if a.get("available") and a.get("transport") != "local"
        }
        if not adapters:
            return self.async_abort(reason="no_adapter")
        if user_input is None:
            return self.async_show_form(
                step_id="adapter",
                data_schema=vol.Schema({vol.Required("adapter"): vol.In(adapters)}),
            )
        if user_input.get("adapter") not in adapters:
            return self.async_abort(reason="no_adapter")
        self.adapter_id = user_input["adapter"]
        try:
            response = await bridge.client.request(
                "POST", "scans", {"scope": "devices", "adapter_id": self.adapter_id}
            )
            self.scan_id = response["scan_id"]
        except (BridgeError, KeyError):
            return self.async_abort(reason="scan_failed")
        return await self.async_step_scan()

    async def async_step_scan(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        bridge = self.runtime.bridges[self.bridge_id]
        try:
            scan = await bridge.client.request(
                "GET", "scans/" + quote(self.scan_id, safe="")
            )
            if scan.get("scan_id") != self.scan_id or not isinstance(
                scan.get("candidates"), list
            ):
                raise BridgeError("Invalid scan.")
            self.candidates = {
                c["candidate_id"]: c
                for c in scan["candidates"]
                if isinstance(c, dict)
                and c.get("candidate_id")
                and c.get("adapter_id") == self.adapter_id
                and c.get("scan_id") == self.scan_id
            }
        except BridgeError:
            return self.async_abort(reason="scan_failed")
        if user_input and (cid := user_input.get("candidate")):
            if cid not in self.candidates:
                return self.async_abort(reason="candidate_expired")
            try:
                self.request_id = await self.runtime.device_registrations.register(
                    self.bridge_id,
                    self.candidates[cid],
                    user_input.get("pairing_mode", "just_works"),
                )
            except BridgeError:
                return self.async_abort(reason="registration_unknown")
            return await self.async_step_wait()
        choices = {
            cid: f"{c.get('name') or 'Bluetooth'} ({c.get('address_suffix') or '?'})"
            for cid, c in self.candidates.items()
        }
        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema(
                {
                    vol.Optional("candidate"): vol.In(choices),
                    vol.Required("pairing_mode", default="just_works"): vol.In(
                        {"just_works": "Just works", "display_pin": "Display PIN"}
                    ),
                }
            ),
            description_placeholders={"status": str(scan.get("status", "unknown"))},
        )

    async def async_step_wait(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            try:
                if user_input.get("cancel"):
                    await self.runtime.device_registrations.cancel_registration(
                        self.request_id
                    )
                result = await self.runtime.device_registrations.finish(self.request_id)
            except BridgeError:
                return self.async_abort(reason="registration_unknown")
            if result.get("status") == "succeeded":
                return self.async_abort(reason="added")
            if result.get("status") in ("failed", "cancelled"):
                if result.get("error_code") == "outcome_unknown":
                    return self.async_abort(reason="registration_unknown")
                return await self.async_step_failed()
        pin = ""
        try:
            operation = await self.runtime.device_registrations.lookup(self.request_id)
            if operation.get("status") == "pending" and (
                job_id := operation.get("job_id")
            ):
                pending = self.runtime.data["device_registrations"][self.request_id]
                bridge = self.runtime.bridges[pending["bridge_id"]]
                job = await bridge.client.request(
                    "GET", "pairings/" + quote(job_id, safe="")
                )
                pin_data = job.get("pin")
                if isinstance(pin_data, dict) and isinstance(pin_data.get("code"), str):
                    pin = pin_data["code"]
        except (BridgeError, KeyError):
            pass
        return self.async_show_form(
            step_id="wait",
            data_schema=vol.Schema({vol.Optional("cancel", default=False): bool}),
            description_placeholders={"pin": pin},
        )

    async def async_step_remove(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        records = self.runtime.data.get("bluetooth_devices", {})
        if not records:
            return self.async_abort(reason="no_devices")
        options = {
            key: (rec.get("name") or "Bluetooth device")
            + " · "
            + self.runtime.proxy_choice(rec["bridge_id"])
            + " · "
            + rec["device_id"][:8]
            for key, rec in records.items()
            if rec["bridge_id"] in self.runtime.bridges
        }
        if not options:
            return self.async_abort(reason="pending_unavailable")
        if user_input is None:
            return self.async_show_form(
                step_id="remove",
                data_schema=vol.Schema({vol.Required("device"): vol.In(options)}),
            )
        self.remove_key = user_input["device"]
        if self.remove_key not in options:
            return self.async_abort(reason="no_devices")
        self.remove_label = options[self.remove_key]
        return await self.async_step_confirm_remove()

    async def async_step_confirm_remove(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="confirm_remove",
                data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
                description_placeholders={"device": self.remove_label},
            )
        if user_input.get("confirm") is not True:
            return self.async_abort(reason="cancelled")
        try:
            await self.runtime.device_registrations.queue_remove(self.remove_key)
        except BridgeError:
            return self.async_abort(reason="removal_failed")
        return self.async_abort(reason="removal_queued")

    async def async_step_failed(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="failed",
                data_schema=vol.Schema(
                    {vol.Required("acknowledge", default=False): bool}
                ),
            )
        if not user_input.get("acknowledge"):
            return self.async_abort(reason="registration_failed")
        try:
            await self.runtime.device_registrations.discard_failed(self.request_id)
        except BridgeError:
            return self.async_abort(reason="registration_unknown")
        return self.async_abort(reason="registration_failed")

    async def async_step_choose_settings(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        records = self.runtime.data.get("bluetooth_devices", {})
        options = {}
        for key, rec in records.items():
            stream = self.runtime.device_streams.get(rec["bridge_id"])
            device = (
                stream.devices.get(rec["device_id"])
                if stream and stream.available
                else None
            )
            if rec["bridge_id"] in self.runtime.bridges:
                name = (
                    (device.get("display_name") or device.get("name") or "Bluetooth")
                    if device
                    else (rec.get("name") or "Bluetooth device")
                    + " · offline · "
                    + rec["device_id"][:8]
                )
                options[key] = (
                    name + " · " + self.runtime.proxy_choice(rec["bridge_id"])
                )
        if not options:
            return self.async_abort(reason="settings_unavailable")
        if user_input is None:
            return self.async_show_form(
                step_id="choose_settings",
                data_schema=vol.Schema({vol.Required("device"): vol.In(options)}),
            )
        if user_input.get("device") not in options:
            return self.async_abort(reason="settings_unavailable")
        self.settings_key = user_input["device"]
        rec = records[self.settings_key]
        if (
            self.runtime.data.get("device_disable", {})
            .get(self.settings_key, {})
            .get("rejected")
        ):
            return await self.async_step_offline_settings()
        stream = self.runtime.device_streams.get(rec["bridge_id"])
        device = (
            stream.devices.get(rec["device_id"])
            if stream and stream.available
            else None
        )
        if not device:
            return await self.async_step_offline_settings()
        self.settings_revision = device.get("config_revision")
        return await self.async_step_settings()

    async def async_step_settings(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        rec = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        stream = self.runtime.device_streams.get(rec["bridge_id"]) if rec else None
        device = (
            stream.devices.get(rec["device_id"])
            if stream and stream.available
            else None
        )
        if not device or type(self.settings_revision) is not int:
            return self.async_abort(reason="settings_unavailable")
        if user_input is not None:
            try:
                await self.runtime.device_registrations.configure(
                    self.settings_key,
                    self.settings_revision,
                    user_input.get(
                        "battery", "battery" in device.get("enabled_features", [])
                    ),
                    user_input["reconnect"],
                    user_input.get("avrcp_mode"),
                )
            except BridgeError:
                return self.async_abort(reason="settings_unknown")
            return self.async_abort(reason="settings_saved")
        fields = {
            vol.Required(
                "reconnect", default=device.get("reconnect_policy") == "auto"
            ): bool
        }
        if "battery" in device.get("capabilities", []):
            fields[
                vol.Required(
                    "battery", default="battery" in device.get("enabled_features", [])
                )
            ] = bool
        if "avrcp" in device.get(
            "capabilities", []
        ) and "avrcp" in stream.bridge.data.get("capabilities", []):
            fields[
                vol.Required(
                    "avrcp_mode",
                    default=self.runtime.data.get("avrcp_modes", {}).get(
                        self.settings_key, "off"
                    ),
                )
            ] = vol.In(
                {
                    "off": "사용 안 함",
                    "event": "이벤트만",
                    "control": "재생 제어와 이벤트",
                }
                if self.hass.config.language == "ko"
                else {
                    "off": "Off",
                    "event": "Events only",
                    "control": "Playback control and events",
                }
            )
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(fields))

    async def async_step_offline_settings(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="offline_settings",
                data_schema=vol.Schema(
                    {
                        vol.Optional("battery", default=False): bool,
                        vol.Optional("reconnect", default=False): bool,
                        vol.Optional("avrcp", default=False): bool,
                    }
                ),
            )
        try:
            await self.runtime.device_registrations.queue_disable(
                self.settings_key,
                user_input.get("battery", False),
                user_input.get("reconnect", False),
                user_input.get("avrcp", False),
            )
        except BridgeError:
            return self.async_abort(reason="settings_unknown")
        return self.async_abort(reason="disable_queued")

    async def async_step_hid_device(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        options = {}
        for key, record in self.runtime.data.get("bluetooth_devices", {}).items():
            stream = self.runtime.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                isinstance(device, dict)
                and isinstance(device.get("capabilities"), list)
                and "hid_input" in device["capabilities"]
                and "hid_input" in stream.bridge.data.get("capabilities", [])
            ):
                options[key] = (
                    (record.get("name") or "Bluetooth device")
                    + " · "
                    + self.runtime.proxy_choice(record["bridge_id"])
                    + " · "
                    + record["device_id"][:8]
                )
        if not options:
            return self.async_abort(reason="hid_unavailable")
        if user_input is None:
            return self.async_show_form(
                step_id="hid_device",
                data_schema=vol.Schema({vol.Required("device"): vol.In(options)}),
            )
        if user_input.get("device") not in options:
            return self.async_abort(reason="hid_unavailable")
        self.settings_key = user_input["device"]
        self.hid_label = options[self.settings_key]
        record = self.runtime.data["bluetooth_devices"][self.settings_key]
        device = self.runtime.device_streams[record["bridge_id"]].devices[
            record["device_id"]
        ]
        self.settings_revision = device.get("config_revision")
        return await self.async_step_hid_controls()

    async def async_step_hid_controls(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        record = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        stream = (
            self.runtime.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        if not isinstance(device, dict) or type(self.settings_revision) is not int:
            return self.async_abort(reason="hid_unavailable")
        if user_input is not None:
            features = device.get("enabled_features")
            if not isinstance(features, list):
                return self.async_abort(reason="hid_unavailable")
            try:
                await self.runtime.device_registrations.configure(
                    self.settings_key,
                    self.settings_revision,
                    "battery" in features,
                    device.get("reconnect_policy") == "auto",
                    hid_controls=user_input.get("controls", []),
                )
            except BridgeError:
                return self.async_abort(reason="settings_unknown")
            return self.async_abort(reason="settings_saved")
        selector = SelectSelector(
            SelectSelectorConfig(
                options=list(HID_CONTROLS),
                multiple=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
        return self.async_show_form(
            step_id="hid_controls",
            description_placeholders={"device": self.hid_label},
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        "controls",
                        default=self.runtime.data.get("hid_controls", {}).get(
                            self.settings_key, []
                        ),
                    ): selector
                }
            ),
        )
