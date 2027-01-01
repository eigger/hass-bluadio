"""Which nearby devices "Add speaker" offers, and what it says without any."""

import asyncio
from copy import deepcopy

import pytest
import voluptuous as vol

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.speaker_flow import SpeakerFlow

from .peer import (
    add,
    approve,
    choices,
    dialog,
    finish,
    missing,
    scanned,
    search,
    until,
)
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
    """The dialog, with a scan that runs until the test ends it."""
    peer.scan_starts = "running"
    await refresh(entry)
    fid, result = await add(hass, entry)
    return fid, result


def listing(hass, fid):
    return dialog(hass, fid).state()


async def submit(hass, fid, values):
    flow = hass.config_entries.subentries
    return await finish(hass, fid, await flow.async_configure(fid, values))


async def restart(hass, fid, peer):
    """Press "Scan again" and let the scan finish."""
    dialog(hass, fid).start_scan()
    await scanned(hass, fid)


def pick_of(peer, key=None):
    c = peer.candidate
    return "/".join((peer.state["bridge_id"], c["adapter_id"], key or c["device_key"]))


async def test_whole_dialog(hass, rig):  # noqa: F811
    """One screen lists finds as they come. Nothing pairs before the choice."""
    entry, peer = rig
    peer.state["candidates"] = []
    fid, result = await opened(hass, entry, peer)
    assert result["step_id"] == "user" and not result["errors"]
    (field,) = result["data_schema"].schema
    assert result["data_schema"].schema[field].serialize() == {
        "selector": {"bluadio_speaker": {"flow_id": fid}}
    }
    state = listing(hass, fid)
    assert state["running"] and not state["options"] and not state["reason"]
    assert 0 < state["remaining"] <= 30
    await until(lambda: peer.count("GET", "scans/scan") > 1)
    # Only the scan itself reports it. The list asks the proxy for the rest.
    peer.state["candidates"] = [peer.candidate]
    peer.scanned = [peer.candidate]
    await until(lambda: choices(hass, fid))
    assert listing(hass, fid)["running"]
    # One proxy with one adapter needs no further distinction.
    ((pick, label),) = choices(hass, fid).items()
    assert label == f"{peer.candidate['name']} ({peer.candidate['address_suffix']})"
    assert not peer.count("POST", "leases") and not peer.count("POST", "pairings")
    peer.scan = "completed"
    await scanned(hass, fid)
    state = listing(hass, fid)
    assert not state["running"] and not state["remaining"] and state["options"]
    result = await submit(hass, fid, {"candidate": pick})
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    (speaker,) = entry.data["speakers"].values()
    assert {s.unique_id for s in entry.subentries.values()} == {
        "group:audio",
        "group:input",
        "group:proxy",
    }
    assert "subentry_id" not in speaker
    # The speaker is registered on this proxy, so it is not offered again.
    peer.scan_starts = "completed"
    fid, result = await show(hass, entry)
    assert result["step_id"] == "user" and not choices(hass, fid)
    assert listing(hass, fid)["reason"] == "nothing_found"


