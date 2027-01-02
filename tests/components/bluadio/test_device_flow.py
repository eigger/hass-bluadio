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
            assert "device_settings" in menu["menu_options"]
            assert "roles" not in menu["menu_options"]
            assert "connection" not in menu["menu_options"]
            assert "reconfigure" not in menu["menu_options"]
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
        "assist_settings",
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


async def test_audio_discovery_merges_wired_and_bluetooth_single_proxy(
    hass, old, contract, monkeypatch
):
    """Single proxy skips discover form and lists wired outputs with BT devices."""
    from copy import deepcopy

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.picker import FLOWS
    from custom_components.bluadio.registry import group

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data.update(
        capabilities=["bluetooth_devices", "avrcp", "device_volume"],
        scopes=["control"],
        adapters=[
            {
                "adapter_id": "hci0",
                "name": "Built-in BT",
                "available": True,
                "transport": "bluetooth",
            },
            {
                "adapter_id": "pw-uac",
                "name": "USB DAC",
                "output_type": "USB DAC",
                "available": True,
                "transport": "local",
            },
        ],
    )
    monkeypatch.setattr(rt.device_streams[old.bid], "watch", AsyncMock())
    bt_scan = {
        "scan_id": "bt-scan",
        "status": "completed",
        "candidates": [
            {
                "scan_id": "bt-scan",
                "candidate_id": "bt-cand",
                "device_key": "11" * 32,
                "adapter_id": "hci0",
                "name": "BT Speaker",
                "address_suffix": "AA:BB",
                "capability": "a2dp_sink",
                "detected_capabilities": ["audio_output", "avrcp"],
                "expires_in_s": 600,
            }
        ],
    }
    wired_scan = {
        "scan_id": "wired-scan",
        "status": "completed",
        "candidates": [
            {
                "scan_id": "wired-scan",
                "candidate_id": "wired-cand",
                "device_key": "22" * 32,
                "adapter_id": "pw-uac",
                "name": "USB DAC Output",
                "address_suffix": "22:22",
                "capability": "local_output",
                "output_type": "USB DAC",
                "expires_in_s": 600,
            }
        ],
    }
    calls = []
    fail_bt = {"value": False}

    async def request(method, path, body=None, **kwargs):
        calls.append((method, path, body))
        if method == "POST" and path == "scans":
            if body == {"adapter_id": "pw-uac"}:
                return {"scan_id": "wired-scan"}
            assert body == {"scope": "devices"}
            if fail_bt["value"]:
                err = BridgeError("busy")
                err.status = 409
                err.code = "busy"
                raise err
            return {"scan_id": "bt-scan"}
        if method == "GET" and path == "scans/wired-scan":
            return deepcopy(wired_scan)
        if method == "GET" and path == "scans/bt-scan":
            return deepcopy(bt_scan)
        if method == "DELETE" and path.startswith("scans/"):
            return None
        return {}

    monkeypatch.setattr(bridge.client, "request", request)
    flow_mgr = hass.config_entries.subentries
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    # Single proxy skips discover step directly to unified list.
    assert form["step_id"] == "user"
    fid = form["flow_id"]
    handler = hass.data[FLOWS][fid]
    await handler.task
    opts = handler.options()
    assert f"{old.bid}/pw-uac/{'22' * 32}" in opts
    assert f"{old.bid}/hci0/{'11' * 32}" in opts
    # Single BT adapter + wired output does NOT redundantly append BT adapter name.
    assert "Built-in BT" not in opts[f"{old.bid}/hci0/{'11' * 32}"]
    assert "USB DAC ·" in opts[f"{old.bid}/pw-uac/{'22' * 32}"]
    flow_mgr.async_abort(fid)
    await hass.async_block_till_done()

    # BT scan failure does not hide wired outputs.
    fail_bt["value"] = True
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    fid = form["flow_id"]
    handler = hass.data[FLOWS][fid]
    await handler.task
    state = handler.state()
    assert state["reason"] is None
    assert any(o["value"].endswith(f"/pw-uac/{'22' * 32}") for o in state["options"])
    flow_mgr.async_abort(fid)
    await hass.async_block_till_done()

    # When 2 BT adapters exist, BT candidates include the adapter label.
    fail_bt["value"] = False
    bridge.data["adapters"].append(
        {
            "adapter_id": "hci1",
            "name": "USB Dongle",
            "available": True,
            "transport": "bluetooth",
        }
    )
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    fid = form["flow_id"]
    handler = hass.data[FLOWS][fid]
    await handler.task
    opts = handler.options()
    assert "Built-in BT" in opts[f"{old.bid}/hci0/{'11' * 32}"]
    assert "USB Dongle" not in opts[f"{old.bid}/pw-uac/{'22' * 32}"]
    # Choosing BT opens approve with keep_connected default True.
    approve_form = await flow_mgr.async_configure(
        fid, {"candidate": f"{old.bid}/hci0/{'11' * 32}"}
    )
    assert approve_form["step_id"] == "approve"
    assert "keep_connected" in {str(k) for k in approve_form["data_schema"].schema}
    assert (
        approve_form["data_schema"]({"speaker": True, "features": True})[
            "keep_connected"
        ]
        is True
    )
    # Submitting keep_connected=False passes it through to POST /v1/pairings.
    pair_bodies = []
    last_lease = {}
    orig_request = request

    async def pair_request(method, path, body=None, **kwargs):
        if method == "POST" and path == "pairings":
            pair_bodies.append(dict(body))
            return {"job_id": "pair-job-1"}
        if method == "GET" and path == "pairings/pair-job-1":
            return {
                "job_id": "pair-job-1",
                "status": "succeeded",
                "speaker_id": pair_bodies[-1]["speaker_id"],
                "route_id": "r-new",
            }
        if method == "POST" and path == "leases":
            last_lease.clear()
            last_lease.update(
                {
                    "lease_id": body["lease_id"],
                    "generation": body["generation"],
                    "device_key": body["device_key"],
                    "purpose": body["purpose"],
                    "status": "active",
                    "ttl_s": 15,
                    "expires_at": "2027-01-03T00:00:15Z",
                    "speaker_id": body["speaker_id"],
                    "bridge_id": old.bid,
                    "adapter_id": body["adapter_id"],
                    "route_id": body.get("route_id"),
                }
            )
            return dict(last_lease)
        if method == "DELETE" and path.startswith("leases/"):
            return {
                **last_lease,
                "status": "released",
                "termination_confirmed": True,
            }
        if method == "GET" and path == "state":
            return deepcopy(bridge.data)
        return await orig_request(method, path, body, **kwargs)

    monkeypatch.setattr(bridge.client, "request", pair_request)
    res = await flow_mgr.async_configure(
        fid, {"speaker": True, "features": False, "keep_connected": False}
    )
    assert res["reason"] == "added"
    assert pair_bodies and pair_bodies[0]["keep_connected"] is False
    created = next(
        s for s in entry.data["speakers"].values() if s["device_key"] == "11" * 32
    )
    assert created["keep_connected"] is False
    assert group(entry, "audio") is not None


