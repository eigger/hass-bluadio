"""Explicit, bounded microphone sessions; audio is never retained here."""

import asyncio
from contextlib import suppress
from urllib.parse import quote
from uuid import uuid4

import aiohttp

from .api import BridgeError


class AudioInputManager:
    """Own capture tasks and reconcile uncertain session creation."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.tasks = {}
        self.sockets = {}
        self.stop_tasks = {}
        self.targets = {}
        self.revoking = set()
        self.lock = asyncio.Lock()

    def valid(self, key, output_id, epoch=None, proof=None):
        sessions = self.sessions
        record = sessions.data.get("bluetooth_devices", {}).get(key)
        output = sessions.entry.data.get("speakers", {}).get(output_id)
        config = sessions.data.get("audio_assist", {}).get(key, {})
        same = bool(
            config.get("same_headset") is True and config.get("output_id") == output_id
        )
        if (
            sessions.closed
            or not record
            or not isinstance(output, dict)
            or output.get("deleting")
            or not output.get("device_key")
            or (output["device_key"] == record.get("device_key")) != same
            or (not same and output_id == record.get("speaker_id"))
            or (
                same
                and (
                    output_id != record.get("speaker_id")
                    or output.get("fixed") != record.get("bridge_id")
                )
            )
            or key in self.revoking
            or key in sessions.data.get("device_disable", {})
            or key in sessions.data.get("device_removals", {})
            or sessions.data.get("audio_input_enabled", {}).get(key) is not True
        ):
            return None
        if proof is not None:
            owner = sessions.owners.get(record["device_key"])
            if (
                not same
                or not owner
                or record["device_key"] in sessions.uncertain
                or owner.get("bridge_id") != record["bridge_id"]
                or any(
                    owner.get(field) != proof.get(field)
                    for field in ("lease_id", "generation", "command_seq")
                )
            ):
                return None
        stream = sessions.device_streams.get(record["bridge_id"])
        device = stream.devices.get(record["device_id"]) if stream else None
        if (
            not stream
            or not stream.available
            or not stream.supported()
            or "audio_input" not in stream.bridge.data.get("capabilities", [])
            or not isinstance(device, dict)
            or device.get("device_key") != record.get("device_key")
            or device.get("adapter_id") != record.get("adapter_id")
            or device.get("device_id") != record["device_id"]
            or device.get("connected") is not True
            or not isinstance(device.get("connection_epoch"), str)
            or not device["connection_epoch"]
            or (epoch is not None and device["connection_epoch"] != epoch)
            or (
                same
                and (
                    device.get("same_headset_switching") is not True
                    or "output_recovery"
                    not in stream.bridge.data.get("capabilities", [])
                    or device.get("profile_transition") == "restore_failed"
                )
            )
            or not isinstance(device.get("enabled_features"), list)
            or "audio_input" not in device["enabled_features"]
            or not isinstance(device.get("capabilities"), list)
            or "audio_input" not in device["capabilities"]
        ):
            return None
        return record, stream, device["connection_epoch"]

    async def capture(self, key, output_id, on_frame, *, proof=None):
        """Deliver one session of 640-byte PCM frames to a caller, never replaying."""
        async with self.lock:
            valid = self.valid(key, output_id, proof=proof)
            pending = self.sessions.data.setdefault("audio_input_pending", {})
            if not valid or key in pending or key in self.tasks:
                raise BridgeError(
                    "Microphone unavailable. Check its approval and output."
                )
            record, stream, epoch = valid
            same = (
                self.sessions.data.get("audio_assist", {})
                .get(key, {})
                .get("same_headset")
                is True
            )
            if same:
                device = stream.devices[record["device_id"]]
                if (
                    (proof is None and record["device_key"] in self.sessions.owners)
                    or (
                        proof is not None
                        and "finite_headset_resume"
                        not in stream.bridge.data.get("capabilities", [])
                    )
                    or device.get("profile_transition") != "idle"
                    or device.get("output_ready") is not True
                ):
                    raise BridgeError(
                        "Stop playback and check headset output before Assist."
                    )
            request_id = str(uuid4())
            operation = {
                "request_id": request_id,
                "bridge_id": record["bridge_id"],
                "device_id": record["device_id"],
            }
            pending[key] = operation
            try:
                await self.sessions.save()
            except BaseException:
                pending.pop(key, None)
                raise
            self.tasks[key] = asyncio.current_task()
            self.targets[key] = (output_id, epoch, proof)
        session_id = None
        try:
            if not self.valid(key, output_id, epoch, proof):
                # This operation was never sent.
                async with self.lock:
                    pending.pop(key, None)
                    await self.sessions.save()
                raise BridgeError("Microphone approval changed. Try again.")
            try:
                result = await stream.bridge.client.request(
                    "POST",
                    "audio-input/sessions",
                    {
                        "request_id": request_id,
                        "device_id": record["device_id"],
                        "max_duration_s": 30,
                        "same_headset": same,
                        **({"pause_confirmed": True} if same else {}),
                        **(
                            {"playback_lease": dict(proof)} if proof is not None else {}
                        ),
                    },
                )
            except BridgeError as err:
                if err.status is not None and err.code in (
                    "invalid_argument",
                    "disconnected",
                    "unsupported_feature",
                    "same_headset_unsupported",
                    "source_unavailable",
                    "busy",
                    "unauthorized",
                    "restore_failed",
                    "not_found",
                ):
                    try:
                        await stream.bridge.client.lookup(request_id)
                    except BridgeError as lookup_error:
                        if (
                            lookup_error.status == 404
                            and lookup_error.code == "not_found"
                        ):
                            async with self.lock:
                                if pending.get(key) is operation:
                                    pending.pop(key)
                                    try:
                                        await self.sessions.save()
                                    except BaseException:
                                        pending[key] = operation
                                        raise
                raise
            session_id = result.get("session_id")
            token = result.get("stream_token")
            if (
                not isinstance(session_id, str)
                or not session_id
                or not isinstance(token, str)
                or not token
                or result.get("device_id") != record["device_id"]
                or result.get("adapter_id") != record["adapter_id"]
                or result.get("connection_epoch") != epoch
                or result.get("status") != "waiting"
                or result.get("sample_rate") != 16000
                or result.get("channels") != 1
                or result.get("format") != "pcm_s16le"
                or result.get("frame_ms") != 20
                or result.get("frame_bytes") != 640
                or not self.valid(key, output_id, epoch, proof)
            ):
                raise BridgeError("Microphone session could not be verified.")
            operation["session_id"] = session_id
            await self.sessions.save()
            if not self.valid(key, output_id, epoch, proof):
                raise BridgeError("Microphone approval changed. Try again.")
            client = stream.bridge.client
            headers = {**client.headers, "X-Bluadio-Stream-Token": token}
            url = (
                client.base
                + "audio-input/sessions/"
                + quote(session_id, safe="")
                + "/stream"
            )
            async with asyncio.timeout(30):
                async with client.session.ws_connect(
                    url, ssl=client.pin, headers=headers, heartbeat=15
                ) as socket:
                    self.sockets[key] = socket
                    async for message in socket:
                        if not self.valid(key, output_id, epoch, proof):
                            raise BridgeError("Microphone connection changed.")
                        if message.type != aiohttp.WSMsgType.BINARY:
                            raise BridgeError(
                                "Microphone stream failed. Check the proxy and try again."
                            )
                        if (
                            not isinstance(message.data, bytes)
                            or len(message.data) != 640
                        ):
                            raise BridgeError("Invalid microphone frame.")
                        await on_frame(message.data)
                    if socket.close_code != 1000:
                        raise BridgeError(
                            "Microphone stream failed. Check the proxy and try again."
                        )
        finally:
            self.tasks.pop(key, None)
            self.targets.pop(key, None)
            self.sockets.pop(key, None)
            # A token is never persisted; a lost response is reconciled by ID.
            with suppress(BridgeError, aiohttp.ClientError, TimeoutError):
                await self.reconcile(key)

    async def stop(self, key):
        """Immediately stop delivery; cleanup can continue after disconnect."""
        task = self.tasks.get(key)
        if task and task is not asyncio.current_task():
            task.cancel()
            socket = self.sockets.get(key)
            if socket:
                with suppress(Exception):
                    await asyncio.wait_for(socket.close(), timeout=2)
            done, _ = await asyncio.wait({task}, timeout=3)
            if done:
                with suppress(asyncio.CancelledError, Exception):
                    task.result()

    async def stop_all(self):
        for key in tuple(self.tasks):
            await self.stop(key)

    def device_changed(self):
        """Cancel promptly on stream loss, revocation or a changed connection."""
        for key, task in tuple(self.tasks.items()):
            target = self.targets.get(key)
            if not target or not self.valid(key, *target):
                task.cancel()
                if key not in self.stop_tasks:
                    stop_task = asyncio.create_task(self.stop(key))
                    self.stop_tasks[key] = stop_task
                    stop_task.add_done_callback(
                        lambda done, key=key: self.stop_tasks.pop(key, None)
                    )

    async def reconcile(self, key):
        """Stop a known session or look up an uncertain creation; never resend it."""
        async with self.lock:
            operation = self.sessions.data.get("audio_input_pending", {}).get(key)
            if not operation or key in self.tasks:
                return
            bridge = self.sessions.bridges.get(operation["bridge_id"])
            if (
                not bridge
                or not bridge.last_update_success
                or not isinstance(bridge.data, dict)
                or not isinstance(bridge.data.get("capabilities"), list)
                or "audio_input" not in bridge.data["capabilities"]
                or not isinstance(bridge.data.get("scopes"), list)
                or "control" not in bridge.data["scopes"]
            ):
                return
            session_id = operation.get("session_id")
            if not session_id:
                rid = operation["request_id"]
                try:
                    result = await bridge.client.lookup(rid)
                except BridgeError as err:
                    if (
                        err.status != 404
                        or err.code != "not_found"
                        or "audio_input_cancel_missing"
                        not in bridge.data["capabilities"]
                    ):
                        raise
                    # A lookup can overtake creation. Only a durable fence
                    # against that late POST proves the request cannot run.
                    result = await bridge.client.request(
                        "POST",
                        "audio-input/cancel-missing",
                        {"request_id": rid, "device_id": operation["device_id"]},
                    )
                    if (
                        result.get("request_id") != rid
                        or result.get("status") != "cancelled"
                    ):
                        return
                if result.get("kind") != "audio_input_session" or result.get(
                    "device_id"
                ) != operation.get("device_id"):
                    return
                if (
                    result.get("status") in ("failed", "cancelled")
                    and result.get("error_code") != "outcome_unknown"
                ):
                    session_id = None
                elif (
                    result.get("status") == "succeeded"
                    and isinstance(result.get("session_id"), str)
                    and result["session_id"]
                ):
                    session_id = result["session_id"]
                else:
                    return
            if session_id:
                result = await bridge.client.request(
                    "DELETE", "audio-input/sessions/" + quote(session_id, safe="")
                )
                if (
                    result.get("session_id") != session_id
                    or result.get("status") != "stopped"
                ):
                    return
            del self.sessions.data["audio_input_pending"][key]
            try:
                await self.sessions.save()
            except BaseException:
                self.sessions.data["audio_input_pending"][key] = operation
                raise

    async def watch_cleanup(self):
        while not self.sessions.closed:
            for key in tuple(self.sessions.data.get("audio_input_pending", {})):
                if key not in self.tasks:
                    with suppress(BridgeError, aiohttp.ClientError, TimeoutError):
                        await self.reconcile(key)
            await asyncio.sleep(10)