async def test_news_from_the_proxy_appears_at_once(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
    await until(lambda: peer.count("GET", "scans/scan"))
    peer.state["candidates"] = [peer.candidate]
    await refresh(entry)  # As a discovery event does.
    assert choices(hass, fid) and listing(hass, fid)["running"]


async def test_create_during_the_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
    await until(lambda: peer.count("GET", "scans/scan"))
    peer.state["candidates"] = [peer.candidate]
    await refresh(entry)
    result = await submit(hass, fid, {"candidate": pick_of(peer)})
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    polled = peer.count("GET", "scans/scan")
    await asyncio.sleep(0.05)
    assert peer.count("GET", "scans/scan") == polled
    assert not peer.count("DELETE", "scans/")


async def test_closing_mid_pairing_keeps_the_scan(hass, rig):  # noqa: F811
    """Deleting the scan would expire the approved candidate."""
    entry, peer = rig
    fid, _ = await opened(hass, entry, peer)
    await until(lambda: choices(hass, fid))
    reached, resume = peer.pause("POST", "leases")
    flow = hass.config_entries.subentries
    await flow.async_configure(fid, {"candidate": pick_of(peer)})
    await asyncio.wait_for(reached.wait(), 2)
    flow.async_abort(fid)
    resume.set()
    await until(lambda: not entry.runtime_data.data["pending"])
    assert not peer.count("DELETE", "scans/")


async def test_stop_and_scan_again(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    fid, _ = await opened(hass, entry, peer)
    await until(lambda: choices(hass, fid))
    flow = dialog(hass, fid)
    flow.stop_search()
    state = listing(hass, fid)
    assert state["stopped"] and not state["running"] and state["options"]
    polled = peer.count("GET", "scans/scan")
    await asyncio.sleep(0.05)
    assert peer.count("GET", "scans/scan") == polled
    assert not peer.count("DELETE", "scans/")
    # The old rows stay while scanning again. Pressing twice starts one scan.
    peer.state["candidates"] = [seen(peer, "other", 600, device_key="cd" * 32)]
    flow.start_scan()
    flow.start_scan()
    await until(lambda: len(choices(hass, fid)) == 1)
    assert not listing(hass, fid)["stopped"]
    await until(lambda: peer.count("POST", "scans") == 2)
    # It joined the stopped scan and ended early, so one more is sent. Once.
    peer.scan = "completed"
    peer.scan_starts = "completed"
    await scanned(hass, fid)
    assert peer.count("POST", "scans") == 3
    assert list(choices(hass, fid)) == [pick_of(peer, "cd" * 32)]
    await restart(hass, fid, peer)
    assert peer.count("POST", "scans") == 4
    assert not peer.count("DELETE", "scans/")


async def test_scan_again_drops_only_what_is_gone(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, _ = await show(hass, entry)
    (pick,) = choices(hass, fid)
    peer.scan_starts = "running"
    peer.state["candidates"] = [seen(peer, "x", 100)]  # Not seen for long.
    await refresh(entry)
    dialog(hass, fid).start_scan()
    await until(lambda: peer.count("GET", "scans/scan") > 1)
    assert list(choices(hass, fid)) == [pick]  # Still listed during the scan.
    peer.scan = "completed"
    await scanned(hass, fid)
    assert not choices(hass, fid)
    assert listing(hass, fid)["reason"] == "nothing_found"


async def test_pairing_failure_does_not_scan_again(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    monkeypatch.setattr(
        peer,
        "succeed",
        lambda: peer.job.update(status="failed", error_code="pairing_rejected"),
    )
    result = await finish(hass, *await approve(hass, entry, peer))
    fid = result["flow_id"]
    assert result["errors"]["base"] == "rejected"
    # The proxy no longer knows it. Only a new scan lists it again.
    assert not choices(hass, fid) and not listing(hass, fid)["running"]
    assert peer.count("POST", "scans") == 1
    await restart(hass, fid, peer)
    assert choices(hass, fid)


@pytest.mark.parametrize("when", ["running", "stopped"])
async def test_closing_cancels_unfinished_scans(hass, rig, when):  # noqa: F811
    entry, peer = rig
    fid, _ = await opened(hass, entry, peer)
    await until(lambda: peer.count("GET", "scans/scan"))
    if when == "stopped":
        dialog(hass, fid).stop_search()
    hass.config_entries.subentries.async_abort(fid)
    await until(lambda: peer.count("DELETE", "scans/scan"))


async def test_closing_after_the_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, _ = await show(hass, entry)
    hass.config_entries.subentries.async_abort(fid)
    await hass.async_block_till_done(wait_background_tasks=False)
    assert not peer.count("DELETE", "scans/")


async def test_closing_the_dialog_stops_the_scan(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
    flow = hass.config_entries.subentries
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
    fid, _ = await show(hass, entry)
    (label,) = choices(hass, fid).values()
    assert mark in label
    peer.candidate["capability"] = "a2dp_sink"
    fid, _ = await show(hass, entry)
    (label,) = choices(hass, fid).values()
    assert mark not in label


async def test_other_capabilities_stay_hidden(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "a2dp_source"
    fid, _ = await show(hass, entry)
    assert not choices(hass, fid)


@pytest.mark.parametrize("newest_first", [True, False])
async def test_scans_of_one_device_share_an_entry(hass, rig, newest_first):  # noqa: F811
    entry, peer = rig
    found = [seen(peer, "new", 600, capability="unknown"), seen(peer, "old", 100)]
    peer.state["candidates"] = found if newest_first else found[::-1]
    fid, _ = await show(hass, entry)
    ((_, c),) = entry.runtime_data.candidates().values()
    assert len(choices(hass, fid)) == 1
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
    fid, _ = await show(hass, entry)
    labels = list(choices(hass, fid).values())
    assert sum(v.endswith(" — Demo adapter") for v in labels) == 2
    assert sum(v.endswith(" — USB adapter") for v in labels) == 1


async def test_choice_survives_a_new_scan(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    fid, _ = await show(hass, entry)
    (pick,) = choices(hass, fid)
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
    fid, _ = await show(hass, entry)
    (pick,) = choices(hass, fid)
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
    assert (
        choices(hass, result["flow_id"]) and result["errors"]["base"] == "unsupported"
    )
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]
    assert len(entry.subentries) == 3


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
    if error:
        peer.fault["POST", "scans"] = error
    fid, _ = await opened(hass, entry, peer)
    if not error:
        await until(lambda: peer.count("GET", "scans/scan"))
        peer.scan = "completed"
    await scanned(hass, fid)
    assert listing(hass, fid)["reason"] == reason
    # The proxy always gets the request, because it may switch an adapter on.
    assert peer.count("POST", "scans") == 1
    peer.fault.clear()
    dialog(hass, fid).start_scan()
    await until(lambda: peer.count("POST", "scans") == 2)
    peer.state["candidates"] = [peer.candidate]
    await until(lambda: peer.scan == "running")
    peer.scan = "completed"
    await scanned(hass, fid)
    assert choices(hass, fid) and not listing(hass, fid)["reason"]


async def test_unreachable_proxy_is_not_called_off(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    peer.state["adapters"][0]["available"] = False
    await refresh(entry)
    peer.fault["POST", "scans"] = peer.fault["GET", "state"] = BridgeError("offline")
    fid, _ = await add(hass, entry)
    for _ in range(2):
        await scanned(hass, fid)
        assert listing(hass, fid)["reason"] == "offline"
        dialog(hass, fid).start_scan()


async def test_closing_during_the_scan_request(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    fid, _ = await opened(hass, entry, peer)
    hass.config_entries.subentries.async_abort(fid)
    reached, resume = peer.pause("POST", "scans")
    flow = hass.config_entries.subentries
    peer.calls.clear()
    fid, _ = await add(hass, entry)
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
    states = []
    dialog(hass, fid).subscribers.add(states.append)
    await until(lambda: peer.count("GET", "scans/scan"))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # The list is told, and submitting learns why it ended.
    assert states[-1]["reason"] == "not_loaded" and not states[-1]["running"]
    polled = peer.count("GET", "scans/scan")
    await asyncio.sleep(0.05)
    assert peer.count("GET", "scans/scan") == polled
    result = await hass.config_entries.subentries.async_configure(fid, {})
    assert result["reason"] == "not_loaded"


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("pairing_rejected", "rejected"),
        ("disconnected", "connect_failed"),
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
    gone = reason in ("rejected", "connect_failed", "timeout", "lost", "expired")
    assert bool(choices(hass, result["flow_id"])) != gone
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
    peer.candidate["expires_in_s"] = 560
    peer.scan_starts = "running"
    await refresh(entry)
    assert entry.runtime_data.candidates()
    fid, result = await add(hass, entry)
    assert result["step_id"] == "user"
    await until(lambda: peer.count("GET", "scans/scan"))
    assert not choices(hass, fid)
    result = await submit(hass, fid, {"candidate": pick_of(peer)})
    assert result["errors"]["base"] == "expired"
    assert not peer.count("POST", "pairings")


async def test_nothing_is_paired_without_a_choice(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry)
    (field,) = result["data_schema"].schema
    assert isinstance(field, vol.Optional) and field.default is vol.UNDEFINED
    for values in ({}, {"candidate": ""}):
        result = await submit(hass, fid, values)
        assert choices(hass, fid) and result["errors"]["base"] == "choose"
    assert not peer.count("POST", "leases") and not peer.count("POST", "pairings")


async def test_only_recent_finds_are_listed(hass, rig):  # noqa: F811
    """The proxy keeps finds for ten minutes, much longer than it can use them."""
    entry, peer = rig
    # An automatic scan saw this one shortly before the dialog joined it.
    fresh = seen(peer, "fresh", 580, device_key="cd" * 32)
    peer.state["candidates"] = [seen(peer, "old", 560), fresh]
    fid, _ = await show(hass, entry)
    (pick,) = choices(hass, fid)
    assert pick.endswith("cd" * 32)
    # A scan that did not run keeps the rows and says why.
    peer.fault["POST", "scans"] = refusal(409, "busy")
    await restart(hass, fid, peer)
    assert list(choices(hass, fid)) == [pick]
    assert listing(hass, fid)["reason"] == "scan_busy"


async def test_empty_submit_after_the_list_expired(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, _ = await show(hass, entry)
    peer.state["candidates"] = []
    await refresh(entry)
    assert not choices(hass, fid)
    result = await submit(hass, fid, {})
    assert (result["step_id"], result["errors"]["base"]) == ("user", "choose")


@pytest.mark.parametrize("change", ["registered", "deleted"])
async def test_registration_changed_under_the_list(hass, rig, change):  # noqa: F811
    """Submitting approves what the list showed, not what is true by then."""
    entry, peer = rig
    other = {
        "name": "Room",
        "device_key": peer.candidate["device_key"],
        "routes": {},
        "revision": 1,
    }

    def register(speakers):
        data = {**deepcopy(dict(entry.data)), "speakers": speakers}
        hass.config_entries.async_update_entry(entry, data=data)

    if change == "deleted":
        register({"room": other})
        await hass.async_block_till_done()
    fid, _ = await show(hass, entry)
    # The scan task may be done with its final publish callback still queued.
    # Subscribe only after that callback, before changing the registration.
    await hass.async_block_till_done()
    states = []
    dialog(hass, fid).subscribers.add(states.append)
    dialog(hass, fid).publish()
    register({} if change == "deleted" else {"room": other})
    await hass.async_block_till_done()
    assert len(states) == 1  # The list was not told.
    result = await submit(hass, fid, {"candidate": pick_of(peer)})
    assert result["errors"]["base"] == "failed"
    assert not peer.count("POST", "pairings")


@pytest.mark.parametrize("language", ["en", "ko"])
async def test_already_paired_device_is_labeled_and_merged(
    hass,
    rig,  # noqa: F811
    language,
):
    entry, peer = rig
    hass.config.language = language
    mark = {"en": "already paired", "ko": "이미 페어링됨"}[language]
    peer.state["candidates"] = [
        seen(peer, "new", 600),
        seen(peer, "old", 100, paired=True),
    ]
    fid, _ = await show(hass, entry)
    ((_, c),) = entry.runtime_data.candidates().values()
    assert c["candidate_id"] == "new" and c["paired"] is True
    (label,) = choices(hass, fid).values()
    assert mark in label
    assert label.endswith(f" · {mark}")


async def test_audio_features_first_then_output_share_device(
    hass,
    rig,  # noqa: F811
    contract,
    monkeypatch,
    remove,
):
    """A headset can gain playback without replacing its registered buttons."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.bluadio.registry import find_device

    entry, peer = rig
    rt = entry.runtime_data
    bid, bridge = next(iter(rt.bridges.items()))
    peer.state.update(
        capabilities=["bluetooth_devices", "audio_input"], scopes=["control"]
    )
    c = dict(
        peer.candidate,
        capability="a2dp_sink",
        detected_capabilities=["audio_input", "audio_output"],
    )
    peer.state["adapters"] = [{"adapter_id": c["adapter_id"], "available": True}]
    bridge.data.update(
        capabilities=peer.state["capabilities"],
        scopes=["control"],
        adapters=peer.state["adapters"],
    )
    device = deepcopy(
        contract["devices"]["http"]["GET /v1/devices/{device_id}"]["response"]
    )
    device.update(
        capabilities=["audio_input", "audio_output"], enabled_features=["battery"]
    )
    original = bridge.client.request
    registrations = []
    deletes = []

    async def request(method, path, body=None, **kwargs):
        if method == "POST" and path == "scans":
            return {"scan_id": c["scan_id"]}
        if method == "GET" and path.startswith("scans/"):
            return {"status": "completed", "scan_id": c["scan_id"], "candidates": [c]}
        if method == "POST" and path == "devices":
            registrations.append(body)
            device["speaker_id"] = body["speaker_id"]
            return {"request_id": body["request_id"], "job_id": "features"}
        if path.startswith("requests/"):
            return {
                "kind": "device_registration",
                "status": "succeeded",
                "device_id": device["device_id"],
            }
        if path == "devices/" + device["device_id"]:
            if method == "DELETE":
                deletes.append(path)
            return device
        return await original(method, path, body, **kwargs)

    monkeypatch.setattr(bridge.client, "request", request)
    flow = hass.config_entries.subentries
    fid, form = await approve(hass, entry, peer)
    assert form["step_id"] == "approve"
    form = await flow.async_configure(fid, {"speaker": False, "features": True})
    assert form["step_id"] == "wait"
    form = await flow.async_configure(fid, {})
    assert form["step_id"] == "roles"
    assert (await flow.async_configure(fid, {"audio_input": False}))[
        "reason"
    ] == "added"
    await hass.async_block_till_done()
    assert not entry.data["speakers"]
    key = bid + "/" + device["device_id"]
    old_id = find_device(rt, "bluetooth:" + key).id
    fid, form = await approve(hass, entry, peer)
    assert form["step_id"] == "approve" and "features" not in form["data_schema"].schema
    result = await finish(hass, fid, await flow.async_configure(fid, {"speaker": True}))
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    (sid,) = entry.data["speakers"]
    assert len(registrations) == 1 and sid == registrations[0]["speaker_id"]
    assert find_device(rt, sid).id == old_id
    entities = er.async_get(hass)
    for platform, uid in (
        ("media_player", sid),
        ("binary_sensor", key + "-device-connection"),
    ):
        assert (
            entities.async_get(
                entities.async_get_entity_id(platform, "bluadio", uid)
            ).device_id
            == old_id
        )
    assert (await remove(hass, entry, sid))["success"]
    await hass.async_block_till_done()
    assert len(deletes) == 1 and key not in rt.data["bluetooth_devices"]
    assert not entry.data["speakers"]
