"""Exercise device approval through the real Home Assistant subentry flow."""

from copy import deepcopy

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .test_subentries import SID, old, settled  # noqa: F401

# ruff: noqa: F811


async def test_approval_and_identity_mapping(hass, old, contract, monkeypatch):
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

    async def lookup(rid):
        assert rid == request_id
        return {
            "kind": "device_registration",
            "status": "succeeded",
            "device_id": device["device_id"],
        }

    monkeypatch.setattr(bridge.client, "request", request)
    monkeypatch.setattr(bridge.client, "lookup", lookup)
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (entry.entry_id, "bluetooth_device"), context={"source": "user"}
    )
    assert form["step_id"] == "user"
    form = await flow.async_configure(form["flow_id"], {"action": "add"})
    assert form["step_id"] == "proxy" and calls == []
    form = await flow.async_configure(form["flow_id"], {"bridge": old.bid})
    assert form["step_id"] == "adapter" and calls == []
    form = await flow.async_configure(form["flow_id"], {"adapter": "adapter-demo"})
    assert form["step_id"] == "scan"
    assert not any(path == "devices" for _, path in calls)
    form = await flow.async_configure(
        form["flow_id"], {"candidate": scan["candidates"][0]["candidate_id"]}
    )
    assert form["step_id"] == "wait"
    result = await flow.async_configure(form["flow_id"], {})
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

    hass.config_entries.async_remove_subentry(
        entry, group(entry, "speaker").subentry_id
    )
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
    subentry = group(entry, "bluetooth_device")
    assert subentry
    hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    assert rt.data["bluetooth_devices"][key] == record
    assert group(entry, "bluetooth_device")
    assert entities.async_get_entity_id("binary_sensor", "bluadio", uid)
