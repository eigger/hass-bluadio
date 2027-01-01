"""Bluetooth stream recovery must not execute or replay device input."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.bluadio.device_manager import DeviceStream


@pytest.mark.asyncio
async def test_snapshot_duplicate_gap_and_new_stream(contract):
    changed = Mock()
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
    )
    stream = DeviceStream(bridge, changed)
    events = contract["devices"]["events"]
    assert await stream.process(events[0])
    assert stream.available and stream.devices == {}
    assert await stream.process(events[0])
    assert changed.call_count == 1
    # Lost state must be recovered by reopening, never replayed.
    assert not await stream.process(events[2])
    stream.invalidate()
    assert not stream.available
    assert not await stream.process(events[1])
    snapshot = {**events[0], "stream_id": "new"}
    assert await stream.process(snapshot)
    assert not await stream.process(events[1])


@pytest.mark.asyncio
async def test_snapshot_rejects_duplicate_ids(contract):
    stream = DeviceStream(SimpleNamespace(), Mock())
    event = contract["devices"]["events"][0]
    device = contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    with pytest.raises(ValueError):
        await stream.process({**event, "data": {"devices": [device, device]}})
    assert not stream.available


def test_capability_gate():
    bridge = SimpleNamespace(
        last_update_success=True, data={"capabilities": [], "scopes": ["control"]}
    )
    stream = DeviceStream(bridge, Mock())
    assert not stream.supported()
    bridge.data["capabilities"].append("bluetooth_devices")
    assert stream.supported()
    bridge.last_update_success = False
    assert not stream.supported()


@pytest.mark.asyncio
async def test_registration_timeout_is_persisted_and_never_resent(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(
        request=AsyncMock(side_effect=BridgeError("connection")),
        lookup=AsyncMock(
            return_value={"kind": "device_registration", "status": "pending"}
        ),
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        entry=SimpleNamespace(data={"speakers": {}}),
        closed=False,
        removing=set(),
        data={},
        save=AsyncMock(),
    )
    manager = DeviceRegistrations(sessions)
    candidate = contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    with pytest.raises(BridgeError):
        await manager.register("proxy", candidate)
    sessions.save.assert_awaited_once()
    request_id = next(iter(sessions.data["device_registrations"]))
    assert (await manager.lookup(request_id))["status"] == "pending"
    with pytest.raises(BridgeError):
        await manager.register("proxy", candidate)
    client.request.assert_awaited_once()
    client.lookup.assert_awaited_once_with(request_id)


@pytest.mark.asyncio
async def test_registration_persist_failure_sends_no_request(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(request=AsyncMock())
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        entry=SimpleNamespace(data={"speakers": {}}),
        closed=False,
        removing=set(),
        data={},
        save=AsyncMock(side_effect=OSError),
    )
    candidate = contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    with pytest.raises(OSError):
        await DeviceRegistrations(sessions).register("proxy", candidate)
    client.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_finish_checks_identity_and_persists_before_forgetting(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    http = contract["devices"]["http"]
    device = http["GET /v1/devices/{device_id}"]["response"]
    candidate = contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    request = http["GET /v1/pairings/{job_id} (device)"]["response"]
    client = SimpleNamespace(
        lookup=AsyncMock(return_value=request), request=AsyncMock(return_value=device)
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    operation = {"bridge_id": "proxy", "body": candidate}
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={"device_registrations": {"rid": operation}},
        save=AsyncMock(side_effect=OSError),
        device_changed=Mock(),
        restart_device_stream=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    with pytest.raises(OSError):
        await manager.finish("rid")
    assert sessions.data["device_registrations"]["rid"] == operation
    assert sessions.data["bluetooth_devices"] == {}
    sessions.save.side_effect = None
    client.request.return_value = {**device, "device_key": "different"}
    with pytest.raises(BridgeError):
        await manager.finish("rid")
    assert "rid" in sessions.data["device_registrations"]
    client.request.return_value = device
    await manager.finish("rid")
    assert not sessions.data["device_registrations"]
    assert (
        sessions.data["bluetooth_devices"]["proxy/" + device["device_id"]]["speaker_id"]
        == device["speaker_id"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("unpair", [True, False])
async def test_offline_removal_waits_and_uncertain_request_is_not_repeated(unpair):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(
        request=AsyncMock(side_effect=BridgeError("connection")),
        lookup=AsyncMock(return_value={"kind": "device_delete", "status": "pending"}),
    )
    bridge = SimpleNamespace(
        last_update_success=False,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    record = {"bridge_id": "proxy", "device_id": "did"}
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={"bluetooth_devices": {"proxy/did": record}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    operation = await manager.queue_remove("proxy/did", unpair=unpair)
    with pytest.raises(BridgeError):
        await manager.queue_remove("proxy/did", unpair=not unpair)
    assert not await manager.process_remove("proxy/did")
    client.request.assert_not_awaited()
    bridge.last_update_success = True
    with pytest.raises(BridgeError):
        await manager.process_remove("proxy/did")
    assert not await manager.process_remove("proxy/did")
    client.request.assert_awaited_once()
    assert sessions.data["bluetooth_devices"]["proxy/did"] == record
    client.lookup.return_value = {
        "kind": "device_delete",
        "status": "succeeded",
        "unpair_status": "failed",
    }
    assert await manager.process_remove("proxy/did")
    assert not sessions.data["bluetooth_devices"]
    assert not sessions.data["device_removals"]
    assert client.request.await_args.kwargs["params"]["unpair"] == str(unpair).lower()
    assert operation.get("unpair_status") == ("failed" if unpair else None)


@pytest.mark.asyncio
async def test_action_timeout_never_repeats_before_lookup():
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(
        request=AsyncMock(side_effect=BridgeError("connection")),
        lookup=AsyncMock(return_value={"kind": "device_connect", "status": "pending"}),
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={
            "bluetooth_devices": {
                "proxy/did": {"bridge_id": "proxy", "device_id": "did"}
            }
        },
        save=AsyncMock(),
    )
    manager = DeviceRegistrations(sessions)
    with pytest.raises(BridgeError):
        await manager.action("proxy/did", "connect")
    with pytest.raises(BridgeError):
        await manager.action("proxy/did", "disconnect")
    client.request.assert_awaited_once()
    assert sessions.data["device_actions"]["proxy/did"]["action"] == "connect"
    sessions.device_changed = lambda: None
    await manager.check_connection_action("proxy/did")
    assert "proxy/did" in sessions.data["device_actions"]
    client.lookup.return_value = {"kind": "device_connect", "status": "failed"}
    await manager.check_connection_action("proxy/did")
    assert not sessions.data["device_actions"]
    client.request.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancellation_is_not_repeated_on_unknown_response():
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(
        request=AsyncMock(side_effect=BridgeError("connection")),
        lookup=AsyncMock(
            return_value={
                "kind": "device_registration",
                "status": "pending",
                "job_id": "job",
            }
        ),
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={"device_registrations": {"rid": {"bridge_id": "proxy"}}},
        save=AsyncMock(),
    )
    manager = DeviceRegistrations(sessions)
    with pytest.raises(BridgeError):
        await manager.cancel_registration("rid")
    await manager.cancel_registration("rid")
    client.request.assert_awaited_once_with("DELETE", "pairings/job")
    assert sessions.data["device_registrations"]["rid"]["cancel_submitted"]


@pytest.mark.asyncio
async def test_configuration_preserves_existing_feature_approvals(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    sent = []

    async def request(method, path, body=None):
        if method == "GET":
            return device
        sent.append(body)
        return {
            "device_id": device["device_id"],
            "config_revision": body["config_revision"],
        }

    client = SimpleNamespace(request=request)
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    record = {
        "bridge_id": "proxy",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={"bluetooth_devices": {"key": record}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.configure("key", device["config_revision"], False, False)
    assert sent[0]["enabled_features"] == []
    assert sent[0]["reconnect_policy"] == "off"
    assert sent[0]["config_revision"] == device["config_revision"] + 1
    assert sessions.data["device_actions"] == {}


@pytest.mark.asyncio
async def test_offline_disable_is_applied_before_removal(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    device = contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    calls = []

    async def request(method, path, body=None, **kwargs):
        calls.append((method, path, body))
        if method == "GET":
            return device
        if method == "PUT":
            return {
                "device_id": device["device_id"],
                "config_revision": body["config_revision"],
            }
        return {"device_id": device["device_id"]}

    bridge = SimpleNamespace(
        last_update_success=False,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=SimpleNamespace(request=request),
    )
    record = {
        "bridge_id": "proxy",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        data={"bluetooth_devices": {"key": record}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    await manager.queue_disable("key", True, True)
    await manager.queue_remove("key")
    assert not await manager.process_disable("key")
    assert not await manager.process_remove("key")
    assert not calls
    bridge.last_update_success = True
    with pytest.raises(BridgeError):
        await manager.action("key", "connect")
    assert not await manager.process_remove("key")
    assert await manager.process_disable("key")
    assert calls[-1][0] == "PUT"
    assert calls[-1][2]["enabled_features"] == []
    assert calls[-1][2]["reconnect_policy"] == "off"
    assert await manager.process_remove("key")
    assert calls[-1][0] == "DELETE"


@pytest.mark.asyncio
async def test_known_rejections_are_cleared_only_after_not_found_lookup(contract):
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    busy = BridgeError("busy")
    busy.status, busy.code = 409, "busy"
    missing = BridgeError("not found")
    missing.status, missing.code = 404, "not_found"
    client = SimpleNamespace(
        request=AsyncMock(side_effect=busy), lookup=AsyncMock(side_effect=missing)
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={"capabilities": ["bluetooth_devices"], "scopes": ["control"]},
        client=client,
    )
    device = contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    record = {
        "bridge_id": "proxy",
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        entry=SimpleNamespace(data={"speakers": {}}),
        closed=False,
        removing=set(),
        data={"bluetooth_devices": {"key": record}},
        save=AsyncMock(),
        device_changed=Mock(),
    )
    manager = DeviceRegistrations(sessions)
    candidate = contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    # An existing registration is rejected locally. Use a distinct candidate
    # to exercise the proxy's explicit busy response.
    with pytest.raises(BridgeError):
        await manager.register("proxy", candidate)
    client.request.assert_not_awaited()
    candidate = dict(candidate, device_key="ef" * 32)
    with pytest.raises(BridgeError):
        await manager.register("proxy", candidate)
    assert not sessions.data["device_registrations"]
    with pytest.raises(BridgeError):
        await manager.action("key", "connect")
    assert not sessions.data["device_actions"]
    await manager.queue_remove("key")
    with pytest.raises(BridgeError):
        await manager.process_remove("key")
    queued = sessions.data["device_removals"]["key"]
    assert queued["rejected"] == "busy" and not queued["submitted"]
    assert not await manager.process_remove("key")
    await manager.queue_remove("key")
    assert "rejected" not in sessions.data["device_removals"]["key"]


@pytest.mark.asyncio
async def test_cleanup_watcher_rechecks_without_an_event(monkeypatch):
    import asyncio

    from custom_components.bluadio import sessions as session_module

    monkeypatch.setattr(session_module, "DEVICE_CLEANUP_INTERVAL", 0.01)
    runtime = SimpleNamespace(closed=False, data={}, schedule_device_cleanup=Mock())
    task = asyncio.create_task(session_module.Sessions.watch_device_cleanup(runtime))
    await asyncio.sleep(0.04)
    runtime.closed = True
    await task
    assert runtime.schedule_device_cleanup.call_count >= 2


@pytest.mark.asyncio
async def test_restore_output_requires_confirmed_capture_end_and_never_replays():
    from unittest.mock import AsyncMock

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.device_manager import DeviceRegistrations

    client = SimpleNamespace(
        request=AsyncMock(side_effect=BridgeError("connection")),
        lookup=AsyncMock(return_value={"kind": "restore_output", "status": "pending"}),
    )
    bridge = SimpleNamespace(
        last_update_success=True,
        data={
            "capabilities": ["bluetooth_devices", "output_recovery"],
            "scopes": ["control"],
        },
        client=client,
    )
    device = {
        "device_id": "did",
        "device_key": "key",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "profile_transition": "restore_failed",
    }
    stream = DeviceStream(bridge, Mock())
    stream.devices = {"did": device}
    stream.available = True
    sessions = SimpleNamespace(
        bridges={"proxy": bridge},
        device_streams={"proxy": stream},
        data={
            "bluetooth_devices": {
                "proxy/did": {
                    "bridge_id": "proxy",
                    "device_id": "did",
                    "device_key": "key",
                    "adapter_id": "adapter",
                }
            }
        },
        audio_input=SimpleNamespace(tasks={}),
        save=AsyncMock(),
    )
    manager = DeviceRegistrations(sessions)
    with pytest.raises(BridgeError):
        await manager.action("proxy/did", "restore-output")
    client.request.assert_not_awaited()
    stream.capture_states["did"] = (False, None)
    with pytest.raises(BridgeError):
        await manager.action("proxy/did", "restore-output")
    with pytest.raises(BridgeError):
        await manager.action("proxy/did", "restore-output")
    client.request.assert_awaited_once()
    assert sessions.data["device_actions"]["proxy/did"]["action"] == "restore-output"
    client.lookup.return_value = {"kind": "restore_output", "status": "succeeded"}
    client.request.side_effect = None
    client.request.return_value = {
        **device,
        "profile_transition": "idle",
        "output_ready": True,
    }
    await manager.action("proxy/did", "restore-output")
    assert client.request.await_count == 2
    assert client.request.await_args.args == ("GET", "devices/did")
    assert "proxy/did" not in sessions.data["device_actions"]
