"""Exercise device approval through the real Home Assistant subentry flow."""

from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_approval_and_identity_mapping(hass, old, contract, monkeypatch):
    monkeypatch.setattr(
        "custom_components.bluadio.device_flow.REGISTRATION_POLL_SECONDS", 0
    )
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices"]
    bridge.data["scopes"] = ["control"]
    bridge.data["adapters"] = [
        {"adapter_id": "adapter-demo", "available": True, "transport": "bluetooth"}
    ]
    http = contract["devices"]["http"]
    scan = deepcopy(contract["http"]["GET /v1/scans/{scan_id}"]["response"])
    device = deepcopy(http["GET /v1/devices/{device_id}"]["response"])
    device["speaker_id"] = SID
    calls = []
    request_id = None

    async def request(method, path, body=None, **kwargs):
        nonlocal request_id
        calls.append((method, path))
        if (method, path) == ("POST", "scans"):
            assert body["scope"] == "devices"
            return {"scan_id": scan["scan_id"]}
        if path.startswith("scans/"):
            return scan
        if (method, path) == ("POST", "devices"):
            request_id = body["request_id"]
            assert body["enabled_features"] == ["battery"]
            assert body["reconnect_policy"] == "off"
            return {"request_id": request_id, "job_id": "job"}
        if (method, path) == ("GET", "devices/" + device["device_id"]):
            return device
        raise AssertionError((method, path))

    poll = True

    async def lookup(rid):
        nonlocal poll
        assert rid == request_id
        if poll:
            poll = False
            return {"kind": "device_registration", "status": "pending"}
        return {
            "kind": "device_registration",
            "status": "succeeded",
            "device_id": device["device_id"],
        }

    monkeypatch.setattr(bridge.client, "request", request)
    monkeypatch.setattr(bridge.client, "lookup", lookup)
    flow = hass.config_entries.subentries
    form = await flow.async_init((entry.entry_id, "audio"), context={"source": "user"})
    assert form["step_id"] == "user"
    from .peer import choices, scanned

    fid = form["flow_id"]
    await scanned(hass, fid)
    pick = next(iter(choices(hass, fid)))
    form = await flow.async_configure(fid, {"candidate": pick})
    assert form["step_id"] == "approve"
    assert not any(path == "devices" for _, path in calls)
    form = await flow.async_configure(fid, {})
    assert form["type"] == "progress" and form["progress_action"] == "register"
    await hass.async_block_till_done()
    result = await flow.async_configure(fid)
    assert result["reason"] == "added"
    key = old.bid + "/" + device["device_id"]
    assert rt.data["bluetooth_devices"][key]["device_key"] == device["device_key"]
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    entity_id = entities.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-device-connection"
    )
    assert entity_id
    assert entities.async_get(entity_id).device_id == old.device.id
    assert dr.async_get(hass).async_get(old.device.id).name_by_user == "My room"
    from custom_components.bluadio.registry import group

    hass.config_entries.async_remove_subentry(entry, group(entry, "audio").subentry_id)
    await hass.async_block_till_done()
    entity_id = entities.async_get_entity_id(
        "binary_sensor", "bluadio", key + "-device-connection"
    )
    assert entity_id
    assert entities.async_get(entity_id).device_id == old.device.id
    assert dr.async_get(hass).async_get(old.device.id).name_by_user == "My room"


async def test_device_group_recovery_keeps_registration(hass, old, contract):
    from custom_components.bluadio.registry import group

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = ["bluetooth_devices"]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device["speaker_id"] = None
    key = old.bid + "/" + device["device_id"]
    record = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": None,
    }
    rt.data.setdefault("bluetooth_devices", {})[key] = record
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    uid = key + "-device-connection"
    assert entities.async_get_entity_id("binary_sensor", "bluadio", uid)
    subentry = group(entry, "input")
    assert subentry
    hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    assert rt.data["bluetooth_devices"][key] == record
    assert group(entry, "input")
    assert entities.async_get_entity_id("binary_sensor", "bluadio", uid)