async def test_audio_discovery_wired_rescan_clears_stale_and_open_posts(
    hass, old, contract, monkeypatch
):
    """Wired GET errors never pollute handler.open and rescans drop stale wired outputs."""
    from copy import deepcopy

    from custom_components.bluadio.api import BridgeError
    from custom_components.bluadio.picker import FLOWS

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data.update(
        capabilities=["bluetooth_devices"],
        scopes=["control"],
        adapters=[
            {
                "adapter_id": "hci0",
                "available": True,
                "transport": "bluetooth",
            },
            {
                "adapter_id": "pw-uac",
                "output_type": "USB DAC",
                "available": True,
                "transport": "local",
            },
        ],
    )
    monkeypatch.setattr(rt.device_streams[old.bid], "watch", AsyncMock())
    mode = {"wired": "ok"}

    async def request(method, path, body=None, **kwargs):
        if method == "POST" and path == "scans":
            if body == {"adapter_id": "pw-uac"}:
                return {"scan_id": "w1"}
            return {"scan_id": "b1"}
        if method == "GET" and path == "scans/w1":
            if mode["wired"] == "fail":
                err = BridgeError("boom")
                err.status = 500
                raise err
            cands = (
                [
                    {
                        "scan_id": "w1",
                        "candidate_id": "wc1",
                        "device_key": "33" * 32,
                        "adapter_id": "pw-uac",
                        "name": "USB DAC",
                        "address_suffix": "33:33",
                        "capability": "local_output",
                        "output_type": "USB DAC",
                        "expires_in_s": 600,
                    }
                ]
                if mode["wired"] == "ok"
                else []
            )
            return {"scan_id": "w1", "status": "completed", "candidates": cands}
        if method == "GET" and path == "scans/b1":
            return {"scan_id": "b1", "status": "completed", "candidates": []}
        if method == "DELETE":
            return None
        return deepcopy(bridge.data)

    monkeypatch.setattr(bridge.client, "request", request)
    flow_mgr = hass.config_entries.subentries
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    fid = form["flow_id"]
    handler = hass.data[FLOWS][fid]
    await handler.task
    assert f"{old.bid}/pw-uac/{'33' * 32}" in handler.options()

    # Wired GET failure must not leave post handle in handler.open.
    mode["wired"] = "fail"
    handler.start_scan()
    await handler.task
    assert not handler.open

    # Wired rescan returning empty removes the stale wired output.
    mode["wired"] = "empty"
    handler.start_scan()
    await handler.task
    assert not handler.options()
    flow_mgr.async_abort(fid)
    await hass.async_block_till_done()


