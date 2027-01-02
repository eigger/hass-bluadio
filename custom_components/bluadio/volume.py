"""AVRCP physical volume observations and automatic axis synchronization."""

import asyncio
import math
from contextlib import suppress
from urllib.parse import quote

import aiohttp

from .api import BridgeError
from .error_sensor import observe_failure


def valid_volume(value):
    """Normalize only finite physical readings, not booleans or percentages."""
    return type(value) in (int, float) and 0 <= value <= 1 and math.isfinite(value)


def volume_observation_allowed(sessions, key):
    """Keep readings across disconnections, but clear them on revocation."""
    record = sessions.data.get("bluetooth_devices", {}).get(key)
    if (
        not record
        or key in sessions.data.get("device_removals", {})
        or sessions.data.get("device_disable", {}).get(key, {}).get("avrcp", False)
        or sessions.data.get("avrcp_modes", {}).get(key, "off")
        not in ("event", "control")
    ):
        return False
    stream = sessions.device_streams.get(record["bridge_id"])
    if not stream or not stream.available:
        return True
    device = stream.devices.get(record["device_id"])
    return bool(
        isinstance(device, dict)
        and device.get("device_key") == record["device_key"]
        and device.get("adapter_id") == record["adapter_id"]
        and isinstance(device.get("enabled_features"), list)
        and "avrcp" in device["enabled_features"]
    )


def physical_volume_state(sessions, key):
    """Return a verified current-connection report, or None."""
    if not volume_observation_allowed(sessions, key):
        return None
    record = sessions.data["bluetooth_devices"][key]
    stream = sessions.device_streams.get(record["bridge_id"])
    if (
        not stream
        or not stream.available
        or not stream.supported()
        or "avrcp" not in stream.bridge.data.get("capabilities", [])
    ):
        return None
    device = stream.devices.get(record["device_id"])
    if (
        not isinstance(device, dict)
        or device.get("device_id") != record["device_id"]
        or device.get("device_key") != record["device_key"]
        or device.get("adapter_id") != record["adapter_id"]
        or device.get("connected") is not True
        or not isinstance(device.get("capabilities"), list)
        or "avrcp" not in device["capabilities"]
        or not isinstance(device.get("enabled_features"), list)
        or "avrcp" not in device["enabled_features"]
    ):
        return None
    epoch = device.get("connection_epoch")
    report = device.get("avrcp_volume")
    if (
        not isinstance(epoch, str)
        or not epoch
        or not isinstance(report, dict)
        or report.get("connection_epoch") != epoch
        or report.get("available") is not True
    ):
        return None
    return report


def sync_target(sessions, key):
    """Resolve an approved physical output and its current lease."""
    return available_target(sessions, key)


def available_target(sessions, key):
    """Resolve a writable playback session before selecting the device axis."""
    record = sessions.data.get("bluetooth_devices", {}).get(key)
    report = physical_volume_state(sessions, key)
    if not record or not report or report.get("write_enabled") is not True:
        return None
    player = sessions.players.get(record.get("speaker_id"))
    if not player or player.key != record.get("device_key"):
        return None
    owner = sessions.owners.get(player.key)
    if (
        not owner
        or owner.get("bridge_id") != record["bridge_id"]
        or owner.get("speaker_id") != record["speaker_id"]
        or owner.get("purpose") != "playback"
        or player.key in sessions.uncertain
        or "device_volume"
        not in sessions.bridges[record["bridge_id"]].data.get("capabilities", [])
        or not valid_volume(report.get("volume"))
        or not isinstance(report.get("connection_epoch"), str)
    ):
        return None
    state = player._reported()
    if not state or state.get("playback") not in ("playing", "paused"):
        return None
    return record, player, owner, report


def apply_volume_readback(stream, record, before, observed):
    """Never overwrite an intervening physical button event with a delayed GET."""
    did = record["device_id"]
    current = stream.devices.get(did)
    if current is None:
        raise BridgeError("Output disconnected. Reconnect the original speaker.")
    latest = current.get("avrcp_volume")
    if latest is not before:
        if (
            not isinstance(latest, dict)
            or latest.get("connection_epoch") != observed["connection_epoch"]
            or latest.get("volume_axis") != observed["volume_axis"]
            or latest.get("available") is not True
            or not valid_volume(latest.get("volume"))
        ):
            raise BridgeError("Volume changed. Stop playback before trying again.")
        return
    stream.devices[did] = {**current, "avrcp_volume": observed}