@pytest.mark.parametrize(
    "status", [None, "succeeded", "shared_preserved", "not_owned", "failed", "unknown"]
)
async def test_input_scan_pin_configuration_and_device_removal(
    hass, old, contract, monkeypatch, remove, status
):
    """Verify the standard device action and explicit pairing removal flow."""
    from custom_components.bluadio.registry import group

    from .peer import choices, scanned

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data.update(
        capabilities=["bluetooth_devices", "hid_input", "audio_input"],
        scopes=["control"],
        adapters=[{"adapter_id": "adapter-demo", "available": True}],
    )
    # This test injects snapshots directly. Do not open a real websocket.
    monkeypatch.setattr(rt.device_streams[old.bid], "watch", AsyncMock())
    assert set(entry.supported_subentry_types) == {"proxy", "audio", "input"}
    scan = deepcopy(contract["http"]["GET /v1/scans/{scan_id}"]["response"])
    c = dict(
        scan["candidates"][0],
        device_key="ef" * 32,
        capability="bluetooth_device",
        detected_capabilities=["hid_input"],
        paired=False,
    )
    scan["candidates"] = [c, dict(c, device_key="cd" * 32, capability="a2dp_sink")]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        device_key=c["device_key"],
        speaker_id=None,
        capabilities=["hid_input", "audio_input"],
        hid={"subtype": None, "state": "disabled"},
        device_name="Example Bluetooth Mouse",
        enabled_features=["battery"],
    )
    key = old.bid + "/" + device["device_id"]
    sent = []
    cancelled = []
    pending = True

    async def request(method, path, body=None, **kwargs):
        if method == "POST" and path == "scans":
            assert body == {"scope": "devices", "adapter_id": "adapter-demo"}
            return {"scan_id": scan["scan_id"]}
        if path.startswith("scans/"):
            return scan
        if method == "POST" and path == "devices":
            sent.append(body)
            return {"request_id": body["request_id"], "job_id": "job"}
        if method == "DELETE" and path == "pairings/job":
            cancelled.append(path)
            return {}
        if path == "devices/" + device["device_id"] + "/config":
            device.update(
                config_revision=body["config_revision"],
                enabled_features=body["enabled_features"],
                input_allowlist=body["input_allowlist"],
                pointer_interval_ms=body.get("pointer_interval_ms", 250),
                gesture_controls=body.get("gesture_controls", []),
            )
            return device
        if path == "pairings/job":
            return {"pin": {"code": "123456"}}
        if path == "devices/" + device["device_id"]:
            if method == "DELETE":
                assert kwargs["params"]["unpair"] == ("true" if status else "false")
                device["unpair_status"] = status or "not_requested"
                sent.append("delete")
            return device
        raise AssertionError((method, path))

    async def lookup(rid):
        if pending:
            return {"kind": "device_registration", "status": "pending", "job_id": "job"}
        return {
            "kind": "device_registration",
            "status": "succeeded",
            "device_id": device["device_id"],
        }

    monkeypatch.setattr(bridge.client, "request", request)
    monkeypatch.setattr(bridge.client, "lookup", lookup)
    flow = hass.config_entries.subentries
    form = await flow.async_init((entry.entry_id, "input"), context={"source": "user"})
    fid = form["flow_id"]
    await scanned(hass, fid)
    (pick,) = choices(hass, fid)
    assert pick.endswith(c["device_key"])
    form = await flow.async_configure(fid, {"candidate": pick})
    assert form["step_id"] == "approve" and not sent
    assert "speaker" not in form["data_schema"].schema
    form = await flow.async_configure(fid, {"display_pin": True})
    assert (
        form["step_id"] == "pin" and form["description_placeholders"]["pin"] == "123456"
    )
    assert sent[0]["reconnect_policy"] == "auto"
    assert sent[0]["pairing_mode"] == "display_pin" and "speaker_id" not in sent[0]
    assert "123456" not in str(rt.data["device_registrations"])
    assert not form["data_schema"].schema
    flow.async_abort(fid)
    await hass.async_block_till_done()
    assert cancelled == ["pairings/job"]
    form = await flow.async_init((entry.entry_id, "input"), context={"source": "user"})
    fid = form["flow_id"]
    assert form["step_id"] == "pending"
    await flow.async_configure(fid, {"next_step_id": "resume"})
    await flow.async_configure(fid, {"request_id": sent[0]["request_id"]})
    pending = False
    form = await flow.async_configure(fid, {})
    assert form["step_id"] == "roles"
    fields = form["data_schema"].schema
    assert form["data_schema"]({}) == {"excluded": []}
    from custom_components.bluadio.hid_keys import KEY_NAMES

    mouse = [*KEY_NAMES.values(), "rel_wheel", "abs_hat0x", "abs_hat0y"]
    assert fields["excluded"].config["options"] == mouse
    initial = ["key_f1"] if status is None else []
    assert (await flow.async_configure(fid, {"excluded": initial}))[
        "reason"
    ] == "settings_saved"
    assert rt.data["hid_controls"][key] == [k for k in mouse if k not in initial]
    assert rt.data["hid_enabled"][key]
    assert len(sent) == 1
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    await hass.async_block_till_done()
    entities = er.async_get(hass)
    assert not entities.async_get_entity_id("switch", "bluadio", key + "-microphone")
    assert not entities.async_get_entity_id("switch", "bluadio", key + "-hid")
    assert rt.data["bluetooth_devices"][key]["group"] == "input"
    for kind in ("audio", "input"):
        sub = group(entry, kind)
        form = await flow.async_init(
            (entry.entry_id, kind),
            context={"source": "reconfigure", "subentry_id": sub.subentry_id},
        )
        options = next(iter(form["data_schema"].schema.values())).container
        assert (key in options) == (kind == "input")
        assert (SID in options) == (kind == "audio")
        if kind == "input":
            fid = form["flow_id"]
            menu = await flow.async_configure(fid, {"device": key})
            assert "roles" not in menu["menu_options"]
            back = await flow.async_configure(fid, {"next_step_id": "reconfigure"})
            assert back["step_id"] == "reconfigure"
            await flow.async_configure(fid, {"device": key})
            controls = await flow.async_configure(fid, {"next_step_id": "hid_controls"})
            assert controls["data_schema"]({}) == {
                "excluded": initial,
                "pointer_motion": False,
                "pointer_interval_ms": 250,
            }
            assert (
                await flow.async_configure(
                    fid,
                    {
                        "excluded": [],
                        "pointer_motion": True,
                        "pointer_interval_ms": 100,
                    },
                )
            )["reason"] == "settings_saved"
            assert device["pointer_interval_ms"] == 100
            assert rt.data["hid_controls"][key] == [*mouse, "rel_motion"]
            rt.data.setdefault("hid_buttons", {})[key] = [{"control": "btn_left"}]
            for excluded in [mouse, []]:
                form = await flow.async_init(
                    (entry.entry_id, kind),
                    context={"source": "reconfigure", "subentry_id": sub.subentry_id},
                )
                fid = form["flow_id"]
                await flow.async_configure(fid, {"device": key})
                settings = await flow.async_configure(
                    fid, {"next_step_id": "hid_controls"}
                )
                assert settings["data_schema"]({})["pointer_motion"] == bool(excluded)
                result = await flow.async_configure(
                    fid, {"excluded": excluded, "pointer_motion": False}
                )
                assert result["reason"] == "settings_saved"
                assert rt.data["hid_enabled"][key] == (not excluded)
                assert device["gesture_controls"] == ([] if excluded else ["btn_left"])
            del rt.data["hid_buttons"][key]
            device["hid"]["subtype"] = "gamepad"
            for before, after in [([], ["abs_x", "abs_ry"]), (["abs_x", "abs_ry"], [])]:
                form = await flow.async_init(
                    (entry.entry_id, kind),
                    context={"source": "reconfigure", "subentry_id": sub.subentry_id},
                )
                fid = form["flow_id"]
                await flow.async_configure(fid, {"device": key})
                axes_form = await flow.async_configure(
                    fid, {"next_step_id": "hid_controls"}
                )
                schema = axes_form["data_schema"]
                assert schema({})["analog_axes"] == before
                assert "pointer_motion" not in schema.schema
                assert "pointer_interval_ms" not in schema.schema
                selector = schema.schema["analog_axes"]
                assert selector.config["multiple"]
                assert set(selector.config["options"]) == {
                    "abs_x",
                    "abs_y",
                    "abs_z",
                    "abs_rx",
                    "abs_ry",
                    "abs_rz",
                }
                result = await flow.async_configure(
                    fid, {"excluded": [], "analog_axes": after}
                )
                assert result["reason"] == "settings_saved"
                assert rt.data["hid_controls"][key] == [
                    *mouse,
                    *after,
                ]
            device["hid"]["subtype"] = None
            continue
        flow.async_abort(form["flow_id"])
    notify = Mock()
    monkeypatch.setattr(rt, "_notify_unpair", notify)
    if not status:
        form = await flow.async_init(
            (entry.entry_id, "input"),
            context={
                "source": "reconfigure",
                "subentry_id": group(entry, "input").subentry_id,
            },
        )
        fid = form["flow_id"]
        await flow.async_configure(fid, {"device": key})
        confirm = await flow.async_configure(fid, {"next_step_id": "remove_device"})
        assert confirm["data_schema"]({}) == {}
        assert len(sent) == 1
        assert (await flow.async_configure(fid, {}))["reason"] == "device_removed"
        notify.assert_not_called()
    else:
        assert (await remove(hass, entry, "bluetooth:" + key))["success"]
        notify.assert_called_once_with(status)
    assert sent[1:] == ["delete"]
    assert key not in rt.data["bluetooth_devices"]
    assert SID in entry.data["speakers"] and len(entry.subentries) == 3


