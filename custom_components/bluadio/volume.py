"""Read-only AVRCP physical volume and mute observations."""

import math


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
    if sessions.data.get("volume_verified", {}).get(key) is not True:
        return None
    return available_target(sessions, key)


def available_target(sessions, key):
    """Resolve a writable playback session before asking for consent."""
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
    from .api import BridgeError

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
