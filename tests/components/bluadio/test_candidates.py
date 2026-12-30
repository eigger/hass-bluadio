"""Which nearby devices "Add speaker" offers, and what it says without any."""

import asyncio

import pytest
import voluptuous as vol

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.speaker_flow import SCAN_AGAIN, SpeakerFlow

from .peer import add, approve, finish, missing, search, until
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
    return await search(hass, entry)


async def opened(hass, entry, peer):
    """The first screen, with a scan that runs until the test ends it."""
    peer.scan_starts = "running"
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
    fid, result = await opened(hass, entry, peer)
    assert result["step_id"] == "user" and not result["errors"]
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
    peer.scan_starts = "completed"
    _, result = await show(hass, entry)
    assert result["step_id"] == "user"


async def test_closing_the_dialog_stops_the_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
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
    found = [seen(peer, "new", 600, capability="unknown"), seen(peer, "old", 100)]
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
        seen(peer, "a", 600),
        seen(peer, "b", 600, adapter_id="second"),
        seen(peer, "c", 600, device_key="cd" * 32),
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
    fid, result = await opened(hass, entry, peer)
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
    fid, _ = await opened(hass, entry, peer)
    peer.fault["POST", "scans"] = peer.fault["GET", "state"] = BridgeError("offline")
    for _ in range(2):
        result = await submit(hass, fid, {})
        assert result["errors"]["base"] == "offline"


async def test_closing_during_the_scan_request(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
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
    fid, _ = await opened(hass, entry, peer)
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


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("pairing_rejected", "rejected"),
        ("timeout", "timeout"),
        ("bond_missing", "lost"),
        ("adapter_unavailable", "adapter_off"),
        ("candidate_expired", "expired"),
        ("busy", "busy_proxy"),
        ("bond_cleanup_failed", "failed_code"),
        (["odd"], "failed"),
        (None, "failed"),
    ],
)
@pytest.mark.parametrize("refused", [True, False])
async def test_pairing_failure_is_explained(
    hass,
    rig,  # noqa: F811
    monkeypatch,
    caplog,
    code,
    reason,
    refused,
):
    """The service reports a code with the job, or refuses the request with it."""
    entry, peer = rig
    if refused:
        err = peer.fault["POST", "pairings"] = missing(409)
        err.code = code if isinstance(code, str) else None
    monkeypatch.setattr(
        peer, "succeed", lambda: peer.job.update(status="failed", error_code=code)
    )
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["errors"]["base"] == reason
    assert result["description_placeholders"]["code"] == (
        code if isinstance(code, str) else ""
    )
    assert ("Pairing failed: " in caplog.text) == isinstance(code, str)
    (field,) = result["data_schema"].schema
    again = reason in ("rejected", "timeout", "lost", "expired")
    assert (field.default is not vol.UNDEFINED and field.default() == "scan") == again
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]


async def test_cancelled_job_does_not_blame_the_speaker(
    hass,
    rig,  # noqa: F811
    monkeypatch,
    caplog,
):
    """Services report pairing_rejected for a job they cancelled themselves."""
    entry, peer = rig
    monkeypatch.setattr(
        peer,
        "succeed",
        lambda: peer.job.update(status="cancelled", error_code="pairing_rejected"),
    )
    result = await finish(hass, *await approve(hass, entry, peer))
    assert result["errors"]["base"] == "failed"
    assert "Pairing failed" not in caplog.text


@pytest.mark.parametrize("status", [None, 503])
async def test_lost_answer_does_not_cancel_the_pairing(
    hass,
    rig,  # noqa: F811
    status,
):
    entry, peer = rig
    peer.fault["GET", "pairings/"] = missing(status)
    fid, result = await approve(hass, entry, peer)
    await until(lambda: peer.count("GET", "pairings/"))
    peer.fault.clear()
    result = await finish(hass, fid, result)
    assert result["reason"] == "added" and entry.data["speakers"]
    assert peer.count("POST", "pairings") == 1
    assert not peer.count("DELETE", "pairings/")


async def test_earlier_finds_are_not_offered(hass, rig):  # noqa: F811
    """Proxies forget an unpaired speaker soon, so approving it would fail."""
    entry, peer = rig
    await refresh(entry)
    assert entry.runtime_data.candidates()
    fid, result = await add(hass, entry)
    assert result["step_id"] == "user" and not peer.count("POST", "scans")
    assert choices(await submit(hass, fid, {})) and peer.count("POST", "scans") == 1


async def test_nothing_is_paired_without_a_choice(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry)
    (field,) = result["data_schema"].schema
    assert isinstance(field, vol.Optional) and field.default is vol.UNDEFINED
    result = await submit(hass, fid, {})
    assert choices(result) and result["errors"]["base"] == "choose"
    assert not peer.count("POST", "leases") and not peer.count("POST", "pairings")


async def test_only_recent_finds_are_listed(hass, rig):  # noqa: F811
    """The proxy keeps finds for ten minutes, much longer than it can use them."""
    entry, peer = rig
    # An automatic scan saw this one shortly before the dialog joined it.
    fresh = seen(peer, "fresh", 580, device_key="cd" * 32)
    peer.state["candidates"] = [seen(peer, "old", 560), fresh]
    fid, result = await show(hass, entry)
    (pick,) = choices(result)
    assert pick.endswith("cd" * 32)
    # A scan that did not run lists nothing and says why.
    peer.fault["POST", "scans"] = refusal(409, "busy")
    result = await submit(hass, fid, {"candidate": SCAN_AGAIN})
    assert (result["step_id"], result["errors"]["base"]) == ("user", "scan_busy")


async def test_empty_submit_after_the_list_expired(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, _ = await show(hass, entry)
    peer.state["candidates"] = []
    await refresh(entry)
    result = await submit(hass, fid, {})
    assert (result["step_id"], result["errors"]["base"]) == ("user", "expired")
