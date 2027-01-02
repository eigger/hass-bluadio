"""Authoritative Bluetooth device snapshots for one authenticated proxy."""

import asyncio
import re
from urllib.parse import quote

import aiohttp

from .api import BridgeError
from .error_sensor import observe_failure
from .hid import HID_CONTROLS, MEDIA_CONTROLS, default_controls
from .registry import AUDIO, INPUT
from .volume import valid_volume


def display_device_name(device):
    """Keep a readable name without control characters or hardware addresses."""
    value = (
        device.get("display_name") or device.get("name") or device.get("device_name")
    )
    if not isinstance(value, str):
        return "Bluetooth device"
    value = re.sub(r"(?i)(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", "[address]", value)
    return (
        "".join(char for char in value if char.isprintable()).strip()[:80]
        or "Bluetooth device"
    )


class DeviceStream:
    """Track state only; input events are never replayed or turned into commands."""

    def __init__(self, bridge, changed, input_handler=None, hid_handler=None):
        self.bridge = bridge
        self.changed = changed
        self.input_handler = input_handler
        self.hid_handler = hid_handler
        self.devices = {}
        self.available = False
        self.stream_id = None
        self.sequence = 0
        self.capture_states = {}

    def supported(self):
        return bool(
            self.bridge.last_update_success
            and self.bridge.data
            and isinstance(self.bridge.data.get("capabilities"), list)
            and "bluetooth_devices" in self.bridge.data["capabilities"]
            and isinstance(self.bridge.data.get("scopes"), list)
            and "control" in self.bridge.data["scopes"]
        )

    def invalidate(self):
        self.available = False
        self.stream_id = None
        self.sequence = 0
        self.capture_states = {}
        self.changed()

    def snapshot(self, data):
        devices = data.get("devices") if isinstance(data, dict) else None
        if not isinstance(devices, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("device_id"), str)
            for item in devices
        ):
            raise ValueError("Invalid device snapshot")
        ids = [item["device_id"] for item in devices]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate device identity")
        self.devices = dict(zip(ids, devices, strict=True))
        self.capture_states = {}
        for item in devices:
            status = item.get("audio_input")
            if isinstance(status, dict) and status.get("state") in (
                "idle",
                "waiting",
                "stopped",
            ):
                self.capture_states[item["device_id"]] = (False, None)
        self.available = True
        self.changed()

    async def process(self, event):
        """Return False to reopen the stream after a gap or invalid event."""
        if not isinstance(event, dict):
            return False
        stream = event.get("stream_id")
        seq = event.get("sequence")
        if not isinstance(stream, str) or not stream or type(seq) is not int or seq < 1:
            return False
        if self.stream_id is None:
            if seq != 1 or event.get("type") != "device.snapshot":
                return False
            self.snapshot(event.get("data"))
            self.stream_id, self.sequence = stream, seq
            return True
        if stream != self.stream_id:
            return False
        if seq <= self.sequence:
            return True
        if seq != self.sequence + 1:
            return False
        self.sequence = seq
        if event.get("type") in (
            "audio_input.started",
            "audio_input.stopped",
            "audio_input.error",
        ):
            did = event.get("device_id")
            device = self.devices.get(did)
            data = event.get("data")
            if (
                not isinstance(device, dict)
                or not isinstance(data, dict)
                or not isinstance(data.get("session_id"), str)
                or not data["session_id"]
                or not isinstance(data.get("connection_epoch"), str)
                or data["connection_epoch"] != device.get("connection_epoch")
            ):
                return False
            if event["type"] == "audio_input.started":
                self.capture_states[did] = (True, data["session_id"])
            elif event["type"] == "audio_input.error":
                self.capture_states[did] = (None, data["session_id"])
            else:
                prior = self.capture_states.get(did)
                if prior and prior[1] not in (None, data["session_id"]):
                    return False
                self.capture_states[did] = (False, None)
            self.changed()
            return True
        if event.get("type") == "device.capabilities_changed":
            current = self.devices.get(event.get("device_id"))
            data = event.get("data")
            if (
                not isinstance(data, dict)
                or not current
                or data.get("device_id") != event.get("device_id")
                or data.get("device_key") != current.get("device_key")
                or data.get("adapter_id") != current.get("adapter_id")
                or data.get("connection_epoch") != current.get("connection_epoch")
            ):
                return False
            self.devices[event["device_id"]] = data
            self.changed()
            return True
        if event.get("type") == "hid.input":
            if self.hid_handler is not None:
                await self.hid_handler(self.bridge.bridge_id, event)
            return True
        if event.get("type") == "avrcp.command":
            if self.input_handler is not None:
                await self.input_handler(self.bridge.bridge_id, event)
            return True
        if event.get("type") == "avrcp.volume_changed":
            data = event.get("data")
            device = self.devices.get(event.get("device_id"))
            if not isinstance(data, dict) or not device:
                return False
            epoch = data.get("connection_epoch")
            if epoch is None:
                return False  # Unattributed invalidation needs a fresh snapshot.
            if epoch != device.get("connection_epoch"):
                return True  # Never apply a prior connection's delayed report.
            available, level, muted = (
                data.get("available"),
                data.get("volume"),
                data.get("muted"),
            )
            if (
                type(available) is not bool
                or (level is not None and not valid_volume(level))
                or (muted is not None and type(muted) is not bool)
            ):
                return False
            report = dict(data)
            previous = device.get("avrcp_volume")
            if (
                available
                and isinstance(previous, dict)
                and previous.get("available") is True
                and previous.get("connection_epoch") == epoch
            ):
                for field in ("volume", "muted"):
                    if field not in report and field in previous:
                        report[field] = previous[field]
            self.devices[event["device_id"]] = {**device, "avrcp_volume": report}
            self.changed()
            return True
        if event.get("type") == "battery.changed":
            data = event.get("data")
            device = self.devices.get(event.get("device_id"))
            if not isinstance(data, dict) or not device:
                return False
            epoch = data.get("connection_epoch")
            if epoch is None:
                # Disconnect/restart reports cannot be attributed to a connection.
                # Read an authoritative snapshot instead of clearing a newer value.
                return False
            if epoch != device.get("connection_epoch"):
                return True
            value = data.get("percentage")
            if data.get("available") is True:
                if type(value) is not int or not 0 <= value <= 100:
                    return False
            elif data.get("available") is not False:
                return False
            self.devices[event["device_id"]] = {**device, "battery": dict(data)}
            self.changed()
            return True
        # Reopen to obtain a snapshot ordered after this connection.
        return event.get("type") not in (
            "device.connected",
            "device.disconnected",
        )

    async def watch(self):
        delay = 1
        while True:
            if not self.supported():
                self.invalidate()
                await asyncio.sleep(30)
                continue
            try:
                async for event in self.bridge.client.device_events():
                    if not self.supported() or not await self.process(event):
                        break
                    delay = 1
            except (
                aiohttp.ClientError,
                BridgeError,
                ValueError,
                TypeError,
                OSError,
                TimeoutError,
            ):
                pass
            self.invalidate()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


