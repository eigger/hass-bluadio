"""Identity, ownership, discovery, and storage regression tests."""

import asyncio
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import persistent_notification
from homeassistant.helpers import device_registry as dr

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.sessions import Sessions

from .peer import choices, search


async def test_simultaneous_discovery(hass, contract, monkeypatch):
    hass.config.internal_url = "https://ha.example"
    flow = hass.config_entries.flow
    bridge = contract["http"]["GET /v1/state"]["response"]["bridge_id"]
    discovery = SimpleNamespace(
        host="192.0.2.2", port=8787, properties={"bridge_id": bridge, "api_major": "1"}
    )
    results = await asyncio.gather(
        *(
            flow.async_init("bluadio", context={"source": "zeroconf"}, data=discovery)
            for _ in range(2)
        )
    )
    (form,) = [r for r in results if r["type"] == "form"]
    assert any(r.get("reason") == "already_in_progress" for r in results)
    (progress,) = flow.async_progress()
    assert progress["context"]["title_placeholders"] == {
        "name": f"Bluadio {bridge[:8]} (192.0.2.2)"
    }
    values = {"address": "bridge.local", "fingerprint": "ab" * 32, "code": "once"}
    original = Client.request
    posts = []

    async def slow(self, method, path, *args, **kwargs):
        if path == "enroll":
            posts.append(path)
            await asyncio.sleep(0)
        return await original(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", slow)
    await asyncio.gather(
        flow.async_configure(form["flow_id"], values),
        flow.async_init("bluadio", context={"source": "user"}, data=values),
    )
    await hass.async_block_till_done()
    assert posts == ["enroll"]
    (entry,) = hass.config_entries.async_entries("bluadio")
    assert (
        len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
    )


async def test_failed_identity_revokes_new_session(hass, contract, monkeypatch):
    hass.config.internal_url = "https://ha.example"
    flow = hass.config_entries.flow
    request = AsyncMock(
        side_effect=[
            contract["http"]["POST /v1/enroll"]["response"],
            {"bridge_id": "different"},
            None,
        ]
    )
    monkeypatch.setattr(Client, "request", request)
    result = await flow.async_init(
        "bluadio",
        context={"source": "user"},
        data={"address": "bridge.local", "fingerprint": "ab" * 32, "code": "once"},
    )
    assert result["errors"]
    assert request.await_args.args == ("DELETE", "session")
    assert not hass.config_entries.async_entries("bluadio")


async def test_visibility_expiry_and_restart(
    hass, contract, mock_config_entry, monkeypatch
):
    create = Mock()
    dismiss = Mock()
    monkeypatch.setattr(persistent_notification, "async_create", create)
    monkeypatch.setattr(persistent_notification, "async_dismiss", dismiss)
    entry = mock_config_entry
    state = contract["http"]["GET /v1/state"]["response"]
    candidate = contract["http"]["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
    state["candidates"] = [candidate]
    candidate["expires_in_s"] = 600
    http = contract["http"]
    scan = http["GET /v1/scans/{scan_id}"]["response"]
    path = "GET /v1/scans/" + http["POST /v1/scans"]["response"]["scan_id"]
    http[path] = {"response": dict(scan, status="completed")}
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    key = candidate["device_key"]
    # A device ignored with 0.1.0 raises no notification but can still be added.
    rt = entry.runtime_data
    for ignored in (True, False):
        rt.ignored.clear()
        if ignored:
            rt.ignored[key] = "Demo"
        await rt.save()
        await hass.config_entries.async_reload(entry.entry_id)
        rt = entry.runtime_data
        dismiss.assert_any_call(hass, "bluadio")
        fid, _ = await search(hass, entry)
        assert choices(hass, fid)
    rt = entry.runtime_data
    create.assert_not_called()
    b = next(iter(rt.bridges.values()))
    b.observed_at -= candidate["expires_in_s"] + 1
    assert not rt.candidates()


async def test_partial_release_and_drain(
    hass, contract, mock_config_entry, monkeypatch
):
    entry = mock_config_entry
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    rt = entry.runtime_data
    body = contract["http"]["POST /v1/leases"]["body"]
    key = body["device_key"]
    rt.owners[key] = dict(body, accepted=False)
    partial = {
        k: body[k] for k in ("device_key", "generation", "lease_id", "bridge_id")
    }
    released = dict(partial, status="released", termination_confirmed=True)
    assert not Sessions.confirmed(dict(body, accepted=True), released)
    assert not Sessions.confirmed(body, dict(released, generation=99))
    draining = dict(partial, status="draining", termination_confirmed=False)
    request = AsyncMock(side_effect=[draining, draining, released])
    monkeypatch.setattr(Client, "request", request)
    with pytest.raises(BridgeError):
        await rt.release(key)
    assert key in rt.uncertain and key in rt.owners
    await rt.release(key)
    assert key not in rt.owners
    assert [c.args[0] for c in request.await_args_list] == ["DELETE", "GET", "DELETE"]


async def test_cancel_race_compensates_only_new_route(
    hass, mock_config_entry, monkeypatch
):
    entry = mock_config_entry
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    rt = entry.runtime_data
    request = AsyncMock(return_value={"unpair_status": "not_requested"})
    monkeypatch.setattr(Client, "request", request)
    rt.data["pending"]["test"] = {
        "cancelled": True,
        "route_id": "new",
        "bridge_id": next(iter(rt.bridges)),
        "speaker_id": "speaker",
    }
    await rt.recover_pair("test")
    request.assert_awaited_once_with(
        "DELETE", "speakers/speaker", route="new", params={"unpair": "true"}
    )
    assert not entry.data["speakers"]


@pytest.mark.parametrize("via_group", [True, False])
async def test_reconfigure_and_remove_proxy(
    hass, contract, monkeypatch, remove, via_group
):
    hass.config.internal_url = "https://ha.example"
    originals = contract["http"]

    async def request(self, method, path, *args, **kwargs):
        data = originals[method + " /v1/" + path]["response"]
        if path in ("enroll", "state"):
            return dict(data, bridge_id=self.base.split("/")[2].split(":")[0])
        return data

    monkeypatch.setattr(Client, "request", request)
    flow = hass.config_entries.flow
    values = {"address": "one.local", "fingerprint": "ab" * 32, "code": "new"}
    first = await flow.async_init("bluadio", context={"source": "user"}, data=values)
    entry = first["result"]
    await hass.async_block_till_done()
    controller = entry.data["controller_id"]
    handler = "bluadio"
    context = {"source": "reconfigure", "entry_id": entry.entry_id}
    if via_group:
        flow = hass.config_entries.subentries
        handler = (entry.entry_id, "proxy")
        context = {
            "source": "reconfigure",
            "subentry_id": next(
                s.subentry_id
                for s in entry.subentries.values()
                if s.subentry_type == "proxy"
            ),
        }
    await hass.config_entries.subentries.async_init(
        (entry.entry_id, "proxy"),
        context={"source": "user"},
        data=dict(values, address="two.local", fingerprint="cd" * 32),
    )
    await hass.async_block_till_done()
    form = await flow.async_init(handler, context=context)
    form = await flow.async_configure(form["flow_id"], {"bridge": "one.local"})
    result = await flow.async_configure(
        form["flow_id"], dict(values, fingerprint="ef" * 32)
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data["bridges"]["one.local"]["fingerprint"] == "ef" * 32
    assert (await remove(hass, entry, "one.local"))["success"]
    await hass.async_block_till_done()
    assert entry.data["controller_id"] == controller
    assert list(entry.runtime_data.bridges) == ["two.local"]
    assert (
        len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1
    )


async def test_proxy_removal_survives_a_reload(hass, contract, monkeypatch, remove):
    hass.config.internal_url = "https://ha.example"
    originals = contract["http"]
    unload = None

    async def request(self, method, path, *args, **kwargs):
        if method == "DELETE" and path == "session" and unload:
            assert await unload()
        data = originals[method + " /v1/" + path]["response"]
        if path in ("enroll", "state"):
            return dict(data, bridge_id=self.base.split("/")[2].split(":")[0])
        return data

    monkeypatch.setattr(Client, "request", request)
    values = {"address": "one.local", "fingerprint": "ab" * 32, "code": "new"}
    first = await hass.config_entries.flow.async_init(
        "bluadio", context={"source": "user"}, data=values
    )
    entry = first["result"]
    await hass.async_block_till_done()
    await hass.config_entries.subentries.async_init(
        (entry.entry_id, "proxy"),
        context={"source": "user"},
        data=dict(values, address="two.local", fingerprint="cd" * 32),
    )
    await hass.async_block_till_done()
    unload = partial(hass.config_entries.async_unload, entry.entry_id)
    assert (await remove(hass, entry, "one.local"))["success"]
    unload = None
    await hass.async_block_till_done()
    assert list(entry.runtime_data.bridges) == ["two.local"]
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.identifiers == {("bluadio", "two.local")}


async def test_stream_gap_epoch_and_unload(
    hass, contract, mock_config_entry, monkeypatch
):
    subscribed = asyncio.Event()
    stopped = asyncio.Event()
    state = contract["http"]["GET /v1/state"]["response"]
    count = 0

    async def stream(self):
        nonlocal count
        count += 1
        if count == 1:
            yield dict(state, type="snapshot")
            state["seq"] = 7
            yield dict(state, type="discovery.updated")
        else:
            state["epoch"] = "next"
            state["seq"] = 0
            yield dict(state, type="snapshot")
            subscribed.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    monkeypatch.setattr(Client, "events", stream)
    entry = mock_config_entry
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await asyncio.wait_for(subscribed.wait(), 4)
    (b,) = entry.runtime_data.bridges.values()
    assert count == 2 and b.data["epoch"] == "next"
    await hass.config_entries.async_unload(entry.entry_id)
    await asyncio.wait_for(stopped.wait(), 2)
