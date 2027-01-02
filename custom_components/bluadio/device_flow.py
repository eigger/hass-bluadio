"""Explicit scan and approval for registering a Bluetooth device."""

import asyncio
from functools import partial
from urllib.parse import quote
from uuid import uuid4

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import BridgeError
from .device_manager import DeviceStream
from .hid import MEDIA_CONTROLS, default_controls, input_profile, supported_controls
from .hid_learning import learn_button
from .picker import FLOWS, SpeakerSelector
from .registry import AUDIO, INPUT, device_group, device_uses_speaker
from .speaker_flow import GONE, SpeakerFlow


def control_selector(options):
    return SelectSelector(
        SelectSelectorConfig(
            options=list(options),
            multiple=True,
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="hid_control",
        )
    )


REGISTRATION_POLL_SECONDS = 2


class AudioFlow(SpeakerFlow, config_entries.ConfigSubentryFlow):
    """Shared device flow for audio endpoints, including headset controls."""

    family: str = AUDIO
    sendspin_pair_poll = 1.5

    def __init__(self):
        super().__init__()
        self._sendspin_flow = None
        self._sendspin_target = None
        self._sendspin_token_mode = False
        self._sendspin_token = None
        self._sendspin_from_settings = False
        self._sendspin_wait_task = None
        self.device_scan = False
        self.bridge_id = None
        self.adapter_id = None
        self.selected = None
        self.include_device = False
        self.keep_connected = True
        self.auto_reconnect = False
        self.sid = None
        self.request_id = None
        self.wait_task = None
        self.waiting = False
        self.dialog_closed = False
        self.candidates = {}
        self.local_candidates = {}
        self.settings_key = None
        self.settings_revision = None
        self.hid_label = None
        self.role_choices = None
        self.registered = None
        self.role_defaults = {}
        self.role_controls = None
        self._settings_snapshot = None
        self._post_hid_sendspin_pair = False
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

    def pending_requests(self):
        return {
            rid: op
            for rid, op in self.runtime.data.get("device_registrations", {}).items()
            if op.get("group", INPUT) == self.family
        }

    async def async_step_pending(self, user_input=None):
        return self.async_show_menu(
            step_id="pending", menu_options=["resume", "discover"]
        )

    async def async_step_user(self, user_input=None):
        if not self.loaded or self.runtime.closed or (self.rt and not self.current):
            return self.async_abort(reason="not_loaded")
        if not self.rt and self.pending_requests():
            self.rt = self.runtime
            return await self.async_step_pending()
        if self.rt is None:
            return await self.async_step_discover()
        return await self._scan_step_user(user_input)

    async def _scan_step_user(self, user_input=None):
        """Submitting a choice is the approval. Nothing connects before that."""
        if not self.loaded or (self.rt and not self.current):
            return self.async_abort(reason="not_loaded")
        if not self.rt:
            rt = self.runtime
            for key in list(rt.data["pending"]):
                if not rt.locks[key].locked():
                    await rt.settle(key)
            if rt.closed:
                return self.async_abort(reason="not_loaded")
            self.rt = rt
            self.hass.data.setdefault(FLOWS, {})[self.flow_id] = self
            self.unsubscribe = [
                b.async_add_listener(partial(self.updated, b))
                for b in rt.bridges.values()
            ]
            self.offer()
            self.start_scan()
        if user_input is None:
            return self.form()
        if not (pick := user_input.get("candidate")):
            return self.form("choose")
        if pick not in self.options():
            return self.form("expired")
        bid, c = self.scan_candidates()[pick]
        self.approved = self.prior  # Stopping publishes, which renews prior.
        self.stop_search()
        # Deleting a scan expires its finds. Keep the chosen proxy's.
        self.cancel_scans(keep=self.rt.bridges[bid])
        self.picked = pick
        return await self.choose_candidate(bid, c)

    def form(self, reason=None):
        return self.async_show_form(
            step_id="user",
            # Home Assistant selects the first item of a required list by itself.
            data_schema=vol.Schema(
                {vol.Optional("candidate"): SpeakerSelector({"flow_id": self.flow_id})}
            ),
            errors={"base": reason} if reason else {},
            description_placeholders={"code": self.pair_code or ""},
        )

    async def _start_speaker_pair(self, bid, c, *, keep_connected_opt=True):
        self.pair_task = self.entry.async_create_background_task(
            self.hass,
            self.run_pair(bid, c, c["name"], keep_connected_opt=keep_connected_opt),
            "Bluadio pairing",
        )
        return await self.async_step_pairing()

    async def async_step_pairing(self, user_input=None):
        if not self.pair_task.done():
            return self.async_show_progress(
                step_id="pairing", progress_action="pair", progress_task=self.pair_task
            )
        return self.async_show_progress_done(next_step_id="finish_pair")

    async def async_step_discover(self, user_input=None):
        if not self.loaded or self.runtime.closed or (self.rt and not self.current):
            return self.async_abort(reason="not_loaded")
        # Select a radio only when more than one path is available. Legacy
        # audio-only proxies still use their original multi-proxy live list.
        bridges = {
            bid: b
            for bid, b in self.runtime.bridges.items()
            if b.last_update_success and bid not in self.runtime.removing
        }
        capable = {
            bid
            for bid, b in bridges.items()
            if DeviceStream(b, lambda: None).supported()
        }
        if self.family == INPUT and not capable:
            return self.async_abort(reason="unsupported")
        if self.family == AUDIO:
            if capable or user_input:
                proxies = {
                    bid: self.runtime.proxy_choice(bid)
                    for bid, b in bridges.items()
                    if b.data.get("adapters")
                }
                if len(proxies) > 1 and user_input is None:
                    self.rt = self.runtime
                    return self.async_show_form(
                        step_id="discover",
                        data_schema=vol.Schema(
                            {vol.Required("proxy"): vol.In(proxies)}
                        ),
                    )
                if not proxies:
                    return self.async_abort(reason="no_adapter")
                choice = user_input.get("proxy") if user_input else next(iter(proxies))
                if choice not in proxies:
                    return self.async_abort(reason="no_adapter")
                self.bridge_id = choice
                self.adapter_id = None
                self.device_scan = choice in capable
        elif capable or user_input:
            paths = {}
            for bid, bridge in bridges.items():
                for adapter in bridge.data.get("adapters", []):
                    radio = bid in capable and adapter.get("transport") != "local"
                    if not radio:
                        continue
                    aid = adapter["adapter_id"]
                    label = adapter.get("name") or aid
                    paths[bid + "/" + aid] = (
                        bid,
                        aid,
                        self.runtime.proxy_choice(bid, adapter=label),
                        radio,
                    )
            if len(paths) > 1 and user_input is None:
                self.rt = self.runtime
                return self.async_show_form(
                    step_id="discover",
                    data_schema=vol.Schema(
                        {
                            vol.Required("adapter"): vol.In(
                                {k: v[2] for k, v in paths.items()}
                            )
                        }
                    ),
                )
            if not paths:
                return self.async_abort(reason="no_adapter")
            choice = user_input.get("adapter") if user_input else next(iter(paths))
            if choice not in paths:
                return self.async_abort(reason="no_adapter")
            self.bridge_id, self.adapter_id, _, self.device_scan = paths[choice]
        self.rt = None
        return await self._scan_step_user()

    def scan_body(self, bridge):
        if self.device_scan:
            body = {"scope": "devices"}
            if self.adapter_id:
                body["adapter_id"] = self.adapter_id
            return body
        if self.adapter_id:
            return {"adapter_id": self.adapter_id}
        return {}

    async def _scan_wired(self, bridge, wired_ids):
        """Query local wired outputs on this proxy so they appear alongside BT devices."""
        found = {}
        failed = None
        any_ok = False
        for aid in wired_ids:
            post = self.hass.async_create_background_task(
                bridge.client.request("POST", "scans", {"adapter_id": aid}),
                "Bluadio wired scan request",
            )
            post.add_done_callback(lambda t: t.cancelled() or t.exception())
            self.open[post] = bridge
            try:
                scan_id = (await asyncio.shield(post))["scan_id"]
                path = "scans/" + quote(scan_id, safe="")
                async with asyncio.timeout(self.scan_timeout):
                    while True:
                        result = await bridge.client.request("GET", path)
                        for c in result.get("candidates", []):
                            if (
                                isinstance(c, dict)
                                and c.get("capability") == "local_output"
                                and c.get("output_type")
                                and all(
                                    c.get(k)
                                    for k in ("device_key", "candidate_id", "scan_id")
                                )
                            ):
                                item = dict(
                                    c,
                                    adapter_id=c.get("adapter_id") or aid,
                                    name=c.get("name") or c["output_type"],
                                    address_suffix=c.get("address_suffix") or "?",
                                )
                                found[
                                    f"{bridge.bridge_id}/{item['adapter_id']}/{item['device_key']}"
                                ] = (bridge.bridge_id, item)
                        if result.get("status") != "running":
                            break
                        await asyncio.sleep(self.scan_interval)
                if result.get("status") == "completed":
                    any_ok = True
                elif failed is None:
                    failed = "scan_failed"
            except BridgeError as err:
                if failed is None:
                    failed = "scan_busy" if err.status == 409 else "scan_failed"
            except (AttributeError, KeyError, TypeError, TimeoutError):
                if failed is None:
                    failed = "scan_failed"
            finally:
                self.open.pop(post, None)
        if any_ok or not wired_ids:
            prefix = f"{bridge.bridge_id}/"
            removed = {k for k in self.local_candidates if k.startswith(prefix)}
            if removed:
                self.local_candidates = {
                    k: v for k, v in self.local_candidates.items() if k not in removed
                }
                self.found -= removed
                self.fresh -= removed
        if found:
            self.local_candidates.update(found)
            self.fresh.update(found)
            self.publish()
        return None if any_ok else failed

    async def scan_one(self, bridge, again=True):
        if (
            self.family == AUDIO
            and self.bridge_id is not None
            and self.adapter_id is None
            and self.device_scan
        ):
            adapters = bridge.data.get("adapters", [])
            wired_ids = [
                a["adapter_id"]
                for a in adapters
                if a.get("transport") == "local" and a.get("available", True)
            ]
            bt_ids = [
                a["adapter_id"] for a in adapters if a.get("transport") != "local"
            ]
            wired_reason = None
            if wired_ids:
                wired_reason = await self._scan_wired(bridge, wired_ids)
            else:
                prefix = f"{bridge.bridge_id}/"
                removed = {k for k in self.local_candidates if k.startswith(prefix)}
                if removed:
                    self.local_candidates = {
                        k: v
                        for k, v in self.local_candidates.items()
                        if k not in removed
                    }
                    self.found -= removed
                    self.fresh -= removed
            if not bt_ids:
                return wired_reason
            bt_reason = await super().scan_one(bridge, again=again)
            if bt_reason and any(k in self.local_candidates for k in self.options()):
                return None
            return bt_reason
        return await super().scan_one(bridge, again=again)

    def scan_candidates(self):
        if self.bridge_id is None:
            return super().scan_candidates()
        bridge = self.runtime.bridges[self.bridge_id]
        if not bridge.last_update_success or self.bridge_id in self.runtime.removing:
            return {}
        if self.scan_body(bridge).get("scope") == "devices":
            return {
                **self.local_candidates,
                **{
                    k: pair
                    for k, pair in self.candidates.items()
                    if self.accepts(pair[1])
                },
            }
        return {
            k: (bid, c)
            for k, (bid, c) in super().scan_candidates().items()
            if bid == self.bridge_id
            and (self.adapter_id is None or c["adapter_id"] == self.adapter_id)
        }

    def accepts(self, c):
        key = c["device_key"]
        for reg_key, rec in self.runtime.data.get("bluetooth_devices", {}).items():
            if rec["device_key"] == key and rec["bridge_id"] == self.bridge_id:
                return bool(
                    self.family == AUDIO
                    and rec.get("group") == AUDIO
                    and rec.get("speaker_id")
                    and not device_uses_speaker(self.runtime, rec)
                    and rec.get("adapter_id") == c["adapter_id"]
                    and reg_key not in self.runtime.data.get("device_removals", {})
                    and (
                        c.get("capability") == "a2dp_sink"
                        or "audio_output" in c.get("detected_capabilities", [])
                    )
                )
        caps = set(c.get("detected_capabilities", []))
        output = c.get("capability") == "a2dp_sink" or any(
            s["device_key"] == key for s in self.speakers.values()
        )
        if output or caps.intersection(("audio_output", "audio_input")):
            return self.family == AUDIO
        if caps.intersection(("hid_input", "avrcp")):
            return self.family == INPUT
        return True  # Some profiles appear only after pairing.

    async def seen(self, bridge, candidates):
        if self.scan_body(bridge).get("scope") != "devices":
            return await super().seen(bridge, candidates)
        self.candidates = {
            f"{bridge.bridge_id}/{c['adapter_id']}/{c['device_key']}": (
                bridge.bridge_id,
                dict(
                    c,
                    device_scan=True,
                    name=c.get("name") or "Bluetooth",
                    address_suffix=c.get("address_suffix") or "?",
                ),
            )
            for c in candidates
            if isinstance(c.get("adapter_id"), str)
            and c["adapter_id"]
            and (self.adapter_id is None or c.get("adapter_id") == self.adapter_id)
            and c.get("capability") in ("a2dp_sink", "bluetooth_device", "unknown")
            and isinstance(c.get("detected_capabilities", []), list)
            and all(isinstance(cap, str) for cap in c.get("detected_capabilities", []))
            and all(c.get(k) for k in ("device_key", "candidate_id", "scan_id"))
        }
        self.fresh.update(self.candidates)
        self.publish()

    async def choose_candidate(self, bid, c):
        if not c.get("device_scan"):
            return await self._start_speaker_pair(bid, c)
        self.output_only = any(
            rec["device_key"] == c["device_key"] and rec["bridge_id"] == bid
            for rec in self.runtime.data.get("bluetooth_devices", {}).values()
        )
        self.selected = c
        self.bridge_id = bid
        return await self.async_step_approve()

    async def async_step_approve(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if not self.accepts(self.selected):
            return self.async_abort(reason="candidate_expired")
        c = self.selected
        bid = self.bridge_id
        caps = c.get("detected_capabilities", [])
        speaker = self.speakers.get(self.approved.get(c["device_key"]), {})
        has_output = bid in speaker.get("routes", {})
        can_play = (
            self.family == AUDIO
            and not has_output
            and (c["capability"] == "a2dp_sink" or "audio_output" in caps or not caps)
        )
        if user_input is None:
            fields = {}
            if self.family == INPUT:
                fields[vol.Optional("reconnect", default=True)] = bool
            if can_play:
                fields[
                    vol.Required("speaker", default=c["capability"] == "a2dp_sink")
                ] = bool
            if can_play and not speaker:
                fields[vol.Required("keep_connected", default=True)] = bool
            if can_play and not self.output_only:
                fields[
                    vol.Required("features", default=c["capability"] != "a2dp_sink")
                ] = bool
            if (
                not c.get("paired")
                and not has_output
                and not self.output_only
                and c["capability"] != "a2dp_sink"
            ):
                fields[vol.Optional("display_pin", default=False)] = bool
            return self.async_show_form(
                step_id="approve",
                data_schema=vol.Schema(fields),
                description_placeholders={
                    "device": f"{c['name']} ({c['address_suffix']})"
                },
            )
        self.include_device = (
            user_input.get("features", not can_play) and not self.output_only
        )
        self.keep_connected = bool(user_input.get("keep_connected", True))
        self.auto_reconnect = (
            self.family == INPUT and user_input.get("reconnect") is True
        )
        self.pin_mode = "display_pin" if user_input.get("display_pin") else "just_works"
        if user_input.get("speaker") and can_play:
            if user_input.get("display_pin"):
                return self.async_abort(reason="speaker_pin")
            return await self._start_speaker_pair(
                bid, c, keep_connected_opt=self.keep_connected
            )
        if not self.include_device:
            return self.async_abort(reason="cancelled")
        return await self.register_device()

    async def async_step_finish_pair(self, user_input=None):
        if (
            self.selected is not None
            and not self.pair_task.cancelled()
            and self.current
            and self.pair_task.result() is None
            and self.include_device
        ):
            return await self.register_device()
        if self.pair_task.cancelled() or not self.loaded:
            return self.async_abort(reason="not_loaded")
        reason = self.pair_task.result()
        # The runtime registers the device with the shared group. That way a
        # pairing confirmed after this dialog has closed is not lost.
        if reason in (None, "confirming"):
            return self.async_abort(reason=reason or "added")
        if reason in GONE:  # Only a new scan can list it again.
            self.found.discard(self.picked)
            self.fresh.discard(self.picked)
            self.reason = None  # The pairing error says what happened.
        return self.form(reason)

    async def register_device(self):
        try:
            self.request_id = await self.runtime.device_registrations.register(
                self.bridge_id,
                self.selected,
                self.pin_mode,
                group=self.family,
                reconnect=self.auto_reconnect,
            )
        except BridgeError:
            reason = (
                "registration_unknown"
                if self.pending_requests()
                else "registration_failed"
            )
            return self.async_abort(reason=reason)
        if self.dialog_closed:
            await self.cancel_waiting_registration()
            return self.async_abort(reason="cancelled")
        return await self.async_step_wait()

    async def async_step_resume(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        pending = self.pending_requests()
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

    async def async_step_wait(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if self.wait_task is not None:
            if not self.wait_task.done():
                return self.async_show_progress(
                    step_id="wait",
                    progress_action="register",
                    progress_task=self.wait_task,
                )
            self.wait_task = None
            return self.async_show_progress_done(next_step_id="check_registration")
        return await self.async_step_check_registration()

    async def async_step_check_registration(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        self.waiting = True
        try:
            pending = self.pending_requests().get(self.request_id)
            result = await self.runtime.device_registrations.finish(self.request_id)
        except BridgeError:
            self.waiting = False
            return self.async_abort(reason="registration_unknown")
        self.waiting = False
        if self.dialog_closed:
            return self.async_abort(reason="cancelled")
        if result.get("status") == "succeeded":
            if pending and (device := result.get("registered_device")):
                self.settings_key = pending["bridge_id"] + "/" + device["device_id"]
                self.registered = device
                self.settings_revision = device.get("config_revision")
                if self.role_fields(device) or self.initial_input(device):
                    return await self.async_step_roles()
            return self.async_abort(reason="added")
        if result.get("status") in ("failed", "cancelled"):
            if result.get("error_code") == "outcome_unknown":
                return self.async_abort(reason="registration_unknown")
            return await self.async_step_failed()
        if result.get("status") != "pending":
            return self.async_abort(reason="registration_unknown")
        self.waiting = True
        if pending and (job_id := result.get("job_id")):
            try:
                bridge = self.runtime.bridges[pending["bridge_id"]]
                job = await bridge.client.request(
                    "GET", "pairings/" + quote(job_id, safe="")
                )
            except (BridgeError, KeyError):
                job = {}
            if self.dialog_closed:
                return self.async_abort(reason="cancelled")
            pin_data = job.get("pin")
            if (
                isinstance(pin_data, dict)
                and isinstance(pin_data.get("code"), str)
                and pin_data["code"]
            ):
                return self.async_show_form(
                    step_id="pin",
                    data_schema=vol.Schema({}),
                    description_placeholders={"pin": pin_data["code"]},
                )
        self.wait_task = self.hass.async_create_background_task(
            asyncio.sleep(REGISTRATION_POLL_SECONDS), "Bluadio registration check"
        )
        return await self.async_step_wait()

    async def async_step_pin(self, user_input=None):
        return await self.async_step_check_registration()

    async def cancel_waiting_registration(self):
        try:
            await self.rt.device_registrations.cancel_registration(self.request_id)
        except BridgeError:
            pass  # Outstanding requests remain available for lookup after reopening.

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

    async def async_step_reconfigure(self, user_input=None):
        if not self.loaded or self.runtime.closed or (self.rt and not self.current):
            return self.async_abort(reason="not_loaded")
        try:
            if self._get_reconfigure_subentry().subentry_type != self.family:
                return self.async_abort(reason="gone")
        except config_entries.UnknownSubEntry:
            return self.async_abort(reason="gone")
        self.rt = self.runtime
        self.settings_key = None
        self.sid = None
        choices = {}
        linked = set()
        for key, rec in self.runtime.data.get("bluetooth_devices", {}).items():
            if (
                rec["bridge_id"] not in self.runtime.bridges
                or device_group(self.runtime, rec) != self.family
            ):
                continue
            name = rec.get("name") or "Bluetooth"
            if device_uses_speaker(self.runtime, rec):
                linked.add(rec["speaker_id"])
                name = self.speakers[rec["speaker_id"]]["name"]
            choices[key] = (
                f"{name} · {self.runtime.proxy_choice(rec['bridge_id'])} · {rec['device_id'][:8]}"
            )
        for sid, speaker in self.speakers.items():
            if (
                self.family == AUDIO
                and sid not in linked
                and not speaker.get("deleting")
            ):
                duplicate = (
                    sum(
                        item["name"] == speaker["name"]
                        for item in self.speakers.values()
                    )
                    > 1
                )
                choices[sid] = speaker["name"] + (f" · {sid[:8]}" if duplicate else "")
        if not choices:
            return self.async_abort(reason="no_devices")
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=vol.Schema({vol.Required("device"): vol.In(choices)}),
            )
        key = user_input["device"]
        if key not in choices:
            return self.async_abort(reason="gone")
        self.device_label = self.hid_label = choices[key]
        if key in self.speakers:
            self.sid = key
            self.settings_key = None
            return await self.async_step_manage()
        self.settings_key = key
        rec = self.runtime.data["bluetooth_devices"][key]
        self.sid = rec["speaker_id"] if device_uses_speaker(self.runtime, rec) else None
        return await self.async_step_manage()

    def _extra_actions(self):
        actions = []
        if self.sid and self._needs_sendspin_pair():
            actions.append("sendspin_pair")
        key = self.settings_key
        if key and key in self.runtime.data.get("bluetooth_devices", {}):
            rec = self.runtime.data["bluetooth_devices"][key]
            device = self.current_device()
            if device:
                self.settings_revision = device.get("config_revision")
                caps = self.capabilities(device)
                if "hid_input" in caps:
                    actions.extend(["hid_controls", "learn_start"])
                if self.family == AUDIO and "audio_input" in caps:
                    actions.append("assist_settings")
            if self.runtime.data.get("hid_buttons", {}).get(key):
                actions.append("choose_button")
            if key in self.runtime.data.get("hid_button_cleanup", {}):
                actions.append("button_cleanup")
            if not device_uses_speaker(self.runtime, rec):
                actions.append("remove_device")
        return actions

    async def async_step_manage(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if self.settings_key:
            if self.settings_key not in self.runtime.data.get("bluetooth_devices", {}):
                return self.async_abort(reason="gone")
            rec = self.runtime.data["bluetooth_devices"][self.settings_key]
            if device_uses_speaker(self.runtime, rec):
                self.sid = rec["speaker_id"]
        elif self.sid:
            speaker = self.speakers.get(self.sid)
            if not speaker or speaker.get("deleting"):
                return self.async_abort(reason="gone")
        else:
            return self.async_abort(reason="gone")
        self.hid_label = self.device_label
        extra = self._extra_actions()
        if not extra:
            return await self.async_step_device_settings()
        return self.async_show_menu(
            step_id="manage",
            menu_options=["device_settings", *extra],
            description_placeholders={"device": self.hid_label},
        )

    async def async_step_remove_device(self, user_input=None):
        """Offer a separate confirmation for standalone Bluetooth registrations."""
        from . import remove_device_registration

        key = self.settings_key
        rec = self.runtime.data.get("bluetooth_devices", {}).get(key)
        if (
            not self.current
            or not rec
            or device_uses_speaker(self.runtime, rec)
            or device_group(self.runtime, rec) != self.family
        ):
            return self.async_abort(reason="gone")
        if user_input is None:
            return self.async_show_form(
                step_id="remove_device",
                description_placeholders={"device": self.hid_label},
                data_schema=vol.Schema({}),
            )
        try:
            await remove_device_registration(self.runtime, key, unpair=False)
        except BridgeError:
            return self.async_abort(reason="removal_pending")
        return self.async_abort(reason="device_removed")

    def current_device(self):
        rec = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        stream = self.runtime.device_streams.get(rec["bridge_id"]) if rec else None
        if stream and stream.available and stream.supported():
            return stream.devices.get(rec["device_id"])
        return None

    def capabilities(self, device):
        rec = self.runtime.data["bluetooth_devices"][self.settings_key]
        bridge = self.runtime.bridges[rec["bridge_id"]]
        return set(device.get("capabilities", [])).intersection(
            bridge.data.get("capabilities", [])
        )

    def initial_input(self, device):
        return (
            self.family == INPUT
            and self.registered is not None
            and "hid_input" in self.capabilities(device)
            and self.settings_key not in self.runtime.data.get("hid_enabled", {})
            and self.settings_key not in self.runtime.data.get("hid_controls", {})
        )

    def role_fields(self, device):
        fields = {}
        caps = self.capabilities(device)
        for role, store in (
            ("audio_input", "audio_input_enabled"),
            ("hid_input", "hid_enabled"),
        ):
            if role in caps and self.family == AUDIO:
                fields[
                    vol.Required(
                        role,
                        default=self.runtime.data.get(store, {}).get(
                            self.settings_key, False
                        ),
                    )
                ] = bool
        if "avrcp" in caps and device.get("media_input_source") == "avrcp":
            fields[
                vol.Required(
                    "avrcp",
                    default=self.runtime.data.get("avrcp_modes", {}).get(
                        self.settings_key, "off"
                    )
                    != "off",
                )
            ] = bool
        rec = self.runtime.data.get("bluetooth_devices", {}).get(self.settings_key)
        bridge = self.runtime.bridges.get(rec["bridge_id"]) if rec else None
        if (
            self.family == AUDIO
            and rec
            and device_uses_speaker(self.runtime, rec)
            and "avrcp" in caps
            and bridge
            and "device_volume" in bridge.data.get("capabilities", [])
        ):
            fields[
                vol.Required(
                    "physical_volume_sync",
                    default=self.runtime.data.get("volume_sync_enabled", {}).get(
                        self.settings_key, False
                    ),
                )
            ] = bool
        return fields

    async def async_step_roles(self, user_input=None):
        if not self.current or self.settings_key not in self.runtime.data.get(
            "bluetooth_devices", {}
        ):
            return self.async_abort(reason="gone")
        device = self.registered or self.current_device()
        if not device or device.get("config_revision") != self.settings_revision:
            return self.async_abort(reason="settings_unavailable")
        fields = self.role_fields(device)
        defaults = {str(field): field.default() for field in fields}
        first = self.initial_input(device)
        if first:
            controls = default_controls(device)
            if (
                device.get("standard_hid_keys") is not True
                and input_profile(device) is None
            ):
                fields[vol.Optional("profile", default="keyboard")] = SelectSelector(
                    SelectSelectorConfig(
                        options=["keyboard", "mouse", "gamepad"],
                        translation_key="input_profile",
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
                controls = list(
                    dict.fromkeys(
                        item
                        for kind in ("keyboard", "mouse", "gamepad")
                        for item in default_controls(device, kind)
                    )
                )
            fields[vol.Optional("excluded", default=[])] = control_selector(controls)
        if user_input is None:
            self.role_defaults = defaults
            self.role_controls = controls if first else None
            return self.async_show_form(step_id="roles", data_schema=vol.Schema(fields))
        if (
            defaults != self.role_defaults
            or set(user_input) != set(fields)
            or self.role_controls != (controls if first else None)
        ):
            return self.async_abort(reason="settings_unavailable")
        changed = {k: user_input[k] for k in defaults if user_input[k] != defaults[k]}
        if first:
            excluded = set(user_input.get("excluded", []))
            approved = [
                item
                for item in default_controls(device, user_input.get("profile"))
                if item not in excluded
            ]
            changed["hid_input"] = bool(approved)
            self.role_choices = changed
            return await self.save_roles(device, approved)
        if not changed:
            return self.async_abort(
                reason="added" if self.registered is not None else "settings_saved"
            )
        self.role_choices = changed
        if changed.get("hid_input") and not self.runtime.data.get(
            "hid_controls", {}
        ).get(self.settings_key):
            self.hid_label = (
                device.get("display_name") or device.get("name") or "Bluetooth"
            )
            return await self.async_step_hid_controls()
        return await self.save_roles(device)

    async def save_roles(self, device, controls=None, interval=None):
        choices = self.role_choices
        key = self.settings_key
        current_mode = self.runtime.data.get("avrcp_modes", {}).get(key, "off")
        current_sync = self.runtime.data.get("volume_sync_enabled", {}).get(key) is True
        mode = choices.get("avrcp_mode")
        if "avrcp" in choices and mode is None:
            mode = (
                ("control" if current_mode == "control" else "event")
                if choices["avrcp"]
                else "off"
            )
        new_sync = choices.get("physical_volume_sync")
        if mode == "off" or choices.get("avrcp") is False:
            new_sync = False if current_sync else None
        elif new_sync is True and current_mode == "off" and mode is None:
            mode = "event"
        battery = choices.get("battery", "battery" in device["enabled_features"])
        reconnect = choices.get("reconnect", device.get("reconnect_policy") == "auto")
        needs_configure = (
            any(
                k in choices
                for k in (
                    "audio_input",
                    "hid_input",
                    "avrcp",
                    "avrcp_mode",
                    "battery",
                    "reconnect",
                )
            )
            or mode is not None
            or controls is not None
            or interval is not None
        )
        disabled_sync_first = False
        volume_sync = getattr(self.runtime, "volume_sync", None)
        chain_sendspin = self._post_hid_sendspin_pair
        self._post_hid_sendspin_pair = False
        try:
            if new_sync is False and mode == "off" and volume_sync is not None:
                await volume_sync.set_enabled(key, False)
                disabled_sync_first = True
            if needs_configure:
                if choices.get("audio_input") is False:
                    await self.runtime.audio_input.stop(key)
                if choices.get("hid_input") is False and (
                    task := getattr(self.runtime, "hid_learning_tasks", {}).get(key)
                ):
                    task.cancel()
                await self.runtime.device_registrations.configure(
                    key,
                    self.settings_revision,
                    battery,
                    reconnect,
                    mode,
                    hid_controls=controls,
                    hid_enabled=choices.get("hid_input"),
                    pointer_interval_ms=interval,
                    audio_input_enabled=choices.get("audio_input"),
                )
        except BridgeError:
            if disabled_sync_first and current_sync and volume_sync is not None:
                await volume_sync.set_enabled(key, True, apply=False)
            return self.async_abort(reason="settings_unknown")
        if new_sync is not None and not disabled_sync_first and volume_sync is not None:
            await volume_sync.set_enabled(key, new_sync)
        if (
            chain_sendspin
            and not self.dialog_closed
            and self.current
            and self.sid
            and self.runtime.sendspin.pairing_target(self.sid)
        ):
            return await self._start_sendspin_pair(from_settings=True)
        return self.async_abort(reason="settings_saved")

    def _build_device_settings_schema(self):
        """Build a single sectioned schema with only the options supported by this device."""
        key = self.settings_key
        speaker = self.speakers.get(self.sid) if self.sid else None
        if speaker and speaker.get("deleting"):
            speaker = None
        rec = self.runtime.data.get("bluetooth_devices", {}).get(key) if key else None
        stream = self.runtime.device_streams.get(rec["bridge_id"]) if rec else None
        rejected_disable = bool(
            key
            and self.runtime.data.get("device_disable", {}).get(key, {}).get("rejected")
        )
        device = (
            stream.devices.get(rec["device_id"])
            if rec and stream and stream.available and not rejected_disable
            else None
        )
        bt_online = bool(
            isinstance(device, dict) and type(device.get("config_revision")) is int
        )
        sections = {}
        snapshot = {
            "has_output": False,
            "has_bt": bt_online,
            "has_offline": False,
            "has_sendspin": False,
            "output_defaults": {},
            "bt_defaults": {},
            "sendspin_defaults": {},
            "sendspin_routes": {},
        }
        output_fields = {}
        connection_fields = {}
        controls_fields = {}

        if speaker:
            snapshot["has_output"] = True
            output_fields[vol.Required("name", default=speaker["name"])] = str
            snapshot["output_defaults"]["name"] = speaker["name"]
            if len(speaker["routes"]) > 1:
                names = {
                    bid: self.runtime.proxy_choice(bid) for bid in speaker["routes"]
                }
                auto = {"auto": self.text("Automatic", "자동"), **names}
                none = {"auto": self.text("No preference", "선호 없음"), **names}
                proxy_default = speaker.get("fixed") or "auto"
                pref_default = speaker.get("preferred") or "auto"
                output_fields |= {
                    vol.Required("proxy", default=proxy_default): vol.In(auto),
                    vol.Required("preferred", default=pref_default): vol.In(none),
                    vol.Optional("remove_route"): vol.In(names),
                }
                snapshot["output_defaults"].update(
                    proxy=proxy_default, preferred=pref_default
                )
            if not speaker.get("output_type"):
                keep_default = speaker.get("keep_connected", True)
                connection_fields[
                    vol.Required("keep_connected", default=keep_default)
                ] = bool
                snapshot["output_defaults"]["keep_connected"] = keep_default

        if bt_online:
            caps = self.capabilities(device)
            reconnect_default = device.get("reconnect_policy") == "auto"
            connection_fields[vol.Required("reconnect", default=reconnect_default)] = (
                bool
            )
            snapshot["bt_defaults"]["reconnect"] = reconnect_default
            if "battery" in device.get("capabilities", []):
                battery_default = "battery" in device.get("enabled_features", [])
                connection_fields[vol.Required("battery", default=battery_default)] = (
                    bool
                )
                snapshot["bt_defaults"]["battery"] = battery_default
            if "avrcp" in device.get(
                "capabilities", []
            ) and "avrcp" in stream.bridge.data.get("capabilities", []):
                avrcp_default = self.runtime.data.get("avrcp_modes", {}).get(key, "off")
                controls_fields[vol.Required("avrcp_mode", default=avrcp_default)] = (
                    vol.In(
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
                )
                snapshot["bt_defaults"]["avrcp_mode"] = avrcp_default
            if (
                self.family == AUDIO
                and rec
                and device_uses_speaker(self.runtime, rec)
                and "avrcp" in caps
                and "device_volume" in stream.bridge.data.get("capabilities", [])
            ):
                sync_default = (
                    self.runtime.data.get("volume_sync_enabled", {}).get(key, False)
                    is True
                )
                controls_fields[
                    vol.Required("physical_volume_sync", default=sync_default)
                ] = bool
                snapshot["bt_defaults"]["physical_volume_sync"] = sync_default
            for role, store in (
                ("audio_input", "audio_input_enabled"),
                ("hid_input", "hid_enabled"),
            ):
                if role in caps and self.family == AUDIO:
                    role_default = self.runtime.data.get(store, {}).get(key, False)
                    controls_fields[vol.Required(role, default=role_default)] = bool
                    snapshot["bt_defaults"][role] = role_default

        if output_fields:
            sections[vol.Required("output")] = section(
                vol.Schema(output_fields), {"collapsed": False}
            )
        if connection_fields:
            sections[vol.Required("connection")] = section(
                vol.Schema(connection_fields), {"collapsed": False}
            )
        if controls_fields:
            sections[vol.Required("controls")] = section(
                vol.Schema(controls_fields), {"collapsed": False}
            )

        ss = getattr(self.runtime, "sendspin", None)
        if (
            self.family == AUDIO
            and speaker
            and ss
            and (ss.any_supported(self.sid) or ss.speaker_config(self.sid))
        ):
            current = ss.speaker_config(self.sid)
            routes = {
                bid: self.runtime.proxy_choice(bid)
                for bid in speaker.get("routes", {})
                if ss.supported(bid) or bid == current.get("bridge_id")
            }
            if routes:
                default_route = (
                    current.get("bridge_id")
                    if current.get("bridge_id") in routes
                    else next(iter(routes))
                )
                enabled_default = bool(current.get("enabled", False))
                ha_preempt_default = bool(
                    current.get("allow_ha_preempt_sendspin", False)
                )
                ss_preempt_default = bool(
                    current.get("allow_sendspin_preempt_ha", False)
                )
                sendspin_fields = {
                    vol.Required("enabled", default=enabled_default): bool,
                    vol.Required("route", default=default_route): vol.In(routes),
                    vol.Required(
                        "allow_ha_preempt_sendspin", default=ha_preempt_default
                    ): bool,
                    vol.Required(
                        "allow_sendspin_preempt_ha", default=ss_preempt_default
                    ): bool,
                }
                sendspin_defaults = {
                    "enabled": enabled_default,
                    "route": default_route,
                    "allow_ha_preempt_sendspin": ha_preempt_default,
                    "allow_sendspin_preempt_ha": ss_preempt_default,
                }
                if current.get("ma_announce_entity_id"):
                    ma_default = current.get("ma_announce_entity_id") or ""
                    sendspin_fields[
                        vol.Optional("ma_announce_entity_id", default=ma_default)
                    ] = str
                    sendspin_defaults["ma_announce_entity_id"] = ma_default
                sections[vol.Required("sendspin")] = section(
                    vol.Schema(sendspin_fields),
                    {"collapsed": not enabled_default},
                )
                snapshot["has_sendspin"] = True
                snapshot["sendspin_defaults"] = sendspin_defaults
                snapshot["sendspin_routes"] = routes

        if rec and not bt_online:
            sync_on = (
                self.family == AUDIO
                and self.runtime.data.get("volume_sync_enabled", {}).get(key) is True
            )
            offline_fields = {
                vol.Optional("battery", default=False): bool,
                vol.Optional("reconnect", default=False): bool,
                vol.Optional("avrcp", default=False): bool,
            }
            if self.family == AUDIO:
                offline_fields[vol.Optional("audio_input", default=False)] = bool
            if sync_on:
                offline_fields[vol.Optional("physical_volume_sync", default=False)] = (
                    bool
                )
            sections[vol.Required("offline_disable")] = section(
                vol.Schema(offline_fields), {"collapsed": False}
            )
            snapshot["has_offline"] = True

        return vol.Schema(sections), snapshot, speaker, device

    async def async_step_device_settings(self, user_input=None):
        """Show and apply all simple options for an audio or input device in one form."""
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if self.settings_key and self.settings_key not in self.runtime.data.get(
            "bluetooth_devices", {}
        ):
            return self.async_abort(reason="gone")
        speaker = self.speakers.get(self.sid) if self.sid else None
        if self.sid and (not speaker or speaker.get("deleting")):
            return self.async_abort(reason="gone")
        schema, snapshot, speaker, device = self._build_device_settings_schema()
        if not schema.schema:
            return self.async_abort(reason="settings_unavailable")
        if user_input is None:
            self.original = speaker
            if device is not None:
                self.settings_revision = device.get("config_revision")
            self._settings_snapshot = snapshot
            return self.async_show_form(
                step_id="device_settings",
                data_schema=schema,
                description_placeholders={"device": self.hid_label},
            )

        out_in = user_input.get("output") or {}
        conn_in = user_input.get("connection") or {}
        ctrl_in = user_input.get("controls") or {}
        ss_in = user_input.get("sendspin") or {}
        off_in = user_input.get("offline_disable") or {}
        prev = self._settings_snapshot or snapshot
        errors = {}

        # Pre-validate before mutating any subsystem.
        speaker_values = {}
        speaker_dirty = False
        if prev["has_output"] and speaker:
            speaker_values = dict(out_in)
            if "keep_connected" in conn_in:
                speaker_values["keep_connected"] = conn_in["keep_connected"]
            if "name" in speaker_values and not speaker_values["name"].strip():
                errors["base"] = "name"
            else:
                fixed = speaker_values.get("proxy", speaker.get("fixed"))
                fixed = None if fixed == "auto" else fixed
                drop = speaker_values.get("remove_route")
                if drop and drop == fixed:
                    errors["base"] = "pinned"
            for field, default in prev["output_defaults"].items():
                if field == "keep_connected":
                    if conn_in.get("keep_connected", default) != default:
                        speaker_dirty = True
                elif out_in.get(field, default) != default:
                    speaker_dirty = True
            if out_in.get("remove_route"):
                speaker_dirty = True

        ss = getattr(self.runtime, "sendspin", None)
        ss_dirty = False
        ss_payload = None
        drop_route = (
            out_in.get("remove_route") if prev["has_output"] and speaker else None
        )
        if prev["has_sendspin"] and ss and speaker:
            defaults = prev["sendspin_defaults"]
            for field, default in defaults.items():
                if ss_in.get(field, default) != default:
                    ss_dirty = True
            if ss_dirty:
                bid = ss_in.get("route", defaults["route"])
                enabled = bool(ss_in.get("enabled", defaults["enabled"]))
                if (
                    bid not in prev["sendspin_routes"]
                    or (enabled and not ss.supported(bid))
                    or (drop_route and drop_route == bid)
                ):
                    errors.setdefault("base", "sendspin_not_supported")
                else:
                    ss_payload = {
                        "enabled": enabled,
                        "bridge_id": bid,
                        "route_id": speaker["routes"][bid],
                        "allow_ha_preempt_sendspin": bool(
                            ss_in.get(
                                "allow_ha_preempt_sendspin",
                                defaults["allow_ha_preempt_sendspin"],
                            )
                        ),
                        "allow_sendspin_preempt_ha": bool(
                            ss_in.get(
                                "allow_sendspin_preempt_ha",
                                defaults["allow_sendspin_preempt_ha"],
                            )
                        ),
                        "ma_announce_entity_id": (
                            ss_in.get(
                                "ma_announce_entity_id",
                                defaults.get("ma_announce_entity_id", ""),
                            )
                            or ""
                        ).strip()
                        or None,
                    }

        bt_values = {}
        bt_changed = {}
        if prev["has_bt"]:
            for field, default in prev["bt_defaults"].items():
                value = (
                    conn_in[field] if field in conn_in else ctrl_in.get(field, default)
                )
                bt_values[field] = value
                if value != default:
                    bt_changed[field] = value

        if errors:
            schema, new_snapshot, new_speaker, new_device = (
                self._build_device_settings_schema()
            )
            if not schema.schema:
                return self.async_abort(reason="gone")
            self.original = new_speaker
            self._settings_snapshot = new_snapshot
            if new_device is not None:
                self.settings_revision = new_device.get("config_revision")
            return self.async_show_form(
                step_id="device_settings",
                data_schema=schema,
                errors=errors,
                description_placeholders={"device": self.hid_label},
            )

        if bt_changed:
            pre_device = self.current_device()
            if (
                not pre_device
                or type(self.settings_revision) is not int
                or pre_device.get("config_revision") != self.settings_revision
            ):
                return self.async_abort(reason="settings_unavailable")

        speaker_changed = False
        bt_applied = False
        sendspin_changed = False
        offline_changed = False
        disable_queued = False
        deferred = False

        # Group 1: Speaker output settings.
        if speaker_dirty and speaker:
            async with self.runtime.locks[speaker["device_key"]]:
                reason, synced = await self.edit(speaker_values)
            if reason:
                self.original = self.speakers.get(self.sid)
                if not self.original:
                    return self.async_abort(reason="gone")
                schema, new_snapshot, new_speaker, new_device = (
                    self._build_device_settings_schema()
                )
                self.original = new_speaker
                self._settings_snapshot = new_snapshot
                if new_device is not None:
                    self.settings_revision = new_device.get("config_revision")
                return self.async_show_form(
                    step_id="device_settings",
                    data_schema=schema,
                    errors={"base": reason},
                    description_placeholders={"device": self.hid_label},
                )
            speaker_changed = True
            deferred |= not synced
            if self.dialog_closed or not self.current:
                return self.async_abort(
                    reason="reconfigure_successful" if synced else "deferred"
                )
            _, new_snapshot, speaker, _ = self._build_device_settings_schema()
            self.original = speaker
            self._settings_snapshot = new_snapshot

        # Group 2: Sendspin (apply before potential HID chaining so edits aren't lost).
        need_hid_chain = bool(
            bt_changed.get("hid_input")
            and not self.runtime.data.get("hid_controls", {}).get(self.settings_key)
        )
        chain_sendspin_pair = False
        if ss_payload is not None and ss:
            try:
                applied = await ss.set_speaker_config(self.sid, **ss_payload)
            except BridgeError as err:
                err_key = (
                    err.translation_key
                    if err.translation_key
                    in ("sendspin_announce_blocked", "sendspin_not_supported")
                    else "sendspin_apply_failed"
                )
                schema, new_snapshot, new_speaker, new_device = (
                    self._build_device_settings_schema()
                )
                if not schema.schema:
                    return self.async_abort(reason="gone")
                self.original = new_speaker
                self._settings_snapshot = new_snapshot
                if new_device is not None:
                    self.settings_revision = new_device.get("config_revision")
                return self.async_show_form(
                    step_id="device_settings",
                    data_schema=schema,
                    errors={"base": err_key},
                    description_placeholders={"device": self.hid_label},
                )
            if self.dialog_closed or not self.current:
                return self.async_abort(
                    reason="settings_saved"
                    if (applied and not deferred)
                    else "deferred"
                )
            sendspin_changed = True
            deferred |= not applied
            if applied and ss_payload["enabled"] and ss.pairing_target(self.sid):
                chain_sendspin_pair = True

        # Group 3: Online Bluetooth device settings.
        if bt_changed:
            key = self.settings_key
            current_device = self.current_device()
            if (
                not current_device
                or type(self.settings_revision) is not int
                or current_device.get("config_revision") != self.settings_revision
            ):
                return self.async_abort(reason="settings_unavailable")
            if need_hid_chain:
                self.role_choices = dict(bt_changed)
                self._post_hid_sendspin_pair = chain_sendspin_pair
                self.hid_label = (
                    current_device.get("display_name")
                    or current_device.get("name")
                    or "Bluetooth"
                )
                return await self.async_step_hid_controls()
            current_mode = self.runtime.data.get("avrcp_modes", {}).get(key, "off")
            current_sync = (
                self.runtime.data.get("volume_sync_enabled", {}).get(key) is True
            )
            mode = bt_changed.get("avrcp_mode")
            new_sync = bt_changed.get("physical_volume_sync")
            if mode == "off":
                new_sync = False if current_sync else None
            elif new_sync is True and current_mode == "off" and mode is None:
                mode = "event"
            needs_configure = (
                any(
                    k in bt_changed
                    for k in (
                        "battery",
                        "reconnect",
                        "avrcp_mode",
                        "audio_input",
                        "hid_input",
                    )
                )
                or mode is not None
            )
            disabled_sync_first = False
            volume_sync = getattr(self.runtime, "volume_sync", None)
            try:
                if new_sync is False and mode == "off" and volume_sync is not None:
                    await volume_sync.set_enabled(key, False)
                    disabled_sync_first = True
                if needs_configure:
                    if bt_changed.get("audio_input") is False:
                        await self.runtime.audio_input.stop(key)
                    if bt_changed.get("hid_input") is False and (
                        task := getattr(self.runtime, "hid_learning_tasks", {}).get(key)
                    ):
                        task.cancel()
                    await self.runtime.device_registrations.configure(
                        key,
                        self.settings_revision,
                        bt_values.get(
                            "battery",
                            "battery" in current_device.get("enabled_features", []),
                        ),
                        bt_values.get(
                            "reconnect",
                            current_device.get("reconnect_policy") == "auto",
                        ),
                        mode,
                        hid_enabled=bt_changed.get("hid_input"),
                        audio_input_enabled=bt_changed.get("audio_input"),
                    )
            except BridgeError:
                if disabled_sync_first and current_sync and volume_sync is not None:
                    await volume_sync.set_enabled(key, True, apply=False)
                return self.async_abort(reason="settings_unknown")
            if (
                new_sync is not None
                and not disabled_sync_first
                and volume_sync is not None
            ):
                await volume_sync.set_enabled(key, new_sync)
            bt_applied = True

        # Group 4: Offline Bluetooth disable requests.
        if prev["has_offline"] and off_in:
            key = self.settings_key
            disable_sync = bool(off_in.get("physical_volume_sync", False))
            remote_fields = (
                off_in.get("battery", False),
                off_in.get("reconnect", False),
                off_in.get("avrcp", False),
                off_in.get("audio_input", False),
            )
            if disable_sync and not any(remote_fields):
                if volume_sync := getattr(self.runtime, "volume_sync", None):
                    await volume_sync.set_enabled(key, False, apply=False)
                offline_changed = True
            elif any(remote_fields):
                try:
                    await self.runtime.device_registrations.queue_disable(
                        key,
                        off_in.get("battery", False),
                        off_in.get("reconnect", False),
                        off_in.get("avrcp", False),
                        audio_input=off_in.get("audio_input", False),
                    )
                except BridgeError:
                    return self.async_abort(reason="settings_unknown")
                if (
                    disable_sync
                    and not off_in.get("avrcp", False)
                    and (volume_sync := getattr(self.runtime, "volume_sync", None))
                ):
                    await volume_sync.set_enabled(key, False, apply=False)
                offline_changed = True
                disable_queued = True

        if chain_sendspin_pair and not self.dialog_closed and self.current:
            return await self._start_sendspin_pair(from_settings=True)
        if disable_queued:
            return self.async_abort(reason="disable_queued")
        if deferred:
            return self.async_abort(reason="deferred")
        if (
            speaker_changed
            and not bt_applied
            and not sendspin_changed
            and not offline_changed
        ):
            return self.async_abort(reason="reconfigure_successful")
        return self.async_abort(reason="settings_saved")

    def _needs_sendspin_pair(self):
        ss = getattr(self.runtime, "sendspin", None)
        return bool(
            self.family == AUDIO
            and ss
            and (ss.any_supported(self.sid) or ss.speaker_config(self.sid))
            and ss.pairing_target(self.sid)
            and ss.speaker_paired(self.sid) is not True
        )

    async def async_step_sendspin_pair(self, user_input=None):
        """Show a progress step for one-time token pairing or start one."""
        del user_input
        if self._sendspin_wait_task is not None:
            if not self._sendspin_wait_task.done() and self.current:
                return self.async_show_progress(
                    step_id="sendspin_pair",
                    progress_action="sendspin_pair",
                    progress_task=self._sendspin_wait_task,
                    description_placeholders={"code": self._sendspin_token or ""},
                )
            return self.async_show_progress_done(next_step_id="sendspin_pair_finish")
        if not self.current:
            return self.async_abort(reason="not_loaded")
        return await self._start_sendspin_pair(from_settings=False)

    async def _start_sendspin_pair(self, *, from_settings=False):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        self._sendspin_target = self.runtime.sendspin.pairing_target(self.sid)
        if not self._sendspin_target:
            return self.async_abort(
                reason="settings_saved" if from_settings else "sendspin_not_supported"
            )
        self._sendspin_flow = str(uuid4())
        self._sendspin_from_settings = from_settings
        return await self._pairing_step("start")

    def _clear_sendspin_pairing(self):
        self._sendspin_flow = None
        self._sendspin_token_mode = False
        self._sendspin_token = None
        self._sendspin_from_settings = False

    async def async_step_sendspin_pair_finish(self, user_input=None):
        del user_input
        task = self._sendspin_wait_task
        self._sendspin_wait_task = None
        self._clear_sendspin_pairing()
        if task is not None and not task.done():
            task.cancel()
        if not self.current or task is None or not task.done() or task.cancelled():
            return self.async_abort(reason="not_loaded")
        if task.exception() is not None:
            return self.async_abort(reason="sendspin_pair_failed")
        return self.async_abort(reason=task.result())

    async def _watch_sendspin_pair(self):
        flow_id = self._sendspin_flow
        target = self._sendspin_target
        if not flow_id or not target:
            return "sendspin_pair_failed"
        ss = self.runtime.sendspin
        changed = asyncio.Event()

        def _on_update():
            changed.set()

        def _disconnected():
            stream = ss.streams.get(target[0])
            state = (
                stream.speakers.get(self.sid)
                if stream and stream.available and stream.server_id == target[2]
                else None
            )
            return (
                isinstance(state, dict)
                and state.get("route_id") == target[1]
                and state.get("connected_to_server") is False
            )

        loop = asyncio.get_running_loop()
        next_poll = loop.time() + self.sendspin_pair_poll
        try:
            ss.callbacks.append(_on_update)
            while self.current and self._sendspin_flow == flow_id:
                if ss.pairing_target(self.sid) != target:
                    return "sendspin_pair_failed"
                if ss.speaker_paired(self.sid) is True:
                    return "sendspin_paired"
                if _disconnected():
                    return "sendspin_pair_failed"
                changed.clear()
                wait_s = max(0.0, next_poll - loop.time())
                try:
                    async with asyncio.timeout(wait_s):
                        await changed.wait()
                except TimeoutError:
                    pass
                if not self.current or self._sendspin_flow != flow_id:
                    return "not_loaded"
                if ss.pairing_target(self.sid) != target:
                    return "sendspin_pair_failed"
                if ss.speaker_paired(self.sid) is True:
                    return "sendspin_paired"
                if _disconnected():
                    return "sendspin_pair_failed"
                if changed.is_set() and loop.time() < next_poll:
                    continue
                next_poll = loop.time() + self.sendspin_pair_poll
                try:
                    result = await ss.pairing(self.sid, target, flow_id, "status")
                except BridgeError:
                    return "sendspin_pair_failed"
                status = result.get("status")
                if status == "paired":
                    return "sendspin_paired"
                if status == "cancelled":
                    return "sendspin_cancelled"
                if status == "token":
                    continue
                return "sendspin_pair_failed"
            return "not_loaded"
        finally:
            if _on_update in ss.callbacks:
                ss.callbacks.remove(_on_update)

    async def async_step_sendspin_code(self, user_input=None):
        del user_input
        return await self._pairing_step("status")

    async def _pairing_step(self, action):
        flow_id = self._sendspin_flow
        if not self.current or not flow_id:
            return self.async_abort(reason="not_loaded")
        fail_reason = (
            "sendspin_saved_pair_failed"
            if self._sendspin_from_settings and action == "start"
            else "sendspin_pair_failed"
        )
        try:
            result = await self.runtime.sendspin.pairing(
                self.sid, self._sendspin_target, flow_id, action
            )
        except BridgeError:
            self._clear_sendspin_pairing()
            return self.async_abort(reason=fail_reason)
        if self.dialog_closed or not self.current or self._sendspin_flow != flow_id:
            self._clear_sendspin_pairing()
            return self.async_abort(
                reason="cancelled" if self.dialog_closed else "not_loaded"
            )
        status = result.get("status")
        if status == "paired":
            reason = (
                "settings_saved"
                if self._sendspin_from_settings and action == "start"
                else "sendspin_paired"
            )
            self._clear_sendspin_pairing()
            return self.async_abort(reason=reason)
        if status == "cancelled":
            reason = (
                fail_reason
                if self._sendspin_from_settings and action == "start"
                else "sendspin_cancelled"
            )
            self._clear_sendspin_pairing()
            return self.async_abort(reason=reason)
        if status == "token":
            token = result.get("token")
            if (
                not isinstance(token, str)
                or not token.isascii()
                or not token.startswith("SP:")
                or not (16 <= len(token) <= 200)
                or not token[3:].isalnum()
            ):
                self._clear_sendspin_pairing()
                return self.async_abort(reason=fail_reason)
            self._sendspin_token_mode = True
            self._sendspin_token = token
            self._sendspin_wait_task = self.entry.async_create_background_task(
                self.hass,
                self._watch_sendspin_pair(),
                "Bluadio Sendspin pairing",
                eager_start=False,
            )
            return await self.async_step_sendspin_pair()
        code = result.get("code")
        if status == "waiting":
            self._sendspin_token_mode = False
            self._sendspin_token = None
            code = "\u2026"
        elif (
            status != "code"
            or not isinstance(code, str)
            or not code.isascii()
            or not code.replace("-", "").isdigit()
            or len(code) > 16
        ):
            self._clear_sendspin_pairing()
            return self.async_abort(reason=fail_reason)
        else:
            self._sendspin_token_mode = False
            self._sendspin_token = None
        return self.async_show_form(
            step_id="sendspin_code",
            description_placeholders={"code": code},
            data_schema=vol.Schema({}),
        )

    async def _cancel_sendspin(self, sid, target, flow):
        try:
            await self.rt.sendspin.pairing(sid, target, flow, "cancel")
        except BridgeError:
            pass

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
        ptt_options = {"": self.text("None", "없음")}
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
                        vol.Optional("output"): vol.In(outputs),
                        vol.Optional("pipeline"): vol.In(pipelines),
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

    async def async_step_learn_start(self, user_input=None):
        if not self.current:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.async_show_form(
                step_id="learn_start",
                description_placeholders={"device": self.hid_label},
            )
        self.learned_control = self.learned_epoch = None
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
                        vol.Optional("name"): vol.All(str, vol.Length(min=1, max=80)),
                        vol.Optional("actions"): SelectSelector(
                            SelectSelectorConfig(
                                options=["short_press", "long_press", "double_press"],
                                translation_key="hid_action",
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
        super().async_remove()
        self.dialog_closed = not self.hass.is_stopping
        if self._sendspin_wait_task and not self._sendspin_wait_task.done():
            self._sendspin_wait_task.cancel()
        self._sendspin_wait_task = None
        self._sendspin_token = None
        if (
            self._sendspin_flow
            and not self._sendspin_token_mode
            and self.rt
            and not self.rt.closed
            and self.dialog_closed
        ):
            self.hass.async_create_task(
                self._cancel_sendspin(
                    self.sid, self._sendspin_target, self._sendspin_flow
                )
            )
            self._sendspin_flow = None
        if self.wait_task and not self.wait_task.done():
            self.wait_task.cancel()
        if (
            self.waiting
            and self.rt
            and not self.rt.closed
            and not self.hass.is_stopping
        ):
            self.waiting = False
            self.hass.async_create_task(self.cancel_waiting_registration())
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
            if key != self.settings_key or not record or not isinstance(buttons, list):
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
                        vol.Required("button", default=next(iter(options))): vol.In(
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
                                    translation_key="hid_action",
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
            )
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
        key = self.settings_key
        if key not in pending or key not in self.runtime.data.get(
            "bluetooth_devices", {}
        ):
            return self.async_abort(reason="no_buttons")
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
        device = self.registered or self.current_device()
        if not isinstance(device, dict) or type(self.settings_revision) is not int:
            return self.async_abort(reason="hid_unavailable")
        saved = self.runtime.data.get("hid_controls", {})
        errors = {}
        interval = None
        if self.family == INPUT:
            profile = default_controls(device)
            if input_profile(device) is None and (
                prior := saved.get(self.settings_key)
            ):
                profile = max(
                    (
                        default_controls(device, kind)
                        for kind in ("keyboard", "mouse", "gamepad")
                    ),
                    key=lambda group: len(set(group).intersection(prior)),
                )
            previous = saved.get(self.settings_key, profile)
            old_interval = device.get("pointer_interval_ms")
            supported = type(old_interval) is int and 100 <= old_interval <= 5000
            motion_available = supported and (
                input_profile(device) == "mouse"
                or "rel_motion" in previous
                or (
                    device.get("standard_hid_keys") is not True
                    and "rel_wheel" in profile
                )
            )
            gamepad = input_profile(device) == "gamepad" or (
                device.get("standard_hid_keys") is not True and "abs_hat0x" in profile
            )
            axes = [
                item
                for item in supported_controls(device)
                if item.startswith("abs_")
                and not item.startswith("abs_hat")
                and (gamepad or item in previous)
            ]
            extra = [
                item
                for item in supported_controls(device)
                if item not in profile
                and item != "rel_motion"
                and item not in axes
                and (not item.startswith("abs_") or item in previous)
            ]
            fields = {
                vol.Optional(
                    "excluded",
                    default=[item for item in profile if item not in previous],
                ): control_selector(profile),
            }
            if extra:
                fields[
                    vol.Optional(
                        "additional",
                        default=[item for item in extra if item in previous],
                    )
                ] = control_selector(extra)
            if axes:
                fields[
                    vol.Optional(
                        "analog_axes",
                        default=[item for item in axes if item in previous],
                    )
                ] = control_selector(axes)
            if motion_available:
                fields[
                    vol.Required("pointer_motion", default="rel_motion" in previous)
                ] = BooleanSelector()
                fields[vol.Optional("pointer_interval_ms", default=old_interval)] = (
                    NumberSelector(
                        NumberSelectorConfig(
                            min=100,
                            max=5000,
                            step=1,
                            unit_of_measurement="ms",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                )
            if user_input is None:
                self.control_profile = (profile, extra, axes, motion_available)
            elif self.control_profile != (profile, extra, axes, motion_available):
                return self.async_abort(reason="settings_unavailable")
            else:
                controls = [
                    item
                    for item in profile
                    if item not in user_input.get("excluded", [])
                ] + user_input.get("additional", [])
                controls.extend(user_input.get("analog_axes", []))
                if user_input.get("pointer_motion"):
                    controls.append("rel_motion")
                if "pointer_interval_ms" in user_input:
                    raw_interval = user_input["pointer_interval_ms"]
                    if (
                        not 100 <= raw_interval <= 5000
                        or not float(raw_interval).is_integer()
                    ):
                        errors["pointer_interval_ms"] = "invalid_interval"
                    else:
                        interval = int(raw_interval)
                if device.get("standard_hid_keys") is not True and len(controls) > 64:
                    errors["additional"] = "update_hid_proxy"
        else:
            fields = {
                vol.Optional(
                    "controls",
                    default=list(saved.get(self.settings_key, [])),
                ): control_selector(
                    k for k in supported_controls(device) if k != "rel_motion"
                )
            }
            controls = (user_input or {}).get("controls", [])
        if user_input is not None and not errors:
            if self.role_choices is not None and not controls:
                errors["excluded" if self.family == INPUT else "controls"] = (
                    "select_controls"
                )
            elif self.role_choices is not None:
                return await self.save_roles(device, controls, interval)
        if user_input is not None and not errors:
            features = device.get("enabled_features")
            if not isinstance(features, list):
                return self.async_abort(reason="hid_unavailable")
            gestures = None
            buttons = self.runtime.data.get("hid_buttons", {}).get(
                self.settings_key, []
            )
            if self.family == INPUT and buttons:
                learned = {button["control"] for button in buttons}
                existing = device.get("gesture_controls") or []
                gestures = [
                    item for item in controls if item in learned or item in existing
                ]
            try:
                await self.runtime.device_registrations.configure(
                    self.settings_key,
                    self.settings_revision,
                    "battery" in features,
                    device.get("reconnect_policy") == "auto",
                    hid_controls=controls,
                    hid_enabled=bool(controls) if self.family == INPUT else None,
                    hid_gesture_controls=gestures,
                    expected_hid_buttons=buttons if gestures is not None else None,
                    pointer_interval_ms=interval,
                )
            except BridgeError:
                return self.async_abort(reason="settings_unknown")
            return self.async_abort(reason="settings_saved")
        return self.async_show_form(
            step_id="hid_controls",
            errors=errors,
            description_placeholders={"device": self.hid_label},
            data_schema=vol.Schema(fields),
        )


class InputFlow(AudioFlow):
    """Standalone HID and media controls."""

    family = INPUT
