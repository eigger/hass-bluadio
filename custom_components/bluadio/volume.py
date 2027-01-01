"""Read-only AVRCP physical volume and mute observations."""

import math


def valid_volume(value):
    """Normalize only finite physical readings, not booleans or percentages."""
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def physical_volume_state(sessions, key):
    """Return a verified current-connection report, or None."""
    record = sessions.data.get("bluetooth_devices", {}).get(key)
    if (
        not record
        or key in sessions.data.get("device_removals", {})
        or sessions.data.get("device_disable", {}).get(key, {}).get("avrcp", False)
        or sessions.data.get("avrcp_modes", {}).get(key, "off")
        not in ("event", "control")
    ):
        return None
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
