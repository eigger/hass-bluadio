"""The WebSocket commands behind the live speaker list, with one or two proxies."""

import asyncio
from copy import deepcopy
from unittest.mock import patch

import pytest

from custom_components.bluadio.api import Client
from custom_components.bluadio.speaker_flow import SpeakerFlow

from .peer import Peer, add, choices, dialog, finish, missing, scanned, until
from .test_pairing import rig  # noqa: F401


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(SpeakerFlow, "scan_interval", 0.01)


async def command(client, name, fid):
    await client.send_json_auto_id({"type": f"bluadio/scan/{name}", "flow_id": fid})
    return await client.receive_json()


async def test_subscription(hass, hass_ws_client, rig):  # noqa: F811
    entry, peer = rig
    peer.scan_starts = "running"
    fid, _ = await add(hass, entry)
    client = await hass_ws_client(hass)
    assert (await command(client, "subscribe", fid))["success"]
    state = (await client.receive_json())["event"]
    assert state.keys() == {"running", "remaining", "stopped", "reason", "options"}
    assert state["running"]

    async def latest(check):
        async with asyncio.timeout(5):
            while not check(state := (await client.receive_json()).get("event", {})):
                pass
        return state

    await client.send_json_auto_id({"type": "bluadio/scan/stop", "flow_id": fid})
    assert (await latest(lambda s: s and not s["running"]))["stopped"]
    assert not dialog(hass, fid).running
    await client.send_json_auto_id({"type": "bluadio/scan/start", "flow_id": fid})
    await client.send_json_auto_id({"type": "bluadio/scan/start", "flow_id": fid})
    await latest(lambda s: s and s["running"])
    await until(lambda: peer.count("POST", "scans") == 2)
    await asyncio.sleep(0.05)
    assert peer.count("POST", "scans") == 2
    await client.close()
    await until(lambda: not dialog(hass, fid).subscribers)


@pytest.mark.parametrize("name", ["subscribe", "start", "stop"])
async def test_only_admins(
    hass,
    hass_ws_client,
    hass_read_only_access_token,
    rig,  # noqa: F811
    name,
):
    entry, _ = rig
    fid, _ = await add(hass, entry)
    await scanned(hass, fid)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await command(client, name, fid)
    assert reply["error"]["code"] == "unauthorized"
    assert not dialog(hass, fid).subscribers


@pytest.mark.parametrize("name", ["subscribe", "start", "stop"])
async def test_unknown_flow(hass, hass_ws_client, rig, name):  # noqa: F811
    entry, _ = rig
    fid, _ = await add(hass, entry)
    hass.config_entries.subentries.async_abort(fid)
    client = await hass_ws_client(hass)
    assert (await command(client, name, fid))["error"]["code"] == "not_found"


async def test_start_after_reload(hass, hass_ws_client, rig):  # noqa: F811
    entry, peer = rig
    fid, _ = await add(hass, entry)
    await scanned(hass, fid)
    assert await hass.config_entries.async_reload(entry.entry_id)
    client = await hass_ws_client(hass)
    assert (await command(client, "start", fid))["error"]["code"] == "not_loaded"
    assert peer.count("POST", "scans") == 1


async def test_removing_the_integration_during_a_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.scan_starts = "running"
    fid, _ = await add(hass, entry)
    states = []
    dialog(hass, fid).subscribers.add(states.append)
    await until(lambda: peer.count("GET", "scans/scan"))
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert states[-1]["reason"] == "not_loaded"


async def test_script_is_served_and_loaded(
    hass,
    hass_client,
    contract,
    mock_config_entry,
):
    urls = []
    hass.config.components.add("frontend")
    mock_config_entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.frontend.add_extra_js_url",
        lambda _, url: urls.append(url),
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    (url,) = urls  # Once, also after a reload.
    assert url.startswith("/bluadio/speaker-picker.js?v=")
    client = await hass_client()
    response = await client.get(url)
    assert response.status == 200
    assert "ha-selector-bluadio_speaker" in await response.text()