class DeviceRegistrations:
    """Persist intent before submitting; an uncertain result is never resent."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.lock = asyncio.Lock()

    async def register(
        self,
        bridge_id,
        candidate,
        pairing_mode="just_works",
        *,
        group=None,
        reconnect=False,
    ):
        from uuid import uuid4

        sessions = self.sessions
        if pairing_mode not in ("just_works", "display_pin"):
            raise BridgeError("Choose a supported pairing method.")
        bridge = sessions.bridges[bridge_id]
        if not DeviceStream(bridge, lambda: None).supported() or sessions.closed:
            raise BridgeError("Proxy unavailable or Bluetooth devices unsupported.")
        required = ("scan_id", "candidate_id", "device_key", "adapter_id")
        if any(
            not isinstance(candidate.get(k), str) or not candidate[k] for k in required
        ):
            raise BridgeError("Scan again and select a current candidate.")
        async with self.lock:
            if sessions.closed or bridge_id in sessions.removing:
                raise BridgeError("Proxy is being removed. Choose another proxy.")
            if any(
                speaker.get("deleting")
                and speaker.get("device_key") == candidate["device_key"]
                for speaker in sessions.entry.data.get("speakers", {}).values()
            ):
                raise BridgeError("Speaker removal is pending. Wait for it to finish.")
            if any(
                rec["bridge_id"] == bridge_id
                and rec["device_key"] == candidate["device_key"]
                for rec in sessions.data.get("bluetooth_devices", {}).values()
            ):
                raise BridgeError("Device already registered. Check device settings.")
            pending = sessions.data.setdefault("device_registrations", {})
            for operation in pending.values():
                if (operation["bridge_id"], operation["body"]["device_key"]) == (
                    bridge_id,
                    candidate["device_key"],
                ):
                    raise BridgeError(
                        "Registration is pending. Check its result first."
                    )
            request_id = str(uuid4())
            body = {
                **{k: candidate[k] for k in required},
                "request_id": request_id,
                "enabled_features": ["battery"],
                "reconnect_policy": "auto"
                if group == INPUT and reconnect is True
                else "off",
                "pairing_mode": pairing_mode,
            }
            if group == AUDIO:
                # Reserve the same identity for a later output. No output or
                # playback lease is created by registering microphone features.
                body["speaker_id"] = next(
                    (
                        sid
                        for sid, s in sessions.entry.data["speakers"].items()
                        if s["device_key"] == candidate["device_key"]
                    ),
                    str(uuid4()),
                )
            pending[request_id] = {"bridge_id": bridge_id, "body": body, "group": group}
            try:
                await sessions.save()
            except BaseException:
                pending.pop(request_id, None)
                raise
            # Even a timeout or crash may follow acceptance. The saved request is
            # only looked up, never submitted again.
            try:
                result = await bridge.client.request("POST", "devices", body)
            except BridgeError as err:
                # These service errors are raised before a request or pairing job
                # is created. Other failures remain pending for lookup.
                if err.status is not None and err.code in {
                    "already_registered",
                    "busy",
                    "adapter_unavailable",
                    "candidate_expired",
                    "identity_conflict",
                    "invalid_argument",
                    "same_headset_unsupported",
                }:
                    operation = pending.pop(request_id)
                    try:
                        await sessions.save()
                    except BaseException:
                        pending[request_id] = operation
                        raise
                raise
            if result.get("request_id") != request_id or not result.get("job_id"):
                raise BridgeError("Registration outcome unknown. Check its result.")
            return request_id

    async def lookup(self, request_id):
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            operation = self.sessions.data.get("device_registrations", {}).get(
                request_id
            )
            if not operation:
                raise BridgeError("Registration request not found locally.")
            bridge = self.sessions.bridges.get(operation["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError(
                    "Proxy unavailable. Check the request when it returns."
                )
            # Keep pending on missing/unknown/failed lookups. Never infer that
            # a missing request means it is safe to submit another one.
            result = await bridge.client.lookup(request_id)
            if result.get("kind") != "device_registration":
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            return result

    async def finish(self, request_id):
        """Save a confirmed registration before clearing its pending record."""
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            pending = self.sessions.data.get("device_registrations", {})
            operation = pending.get(request_id)
            if not operation:
                raise BridgeError("Registration request not found locally.")
            bridge_id = operation["bridge_id"]
            bridge = self.sessions.bridges.get(bridge_id)
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError(
                    "Proxy unavailable. Check the request when it returns."
                )
            result = await bridge.client.lookup(request_id)
            if result.get("kind") != "device_registration":
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            if result.get("status") != "succeeded":
                return result
            did = result.get("device_id")
            if not isinstance(did, str) or not did:
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            device = await bridge.client.request(
                "GET", "devices/" + quote(did, safe="")
            )
            body = operation["body"]
            if (
                device.get("device_id") != did
                or device.get("device_key") != body["device_key"]
                or device.get("adapter_id") != body["adapter_id"]
            ):
                raise BridgeError("Registration identity mismatch. Check proxy state.")
            records = self.sessions.data.setdefault("bluetooth_devices", {})
            key = bridge_id + "/" + did
            previous = records.get(key)
            records[key] = {
                "bridge_id": bridge_id,
                "device_id": did,
                "device_key": body["device_key"],
                "adapter_id": body["adapter_id"],
                "speaker_id": device.get("speaker_id"),
                "name": display_device_name(device),
                "group": operation.get("group"),
            }
            del pending[request_id]
            try:
                await self.sessions.save()
            except BaseException:
                pending[request_id] = operation
                if previous is None:
                    records.pop(key, None)
                else:
                    records[key] = previous
                raise
            self.sessions.restart_device_stream(bridge_id)
            self.sessions.device_changed()
            return {**result, "registered_device": device}

    async def queue_remove(self, key, *, unpair=False):
        """Persist the removal choice before contacting the proxy."""
        from uuid import uuid4

        if hid := getattr(self.sessions, "hid", None):
            hid.revoking.add(key)
        if audio := getattr(self.sessions, "audio_input", None):
            audio.revoking.add(key)
            await audio.stop(key)
        if task := getattr(self.sessions, "hid_learning_tasks", {}).get(key):
            task.cancel()
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            records = self.sessions.data.get("bluetooth_devices", {})
            if key not in records:
                raise BridgeError("Device is no longer registered.")
            queued = self.sessions.data.setdefault("device_removals", {})
            if key in queued and queued[key].get("rejected"):
                old = queued.pop(key)
                try:
                    await self.sessions.save()
                except BaseException:
                    queued[key] = old
                    raise
            if key in queued and queued[key]["submitted"]:
                record = records[key]
                bridge = self.sessions.bridges.get(record["bridge_id"])
                if not bridge or not DeviceStream(bridge, lambda: None).supported():
                    raise BridgeError(
                        "Previous removal is unconfirmed. Restore the proxy."
                    )
                result = await bridge.client.lookup(queued[key]["request_id"])
                if (
                    result.get("kind") != "device_delete"
                    or result.get("status") not in ("failed", "cancelled")
                    or result.get("error_code") == "outcome_unknown"
                ):
                    raise BridgeError(
                        "Previous removal is unconfirmed. Check proxy state."
                    )
                old = queued.pop(key)
                try:
                    await self.sessions.save()
                except BaseException:
                    queued[key] = old
                    raise
            if key not in queued:
                queued[key] = {
                    "request_id": str(uuid4()),
                    "submitted": False,
                    "unpair": unpair is True,
                }
                try:
                    await self.sessions.save()
                except BaseException:
                    del queued[key]
                    raise
            elif (queued[key].get("unpair") is True) != unpair:
                raise BridgeError("Removal already queued. Check device diagnostics.")
            self.sessions.device_changed()
            return queued[key]

    async def process_remove(self, key):
        """Send once when online; resolve any uncertain result by request lookup."""
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            records = self.sessions.data.get("bluetooth_devices", {})
            queued = self.sessions.data.get("device_removals", {})
            record, operation = records.get(key), queued.get(key)
            if key in self.sessions.data.get("device_disable", {}):
                return False
            if not record or not operation:
                raise BridgeError("No removal is pending for this device.")
            if operation.get("rejected"):
                return False
            bridge = self.sessions.bridges.get(record["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                return False
            if not await self._settle_action(bridge, key):
                return False
            request_id = operation["request_id"]
            if operation["submitted"]:
                result = await bridge.client.lookup(request_id)
                if (
                    result.get("kind") != "device_delete"
                    or result.get("status") != "succeeded"
                ):
                    return False
            else:
                operation["submitted"] = True
                try:
                    await self.sessions.save()
                except BaseException:
                    operation["submitted"] = False
                    raise
                try:
                    result = await bridge.client.request(
                        "DELETE",
                        "devices/" + quote(record["device_id"], safe=""),
                        params={
                            "request_id": request_id,
                            "unpair": "true"
                            if operation.get("unpair") is True
                            else "false",
                            "confirm_shared": "true",
                        },
                    )
                except BridgeError as err:
                    if (
                        err.status is not None
                        and err.code in ("busy", "shared_device", "invalid_argument")
                        and await self._not_recorded(bridge, request_id)
                    ):
                        operation.update(submitted=False, rejected=err.code)
                        try:
                            await self.sessions.save()
                        except BaseException:
                            operation.pop("rejected", None)
                            operation["submitted"] = True
                            raise
                    raise
                if result.get("device_id") != record["device_id"]:
                    return False
            del records[key]
            del queued[key]
            modes = self.sessions.data.get("avrcp_modes", {})
            previous_mode = modes.pop(key, None)
            hid_flags = self.sessions.data.get("hid_enabled", {})
            hid_controls = self.sessions.data.get("hid_controls", {})
            hid_buttons = self.sessions.data.get("hid_buttons", {})
            button_cleanup = self.sessions.data.get("hid_button_cleanup", {})
            mic_flags = self.sessions.data.get("audio_input_enabled", {})
            assist = self.sessions.data.get("audio_assist", {})
            previous_hid = hid_flags.pop(key, None)
            previous_controls = hid_controls.pop(key, None)
            previous_buttons = hid_buttons.pop(key, None)
            previous_cleanup = button_cleanup.pop(key, None)
            volume = self.sessions.data.get("volume_verified", {})
            sync = self.sessions.data.get("volume_sync", {})
            sync_enabled = self.sessions.data.get("volume_sync_enabled", {})
            previous_verified = volume.pop(key, None)
            previous_sync = sync.pop(key, None)
            previous_sync_enabled = sync_enabled.pop(key, None)
            previous_mic = mic_flags.pop(key, None)
            previous_assist = assist.pop(key, None)
            try:
                await self.sessions.save()
            except BaseException:
                records[key] = record
                queued[key] = operation
                if previous_mode is not None:
                    modes[key] = previous_mode
                if previous_hid is not None:
                    hid_flags[key] = previous_hid
                if previous_controls is not None:
                    hid_controls[key] = previous_controls
                if previous_buttons is not None:
                    hid_buttons[key] = previous_buttons
                if previous_cleanup is not None:
                    button_cleanup[key] = previous_cleanup
                if previous_mic is not None:
                    mic_flags[key] = previous_mic
                if previous_verified is not None:
                    volume[key] = previous_verified
                if previous_sync is not None:
                    sync[key] = previous_sync
                if previous_sync_enabled is not None:
                    sync_enabled[key] = previous_sync_enabled
                if previous_assist is not None:
                    assist[key] = previous_assist
                raise
            if operation.get("unpair") is True:
                status = result.get("unpair_status")
                operation["unpair_status"] = (
                    status
                    if status
                    in ("succeeded", "shared_preserved", "not_owned", "failed")
                    else "unknown"
                )
            self.sessions.device_changed()
            return True

    async def action(self, key, action):
        """Submit one explicitly requested connect/disconnect operation."""
        from uuid import uuid4

        if action not in ("connect", "disconnect", "restore-output"):
            raise ValueError("Unsupported action")
        async with self.lock, observe_failure(self.sessions, key, action):
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            record = self.sessions.data.get("bluetooth_devices", {}).get(key)
            if (
                not record
                or key in self.sessions.data.get("device_removals", {})
                or key in self.sessions.data.get("device_disable", {})
            ):
                raise BridgeError("Device unavailable or cleanup pending.")
            bridge = self.sessions.bridges.get(record["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError("Proxy unavailable. Check its connection.")
            pending = self.sessions.data.setdefault("device_actions", {})
            if key in pending:
                prior = pending[key]
                result = await bridge.client.lookup(prior["request_id"])
                if (
                    result.get("kind")
                    != (
                        "restore_output"
                        if prior["action"] == "restore-output"
                        else "device_" + prior["action"]
                    )
                    or result.get("status") not in ("succeeded", "failed", "cancelled")
                    or result.get("error_code") == "outcome_unknown"
                ):
                    raise BridgeError(
                        "Previous device action is unconfirmed. Check proxy state."
                    )
                if prior["action"] == "restore-output":
                    state = await bridge.client.request(
                        "GET", "devices/" + quote(record["device_id"], safe="")
                    )
                    if (
                        state.get("device_id") != record["device_id"]
                        or state.get("device_key") != record.get("device_key")
                        or state.get("adapter_id") != record.get("adapter_id")
                    ):
                        raise BridgeError(
                            "Output recovery state unconfirmed. Check the original headset."
                        )
                del pending[key]
                try:
                    await self.sessions.save()
                except BaseException:
                    pending[key] = prior
                    raise
                if prior["action"] == "restore-output":
                    return
            if action == "restore-output":
                stream = self.sessions.device_streams.get(record["bridge_id"])
                device = stream.devices.get(record["device_id"]) if stream else None
                if not (
                    stream
                    and stream.available
                    and stream.supported()
                    and "output_recovery" in bridge.data.get("capabilities", [])
                    and isinstance(device, dict)
                    and device.get("device_key") == record.get("device_key")
                    and device.get("adapter_id") == record.get("adapter_id")
                    and device.get("connected") is True
                    and device.get("profile_transition") == "restore_failed"
                    and isinstance(device.get("connection_epoch"), str)
                    and bool(device["connection_epoch"])
                    and stream.capture_states.get(record["device_id"], (None,))[0]
                    is False
                    and self.sessions.audio_input.tasks.get(key) is None
                    and key not in self.sessions.data.get("audio_input_pending", {})
                ):
                    raise BridgeError(
                        "Output recovery unavailable. Check the original headset and microphone."
                    )
            request_id = str(uuid4())
            operation = {"request_id": request_id, "action": action}
            pending[key] = operation
            try:
                await self.sessions.save()
            except BaseException:
                del pending[key]
                raise
            try:
                result = await bridge.client.request(
                    "POST",
                    "devices/" + quote(record["device_id"], safe="") + "/" + action,
                    {"request_id": request_id},
                )
            except BridgeError as err:
                if (
                    err.status is not None
                    and err.code
                    in (
                        "busy",
                        "bond_missing",
                        "adapter_unavailable",
                        "invalid_argument",
                        "use_speaker_lease",
                        "not_found",
                        "invalid_state",
                        "unsupported_feature",
                        "disconnected",
                    )
                    and await self._not_recorded(bridge, request_id)
                ):
                    del pending[key]
                    try:
                        await self.sessions.save()
                    except BaseException:
                        pending[key] = operation
                        raise
                raise
            if result.get("device_id") != record["device_id"] or (
                action == "restore-output"
                and (
                    result.get("device_key") != record.get("device_key")
                    or result.get("adapter_id") != record.get("adapter_id")
                    or result.get("profile_transition") != "idle"
                    or result.get("output_ready") is not True
                )
            ):
                raise BridgeError("Device action outcome unknown. Check proxy state.")
            del pending[key]
            try:
                await self.sessions.save()
            except BaseException:
                pending[key] = operation
                raise

    async def cancel_registration(self, request_id):
        """Send cancellation at most once; retain the request until confirmed."""
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            operation = self.sessions.data.get("device_registrations", {}).get(
                request_id
            )
            if not operation:
                raise BridgeError("Registration request not found locally.")
            bridge = self.sessions.bridges.get(operation["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError(
                    "Proxy unavailable. Check the request when it returns."
                )
            result = await bridge.client.lookup(request_id)
            if result.get("kind") != "device_registration":
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            if result.get("status") != "pending":
                return
            jid = result.get("job_id")
            if not isinstance(jid, str) or not jid:
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            if operation.get("cancel_submitted"):
                return
            operation["cancel_submitted"] = True
            try:
                await self.sessions.save()
            except BaseException:
                operation.pop("cancel_submitted", None)
                raise
            await bridge.client.request("DELETE", "pairings/" + quote(jid, safe=""))

    async def discard_failed(self, request_id):
        """Forget only a confirmed terminal failure, never an unknown outcome."""
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            pending = self.sessions.data.get("device_registrations", {})
            operation = pending.get(request_id)
            if not operation:
                raise BridgeError("Registration request not found locally.")
            bridge = self.sessions.bridges.get(operation["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError(
                    "Proxy unavailable. Check the request when it returns."
                )
            result = await bridge.client.lookup(request_id)
            if (
                result.get("kind") != "device_registration"
                or result.get("status") not in ("failed", "cancelled")
                or result.get("error_code") == "outcome_unknown"
            ):
                raise BridgeError("Registration outcome unknown. Check proxy state.")
            del pending[request_id]
            try:
                await self.sessions.save()
            except BaseException:
                pending[request_id] = operation
                raise

    async def configure(
        self,
        key,
        expected_revision,
        battery,
        reconnect,
        avrcp_mode=None,
        *,
        hid_enabled=None,
        audio_input_enabled=None,
        same_headset_switching=None,
        hid_controls=None,
        hid_gesture_controls=None,
        pointer_interval_ms=None,
        learned_button=None,
        learned_epoch=None,
        expected_hid_controls=None,
        expected_hid_buttons=None,
    ):
        """Change only explicitly exposed settings, preserving other approvals."""
        from uuid import uuid4

        async with self.lock, observe_failure(self.sessions, key, "settings"):
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            if (
                expected_hid_controls is not None
                and self.sessions.data.get("hid_controls", {}).get(key, [])
                != expected_hid_controls
            ):
                raise BridgeError("HID approval changed. Check the device settings.")
            if (
                expected_hid_buttons is not None
                and self.sessions.data.get("hid_buttons", {}).get(key, [])
                != expected_hid_buttons
            ):
                raise BridgeError("Button settings changed. Check the device settings.")
            record = self.sessions.data.get("bluetooth_devices", {}).get(key)
            if (
                not record
                or key in self.sessions.data.get("device_removals", {})
                or key in self.sessions.data.get("device_disable", {})
                or (
                    learned_button is not None
                    and key in self.sessions.data.get("hid_button_cleanup", {})
                )
            ):
                raise BridgeError("Device unavailable or cleanup pending.")
            bridge = self.sessions.bridges.get(record["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                raise BridgeError("Proxy unavailable. Check its connection.")

            def check_learning():
                if learned_button is None:
                    return
                stream = self.sessions.device_streams.get(record["bridge_id"])
                device = stream.devices.get(record["device_id"]) if stream else None
                hid = getattr(self.sessions, "hid", None)
                if (
                    getattr(self.sessions, "closed", False)
                    or self.sessions.data.get("hid_enabled", {}).get(key) is not True
                    or key in self.sessions.data.get("device_disable", {})
                    or key in self.sessions.data.get("device_removals", {})
                    or (hid is not None and key in hid.revoking)
                    or not stream
                    or not stream.available
                    or not stream.supported()
                    or not isinstance(device, dict)
                    or device.get("device_id") != record["device_id"]
                    or device.get("device_key") != record.get("device_key")
                    or device.get("adapter_id") != record.get("adapter_id")
                    or device.get("connected") is not True
                    or not isinstance(device.get("enabled_features"), list)
                    or "hid_input" not in device["enabled_features"]
                    or not learned_epoch
                    or device.get("connection_epoch") != learned_epoch
                    or (
                        learned_button.get("control") in MEDIA_CONTROLS
                        and device.get("media_input_source") == "avrcp"
                        and "avrcp" in device["enabled_features"]
                    )
                ):
                    raise BridgeError("Device or HID approval changed. Learn again.")

            check_learning()
            pending = self.sessions.data.setdefault("device_actions", {})
            if key in pending:
                prior = pending[key]
                previous = await bridge.client.lookup(prior["request_id"])
                if (
                    previous.get("kind") != "device_" + prior["action"]
                    or previous.get("status")
                    not in ("succeeded", "failed", "cancelled")
                    or previous.get("error_code") == "outcome_unknown"
                ):
                    raise BridgeError(
                        "Previous device action is unconfirmed. Check proxy state."
                    )
                del pending[key]
                try:
                    await self.sessions.save()
                except BaseException:
                    pending[key] = prior
                    raise
            path = "devices/" + quote(record["device_id"], safe="")
            current = await bridge.client.request("GET", path)
            check_learning()
            if (
                current.get("device_id") != record["device_id"]
                or current.get("device_key") != record["device_key"]
                or current.get("adapter_id") != record["adapter_id"]
                or current.get("config_revision") != expected_revision
                or (
                    learned_button is not None
                    and (
                        current.get("connected") is not True
                        or current.get("connection_epoch") != learned_epoch
                    )
                )
            ):
                raise BridgeError("Device settings changed. Open settings again.")
            enabled = current.get("enabled_features")
            caps = current.get("capabilities")
            if avrcp_mode is not None and avrcp_mode not in ("off", "event", "control"):
                raise BridgeError("Choose a supported media button mode.")
            if hid_enabled is not None and type(hid_enabled) is not bool:
                raise BridgeError("Choose whether to enable HID input.")
            if (
                audio_input_enabled is not None
                and type(audio_input_enabled) is not bool
            ):
                raise BridgeError("Choose whether to allow microphone capture.")
            if (
                same_headset_switching is not None
                and type(same_headset_switching) is not bool
            ):
                raise BridgeError("Choose whether to allow headset profile switching.")
            if (
                hid_enabled is True
                and hid_controls is None
                and record.get("group") == INPUT
                and key not in self.sessions.data.get("hid_controls", {})
            ):
                hid_controls = default_controls(current)
            if hid_controls is not None and (
                not isinstance(hid_controls, list)
                or len(hid_controls) > len(HID_CONTROLS)
                or any(
                    not isinstance(item, str) or item not in HID_CONTROLS
                    for item in hid_controls
                )
                or len(set(hid_controls)) != len(hid_controls)
            ):
                raise BridgeError("Choose supported HID controls without duplicates.")
            if pointer_interval_ms is not None and (
                type(pointer_interval_ms) is not int
                or not 100 <= pointer_interval_ms <= 5000
                or type(current.get("pointer_interval_ms")) is not int
            ):
                raise BridgeError(
                    "Update the proxy and choose a movement interval from 100 to 5000 ms."
                )
            if hid_gesture_controls is not None and (
                not isinstance(hid_gesture_controls, list)
                or len(hid_gesture_controls) > len(HID_CONTROLS)
                or any(
                    not isinstance(item, str)
                    or item not in HID_CONTROLS
                    or not item.startswith(("key_", "btn_"))
                    or item not in (hid_controls or [])
                    for item in hid_gesture_controls
                )
                or len(set(hid_gesture_controls)) != len(hid_gesture_controls)
            ):
                raise BridgeError("Choose supported approved buttons.")
            local_controls = self.sessions.data.setdefault("hid_controls", {})
            approved_controls = (
                hid_controls
                if hid_controls is not None
                else local_controls.get(key, [])
            )
            if (
                not isinstance(enabled, list)
                or not isinstance(caps, list)
                or (battery and "battery" not in caps and "battery" not in enabled)
            ):
                raise BridgeError(
                    "Device features are unavailable. Refresh proxy state."
                )
            if hid_enabled is True and (
                "hid_input" not in caps
                or "hid_input" not in bridge.data.get("capabilities", [])
            ):
                raise BridgeError.translated("hid_unsupported")
            if hid_enabled is True and not approved_controls:
                raise BridgeError.translated("hid_select_controls")
            if audio_input_enabled is True and (
                record.get("group") == INPUT
                or "audio_input" not in caps
                or "audio_input" not in bridge.data.get("capabilities", [])
                or (
                    getattr(self.sessions, "audio_input", None)
                    and key in self.sessions.audio_input.revoking
                )
            ):
                raise BridgeError("Microphone capture is unavailable on this device.")
            if avrcp_mode not in (None, "off") and (
                "avrcp" not in caps
                or "avrcp" not in bridge.data.get("capabilities", [])
                or current.get("media_input_source") != "avrcp"
            ):
                raise BridgeError(
                    "Media buttons are unavailable. Check the proxy and input source."
                )
            features = [feature for feature in enabled if feature != "battery"]
            if battery:
                features.append("battery")
            if avrcp_mode is not None:
                features = [feature for feature in features if feature != "avrcp"]
                if avrcp_mode != "off":
                    features.append("avrcp")
                # Keep previously approved observations across a failed update.
                # Never enable new input or retain control on an uncertain change.
                modes = self.sessions.data.setdefault("avrcp_modes", {})
                previous_mode = modes.get(key)
                fallback_mode = (
                    "event"
                    if previous_mode in ("event", "control") and avrcp_mode != "off"
                    else "off"
                )
                modes[key] = fallback_mode
                try:
                    await self.sessions.save()
                except BaseException:
                    if previous_mode is None:
                        modes.pop(key, None)
                    else:
                        modes[key] = previous_mode
                    raise
            if hid_enabled is not None:
                features = [feature for feature in features if feature != "hid_input"]
                if hid_enabled:
                    features.append("hid_input")
            if audio_input_enabled is not None:
                features = [feature for feature in features if feature != "audio_input"]
                if audio_input_enabled:
                    features.append("audio_input")
            # Revoke locally before the network operation; new approvals are
            # published only after the proxy confirms the exact update.
            hid_flags = self.sessions.data.setdefault("hid_enabled", {})
            previous_controls = local_controls.get(key)
            previous_flag = hid_flags.get(key)
            mic_flags = self.sessions.data.setdefault("audio_input_enabled", {})
            previous_mic = mic_flags.get(key)
            if audio_input_enabled is not None:
                mic_flags[key] = False
                try:
                    await self.sessions.save()
                except BaseException:
                    if previous_mic is None:
                        mic_flags.pop(key, None)
                    else:
                        mic_flags[key] = previous_mic
                    raise
            if hid_controls is not None or hid_enabled is not None:
                if hid_controls is not None:
                    local_controls[key] = [
                        item
                        for item in (previous_controls or [])
                        if item in hid_controls
                    ]
                if hid_enabled is not None:
                    hid_flags[key] = False
                try:
                    await self.sessions.save()
                except BaseException:
                    if previous_controls is None:
                        local_controls.pop(key, None)
                    else:
                        local_controls[key] = previous_controls
                    if previous_flag is None:
                        hid_flags.pop(key, None)
                    else:
                        hid_flags[key] = previous_flag
                    manager = getattr(self.sessions, "hid", None)
                    if manager and (
                        hid_enabled is False
                        or (
                            hid_controls is not None
                            and any(
                                item not in hid_controls
                                for item in (previous_controls or [])
                            )
                        )
                    ):
                        # Saving a revocation failed; suppress locally until the
                        # user successfully requests HID disable.
                        manager.revoking.add(key)
                    raise
            request_id = str(uuid4())
            operation = {"request_id": request_id, "action": "config"}
            body = {
                "request_id": request_id,
                "config_revision": expected_revision + 1,
                "enabled_features": features,
                "reconnect_policy": "auto" if reconnect else "off",
            }
            if same_headset_switching is not None:
                body["same_headset_switching"] = same_headset_switching
            if hid_controls is not None or hid_enabled is True:
                body["input_allowlist"] = list(approved_controls)
            if pointer_interval_ms is not None:
                body["pointer_interval_ms"] = pointer_interval_ms
            if hid_gesture_controls is not None:
                body["gesture_controls"] = list(hid_gesture_controls)
            pending[key] = operation
            cleanup = self.sessions.data.setdefault("hid_button_cleanup", {})
            if learned_button is not None:
                old_gestures = current.get("gesture_controls")
                if not isinstance(old_gestures, list):
                    del pending[key]
                    raise BridgeError("Button settings unavailable. Try again.")
                cleanup[key] = {
                    "control": learned_button["control"],
                    "preserve_gesture": learned_button["control"] in old_gestures,
                }
            try:
                await self.sessions.save()
            except BaseException:
                del pending[key]
                if learned_button is not None:
                    cleanup.pop(key, None)
                raise
            try:
                check_learning()
            except BridgeError:
                del pending[key]
                if learned_button is not None:
                    saved_cleanup = cleanup.pop(key)
                try:
                    await self.sessions.save()
                except BaseException:
                    pending[key] = operation
                    if learned_button is not None:
                        cleanup[key] = saved_cleanup
                    raise
                raise
            try:
                result = await bridge.client.request("PUT", path + "/config", body)
            except BridgeError as err:
                if err.code in ("stale_revision", "invalid_argument"):
                    del pending[key]
                    try:
                        await self.sessions.save()
                    except BaseException:
                        pending[key] = operation
                        raise
                raise
            check_learning()
            if (
                result.get("device_id") != record["device_id"]
                or result.get("config_revision") != expected_revision + 1
                or (
                    pointer_interval_ms is not None
                    and result.get("pointer_interval_ms") != pointer_interval_ms
                )
                or (
                    "rel_motion" in approved_controls
                    and "input_allowlist" in body
                    and result.get("input_allowlist") != approved_controls
                )
                or (
                    audio_input_enabled is not None
                    and (
                        result.get("device_key") != record.get("device_key")
                        or result.get("adapter_id") != record.get("adapter_id")
                        or not isinstance(result.get("enabled_features"), list)
                        or ("audio_input" in result["enabled_features"])
                        != audio_input_enabled
                    )
                )
                or (
                    same_headset_switching is not None
                    and result.get("same_headset_switching")
                    is not same_headset_switching
                )
                or (
                    learned_button is not None
                    and (
                        result.get("connected") is not True
                        or result.get("connection_epoch") != learned_epoch
                    )
                )
                or (
                    hid_gesture_controls is not None
                    and (
                        result.get("gesture_controls") != hid_gesture_controls
                        or result.get("input_allowlist") != approved_controls
                    )
                )
            ):
                raise BridgeError("Settings outcome unknown. Check proxy state.")
            hid_manager = getattr(self.sessions, "hid", None)
            if learned_button is not None and hid_manager:
                hid_manager.learning_pending.add(key)
            del pending[key]
            if avrcp_mode is not None:
                self.sessions.data.setdefault("avrcp_modes", {})[key] = avrcp_mode
            if hid_controls is not None:
                local_controls[key] = list(hid_controls)
            if hid_enabled is not None:
                hid_manager = getattr(self.sessions, "hid", None)
                hid_flags[key] = bool(
                    hid_enabled and not (hid_manager and key in hid_manager.revoking)
                )
            if audio_input_enabled is not None:
                audio = getattr(self.sessions, "audio_input", None)
                mic_flags[key] = bool(
                    audio_input_enabled and not (audio and key in audio.revoking)
                )
            buttons = self.sessions.data.setdefault("hid_buttons", {})
            previous_buttons = buttons.get(key)
            if learned_button is not None:
                buttons[key] = [*(previous_buttons or []), learned_button]
                saved_cleanup = cleanup.pop(key)
            try:
                await self.sessions.save()
                check_learning()
            except BaseException:
                pending[key] = operation
                if avrcp_mode is not None:
                    self.sessions.data["avrcp_modes"][key] = fallback_mode
                if hid_controls is not None:
                    local_controls[key] = [
                        item
                        for item in (previous_controls or [])
                        if item in hid_controls
                    ]
                if hid_enabled is not None:
                    hid_flags[key] = False
                if audio_input_enabled is not None:
                    mic_flags[key] = False
                if learned_button is not None:
                    cleanup[key] = saved_cleanup
                    if previous_buttons is None:
                        buttons.pop(key, None)
                    else:
                        buttons[key] = previous_buttons
                    try:
                        await self.sessions.save()
                    except BaseException:  # noqa: BLE001 - keep revocation on cancellation
                        if hid_manager:
                            hid_manager.revoking.add(key)
                raise
            finally:
                if learned_button is not None and hid_manager:
                    hid_manager.learning_pending.discard(key)
            self.sessions.device_changed()

    async def queue_disable(
        self, key, battery, reconnect, avrcp=False, hid=False, audio_input=False
    ):
        """Persist explicit revocation before waiting for proxy cleanup."""
        if not battery and not reconnect and not avrcp and not hid and not audio_input:
            raise BridgeError("Choose a feature to disable.")
        hid_manager = getattr(self.sessions, "hid", None)
        if hid and hid_manager:
            hid_manager.revoking.add(key)
        if hid and (task := getattr(self.sessions, "hid_learning_tasks", {}).get(key)):
            task.cancel()
        audio = getattr(self.sessions, "audio_input", None)
        if audio_input and audio:
            audio.revoking.add(key)
            await audio.stop(key)
        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            if key not in self.sessions.data.get("bluetooth_devices", {}):
                raise BridgeError("Device is no longer registered.")
            queue = self.sessions.data.setdefault("device_disable", {})
            old = dict(queue[key]) if key in queue else None
            if (
                old
                and (hid or audio_input)
                and not battery
                and not reconnect
                and not avrcp
            ):
                current = dict(old)
                if old.get("rejected") and old.get("submitted") is False:
                    # This request was verified absent on the proxy. A new
                    # explicit disable may safely retry every pending revocation.
                    current.pop("rejected", None)
                    current.pop("request_id", None)
                    if current.pop("next_hid", False):
                        current["hid"] = True
                    if current.pop("next_audio_input", False):
                        current["audio_input"] = True
                    if hid:
                        current["hid"] = True
                    if audio_input:
                        current["audio_input"] = True
                else:
                    if hid:
                        current["next_hid" if old.get("submitted") else "hid"] = True
                    if audio_input:
                        current[
                            "next_audio_input"
                            if old.get("submitted")
                            else "audio_input"
                        ] = True
                queue[key] = current
            elif old and not old.get("rejected"):
                raise BridgeError("A disable request is already pending.")
            else:
                queue[key] = {
                    "battery": battery,
                    "reconnect": reconnect,
                    "avrcp": avrcp,
                    "hid": hid,
                    "audio_input": audio_input,
                    "submitted": False,
                }
            modes = self.sessions.data.setdefault("avrcp_modes", {})
            flags = self.sessions.data.setdefault("hid_enabled", {})
            old_mode, old_flag = modes.get(key), flags.get(key)
            mic_flags = self.sessions.data.setdefault("audio_input_enabled", {})
            old_mic = mic_flags.get(key)
            sync_flags = self.sessions.data.setdefault("volume_sync_enabled", {})
            old_sync_had = key in sync_flags
            old_sync = sync_flags.get(key)
            if avrcp:
                modes[key] = "off"
                sync_flags[key] = False
            if hid:
                flags[key] = False
            if audio_input:
                mic_flags[key] = False
            try:
                await self.sessions.save()
            except BaseException:
                if avrcp:
                    if old_mode is None:
                        modes.pop(key, None)
                    else:
                        modes[key] = old_mode
                    if old_sync_had:
                        sync_flags[key] = old_sync
                    else:
                        sync_flags.pop(key, None)
                if hid:
                    if old_flag is None:
                        flags.pop(key, None)
                    else:
                        flags[key] = old_flag
                if audio_input:
                    if old_mic is None:
                        mic_flags.pop(key, None)
                    else:
                        mic_flags[key] = old_mic
                if old is None:
                    del queue[key]
                else:
                    queue[key] = old
                raise
            if hid and hid_manager:
                hid_manager.revoking.discard(key)
            if audio_input and audio:
                audio.revoking.discard(key)
            self.sessions.device_changed()

    async def process_disable(self, key):
        """Apply the saved disable before allowing new device actions."""
        from uuid import uuid4

        async with self.lock:
            if getattr(self.sessions, "closed", False):
                raise BridgeError("Bluadio was unloaded. Try again after reload.")
            queue = self.sessions.data.get("device_disable", {})
            operation = queue.get(key)
            record = self.sessions.data.get("bluetooth_devices", {}).get(key)
            if not operation or not record or operation.get("rejected"):
                return False
            bridge = self.sessions.bridges.get(record["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                return False
            if not await self._settle_action(bridge, key):
                return False
            path = "devices/" + quote(record["device_id"], safe="")
            if operation["submitted"]:
                result = await bridge.client.lookup(operation["request_id"])
                if (
                    result.get("kind") != "device_config"
                    or result.get("status") != "succeeded"
                ):
                    return False
            else:
                current = await bridge.client.request("GET", path)
                if (
                    current.get("device_id") != record["device_id"]
                    or current.get("device_key") != record["device_key"]
                    or current.get("adapter_id") != record["adapter_id"]
                    or type(current.get("config_revision")) is not int
                    or not isinstance(current.get("enabled_features"), list)
                ):
                    raise BridgeError("Device state is invalid. Check the proxy.")
                features = current["enabled_features"]
                if operation["battery"]:
                    features = [f for f in features if f != "battery"]
                if operation.get("avrcp"):
                    features = [f for f in features if f != "avrcp"]
                if operation.get("hid"):
                    features = [f for f in features if f != "hid_input"]
                if operation.get("audio_input"):
                    features = [f for f in features if f != "audio_input"]
                reconnect = (
                    "off" if operation["reconnect"] else current.get("reconnect_policy")
                )
                if reconnect not in ("off", "auto"):
                    raise BridgeError("Device state is invalid. Check the proxy.")
                request_id = str(uuid4())
                body = {
                    "request_id": request_id,
                    "config_revision": current["config_revision"] + 1,
                    "enabled_features": features,
                    "reconnect_policy": reconnect,
                }
                operation.update(submitted=True, request_id=request_id)
                try:
                    await self.sessions.save()
                except BaseException:
                    operation.pop("request_id", None)
                    operation["submitted"] = False
                    raise
                try:
                    result = await bridge.client.request("PUT", path + "/config", body)
                except BridgeError as err:
                    if (
                        err.status is not None
                        and err.code
                        in (
                            "stale_revision",
                            "invalid_argument",
                            "busy",
                            "adapter_unavailable",
                        )
                        and await self._not_recorded(bridge, request_id)
                    ):
                        operation.update(submitted=False, rejected=err.code)
                        try:
                            await self.sessions.save()
                        except BaseException:
                            operation.pop("rejected", None)
                            operation["submitted"] = True
                            raise
                    raise
                if (
                    result.get("device_id") != record["device_id"]
                    or result.get("config_revision") != body["config_revision"]
                ):
                    return False
            if operation.get("next_hid") or operation.get("next_audio_input"):
                queue[key] = {
                    "battery": False,
                    "reconnect": False,
                    "avrcp": False,
                    "hid": bool(operation.get("next_hid")),
                    "audio_input": bool(operation.get("next_audio_input")),
                    "submitted": False,
                }
            else:
                del queue[key]
            try:
                await self.sessions.save()
            except BaseException:
                queue[key] = operation
                raise
            self.sessions.device_changed()
            return True

    async def check_connection_action(self, key):
        """Only look up a pending connect or disconnect, never replay it."""
        async with self.lock:
            operation = self.sessions.data.get("device_actions", {}).get(key, {})
            record = self.sessions.data.get("bluetooth_devices", {}).get(key)
            if not record or operation.get("action") not in ("connect", "disconnect"):
                return
            bridge = self.sessions.bridges.get(record["bridge_id"])
            if not bridge or not DeviceStream(bridge, lambda: None).supported():
                return
            if await self._settle_action(bridge, key):
                self.sessions.device_changed()

    async def _settle_action(self, bridge, key):
        """Resolve earlier explicit device actions before cleanup."""
        pending = self.sessions.data.get("device_actions", {})
        operation = pending.get(key)
        if not operation:
            return True
        result = await bridge.client.lookup(operation["request_id"])
        if (
            result.get("kind") != "device_" + operation["action"]
            or result.get("status") not in ("succeeded", "failed", "cancelled")
            or result.get("error_code") == "outcome_unknown"
        ):
            return False
        del pending[key]
        try:
            await self.sessions.save()
        except BaseException:
            pending[key] = operation
            raise
        return True

    async def _not_recorded(self, bridge, request_id):
        """Only a definitive not-found lookup permits retiring a rejected request."""
        try:
            await bridge.client.lookup(request_id)
        except BridgeError as err:
            return err.status == 404 and err.code == "not_found"
        return False