async def test_audio_discovery_multiple_proxies_asks_only_proxy(
    hass, old, contract, monkeypatch
):
    from copy import deepcopy

    entry = old.entry
    second_bid = "second-bridge-id"
    base_cfg = dict(entry.data["bridges"][old.bid])
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            "bridges": {
                **entry.data["bridges"],
                second_bid: {**base_cfg, "address": "https://10.0.0.2:8787"},
            },
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    for bid in (old.bid, second_bid):
        b = rt.bridges[bid]
        b.last_update_success = True
        if b.data is None:
            b.data = deepcopy(rt.bridges[old.bid].data)
            b.data["bridge_id"] = bid
        b.data["capabilities"] = ["bluetooth_devices"]
        b.data["scopes"] = ["control"]
        b.data["adapters"] = [
            {"adapter_id": "hci0", "available": True, "transport": "bluetooth"},
            {
                "adapter_id": "pw-aux",
                "output_type": "AUX",
                "available": True,
                "transport": "local",
            },
        ]
        monkeypatch.setattr(rt.device_streams[bid], "watch", AsyncMock())
    monkeypatch.setattr(
        rt.bridges[old.bid].client,
        "request",
        AsyncMock(
            return_value={"scan_id": "s", "status": "completed", "candidates": []}
        ),
    )
    form = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    assert form["step_id"] == "discover"
    assert list(form["data_schema"].schema) == ["proxy"]
    container = next(iter(form["data_schema"].schema.values())).container
    assert set(container) == {old.bid, second_bid}
    next_form = await hass.config_entries.subentries.async_configure(
        form["flow_id"], {"proxy": old.bid}
    )
    assert next_form["step_id"] == "user"
    hass.config_entries.subentries.async_abort(form["flow_id"])
    await hass.async_block_till_done()
    assert deepcopy(entry.data["bridges"])