class VolumeSyncManager:
    """Automatically keeps the active playback volume axis aligned with device settings."""

    def __init__(self, sessions):
        self.sessions = sessions
        self._tasks = {}
        self._attempted = {}

    async def set_axis(self, key, enable):
        """Switch a confirmed active playback lease to device or software volume."""
        async with observe_failure(self.sessions, key, "volume_sync"):
            target = sync_target(self.sessions, key)
            if not target:
                raise BridgeError(
                    "Physical volume unavailable. Check the active output and connection."
                )
            record, player, owner, report = target
            async with self.sessions.locks[player.key]:
                target = sync_target(self.sessions, key)
                if not target or target[2] is not owner:
                    raise BridgeError(
                        "Output changed. Check the active speaker and try again."
                    )
                report = target[3]
                saved = self.sessions.data.setdefault("volume_sync", {})
                previous = saved.get(key)
                epoch = report["connection_epoch"]
                if previous and previous.get("lease_id") == owner["lease_id"]:
                    if previous.get("status") != "active":
                        raise BridgeError(
                            "Volume change is unconfirmed. Stop playback before trying again."
                        )
                    if previous.get("epoch") == epoch:
                        if report.get("volume_axis") != "device":
                            raise BridgeError(
                                "Volume change is unconfirmed. Stop playback before trying again."
                            )
                        if enable:
                            return
                    else:
                        if report.get("volume_axis") == "device":
                            raise BridgeError(
                                "Volume change is unconfirmed. Stop playback before trying again."
                            )
                        if not enable:
                            del saved[key]
                            await self.sessions.save()
                            return
                elif not enable:
                    return
                operation = {
                    "lease_id": owner["lease_id"],
                    "epoch": epoch,
                    "status": "pending",
                }
                saved[key] = operation
                await self.sessions.save()

                def valid():
                    current = sync_target(self.sessions, key)
                    return bool(
                        current
                        and current[2] is owner
                        and current[3].get("connection_epoch") == epoch
                    )

                state = player._reported()
                if not enable and owner.get("source") == "sendspin":
                    # The normal speaker snapshot can predate a server-side gain change.
                    state = player._sendspin_state() or {}
                    if state.get("lease_id") != owner["lease_id"] or type(
                        state.get("pcm_volume")
                    ) not in (int, float):
                        raise BridgeError(
                            "Sendspin volume unavailable. Stop playback before trying again."
                        )
                    state = {"volume": state["pcm_volume"]}
                args = (
                    {
                        "volume": report["volume"],
                        "volume_axis": "device",
                        "connection_epoch": epoch,
                    }
                    if enable
                    else {"volume": state["volume"]}
                )
                sent = await self.sessions.command(
                    player.key, "volume_set", args, guard=valid
                )
                if not sent:
                    raise BridgeError(
                        "Output changed. Stop playback before trying again."
                    )
                await self.sessions.seek_result(
                    self.sessions.client(owner), owner["lease_id"], owner["command_id"]
                )
                stream = self.sessions.device_streams.get(record["bridge_id"])
                if (
                    not valid()
                    or not stream
                    or record["device_id"] not in stream.devices
                ):
                    raise BridgeError(
                        "Output changed. Stop playback before trying again."
                    )
                before = stream.devices[record["device_id"]].get("avrcp_volume")
                device = await self.sessions.client(owner).request(
                    "GET", "devices/" + quote(record["device_id"], safe="")
                )
                observed = device.get("avrcp_volume", {})
                if (
                    not valid()
                    or self.sessions.device_streams.get(record["bridge_id"])
                    is not stream
                    or device.get("device_key") != record["device_key"]
                    or device.get("connection_epoch") != epoch
                    or not isinstance(observed, dict)
                    or observed.get("connection_epoch") != epoch
                    or observed.get("volume_axis") != ("device" if enable else "mpv")
                ):
                    raise BridgeError(
                        "Volume change is unconfirmed. Stop playback before trying again."
                    )
                apply_volume_readback(stream, record, before, observed)
                if enable:
                    operation["status"] = "active"
                else:
                    del saved[key]
                try:
                    await self.sessions.save()
                except BaseException:
                    operation["status"] = "pending"
                    saved[key] = operation
                    raise
                self.sessions.device_changed()
                player.async_write_ha_state()

    async def set_enabled(self, key, enabled, *, apply=True):
        """Persist per-device physical volume sync preference and apply if active."""
        flags = self.sessions.data.setdefault("volume_sync_enabled", {})
        had_previous = key in flags
        previous = flags.get(key)
        flags[key] = bool(enabled)
        try:
            await self.sessions.save()
        except BaseException:
            if had_previous:
                flags[key] = previous
            else:
                flags.pop(key, None)
            raise
        self._attempted.pop(key, None)
        if apply:
            await self.reconcile_now(key)
            self.sessions.device_changed()

    async def reconcile_now(self, key):
        """Apply the saved preference to an active session immediately if possible."""
        if getattr(self.sessions, "closed", False):
            return
        while existing := self._tasks.get(key):
            with suppress(
                asyncio.CancelledError, BridgeError, aiohttp.ClientError, TimeoutError
            ):
                await existing
            if getattr(self.sessions, "closed", False):
                return
        if getattr(self.sessions, "closed", False):
            return
        desired = self.sessions.data.get("volume_sync_enabled", {}).get(key) is True
        target = sync_target(self.sessions, key)
        if not target:
            return
        _, _, owner, report = target
        lease_id = owner["lease_id"]
        epoch = report["connection_epoch"]
        axis = report.get("volume_axis")
        saved = self.sessions.data.get("volume_sync", {}).get(key)
        if not self._needs_change(saved, lease_id, epoch, axis, desired):
            return
        self._attempted[key] = (lease_id, epoch, desired)
        with suppress(BridgeError, aiohttp.ClientError, TimeoutError):
            await self.set_axis(key, desired)

    @staticmethod
    def _needs_change(saved, lease_id, epoch, axis, desired):
        same_lease = bool(saved and saved.get("lease_id") == lease_id)
        if same_lease and saved.get("status") != "active":
            return False
        if desired:
            return not (
                same_lease
                and saved.get("status") == "active"
                and saved.get("epoch") == epoch
                and axis == "device"
            )
        return bool(
            same_lease
            and saved.get("status") == "active"
            and (axis == "device" or saved.get("epoch") != epoch)
        )

    def schedule(self):
        """Schedule at most one automatic axis transition per (lease, epoch, mode)."""
        if getattr(self.sessions, "closed", False):
            return
        for key in tuple(self.sessions.data.get("bluetooth_devices", {})):
            if key in self._tasks:
                continue
            desired = self.sessions.data.get("volume_sync_enabled", {}).get(key) is True
            target = sync_target(self.sessions, key)
            if not target:
                continue
            _, _, owner, report = target
            lease_id = owner["lease_id"]
            epoch = report["connection_epoch"]
            axis = report.get("volume_axis")
            saved = self.sessions.data.get("volume_sync", {}).get(key)
            if not self._needs_change(saved, lease_id, epoch, axis, desired):
                continue
            marker = (lease_id, epoch, desired)
            if self._attempted.get(key) == marker:
                continue
            self._attempted[key] = marker
            self._spawn(key, desired)

    def _spawn(self, key, enable):
        entry = getattr(self.sessions, "entry", None)
        hass = getattr(self.sessions, "hass", None)
        if entry is not None and hass is not None:
            task = entry.async_create_background_task(
                hass, self._run(key, enable), "Bluadio physical volume sync"
            )
        else:
            task = asyncio.create_task(self._run(key, enable))
        self._tasks[key] = task

    async def _run(self, key, enable):
        try:
            with suppress(BridgeError, aiohttp.ClientError, TimeoutError):
                await self.set_axis(key, enable)
        finally:
            if self._tasks.get(key) is asyncio.current_task():
                self._tasks.pop(key, None)
            if not getattr(self.sessions, "closed", False):
                self.schedule()

    async def stop_all(self):
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
