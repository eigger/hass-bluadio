"""Learned HID device trigger contract."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.bluadio import device_trigger


@pytest.mark.parametrize("gesture", ["short_press", "long_press", "double_press"])
async def test_named_trigger_is_stable_and_only_approved_gestures_fire(
    monkeypatch, gesture
):
    button = {
        "id": "stable-id",
        "name": "Desk button",
        "control": "key_f1",
        "actions": ["short_press", "long_press", "double_press"],
    }
    sessions = SimpleNamespace(
        data={
            "hid_buttons": {"proxy/device": [button]},
            "hid_enabled": {"proxy/device": True},
            "hid_controls": {"proxy/device": ["key_f1"]},
        },
        hid=SimpleNamespace(trigger_listeners={}),
    )
    monkeypatch.setattr(
        device_trigger,
        "_devices",
        lambda hass, device_id: iter([(sessions, "proxy/device", [button])]),
    )
    hass = SimpleNamespace(async_run_hass_job=Mock())
    choices = await device_trigger.async_get_triggers(hass, "device")
    assert {item["subtype"] for item in choices} == {
        "short_press",
        "long_press",
        "double_press",
    }
    config = next(item for item in choices if item["subtype"] == gesture)
    remove = await device_trigger.async_attach_trigger(
        hass, config, lambda _: None, {"trigger_data": {}}
    )
    receive = sessions.hid.trigger_listeners["proxy/device"][0]
    receive(config["subtype"], "key_other")
    assert not hass.async_run_hass_job.called
    button["name"] = "Renamed"
    receive(config["subtype"], "key_f1")
    assert hass.async_run_hass_job.call_count == 1
    payload = hass.async_run_hass_job.call_args.args[1]
    assert payload["trigger"]["button_id"] == "stable-id"
    assert "control" not in payload["trigger"]
    button["actions"] = []
    receive(config["subtype"], "key_f1")
    assert hass.async_run_hass_job.call_count == 1
    remove()
    assert not sessions.hid.trigger_listeners["proxy/device"]
