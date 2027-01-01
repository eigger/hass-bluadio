"""Diagnostics must never include proxy, media or microphone identifiers."""

import json
from types import SimpleNamespace

from custom_components.bluadio.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_isolate_identifiers_and_offline_devices():
    bridge = SimpleNamespace(
        data={"service_version": "0.14.0", "capabilities": ["secret", "device_volume"]},
        state_latency_ms=72,
        last_update_success=True,
    )
    stream = SimpleNamespace(
        available=True,
        devices={
            "secret": {
                "name": "secret",
                "profile_transition": "restore_failed",
                "capabilities": ["audio_input", "audio_output", "secret"],
            }
        },
    )
    sessions = SimpleNamespace(
        bridges={"secret": bridge},
        device_streams={"secret": stream},
        ble=SimpleNamespace(
            diagnostics=lambda _: {"adapter_errors": "secret", "slots_free": 2}
        ),
    )
    entry = SimpleNamespace(runtime_data=sessions)
    result = await async_get_config_entry_diagnostics(None, entry)
    assert "secret" not in json.dumps(result)
    proxy = result["proxies"][0]
    assert proxy["devices"][0]["recovery_required"]
    assert proxy["devices"][0]["supported"] == ["audio_input", "audio_output"]
    assert proxy["capabilities"] == ["device_volume"]
    assert proxy["last_successful_state_ms"] == 72
    assert proxy["ble"]["slots_free"] == 2
    stream.available = False
    bridge.data["service_version"] = "secret"
    result = await async_get_config_entry_diagnostics(None, entry)
    assert "secret" not in json.dumps(result)
    assert result["proxies"][0]["devices"] == []
