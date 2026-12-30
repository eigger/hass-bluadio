"""Which nearby devices the pairing dialog offers, and what it says without any."""

import pytest

from custom_components.bluadio.api import BridgeError

from .peer import finish, missing
from .test_pairing import rig  # noqa: F401


def seen(peer, scan, left, **extra):
    return dict(
        peer.candidate, scan_id=scan, candidate_id=scan, expires_in_s=left, **extra
    )


async def show(hass, entry, peer, step="approve"):
    await next(iter(entry.runtime_data.bridges.values())).async_refresh()
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    return fid, await flow.async_configure(fid, {"next_step_id": step})


def choices(result, field="candidate"):
    return result["data_schema"].schema[field].container


@pytest.mark.parametrize("language", ["en", "ko"])
async def test_unconfirmed_device_is_listed_and_marked(hass, rig, language):  # noqa: F811
    entry, peer = rig
    hass.config.language = language
    peer.candidate["capability"] = "unknown"
    mark = {"en": "not confirmed as a speaker", "ko": "스피커인지 미확인"}[language]
    for step, field in (("approve", "candidate"), ("ignore", "speaker")):
        _, result = await show(hass, entry, peer, step)
        (label,) = choices(result, field).values()
        assert mark in label
    entry.runtime_data.notify()
    assert not entry.runtime_data.notified
    peer.candidate["capability"] = "a2dp_sink"
    _, result = await show(hass, entry, peer)
    (label,) = choices(result).values()
    assert mark not in label


async def test_ignored_name_has_no_mark(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "unknown"
    fid, _ = await show(hass, entry, peer, "ignore")
    key = peer.candidate["device_key"]
    await hass.config_entries.options.async_configure(fid, {"speaker": key})
    _, result = await show(hass, entry, peer, "restore")
    (name,) = choices(result, "speaker").values()
    assert name == f"{peer.candidate['name']} ({peer.candidate['address_suffix']})"


async def test_other_capabilities_stay_hidden(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "a2dp_source"
    _, result = await show(hass, entry, peer)
    assert result["reason"] == "expired"


@pytest.mark.parametrize("newest_first", [True, False])
async def test_scans_of_one_device_share_an_entry(hass, rig, newest_first):  # noqa: F811
    entry, peer = rig
    found = [seen(peer, "new", 500, capability="unknown"), seen(peer, "old", 100)]
    peer.state["candidates"] = found if newest_first else found[::-1]
    _, result = await show(hass, entry, peer)
    ((_, c),) = entry.runtime_data.candidates().values()
    assert len(choices(result)) == 1
    # The latest scan is used, and an earlier confirmation is not forgotten.
    assert (c["candidate_id"], c["capability"]) == ("new", "a2dp_sink")


async def test_adapters_and_devices_stay_separate(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = [
        seen(peer, "a", 100),
        seen(peer, "b", 100, adapter_id="second"),
        seen(peer, "c", 100, device_key="cd" * 32),
    ]
    _, result = await show(hass, entry, peer)
    assert len(choices(result)) == 3


async def test_choice_survives_a_new_scan(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry, peer)
    (pick,) = choices(result)
    peer.state["candidates"] = [seen(peer, "later", 600)]
    await next(iter(entry.runtime_data.bridges.values())).async_refresh()
    sent = []
    respond = peer.respond

    def record(method, path, body, route):
        if path == "pairings":
            sent.append(body["candidate_id"])
        return respond(method, path, body, route)

    monkeypatch.setattr(peer, "respond", record)
    result = await hass.config_entries.options.async_configure(fid, {"candidate": pick})
    assert (await finish(hass, fid, result))["type"] == "create_entry"
    assert sent == ["later"]


async def test_choice_that_disappeared_is_refused(hass, rig):  # noqa: F811
    entry, peer = rig
    fid, result = await show(hass, entry, peer)
    (pick,) = choices(result)
    peer.state["candidates"] = []
    await next(iter(entry.runtime_data.bridges.values())).async_refresh()
    result = await hass.config_entries.options.async_configure(fid, {"candidate": pick})
    assert result["reason"] == "expired"
    assert not peer.count("POST", "pairings")


async def test_device_without_audio_output_is_explained(hass, rig, monkeypatch):  # noqa: F811
    entry, peer = rig
    peer.candidate["capability"] = "unknown"
    monkeypatch.setattr(
        peer,
        "succeed",
        lambda: peer.job.update(status="failed", error_code="unsupported_profile"),
    )
    fid, result = await show(hass, entry, peer)
    (pick,) = choices(result)
    result = await hass.config_entries.options.async_configure(fid, {"candidate": pick})
    assert (await finish(hass, fid, result))["reason"] == "unsupported"
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]


@pytest.mark.parametrize(
    ("adapters", "reason"),
    [
        ([{"available": False, "powered": False}], "adapter_off"),
        ([], "adapter_off"),
        ([{"available": False, "powered": True}], "adapter_off"),
        ([{"available": False}, {"available": True}], None),
    ],
)
async def test_adapter_off_is_explained(hass, rig, adapters, reason):  # noqa: F811
    entry, peer = rig
    peer.state["candidates"] = []
    peer.state["adapters"] = [
        dict(peer.state["adapters"][0], adapter_id=str(i), **a)
        for i, a in enumerate(adapters)
    ]
    _, result = await show(hass, entry, peer)
    assert result["reason"] == (reason or "expired")
    fid, _ = await show(hass, entry, peer, "scan")
    peer.fault["POST", "scans"] = missing(409)
    (bid,) = entry.runtime_data.bridges
    result = await hass.config_entries.options.async_configure(fid, {"bridge": bid})
    assert result["reason"] == (reason or "failed")


async def test_unreachable_proxy_is_not_called_off(hass, rig):  # noqa: F811
    entry, peer = rig
    peer.state["adapters"][0]["available"] = False
    fid, _ = await show(hass, entry, peer, "scan")
    peer.fault["POST", "scans"] = peer.fault["GET", "state"] = BridgeError("offline")
    (bid,) = entry.runtime_data.bridges
    result = await hass.config_entries.options.async_configure(fid, {"bridge": bid})
    assert result["reason"] == "failed"


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("pairing_rejected", "rejected"),
        ("timeout", "timeout"),
        ("bond_missing", "lost"),
        ("adapter_unavailable", "adapter_off"),
        ("bond_cleanup_failed", "failed_code"),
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
        err.code = code
    monkeypatch.setattr(
        peer, "succeed", lambda: peer.job.update(status="failed", error_code=code)
    )
    fid, result = await show(hass, entry, peer)
    (pick,) = choices(result)
    result = await hass.config_entries.options.async_configure(fid, {"candidate": pick})
    result = await finish(hass, fid, result)
    assert result["reason"] == reason
    assert result["description_placeholders"]["code"] == (code or "")
    assert (f"Pairing failed: {code}" in caplog.text) == bool(code)
    rt = entry.runtime_data
    assert not rt.data["pending"] and not rt.owners and not entry.data["speakers"]