async def test_pending_registration_blocks_shared_delete_before_cleanup(
    hass, old, remove
):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    key = old.bid + "/shared"
    rt.data["bluetooth_devices"] = {
        key: {
            "bridge_id": old.bid,
            "device_id": "shared",
            "speaker_id": SID,
            "device_key": old.record["device_key"],
        }
    }
    from custom_components.bluadio import BridgeError, async_remove_config_entry_device

    stale = Mock(identifiers={("bluadio", "bluetooth:" + key)})
    with pytest.raises(BridgeError) as exc:
        await async_remove_config_entry_device(hass, entry, stale)
    assert exc.value.translation_key == "linked_player"
    rt.data["device_registrations"] = {
        "pending": {"body": {"device_key": old.record["device_key"]}}
    }
    rt.data["hid_controls"] = {key: ["key_f1"]}
    assert not (await remove(hass, entry, SID))["success"]
    assert not rt.data.get("device_removals")
    assert rt.data["hid_controls"][key] == ["key_f1"]
    assert not entry.data["speakers"][SID].get("deleting")


def test_input_flow_translation_keys_present():
    """Every step/abort key inherited by InputFlow exists in input translations."""
    import ast
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "custom_components" / "bluadio"
    tree = ast.parse((root / "device_flow.py").read_text(encoding="utf-8"))
    audio_only_steps = {
        "output",
        "assist_settings",
        "sendspin_settings",
        "sendspin_pair",
        "sendspin_code",
    }
    steps, aborts = set(), set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"async_show_form", "async_abort"}
        ):
            target = steps if node.func.attr == "async_show_form" else aborts
            label = "step_id" if node.func.attr == "async_show_form" else "reason"
            for kw in node.keywords:
                if (
                    kw.arg == label
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                ):
                    target.add(kw.value.value)
    for filename in ("strings.json", "translations/en.json", "translations/ko.json"):
        groups = json.loads((root / filename).read_text(encoding="utf-8"))[
            "config_subentries"
        ]
        section = groups["input"]
        assert (steps - audio_only_steps) <= set(section["step"]), filename
        audio = groups["audio"]
        assert audio_only_steps <= set(audio["step"]), filename
        assert "sendspin_pair" in audio["progress"], filename
        assert "data" not in audio["step"]["sendspin_code"], filename
        audio_only_aborts = {
            "sendspin_pair_failed",
            "sendspin_saved_pair_failed",
            "sendspin_paired",
            "sendspin_cancelled",
        }
        assert audio_only_aborts <= set(audio["abort"]), filename
        assert aborts - audio_only_aborts <= set(section["abort"]), filename


