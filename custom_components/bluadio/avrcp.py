"""Verified AVRCP input and explicitly approved playback control."""

from .api import BridgeError

COMMANDS = ("play", "pause", "play_pause", "stop", "next", "previous")


class AvrcpManager:
    """Accept only fresh, attributed input from the selected device stream."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.listeners = {}

    def eligible(self, bridge_id, event, mode=None):
        sessions = self.sessions
        if sessions.closed:
            return None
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
            or "avrcp" not in bridge.data.get("capabilities", [])
            or event.get("stream_id") != stream.stream_id
            or key in sessions.data.get("device_disable", {})
            or key in sessions.data.get("device_removals", {})
        ):
            return None
        selected = sessions.data.get("avrcp_modes", {}).get(key, "off")
        if selected not in ("event", "control") or (
            mode is not None and selected != mode
        ):
            return None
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
            or data.get("input_attribution") != "verified"
            or device.get("input_attribution") != "verified"
            or device.get("media_input_source") != "avrcp"
            or not isinstance(device.get("capabilities"), list)
            or "avrcp" not in device["capabilities"]
            or not isinstance(device.get("enabled_features"), list)
            or "avrcp" not in device["enabled_features"]
            or data.get("command") not in COMMANDS
        ):
            return None
        return key, record, device

    async def handle(self, bridge_id, event):
        matched = self.eligible(bridge_id, event)
        if not matched:
            return
        key, record, _ = matched
        command = event["data"]["command"]
        if callback := self.listeners.get(key):
            callback(command)
        if self.sessions.data.get("avrcp_modes", {}).get(key) != "control":
            return
        sid = record.get("speaker_id")
        player = self.sessions.players.get(sid)
        owner = self.sessions.owners.get(record["device_key"])
        if not player:
            return
        if not owner:
            if command not in ("play", "play_pause", "next", "previous"):
                return
            sendspin = getattr(self.sessions, "sendspin", None)
            idle = sendspin.idle_controller(sid) if sendspin else None
            if (
                not idle
                or idle[0] != bridge_id
                or record["device_key"] in self.sessions.uncertain
            ):
                return
            idle_route = idle[1]["route_id"]
            idle_epoch = idle[1]["connection_epoch"]
            idle_group = idle[1]["group_id"]
            received_at = self.sessions.hass.loop.time()

            def idle_guard(*, reserved=False):
                cur = sendspin.idle_controller(sid)
                return bool(
                    self.eligible(bridge_id, event, "control")
                    and self.sessions.owners.get(record["device_key"]) is None
                    and record["device_key"] not in self.sessions.uncertain
                    and 0 <= self.sessions.hass.loop.time() - received_at <= 2
                    and cur
                    and cur[0] == bridge_id
                    and cur[1]["route_id"] == idle_route
                    and cur[1]["connection_epoch"] == idle_epoch
                    and cur[1]["group_id"] == idle_group
                    and self.sessions.players.get(sid) is player
                )

            async def execute_idle():
                try:
                    await player.avrcp_command(command, idle_guard)
                except BridgeError:
                    return

            self.sessions.entry.async_create_background_task(
                self.sessions.hass, execute_idle(), "Bluadio media button"
            )
            return
        received_at = self.sessions.hass.loop.time()
        is_sendspin = owner.get("source") == "sendspin"
        target = player._controller_target() if is_sendspin else None
        lease_id, generation = owner.get("lease_id"), owner.get("generation")
        command_seq = owner.get("command_seq")
        playlist = getattr(player, "playlist", None)
        play = getattr(playlist, "play", None)
        intent = getattr(playlist, "intent", None)

        def guard(*, reserved=False):
            match = self.eligible(bridge_id, event, "control")
            current = self.sessions.owners.get(record["device_key"])
            speaker = self.sessions.entry.data.get("speakers", {}).get(sid, {})
            bridge = self.sessions.bridges.get(bridge_id)
            deadline = self.sessions.lease_deadlines.get(record["device_key"])
            leases = (
                bridge.data.get("leases", [])
                if bridge and isinstance(bridge.data, dict)
                else []
            )
            identity_fields = (
                "lease_id",
                "controller_id",
                "bridge_id",
                "device_key",
                "speaker_id",
                "adapter_id",
                "route_id",
                "purpose",
            )
            owner_valid = (
                all(
                    isinstance(owner.get(field), str) and owner[field]
                    for field in identity_fields
                )
                and type(owner.get("generation")) is int
            )
            lease_ok = (
                owner_valid
                and isinstance(leases, list)
                and any(
                    isinstance(lease, dict)
                    and lease.get("status") == "active"
                    and all(
                        lease.get(field) == owner.get(field)
                        for field in (
                            "lease_id",
                            "generation",
                            "controller_id",
                            "bridge_id",
                            "device_key",
                            "speaker_id",
                            "adapter_id",
                            "route_id",
                            "purpose",
                        )
                    )
                    for lease in leases
                )
            )
            return bool(
                match
                and current is owner
                and (not is_sendspin or target == player._controller_target())
                and current.get("accepted") is True
                and current.get("lease_id") == lease_id
                and current.get("generation") == generation
                and (current.get("command_seq") or 0)
                == (command_seq or 0) + int(reserved)
                and getattr(player, "playlist", None) is playlist
                and getattr(playlist, "play", None) == play
                and getattr(playlist, "intent", None) == intent
                and 0 <= self.sessions.hass.loop.time() - received_at <= 2
                and current.get("purpose") == "playback"
                and current.get("bridge_id") == bridge_id
                and current.get("speaker_id") == sid
                and current.get("adapter_id") == record["adapter_id"]
                and current.get("route_id") == speaker.get("routes", {}).get(bridge_id)
                and speaker.get("device_key") == record["device_key"]
                and not speaker.get("deleting")
                and record["device_key"] not in self.sessions.uncertain
                and bridge
                and bridge.last_update_success
                and deadline is not None
                and deadline[0] is owner
                and self.sessions.hass.loop.time() < deadline[1]
                and lease_ok
                and (
                    player._reported()
                    or (owner.get("source") == "sendspin" and player._sendspin_state())
                )
                and self.sessions.players.get(sid) is player
            )

        async def execute():
            try:
                await player.avrcp_command(command, guard)
            except BridgeError:
                # The existing queue records uncertain outcomes; never replay input.
                return

        self.sessions.entry.async_create_background_task(
            self.sessions.hass, execute(), "Bluadio media button"
        )