async def test_physical_volume_sync_roles_and_offline_settings(
    hass, old, contract, monkeypatch
):
    from copy import deepcopy

    from custom_components.bluadio.registry import group

    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    rt = entry.runtime_data
    bridge = rt.bridges[old.bid]
    bridge.data["capabilities"] = [
        "bluetooth_devices",
        "avrcp",
        "device_volume",
        "audio_input",
    ]
    bridge.data["scopes"] = ["control"]
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        speaker_id=SID,
        capabilities=["avrcp", "audio_input"],
        enabled_features=[],
        media_input_source="avrcp",
        config_revision=1,
    )
    key = old.bid + "/" + device["device_id"]
    rt.data.setdefault("bluetooth_devices", {})[key] = {
        "bridge_id": old.bid,
        "device_id": device["device_id"],
        "device_key": device["device_key"],
        "adapter_id": device["adapter_id"],
        "speaker_id": SID,
        "group": "audio",
        "name": "Headset",
    }
    monkeypatch.setattr(rt.device_streams[old.bid], "watch", AsyncMock())
    rt.device_streams[old.bid].snapshot({"devices": [device]})

    writes = []

    async def fake_request(method, path, body=None, **kwargs):
        if method == "GET" and path.startswith("devices/"):
            return deepcopy(device)
        if method == "PUT" and path.endswith("/config"):
            writes.append(dict(body))
            device.update(
                config_revision=device["config_revision"] + 1,
                enabled_features=body["enabled_features"],
            )
            return deepcopy(device)
        return {}

    monkeypatch.setattr(bridge.client, "request", fake_request)
    sub = group(entry, "audio")
    flow_mgr = hass.config_entries.subentries

    # Enabling physical_volume_sync in device_settings auto-enables AVRCP as event mode.
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    menu = await flow_mgr.async_configure(form["flow_id"], {"device": key})
    assert menu["step_id"] == "manage"
    assert "device_settings" in menu["menu_options"]
    assert "roles" not in menu["menu_options"]
    assert "connection" not in menu["menu_options"]
    assert "output" not in menu["menu_options"]
    assert "reconfigure" not in menu["menu_options"]
    ds_form = await flow_mgr.async_configure(
        form["flow_id"], {"next_step_id": "device_settings"}
    )
    assert ds_form["step_id"] == "device_settings"
    assert {"output", "connection", "controls"} <= {
        str(k) for k in ds_form["data_schema"].schema
    }
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "controls": {"physical_volume_sync": True},
        },
    )
    assert res["reason"] == "settings_saved"
    assert rt.data["volume_sync_enabled"][key] is True
    assert rt.data["avrcp_modes"][key] == "event"
    assert writes and "avrcp" in writes[-1]["enabled_features"]

    # Disabling only physical_volume_sync does not call configure PUT.
    before_writes = len(writes)
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    await flow_mgr.async_configure(form["flow_id"], {"device": key})
    await flow_mgr.async_configure(form["flow_id"], {"next_step_id": "device_settings"})
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "controls": {"physical_volume_sync": False},
        },
    )
    assert res["reason"] == "settings_saved"
    assert rt.data["volume_sync_enabled"][key] is False
    assert len(writes) == before_writes

    # Offline device_settings skips menu (no extra actions) and allows local disable.
    rt.data["volume_sync_enabled"][key] = True
    rt.device_streams[old.bid].invalidate()
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    off_form = await flow_mgr.async_configure(form["flow_id"], {"device": key})
    assert off_form["step_id"] == "device_settings"
    off_sections = {str(k) for k in off_form["data_schema"].schema}
    assert {"output", "connection", "offline_disable"} <= off_sections
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "offline_disable": {"physical_volume_sync": True},
        },
    )
    assert res["reason"] == "settings_saved"
    assert rt.data["volume_sync_enabled"][key] is False

    # Simultaneous avrcp_mode="off" + physical_volume_sync=True (when sync was False)
    # must leave BOTH disabled rather than saving sync=True with AVRCP off.
    rt.data["avrcp_modes"][key] = "event"
    rt.data["volume_sync_enabled"][key] = False
    device["enabled_features"] = ["avrcp"]
    rt.device_streams[old.bid].snapshot({"devices": [device]})
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    await flow_mgr.async_configure(form["flow_id"], {"device": key})
    await flow_mgr.async_configure(form["flow_id"], {"next_step_id": "device_settings"})
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "controls": {"avrcp_mode": "off", "physical_volume_sync": True},
        },
    )
    assert res["reason"] == "settings_saved"
    assert rt.data["avrcp_modes"][key] == "off"
    assert rt.data["volume_sync_enabled"][key] is False

    # Switching avrcp_mode to off disables sync and rolls back on PUT failure.
    from custom_components.bluadio.api import BridgeError

    rt.data["avrcp_modes"][key] = "event"
    rt.data["volume_sync_enabled"][key] = True
    device["enabled_features"] = ["avrcp"]
    rt.device_streams[old.bid].snapshot({"devices": [device]})

    async def fail_put(method, path, body=None, **kwargs):
        if method == "PUT":
            err = BridgeError("boom")
            err.status = 500
            raise err
        return deepcopy(device)

    monkeypatch.setattr(bridge.client, "request", fail_put)
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    await flow_mgr.async_configure(form["flow_id"], {"device": key})
    await flow_mgr.async_configure(form["flow_id"], {"next_step_id": "device_settings"})
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "controls": {"avrcp_mode": "off"},
        },
    )
    assert res["reason"] == "settings_unknown"
    assert rt.data["volume_sync_enabled"][key] is True

    # Offline disable revoking avrcp and audio_input clears volume_sync_enabled too.
    rt.device_streams[old.bid].invalidate()
    form = await flow_mgr.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": sub.subentry_id},
    )
    off_form = await flow_mgr.async_configure(form["flow_id"], {"device": key})
    assert off_form["step_id"] == "device_settings"
    res = await flow_mgr.async_configure(
        form["flow_id"],
        {
            "output": {},
            "connection": {},
            "offline_disable": {"avrcp": True, "audio_input": True},
        },
    )
    assert res["reason"] == "disable_queued"
    assert rt.data["volume_sync_enabled"][key] is False
    assert rt.data["device_disable"][key]["audio_input"] is True
    assert rt.data["device_disable"][key]["avrcp"] is True
