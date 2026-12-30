"""Which nearby devices "Add speaker" offers, and what it says without any."""

import asyncio

import pytest

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.speaker_flow import SCAN_AGAIN, SpeakerFlow

from .peer import add, approve, finish, missing, until
from .test_pairing import rig  # noqa: F401


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(SpeakerFlow, "scan_interval", 0.01)


def seen(peer, scan, left, **extra):
    return dict(
        peer.candidate, scan_id=scan, candidate_id=scan, expires_in_s=left, **extra
    )


async def refresh(entry):
    await next(iter(entry.runtime_data.bridges.values())).async_refresh()


async def show(hass, entry):
    await refresh(entry)
    return await add(hass, entry)


async def submit(hass, fid, values):
    flow = hass.config_entries.subentries
    return await finish(hass, fid, await flow.async_configure(fid, values))


def choices(result):
    assert result["step_id"] == "pick", result
    return {
        k: v
        for k, v in result["data_schema"].schema["candidate"].container.items()
        if k != SCAN_AGAIN
    }


async def test_whole_dialog(hass, rig):  # noqa: F811
    """Guidance, progress, list, pairing. Nothing pairs before the choice."""
    entry, peer = rig
    peer.state["candidates"] = []
    fid, result = await show(hass, entry)
    assert (result["step_id"], result["errors"]) == ("user", {})
    result = await hass.config_entries.subentries.async_configure(fid, {})
    assert (result["type"], result["progress_action"]) == ("progress", "scan")
    await until(lambda: peer.count("GET", "scans/scan") > 1)
    peer.state["candidates"] = [peer.candidate]
    peer.scan = "completed"
    result = await finish(hass, fid, result)
    # One proxy with one adapter needs no further distinction.
    ((pick, label),) = choices(result).items()
    assert label == f"{peer.candidate['name']} ({peer.candidate['address_suffix']})"
    assert not peer.count("POST", "leases") and not peer.count("POST", "pairings")
    result = await submit(hass, fid, {"candidate": pick})
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    ((sid, speaker),) = entry.data["speakers"].items()
    (subentry,) = entry.subentries.values()
    assert (subentry.unique_id, subentry.title, dict(subentry.data)) == (
        sid,
        speaker["name"],
        {},
    )
    # The speaker is registered on this proxy, so it is not offered again.
    _, result = await show(hass, entry)
    assert result["step_id"] == "user"


async def test_closing_the_dialog_stops_the_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await show(hass, entry)
    flow = hass.config_entries.subentries
    await flow.async_configure(fid, {})
    await until(lambda: peer.count("GET", "scans/scan"))
    flow.async_abort(fid)
    await until(lambda: peer.count("DELETE", "scans/scan"))
    polled = peer.count("GET", "scans/scan")
    await asyncio.sleep(0.05)
    assert peer.count("GET", "scans/scan") == polled


@pytest.mark.parametrize("language", ["en", "ko"])
async def test_unconfirmed_device_is_listed_and_marked(hass, rig, language):  # noqa: F811
    entry, peer = rig
    hass.config.language = language
    peer.candidate["capability"] = "unknown"
    mark = {"en": "not confirmed as a speaker", "ko": "스피커인지 미확인"}[language]
    _, result = await show(hass, entry)
    (label,) = choices(result).values()
    assert mark in label
    entry.runtime_data.notify()
    assert not entry.runtime_data.notified
    peer.candidate["capability"] = "a2dp_sink"
    _, result = await show(hass, entry)
    (label,) = choices(result).values()
    assert mark not in label


