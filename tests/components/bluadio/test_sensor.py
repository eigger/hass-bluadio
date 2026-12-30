"""Diagnostics of proxies and speakers."""

from .test_pairing import rig  # noqa: F401

# ruff: noqa: F811
from .test_speaker_proxy import bluetooth, state_of
from .test_subentries import SID, edit, old, play, settled, two  # noqa: F401


async def test_last_error(hass, old, two):
    entry, rt = old.entry, old.entry.runtime_data
    await settled(hass, entry)
    first = rt.bridges[old.bid]
    remote = {"speaker_id": SID, "route_id": "route2", "error_code": None}
    remote["connection"] = "disconnected"
    two.data["speakers"] = [remote]

    def check(state, code, proxy):
        first.async_update_listeners()
        sensor = state_of(hass, "sensor", SID + "-error")
        assert sensor.state == state
        assert sensor.attributes["code"] == code
        assert sensor.attributes["proxy"] == proxy

    check("none", None, None)
    first.data["speakers"][0]["error_code"] = "sink_missing"
    check("sink_missing", "sink_missing", rt.proxy_name(old.bid))
    # An old error on another proxy does not hide a later success.
    rt.data["last_tried"] = {SID: "second"}
    check("none", None, None)
    # The other proxy played last, but the newest attempt failed before any sound.
    rt.data["last_played"] = {SID: ["second", "route2"]}
    first.data["speakers"][0]["error_code"] = None
    await play(old)
    await rt.release(old.record["device_key"])
    assert (await rt.store.async_load())["last_tried"] == {SID: old.bid}
    for code in ("timeout", "unsupported_media"):
        first.data["speakers"][0]["error_code"] = code
        check(code, code, rt.proxy_name(old.bid))
    rt.data["last_tried"][SID] = "second"
    remote["error_code"] = "from_a_newer_service"
    check("other", "from_a_newer_service", rt.proxy_name("second"))
    two.last_update_success = False  # Another proxy cannot answer for it.
    check("unknown", None, None)


async def test_proxy_sensors(hass, old):
    entry = old.entry
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settled(hass, entry)
    bridge = entry.runtime_data.bridges[old.bid]
    onboard = {"name": "hci", "transport": "onboard", "available": True}

    def check(status, adapter, active):
        bridge.async_update_listeners()
        assert state_of(hass, "binary_sensor", old.bid + "-status").state == status
        assert state_of(hass, "sensor", old.bid + "-address").state == "bridge:443"
        assert state_of(hass, "sensor", old.bid + "-adapter").state == adapter
        assert state_of(hass, "sensor", old.bid + "-active").state == active

    bridge.data["adapters"] = [dict(onboard, active_speaker_ids=[])]
    check("on", "ok", "none")
    bridge.data["adapters"] = [dict(onboard, active_speaker_ids=[SID, "unknown-one"])]
    check("on", "ok", "Room, unknown-")
    off = dict(onboard, available=False, error_code="powered_off")
    bridge.data["adapters"] = [off]
    check("on", "powered_off", "none")
    bridge.data["adapters"] = [off, onboard]  # The other one still plays.
    check("on", "ok", "none")
    adapter = state_of(hass, "sensor", old.bid + "-adapter")
    assert [a["state"] for a in adapter.attributes["adapters"]] == ["powered_off", "ok"]
    bridge.data["adapters"] = []
    check("on", "unavailable", "none")
    bridge.last_update_success = False
    check("off", "unavailable", "unavailable")


async def test_proxy_that_never_answered(hass, old, monkeypatch):
    """Its status and address must exist exactly when they are needed."""
    from custom_components.bluadio.api import BridgeError, Client

    async def down(self, *args, **kwargs):
        raise BridgeError("down")

    monkeypatch.setattr(Client, "request", down)
    assert await hass.config_entries.async_setup(old.entry.entry_id)
    await hass.async_block_till_done()
    assert state_of(hass, "binary_sensor", old.bid + "-status").state == "off"
    assert state_of(hass, "sensor", old.bid + "-address").state == "bridge:443"
    assert state_of(hass, "sensor", old.bid + "-adapter").state == "unavailable"
    assert state_of(hass, "sensor", SID + "-error").state == "unavailable"
    assert bluetooth(hass).state == "unavailable"