@pytest.fixture
async def two(hass, contract, mock_config_entry, monkeypatch):
    peers = []
    for bid, key in (("first", "ab" * 32), ("second", "cd" * 32)):
        peer = Peer(deepcopy(contract))
        peer.state["bridge_id"] = bid
        peer.candidate["device_key"] = key
        peers.append(peer)

    async def request(self, *args, **kwargs):
        peer = peers["second" in self.base]
        return await peer.request(self, *args, **kwargs)

    async def events(self):
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", events)
    entry = mock_config_entry
    (config,) = entry.data["bridges"].values()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry,
        data={
            "controller_id": "controller",
            "bridges": {
                p.state["bridge_id"]: dict(
                    config, address=f"https://{p.state['bridge_id']}"
                )
                for p in peers
            },
            "speakers": {},
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry, *peers


def pick_of(peer):
    c = peer.candidate
    return "/".join((peer.state["bridge_id"], c["adapter_id"], c["device_key"]))


@pytest.mark.parametrize("failure", ["refused", "slow"])
async def test_one_proxy_does_not_hold_up_the_other(hass, two, failure):
    entry, first, second = two
    second.scan_starts = "running"
    if failure == "refused":
        first.fault["POST", "scans"] = missing(409)
        first.state["candidates"] = []
    else:
        _, resume = first.pause("POST", "scans")
        first.state["candidates"] = []
    fid, _ = await add(hass, entry)
    await until(lambda: pick_of(second) in choices(hass, fid))
    assert dialog(hass, fid).state()["running"]
    second.scan = "completed"
    if failure == "slow":
        resume.set()
    await scanned(hass, fid)
    state = dialog(hass, fid).state()
    assert state["options"] and not state["reason"]


async def test_create_cancels_scans_on_other_proxies(hass, two):
    entry, first, second = two
    first.scan_starts = second.scan_starts = "running"
    fid, _ = await add(hass, entry)
    await until(lambda: len(choices(hass, fid)) == 2)
    flow = hass.config_entries.subentries
    result = await flow.async_configure(fid, {"candidate": pick_of(first)})
    assert (await finish(hass, fid, result))["reason"] == "added"
    await until(lambda: second.count("DELETE", "scans/scan"))
    await asyncio.sleep(0.02)
    assert not first.count("DELETE", "scans/")


async def test_a_failed_pairing_loses_the_cancelled_rows(hass, two, monkeypatch):
    """Deleting a scan expires its finds on that proxy."""
    entry, first, second = two
    first.scan_starts = second.scan_starts = "running"
    fid, _ = await add(hass, entry)
    await until(lambda: len(choices(hass, fid)) == 2)
    monkeypatch.setattr(
        first,
        "succeed",
        lambda: first.job.update(status="failed", error_code="unsupported_profile"),
    )
    flow = hass.config_entries.subentries
    result = await flow.async_configure(fid, {"candidate": pick_of(first)})
    await until(lambda: second.count("DELETE", "scans/scan"))
    assert (await finish(hass, fid, result))["errors"]["base"] == "unsupported"
    await entry.runtime_data.bridges["second"].async_refresh()
    assert list(choices(hass, fid)) == [pick_of(first)]


@pytest.mark.parametrize("failed", ["one", "both"])
async def test_a_refused_rescan_keeps_the_rows(hass, two, failed):
    entry, first, second = two
    fid, _ = await add(hass, entry)
    await scanned(hass, fid)
    assert len(choices(hass, fid)) == 2
    for peer in (first, second):
        peer.candidate["expires_in_s"] = 100  # Not seen again.
    for bridge in entry.runtime_data.bridges.values():
        await bridge.async_refresh()
    first.fault["POST", "scans"] = missing(409)
    if failed == "both":
        second.fault["POST", "scans"] = missing(409)
    dialog(hass, fid).start_scan()
    await scanned(hass, fid)
    state = dialog(hass, fid).state()
    kept = [pick_of(first)] + ([pick_of(second)] if failed == "both" else [])
    assert [o["value"] for o in state["options"]] == kept
    assert state["reason"] == ("scan_busy" if failed == "both" else None)