async def test_other_capabilities_stay_hidden(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "a2dp_source"
    _, result = await show(hass, entry)
    assert result["step_id"] == "user"


@pytest.mark.parametrize("newest_first", [True, False])
async def test_scans_of_one_device_share_an_entry(hass, rig, newest_first):  # noqa: F811
    entry, peer = rig
    found = [seen(peer, "new", 500, capability="unknown"), seen(peer, "old", 100)]
    peer.state["candidates"] = found if newest_first else found[::-1]
    _, result = await show(hass, entry)
    ((_, c),) = entry.runtime_data.candidates().values()
    assert len(choices(result)) == 1
    # The latest scan is used, and an earlier confirmation is not forgotten.
    assert (c["candidate_id"], c["capability"]) == ("new", "a2dp_sink")


async def test_adapters_are_named_only_when_there_are_several(hass, rig):  # noqa: F811
    entry, peer = rig
    adapter = peer.state["adapters"][0]
    peer.state["adapters"] = [
        adapter,
        dict(adapter, adapter_id="second", name="USB adapter"),
    ]
    peer.state["candidates"] = [
        seen(peer, "a", 100),
        seen(peer, "b", 100, adapter_id="second"),
        seen(peer, "c", 100, device_key="cd" * 32),
    ]
    _, result = await show(hass, entry)
    labels = list(choices(result).values())
    assert sum(v.endswith(" — Demo adapter") for v in labels) == 2
    assert sum(v.endswith(" — USB adapter") for v in labels) == 1


async def test_choice_survives_a_new_scan(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry)
    (pick,) = choices(result)
    peer.state["candidates"] = [seen(peer, "later", 600)]
    await refresh(entry)
    sent = []
    respond = peer.respond

    def record(method, path, body, route):
        if path == "pairings":
            sent.append(body["candidate_id"])
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", record)
    assert (await submit(hass, fid, {"candidate": pick}))["reason"] == "added"
    assert sent == ["later"]


async def test_choice_that_disappeared_is_refused(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry)
    (pick,) = choices(result)
    peer.state["candidates"] = []
    await refresh(entry)
    result = await submit(hass, fid, {"candidate": pick})
    assert (result["step_id"], result["errors"]["base"]) == ("user", "expired")
    assert not peer.count("POST", "pairings")


async def test_device_without_audio_output_is_explained(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "unknown"
    monkeypatch.setattr(
        peer,
        "succeed",
        lambda: peer.job.update(status="failed", error_code="unsupported_profile"),
    )
    result = await finish(hass, *await approve(hass, entry, peer))
    # The list stays open, so another device can be chosen right away.
    assert choices(result) and result["errors"]["base"] == "unsupported"
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]
    assert not entry.subentries


def refusal(status, code=None):
    err = missing(status)
    err.code = code
    return err


@pytest.mark.parametrize(
    ("adapters", "error", "reason"),
    [
        # Service 0.1.0 only says busy.
        ([{"available": False, "powered": False}], refusal(409, "busy"), "adapter_off"),
        ([], refusal(409, "busy"), "adapter_off"),
        (
            [{"available": False}, {"available": True}],
            refusal(409, "busy"),
            "scan_busy",
        ),
        # Service 0.1.1 first tries to switch the adapter on.
        ([{"available": True}], refusal(409, "adapter_unavailable"), "adapter_off"),
        ([{"available": True}], refusal(None), "scan_failed"),
        ([{"available": True}], None, "nothing_found"),
    ],
)
async def test_reason_and_retry(hass, rig, adapters, error, reason):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    peer.state["adapters"] = [
        dict(peer.state["adapters"][0], adapter_id=str(i), **a)
        for i, a in enumerate(adapters)
    ]
    fid, result = await show(hass, entry)
    if error:
        peer.fault["POST", "scans"] = error
    peer.gates.clear()
    task = hass.async_create_task(submit(hass, fid, {}))
    if not error:
        await until(lambda: peer.count("GET", "scans/scan"))
        peer.scan = "completed"
    result = await task
    assert (result["step_id"], result["errors"]["base"]) == ("user", reason)
    # The proxy always gets the request, because it may switch an adapter on.
    assert peer.count("POST", "scans") == 1
    peer.fault.clear()
    task = hass.async_create_task(submit(hass, fid, {}))
    await until(lambda: peer.count("POST", "scans") == 2)
    peer.state["candidates"] = [peer.candidate]
    await until(lambda: peer.scan == "running")
    peer.scan = "completed"
    assert choices(await task)


async def test_unreachable_proxy_is_not_called_off(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    peer.state["adapters"][0]["available"] = False
    fid, _ = await show(hass, entry)
    peer.fault["POST", "scans"] = peer.fault["GET", "state"] = BridgeError("offline")
    for _ in range(2):
        result = await submit(hass, fid, {})
        assert result["errors"]["base"] == "offline"


async def test_closing_during_the_scan_request(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await show(hass, entry)
    reached, resume = peer.pause("POST", "scans")
    flow = hass.config_entries.subentries
    await flow.async_configure(fid, {})
    await asyncio.wait_for(reached.wait(), 2)
    flow.async_abort(fid)
    await asyncio.sleep(0.01)
    resume.set()
    await until(lambda: peer.count("DELETE", "scans/scan"))
    assert not peer.count("GET", "scans/scan")


async def test_reload_during_a_scan_ends_the_dialog(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await show(hass, entry)
    events = []
    hass.bus.async_listen("data_entry_flow_progressed", events.append)
    flow = hass.config_entries.subentries
    await flow.async_configure(fid, {})
    await until(lambda: peer.count("GET", "scans/scan"))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # The window is told to look again, and then learns why it ended.
    assert events
    result = await flow.async_configure(fid)
    assert result["reason"] == "not_loaded"
