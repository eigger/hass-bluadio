"""Private HID learning stream tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.device_manager import DeviceRegistrations
from custom_components.bluadio.hid_learning import learn_button

from .test_subentries import old, settled  # noqa: F401

# ruff: noqa: F811


def setup(events):
    async def stream_events():
        for event in events:
            yield event

    client = SimpleNamespace(
        device_events=stream_events,
        request=AsyncMock(
            return_value={"device_id": "dev", "learn_id": "learn", "status": "waiting"}
        ),
    )
    bridge = SimpleNamespace(client=client)
    device = {
        "device_key": "key",
        "adapter_id": "adapter",
        "connected": True,
        "connection_epoch": "epoch",
        "enabled_features": ["hid_input"],
    }
    stream = SimpleNamespace(
        devices={"dev": device}, available=True, supported=lambda: True, bridge=bridge
    )
    sessions = SimpleNamespace(
        closed=False,
        data={
            "bluetooth_devices": {
                "proxy/dev": {
                    "bridge_id": "proxy",
                    "device_id": "dev",
                    "device_key": "key",
                    "adapter_id": "adapter",
                }
            },
            "hid_enabled": {"proxy/dev": True},
        },
        device_streams={"proxy": stream},
    )
    return sessions, client


SNAPSHOT = {
    "stream_id": "private",
    "sequence": 1,
    "type": "device.snapshot",
    "data": {
        "devices": [
            {
                "device_id": "dev",
                "device_key": "key",
                "adapter_id": "adapter",
                "connected": True,
                "connection_epoch": "epoch",
                "enabled_features": ["hid_input"],
            }
        ]
    },
}


@pytest.mark.asyncio
async def test_learn_uses_private_stream_and_matches_result():
    sessions, client = setup(
        [
            SNAPSHOT,
            {
                "stream_id": "private",
                "sequence": 2,
                "type": "hid.learned",
                "device_id": "dev",
                "data": {
                    "learn_id": "learn",
                    "status": "captured",
                    "connection_epoch": "epoch",
                    "control": "key_f1",
                },
            },
        ]
    )
    assert await learn_button(sessions, "proxy/dev") == ("key_f1", "epoch")
    assert client.request.await_args.args[2]["stream_id"] == "private"


@pytest.mark.asyncio
async def test_learn_rejects_sequence_gap():
    sessions, _ = setup([SNAPSHOT, {"stream_id": "private", "sequence": 3}])
    with pytest.raises(BridgeError):
        await learn_button(sessions, "proxy/dev")


@pytest.mark.asyncio
async def test_cancel_closes_private_stream_without_retry():
    closed = asyncio.Event()
    started = asyncio.Event()
    sessions, client = setup([])

    async def private_events():
        try:
            yield SNAPSHOT
            started.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    client.device_events = private_events
    task = asyncio.create_task(learn_button(sessions, "proxy/dev"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    assert client.request.await_count == 1


@pytest.mark.asyncio
async def test_snapshot_connection_change_prevents_learning():
    from copy import deepcopy

    snapshot = deepcopy(SNAPSHOT)
    snapshot["data"]["devices"][0]["connection_epoch"] = "different"
    sessions, client = setup([snapshot])
    with pytest.raises(BridgeError):
        await learn_button(sessions, "proxy/dev")
    client.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_revocation_while_config_is_read_prevents_learning_write():
    from unittest.mock import Mock

    sessions, client = setup([])
    device = sessions.device_streams["proxy"].devices["dev"]
    device.update(device_id="dev", config_revision=1, capabilities=["hid_input"])
    bridge = sessions.device_streams["proxy"].bridge
    bridge.last_update_success = True
    bridge.data = {
        "capabilities": ["bluetooth_devices", "hid_input"],
        "scopes": ["control"],
    }
    sessions.bridges = {"proxy": bridge}
    sessions.hid = SimpleNamespace(revoking=set(), learning_pending=set())
    sessions.save = AsyncMock()
    sessions.device_changed = Mock()
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def request(method, path, body=None):
        assert method == "GET"
        entered.set()
        await proceed.wait()
        return device

    client.request = AsyncMock(side_effect=request)
    manager = DeviceRegistrations(sessions)
    task = asyncio.create_task(
        manager.configure(
            "proxy/dev",
            1,
            False,
            False,
            hid_controls=["key_f1"],
            hid_gesture_controls=["key_f1"],
            learned_button={"control": "key_f1"},
            learned_epoch="epoch",
        )
    )
    await entered.wait()
    sessions.hid.revoking.add("proxy/dev")
    proceed.set()
    with pytest.raises(BridgeError):
        await task
    assert client.request.await_count == 1
    assert not sessions.data.get("hid_buttons")


@pytest.mark.asyncio
async def test_revocation_after_config_write_keeps_cleanup_intent():
    from unittest.mock import Mock

    sessions, client = setup([])
    device = sessions.device_streams["proxy"].devices["dev"]
    device.update(
        device_id="dev",
        config_revision=1,
        capabilities=["hid_input"],
        gesture_controls=[],
    )
    bridge = sessions.device_streams["proxy"].bridge
    bridge.last_update_success = True
    bridge.data = {
        "capabilities": ["bluetooth_devices", "hid_input"],
        "scopes": ["control"],
    }
    sessions.bridges = {"proxy": bridge}
    sessions.hid = SimpleNamespace(revoking=set(), learning_pending=set())
    sessions.save = AsyncMock()
    sessions.device_changed = Mock()

    async def request(method, path, body=None):
        if method == "GET":
            return dict(device)
        sessions.hid.revoking.add("proxy/dev")
        return {
            **device,
            "config_revision": 2,
            "input_allowlist": ["key_f1"],
            "gesture_controls": ["key_f1"],
        }

    client.request = AsyncMock(side_effect=request)
    manager = DeviceRegistrations(sessions)
    with pytest.raises(BridgeError):
        await manager.configure(
            "proxy/dev",
            1,
            False,
            False,
            hid_controls=["key_f1"],
            hid_gesture_controls=["key_f1"],
            learned_button={"control": "key_f1"},
            learned_epoch="epoch",
        )
    assert client.request.await_count == 2
    assert sessions.data["hid_button_cleanup"]["proxy/dev"] == {
        "control": "key_f1",
        "preserve_gesture": False,
    }
    assert not sessions.data.get("hid_buttons")


async def test_learning_flow_requires_confirmation(hass, old, contract, monkeypatch):
    from copy import deepcopy

    from custom_components.bluadio import device_flow

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices", "hid_input"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        connected=True,
        connection_epoch="epoch",
        capabilities=["hid_input"],
        enabled_features=["hid_input"],
        input_allowlist=["key_f2"],
        gesture_controls=[],
        hid={"state": "connected", "subtype": "keyboard"},
    )
    key = f"{old.bid}/{device['device_id']}"
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
    }
    rt.data["hid_enabled"] = {key: True}
    rt.data["hid_controls"] = {key: ["key_f2"]}
    stream = rt.device_streams[old.bid]
    await stream.process(
        {
            "stream_id": "shared",
            "sequence": 1,
            "type": "device.snapshot",
            "data": {"devices": [device]},
        }
    )

    ready = asyncio.Event()

    async def learn(*args):
        await ready.wait()
        return "key_f1", "epoch"

    fail_delete = False

    async def request(method, path, body=None, **kwargs):
        nonlocal fail_delete
        if method == "GET":
            return deepcopy(device)
        if fail_delete:
            fail_delete = False
            error = BridgeError("rejected")
            error.code = "invalid_argument"
            raise error
        device.update(
            {
                k: body[k]
                for k in (
                    "config_revision",
                    "enabled_features",
                    "input_allowlist",
                    "gesture_controls",
                )
            }
        )
        return deepcopy(device)

    monkeypatch.setattr(device_flow, "learn_button", learn)
    monkeypatch.setattr(bridge.client, "request", request)
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (entry.entry_id, "input"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "input"
            ),
        },
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    form = await flow.async_configure(form["flow_id"], {"next_step_id": "learn_start"})
    assert form.get("step_id") == "learn_start", form
    form = await flow.async_configure(form["flow_id"], {})
    assert form.get("type") == "progress", form
    ready.set()
    await hass.async_block_till_done()
    if form["type"] == "progress":
        form = await flow.async_configure(form["flow_id"])
    assert form.get("step_id") == "learn_confirm", form
    assert not rt.data.get("hid_buttons")
    done = await flow.async_configure(
        form["flow_id"], {"name": "Desk", "actions": ["short_press"]}
    )
    assert done["reason"] == "settings_saved"
    button = rt.data["hid_buttons"][key][0]
    assert button["name"] == "Desk" and button["actions"] == ["short_press"]
    assert device["gesture_controls"] == ["key_f1"]
    await hass.async_block_till_done()
    from homeassistant.helpers import entity_registry as er

    from custom_components.bluadio import device_trigger

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-device-connection"
    )
    device_id = registry.async_get(entity_id).device_id
    triggers = await device_trigger.async_get_triggers(hass, device_id)
    assert len(triggers) == 1 and triggers[0]["button_id"] == button["id"]
    fired = []

    async def action(variables, context=None):
        fired.append(variables)

    remove = await device_trigger.async_attach_trigger(
        hass, triggers[0], action, {"trigger_data": {}}
    )
    event = {
        "stream_id": "shared",
        "device_id": device["device_id"],
        "data": {
            "connection_epoch": "epoch",
            "source": "hid",
            "control": "key_f1",
            "action": "short_press",
            "value": None,
        },
    }
    await rt.hid.handle(old.bid, event)
    await hass.async_block_till_done()
    assert len(fired) == 1 and "control" not in fired[0]["trigger"]
    from custom_components.bluadio.hid import HidInputManager

    reloaded = SimpleNamespace(**vars(rt))
    reloaded.hid = HidInputManager(reloaded)
    entry.runtime_data = reloaded
    await reloaded.hid.handle(old.bid, event)
    await hass.async_block_till_done()
    assert len(fired) == 2
    entry.runtime_data = rt
    remove()
    form = await flow.async_init(
        (entry.entry_id, "input"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "input"
            ),
        },
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    form = await flow.async_configure(
        form["flow_id"], {"next_step_id": "choose_button"}
    )
    form = await flow.async_configure(form["flow_id"], {"button": button["id"]})
    done = await flow.async_configure(
        form["flow_id"],
        {"name": "Renamed", "actions": ["long_press"], "delete": False},
    )
    assert done["reason"] == "settings_saved"
    assert rt.data["hid_buttons"][key][0]["id"] == button["id"]
    assert rt.data["hid_buttons"][key][0]["name"] == "Renamed"
    form = await flow.async_init(
        (entry.entry_id, "input"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "input"
            ),
        },
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    form = await flow.async_configure(
        form["flow_id"], {"next_step_id": "choose_button"}
    )
    form = await flow.async_configure(form["flow_id"], {"button": button["id"]})
    form = await flow.async_configure(
        form["flow_id"],
        {"name": "Renamed", "actions": ["long_press"], "delete": True},
    )
    assert form["step_id"] == "delete_button"
    form = await flow.async_configure(form["flow_id"], {"navigation": "back"})
    assert form["step_id"] == "edit_button"
    assert rt.data["hid_buttons"][key]
    form = await flow.async_configure(
        form["flow_id"],
        {"name": "Renamed", "actions": ["long_press"], "delete": True},
    )
    fail_delete = True
    done = await flow.async_configure(form["flow_id"], {"navigation": "delete"})
    assert done["reason"] == "button_cleanup_pending"
    assert rt.data["hid_buttons"][key] == []
    assert "key_f1" not in rt.data["hid_controls"][key]
    assert rt.data["hid_button_cleanup"][key] == "key_f1"
    rt.data.setdefault("device_actions", {})[key] = {
        "request_id": "uncertain",
        "action": "config",
    }
    lookup = AsyncMock(return_value={"kind": "device_config", "status": "pending"})
    monkeypatch.setattr(bridge.client, "lookup", lookup)
    form = await flow.async_init(
        (entry.entry_id, "input"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "input"
            ),
        },
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    done = await flow.async_configure(
        form["flow_id"], {"next_step_id": "button_cleanup"}
    )
    assert done["reason"] == "button_cleanup_pending"
    assert rt.data["hid_button_cleanup"][key] == "key_f1"
    lookup.return_value = {
        "kind": "device_config",
        "status": "failed",
        "error_code": "invalid_argument",
    }
    form = await flow.async_init(
        (entry.entry_id, "input"),
        context={
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "input"
            ),
        },
    )
    form = await flow.async_configure(form["flow_id"], {"device": key})
    done = await flow.async_configure(
        form["flow_id"], {"next_step_id": "button_cleanup"}
    )
    assert done["reason"] == "settings_saved"
    assert not rt.data["hid_button_cleanup"]
    assert "key_f1" not in device["input_allowlist"]
