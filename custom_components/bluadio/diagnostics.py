"""Local, allowlisted diagnostics for playback and BLE troubleshooting."""

import re

_FEATURES = (
    "ble_proxy",
    "bluetooth_devices",
    "battery",
    "avrcp",
    "hid_input",
    "device_volume",
    "audio_input",
    "audio_output",
    "output_recovery",
    "finite_headset_resume",
    "self_update",
    "sendspin",
)


async def async_get_config_entry_diagnostics(hass, entry):
    """Exclude addresses, identifiers, media, input and free-form errors."""
    sessions = entry.runtime_data
    reports = []
    for key, bridge in sessions.bridges.items():
        data = bridge.data or {}
        version = data.get("service_version")
        capabilities = data.get("capabilities")
        ble = sessions.ble.diagnostics(key)
        stream = sessions.device_streams.get(key)
        devices = stream.devices.values() if stream and stream.available else ()
        reports.append(
            {
                "online": bridge.last_update_success,
                "service_version": version
                if isinstance(version, str)
                and re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}(?:b\d{1,5})?", version)
                else None,
                "last_successful_state_ms": bridge.state_latency_ms,
                "capabilities": [
                    name
                    for name in _FEATURES
                    if isinstance(capabilities, list) and name in capabilities
                ],
                "ble": {
                    field: ble.get(field)
                    for field in (
                        "status",
                        "active_connections",
                        "slots_free",
                        "slots_total",
                        "connect_failures",
                        "dropped_advertisements",
                        "last_advertisement_age_s",
                    )
                },
                "sendspin": (
                    sessions.sendspin.diagnostics(key)
                    if getattr(sessions, "sendspin", None)
                    else {"supported": False, "enabled": False, "stream_online": False}
                ),
                "device_stream_online": bool(stream and stream.available),
                "devices": [
                    {
                        "connected": device.get("connected") is True,
                        "volume_writable": (device.get("avrcp_volume") or {}).get(
                            "write_enabled"
                        )
                        is True,
                        "output_ready": device.get("output_ready") is True,
                        "recovery_required": device.get("profile_transition")
                        == "restore_failed",
                        "supported": [
                            name
                            for name in _FEATURES
                            if name in (device.get("capabilities") or [])
                        ],
                        "enabled": [
                            name
                            for name in _FEATURES
                            if name in (device.get("enabled_features") or [])
                        ],
                    }
                    for device in devices
                ],
            }
        )
    return {"proxies": reports}