def test_standalone_removal_menu_is_consistent():
    """Audio and input share one explicit keep-pairing action without a toggle."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "custom_components" / "bluadio"
    for filename in ("strings.json", "translations/en.json", "translations/ko.json"):
        groups = json.loads((root / filename).read_text(encoding="utf-8"))[
            "config_subentries"
        ]
        audio, inputs = (groups[name]["step"] for name in ("audio", "input"))
        confirmation = audio["remove_device"]
        assert confirmation == inputs["remove_device"]
        assert "data" not in confirmation
        for steps in (audio, inputs):
            menu = steps["manage"]["menu_options"]
            assert menu["remove_device"] == confirmation["title"]
            assert menu["hid_controls"] == audio["hid_controls"]["title"]


def test_hid_defaults_and_labels():
    import json
    from pathlib import Path

    from custom_components.bluadio.hid import HID_CONTROLS, default_controls

    keys = default_controls({"name": "Mouse", "hid": {"subtype": "keyboard"}})
    assert len(keys) == 64 and all(k.startswith("key_") for k in keys)
    assert "rel_wheel" in default_controls({"name": "Bluetooth Trackball"})
    pads = default_controls({"hid": {"subtype": "gamepad"}})
    assert "btn_south" in pads and "abs_x" not in pads
    assert "btn_left" not in pads and not any(k.startswith("key_") for k in pads)
    expanded = default_controls(
        {
            "standard_hid_keys": True,
            "name": "Wireless Controller",
            "hid": {"subtype": None},
        }
    )
    assert {"abs_hat0x", "abs_hat0y"} <= set(expanded)
    assert {"key_0", "key_kp1", "key_leftctrl", "key_f24", "btn_south"} <= set(expanded)
    assert not {"abs_x", "rel_motion"}.intersection(expanded)
    for lang in ("ko", "en"):
        path = (
            Path(__file__).resolve().parents[3]
            / "custom_components"
            / "bluadio"
            / "translations"
            / f"{lang}.json"
        )
        labels = json.loads(path.read_text())["selector"]["hid_control"]["options"]
        assert set(labels) == set(HID_CONTROLS)
        assert all(value and value != key for key, value in labels.items())
