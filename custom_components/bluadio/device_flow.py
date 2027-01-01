"""Explicit scan and approval for registering a Bluetooth device."""

import asyncio
from urllib.parse import quote
from uuid import uuid4

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import BridgeError
from .device_manager import DeviceStream
from .hid import HID_CONTROLS, MEDIA_CONTROLS
from .hid_learning import learn_button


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
        self.learning = False
        self.learn_task = None
        self.learned_control = None
        self.learned_epoch = None
        self.button_id = None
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
            "learn_button": "Learn a button",
            "manage_buttons": "Edit learned buttons",
            "assist": "Configure Assist",
            "remove": "Remove",
        }
        if self.hass.config.language == "ko":
            actions["hid_controls"] = "HID 입력 승인"
            actions["learn_button"] = "버튼 학습"
            actions["manage_buttons"] = "학습한 버튼 편집"
            actions["assist"] = "Assist 설정"
        if pending:
            actions["resume"] = "Check previous registration"
        if self.runtime.data.get("hid_button_cleanup"):
            actions["button_cleanup"] = (
                "버튼 삭제 마무리"
                if self.hass.config.language == "ko"
                else "Finish button deletion"
            )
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
        if action == "learn_button":
            self.learning = True
            return await self.async_step_hid_device()
        if action == "manage_buttons":
            return await self.async_step_choose_button()
        if action == "button_cleanup":
            return await self.async_step_button_cleanup()
        if action == "assist":
            return await self.async_step_assist_device()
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

    async def async_step_assist_device(self, user_input=None):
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
                and "audio_input" in device["capabilities"]
            ):
                options[key] = (
                    f"{record.get('name') or 'Bluetooth device'} · {self.runtime.proxy_choice(record['bridge_id'])} · {record['device_id'][:8]}"
                )
        if not options:
            return self.async_abort(reason="assist_unavailable")
        if user_input is None:
            return self.async_show_form(
                step_id="assist_device",
                data_schema=vol.Schema({vol.Required("device"): vol.In(options)}),
            )
        if user_input.get("device") not in options:
            return self.async_abort(reason="assist_unavailable")
        self.settings_key = user_input["device"]
        self.hid_label = options[self.settings_key]
        return await self.async_step_assist_settings()

    async def async_step_assist_settings(self, user_input=None):
        from . import setup_assist_platform

        if not self.current:
            return self.async_abort(reason="not_loaded")
        if not await setup_assist_platform(self.hass, self._get_entry()):
            return self.async_abort(reason="assist_setup_needed")
        if not self.current:
            return self.async_abort(reason="not_loaded")
        from homeassistant.components.assist_pipeline import async_get_pipelines

        record = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        if not record:
            return self.async_abort(reason="assist_unavailable")
        outputs = {
            sid: speaker.get("name") or sid
            for sid, speaker in self._get_entry().data.get("speakers", {}).items()
            if not speaker.get("deleting")
            and speaker.get("fixed")
            and speaker.get("fixed") in speaker.get("routes", {})
            and speaker.get("device_key")
        }
        pipelines = {
            pipeline.id: pipeline.name
            for pipeline in async_get_pipelines(self.hass)
            if pipeline.stt_engine and pipeline.tts_engine
        }
        if not outputs or not pipelines:
            return self.async_abort(reason="assist_setup_needed")
        stream = self.runtime.device_streams.get(record["bridge_id"])
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available
            else None
        )
        controls = self.runtime.data.get("hid_controls", {}).get(self.settings_key, [])
        gestures = (
            device.get("gesture_controls", []) if isinstance(device, dict) else []
        )
        ptt_options = {"": "None"}
        if isinstance(controls, list) and isinstance(gestures, list):
            ptt_options.update(
                {
                    item: item
                    for item in controls
                    if isinstance(item, str)
                    and item.startswith(("key_", "btn_"))
                    and item not in gestures
                }
            )
        if user_input is None:
            return self.async_show_form(
                step_id="assist_settings",
                description_placeholders={"device": self.hid_label},
                data_schema=vol.Schema(
                    {
                        vol.Required("output"): vol.In(outputs),
                        vol.Required("pipeline"): vol.In(pipelines),
                        vol.Optional("ptt", default=""): vol.In(ptt_options),
                        vol.Optional("same_headset", default=False): bool,
                    }
                ),
            )
        output_id, pipeline_id, ptt = (
            user_input.get("output"),
            user_input.get("pipeline"),
            user_input.get("ptt", ""),
        )
        if (
            output_id not in outputs
            or pipeline_id not in pipelines
            or ptt not in ptt_options
        ):
            return self.async_abort(reason="assist_setup_needed")
        speaker = self._get_entry().data["speakers"][output_id]
        same_headset = speaker.get("device_key") == record.get("device_key")
        if same_headset:
            if (
                user_input.get("same_headset") is not True
                or not isinstance(device, dict)
                or "output_recovery" not in stream.bridge.data.get("capabilities", [])
                or speaker.get("fixed") != record.get("bridge_id")
                or output_id != record.get("speaker_id")
                or type(device.get("config_revision")) is not int
                or not isinstance(device.get("enabled_features"), list)
            ):
                return self.async_abort(reason="assist_setup_needed")
            try:
                await self.runtime.device_registrations.configure(
                    self.settings_key,
                    device["config_revision"],
                    "battery" in device["enabled_features"],
                    device.get("reconnect_policy") == "auto",
                    same_headset_switching=True,
                )
            except BridgeError:
                return self.async_abort(reason="assist_unavailable")
        configuration = {
            "output_id": output_id,
            "output_key": speaker["device_key"],
            "bridge_id": speaker["fixed"],
            "route_id": speaker["routes"][speaker["fixed"]],
            "pipeline_id": pipeline_id,
            "ptt_control": ptt,
            "same_headset": same_headset,
        }
        async with self.runtime.device_registrations.lock:
            options_data = self.runtime.data.setdefault("audio_assist", {})
            old = options_data.get(self.settings_key)
            options_data[self.settings_key] = configuration
            try:
                await self.runtime.save()
            except BaseException:
                if old is None:
                    options_data.pop(self.settings_key, None)
                else:
                    options_data[self.settings_key] = old
                raise
        self.runtime.device_changed()
        return self.async_abort(reason="settings_saved")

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
        if self.learning:
            return await self.async_step_learn_start()
        return await self.async_step_hid_controls()

    async def async_step_learn_start(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="learn_start",
                description_placeholders={"device": self.hid_label},
            )
        tasks = getattr(self.runtime, "hid_learning_tasks", None)
        if tasks is None:
            tasks = self.runtime.hid_learning_tasks = {}
        if self.settings_key in tasks and not tasks[self.settings_key].done():
            return self.async_abort(reason="learn_failed")
        # Reserve learning before awaiting capture cleanup so a new PTT cannot
        # start while its eventual release would be consumed by learning.
        reservation = asyncio.current_task()
        tasks[self.settings_key] = reservation
        try:
            satellite = self.runtime.assist_entities.get(self.settings_key)
            if (
                satellite
                and satellite.ptt_run
                and satellite.run_task
                and not satellite.run_task.done()
            ):
                satellite.run_task.cancel()
                try:
                    await satellite.run_task
                except asyncio.CancelledError:
                    if reservation.cancelling():
                        raise
            self.learn_task = self._get_entry().async_create_background_task(
                self.hass,
                learn_button(self.runtime, self.settings_key),
                "Bluadio learn button",
            )
        finally:
            if tasks.get(self.settings_key) is reservation:
                tasks.pop(self.settings_key, None)
        tasks[self.settings_key] = self.learn_task
        self.learn_task.add_done_callback(
            lambda task: (
                tasks.pop(self.settings_key, None)
                if tasks.get(self.settings_key) is task
                else None
            )
        )
        return self.async_show_progress(
            step_id="learn_wait", progress_action="learn", progress_task=self.learn_task
        )

    async def async_step_learn_wait(self, user_input=None):
        if not self.learn_task.done():
            return self.async_show_progress(
                step_id="learn_wait",
                progress_action="learn",
                progress_task=self.learn_task,
            )
        return self.async_show_progress_done(next_step_id="learn_confirm")

    async def async_step_learn_confirm(self, user_input=None):
        if not self.current or self.learn_task.cancelled():
            return self.async_abort(reason="not_loaded")
        if self.learned_control is None:
            try:
                self.learned_control, self.learned_epoch = self.learn_task.result()
            except (
                BridgeError,
                aiohttp.ClientError,
                TimeoutError,
                StopAsyncIteration,
                ValueError,
            ):
                return self.async_abort(reason="learn_failed")
        if user_input is None:
            return self.async_show_form(
                step_id="learn_confirm",
                description_placeholders={
                    "device": self.hid_label,
                    "control": self.learned_control,
                },
                data_schema=vol.Schema(
                    {
                        vol.Required("name"): vol.All(str, vol.Length(min=1, max=80)),
                        vol.Required("actions"): SelectSelector(
                            SelectSelectorConfig(
                                options=["short_press", "long_press", "double_press"],
                                multiple=True,
                                mode=SelectSelectorMode.DROPDOWN,
                            )
                        ),
                    }
                ),
            )
        actions = user_input.get("actions")
        name = user_input.get("name", "").strip()
        if (
            not name
            or not isinstance(actions, list)
            or not actions
            or any(
                action not in ("short_press", "long_press", "double_press")
                for action in actions
            )
        ):
            return self.async_abort(reason="learn_failed")
        record = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        stream = (
            self.runtime.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available
            else None
        )
        if (
            not isinstance(device, dict)
            or device.get("connection_epoch") != self.learned_epoch
            or device.get("connected") is not True
            or self.runtime.data.get("hid_enabled", {}).get(self.settings_key)
            is not True
            or self.settings_key in self.runtime.data.get("device_disable", {})
            or self.settings_key in self.runtime.data.get("device_removals", {})
        ):
            return self.async_abort(reason="learn_failed")
        features = device.get("enabled_features")
        gestures = device.get("gesture_controls", [])
        if not isinstance(features, list) or not isinstance(gestures, list):
            return self.async_abort(reason="learn_failed")
        if (
            self.learned_control in MEDIA_CONTROLS
            and device.get("media_input_source") == "avrcp"
            and "avrcp" in features
        ):
            return self.async_abort(reason="learn_media_conflict")
        controls = list(
            self.runtime.data.get("hid_controls", {}).get(self.settings_key, [])
        )
        gestures = [item for item in gestures if item in controls]
        owns_approval = self.learned_control not in controls
        if self.learned_control not in controls:
            controls.append(self.learned_control)
        if self.learned_control not in gestures:
            gestures = [*gestures, self.learned_control]
        try:
            await self.runtime.device_registrations.configure(
                self.settings_key,
                self.settings_revision,
                "battery" in features,
                device.get("reconnect_policy") == "auto",
                hid_controls=controls,
                hid_gesture_controls=gestures,
                learned_button={
                    "id": str(uuid4()),
                    "name": name,
                    "control": self.learned_control,
                    "actions": actions,
                    "owns_approval": owns_approval,
                },
                learned_epoch=self.learned_epoch,
            )
        except BridgeError:
            return self.async_abort(
                reason="button_cleanup_pending"
                if self.settings_key in self.runtime.data.get("hid_button_cleanup", {})
                else "settings_unknown"
            )
        self.learned_control = None
        self.learned_epoch = None
        return self.async_abort(reason="settings_saved")

    def async_remove(self):
        """Cancel the private stream when the flow is closed."""
        if self.learn_task and not self.learn_task.done():
            self.learn_task.cancel()
        self.learned_control = None
        self.learned_epoch = None

    async def async_step_choose_button(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        options = {}
        for key, buttons in self.runtime.data.get("hid_buttons", {}).items():
            record = self.runtime.data.get("bluetooth_devices", {}).get(key)
            if not record or not isinstance(buttons, list):
                continue
            for button in buttons:
                options[button["id"]] = (
                    key,
                    (
                        f"{button['name']} · {record.get('name') or 'Bluetooth device'}"
                        f" · {record['device_id'][:8]} · {button['id'][:8]}"
                    ),
                )
        if not options:
            return self.async_abort(reason="no_buttons")
        if user_input is None:
            return self.async_show_form(
                step_id="choose_button",
                data_schema=vol.Schema(
                    {
                        vol.Required("button"): vol.In(
                            {bid: label for bid, (_, label) in options.items()}
                        )
                    }
                ),
            )
        self.button_id = user_input.get("button")
        if self.button_id not in options:
            return self.async_abort(reason="no_buttons")
        self.settings_key = options[self.button_id][0]
        self.hid_label = options[self.button_id][1]
        return await self.async_step_edit_button()

    async def async_step_edit_button(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        manager = self.runtime.device_registrations
        async with manager.lock:
            buttons = self.runtime.data.get("hid_buttons", {}).get(
                self.settings_key, []
            )
            button = next(
                (item for item in buttons if item.get("id") == self.button_id), None
            )
            if not button:
                return self.async_abort(reason="no_buttons")
            if user_input is None:
                return self.async_show_form(
                    step_id="edit_button",
                    description_placeholders={"device": self.hid_label},
                    data_schema=vol.Schema(
                        {
                            vol.Required("name", default=button["name"]): vol.All(
                                str, vol.Length(min=1, max=80)
                            ),
                            vol.Required(
                                "actions", default=button["actions"]
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=[
                                        "short_press",
                                        "long_press",
                                        "double_press",
                                    ],
                                    multiple=True,
                                    mode=SelectSelectorMode.DROPDOWN,
                                )
                            ),
                            vol.Optional("delete", default=False): bool,
                        }
                    ),
                )
            if user_input.get("delete"):
                return await self.async_step_delete_button()
            name = user_input.get("name", "").strip()
            actions = user_input.get("actions")
            if (
                not name
                or not isinstance(actions, list)
                or not actions
                or any(
                    action not in ("short_press", "long_press", "double_press")
                    for action in actions
                )
            ):
                return self.async_abort(reason="learn_failed")
            updated = [
                {**item, "name": name, "actions": actions} if item is button else item
                for item in buttons
            ]
            self.runtime.data["hid_buttons"][self.settings_key] = updated
            try:
                await self.runtime.save()
            except BaseException:
                self.runtime.data["hid_buttons"][self.settings_key] = buttons
                raise
        return self.async_abort(reason="settings_saved")

    async def async_step_delete_button(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="delete_button",
                description_placeholders={"device": self.hid_label},
                data_schema=vol.Schema({vol.Required("confirm"): bool}),
            )
        if user_input.get("confirm") is not True:
            return self.async_abort(reason="cancelled")
        if self.settings_key in self.runtime.data.get("hid_button_cleanup", {}):
            return self.async_abort(reason="button_cleanup_pending")
        buttons = self.runtime.data.get("hid_buttons", {}).get(self.settings_key, [])
        button = next(
            (item for item in buttons if item.get("id") == self.button_id), None
        )
        record = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        stream = (
            self.runtime.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available
            else None
        )
        if not button or not isinstance(device, dict):
            return self.async_abort(reason="settings_unavailable")
        remaining = [dict(item) for item in buttons if item.get("id") != self.button_id]
        same = [item for item in remaining if item.get("control") == button["control"]]
        controls = list(
            self.runtime.data.get("hid_controls", {}).get(self.settings_key, [])
        )
        if button.get("owns_approval"):
            if same:
                same[0]["owns_approval"] = True
            else:
                controls = [item for item in controls if item != button["control"]]
        gestures = device.get("gesture_controls", [])
        features = device.get("enabled_features")
        if not isinstance(gestures, list) or not isinstance(features, list):
            return self.async_abort(reason="settings_unavailable")
        gestures = [
            item
            for item in gestures
            if item in controls and (item != button["control"] or same)
        ]
        # Revoke locally before contacting the proxy. An uncertain response must
        # never restore a deleted trigger or a control granted by this learning.
        async with self.runtime.device_registrations.lock:
            if self.runtime.data.get("hid_buttons", {}).get(
                self.settings_key
            ) != buttons or self.settings_key in self.runtime.data.get(
                "hid_button_cleanup", {}
            ):
                return self.async_abort(reason="settings_unknown")
            self.runtime.data["hid_buttons"][self.settings_key] = remaining
            self.runtime.data.setdefault("hid_controls", {})[self.settings_key] = (
                controls
            )
            self.runtime.data.setdefault("hid_button_cleanup", {})[
                self.settings_key
            ] = button["control"]
            try:
                await self.runtime.save()
            except BaseException:
                self.runtime.hid.revoking.add(self.settings_key)
                raise
        try:
            await self.runtime.device_registrations.configure(
                self.settings_key,
                device.get("config_revision"),
                "battery" in features,
                device.get("reconnect_policy") == "auto",
                hid_controls=controls,
                hid_gesture_controls=gestures,
                expected_hid_controls=controls,
                expected_hid_buttons=remaining,
            )
        except BridgeError:
            return self.async_abort(reason="button_cleanup_pending")
        async with self.runtime.device_registrations.lock:
            self.runtime.data["hid_button_cleanup"].pop(self.settings_key, None)
            await self.runtime.save()
        return self.async_abort(reason="settings_saved")

    async def async_step_button_cleanup(self, user_input=None):
        """Reconcile a locally revoked button without replaying an unknown request."""
        if not self.current:
            return self.async_abort(reason="not_loaded")
        pending = self.runtime.data.get("hid_button_cleanup", {})
        options = {}
        for key in pending:
            record = self.runtime.data.get("bluetooth_devices", {}).get(key)
            if record:
                options[key] = (
                    f"{record.get('name') or 'Bluetooth device'} · {record['device_id'][:8]}"
                )
        if not options:
            return self.async_abort(reason="no_buttons")
        if user_input is None:
            return self.async_show_form(
                step_id="button_cleanup",
                data_schema=vol.Schema({vol.Required("device"): vol.In(options)}),
            )
        key = user_input.get("device")
        if key not in options:
            return self.async_abort(reason="button_cleanup_pending")
        intent = pending[key]
        control = intent.get("control") if isinstance(intent, dict) else intent
        preserve_gesture = (
            isinstance(intent, dict) and intent.get("preserve_gesture") is True
        )
        record = self.runtime.data["bluetooth_devices"][key]
        bridge = self.runtime.bridges.get(record["bridge_id"])
        if not bridge or not DeviceStream(bridge, lambda: None).supported():
            return self.async_abort(reason="button_cleanup_pending")
        try:
            prior = self.runtime.data.get("device_actions", {}).get(key)
            if prior:
                result = await bridge.client.lookup(prior["request_id"])
                if (
                    result.get("kind") != "device_" + prior["action"]
                    or result.get("status") not in ("succeeded", "failed", "cancelled")
                    or result.get("error_code") == "outcome_unknown"
                ):
                    return self.async_abort(reason="button_cleanup_pending")
            device = await bridge.client.request(
                "GET", "devices/" + quote(record["device_id"], safe="")
            )
            if (
                device.get("device_id") != record["device_id"]
                or device.get("device_key") != record["device_key"]
                or device.get("adapter_id") != record["adapter_id"]
                or type(device.get("config_revision")) is not int
                or not isinstance(device.get("enabled_features"), list)
                or not isinstance(device.get("gesture_controls"), list)
            ):
                return self.async_abort(reason="button_cleanup_pending")
            controls = list(self.runtime.data.get("hid_controls", {}).get(key, []))
            buttons = self.runtime.data.get("hid_buttons", {}).get(key, [])
            still_used = any(button.get("control") == control for button in buttons)
            gestures = [
                item
                for item in device["gesture_controls"]
                if item in controls
                and (item != control or still_used or preserve_gesture)
            ]
            if (
                device.get("input_allowlist") != controls
                or device["gesture_controls"] != gestures
            ):
                await self.runtime.device_registrations.configure(
                    key,
                    device["config_revision"],
                    "battery" in device["enabled_features"],
                    device.get("reconnect_policy") == "auto",
                    hid_controls=controls,
                    hid_gesture_controls=gestures,
                    expected_hid_controls=controls,
                    expected_hid_buttons=buttons,
                )
        except BridgeError:
            return self.async_abort(reason="button_cleanup_pending")
        async with self.runtime.device_registrations.lock:
            if pending.get(key) == intent:
                pending.pop(key)
                await self.runtime.save()
        return self.async_abort(reason="settings_saved")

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
