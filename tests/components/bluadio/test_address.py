"""Follow a proxy to a new address without trusting the announcement."""

import asyncio
import datetime
import hashlib
import ssl
from ipaddress import ip_address
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.coordinator import FOUND, Bridge
from custom_components.bluadio.registry import find_device, proxy_choice

from .test_subentries import SID, old, play  # noqa: F401

OLD = "https://192.0.2.1:8787"
NEW = "https://192.0.2.2:8787"


@pytest.fixture
def bid(mock_config_entry):
    return next(iter(mock_config_entry.data["bridges"]))


@pytest.fixture
def network(contract, monkeypatch):
    """Answer by address: reachable ones as the proxy, others not at all."""
    net = SimpleNamespace(up={OLD}, imposters={}, calls=[])
    original = Client.request

    async def request(self, method, path, *args, **kwargs):
        address = self.base.removesuffix("/v1/")
        net.calls.append((address, path))
        if error := net.imposters.get(address):
            if isinstance(error, dict):
                return error
            raise error
        if address not in net.up:
            raise BridgeError.translated("connection")
        return await original(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", request)
    return net


def register(hass, entry, bid, address=OLD):
    entry.add_to_hass(hass)
    config = dict(entry.data["bridges"][bid], address=address)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "bridges": {bid: config}}
    )


async def announce(hass, bid, *hosts, known=True):
    result = await hass.config_entries.flow.async_init(
        "bluadio",
        context={"source": "zeroconf"},
        data=SimpleNamespace(
            host=hosts[0],
            ip_addresses=[ip_address(h) for h in hosts],
            port=8787,
            properties={"bridge_id": bid, "api_major": "1"},
        ),
    )
    if known:
        assert result["reason"] == "already_configured"
    else:
        hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done(wait_background_tasks=False)


async def refresh(hass, entry, bid):
    bridge = entry.runtime_data.bridges[bid]
    await bridge.async_refresh()
    await hass.async_block_till_done()
    return bridge


async def test_follows_a_moved_proxy(hass, mock_config_entry, bid, network):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry.runtime_data
    before = dict(entry.data["bridges"][bid])
    device = find_device(runtime, bid).id
    entities = {e.entity_id for e in er.async_get(hass).entities.values()}

    network.up = {NEW}
    await announce(hass, bid, "192.0.2.2")
    bridge = await refresh(hass, entry, bid)

    assert bridge.last_update_success
    assert entry.data["bridges"][bid] == {**before, "address": NEW}
    assert bridge.client.base == NEW + "/v1/"
    assert entry.runtime_data is runtime
    assert find_device(runtime, bid).id == device
    assert {e.entity_id for e in er.async_get(hass).entities.values()} == entities
    assert not any(path == "enroll" for _, path in network.calls)


async def test_working_address_is_kept(hass, mock_config_entry, bid, network):
    """Wi-Fi and Ethernet may both be up. Do not move back and forth."""
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    network.up = {OLD, NEW}
    network.calls.clear()
    await announce(hass, bid, "192.0.2.2", "192.0.2.1")
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == OLD
    assert not any(address == NEW for address, _ in network.calls)

    # The second address was remembered, so losing the first one is enough.
    network.up = {NEW}
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == NEW


async def test_imposters_are_refused(hass, contract, mock_config_entry, bid, network):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    state = contract["http"]["GET /v1/state"]["response"]
    network.up = set()
    for answer in (
        BridgeError.translated("connection"),
        dict(state, bridge_id="another"),
    ):
        network.imposters = {NEW: answer}
        await announce(hass, bid, "192.0.2.2")
        bridge = await refresh(hass, entry, bid)
        assert not bridge.last_update_success
        assert entry.data["bridges"][bid]["address"] == OLD
        assert bridge.client.base == OLD + "/v1/"


async def test_answering_proxy_has_not_moved(hass, mock_config_entry, bid, network):
    """A refused token needs a new registration, not another address."""
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    refused = BridgeError("no")
    refused.status = 401
    network.imposters = {OLD: refused}
    network.up = {NEW}
    network.calls.clear()
    await announce(hass, bid, "192.0.2.2")
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == OLD
    assert not any(address == NEW for address, _ in network.calls)


async def test_registered_host_name_is_kept(hass, mock_config_entry, bid, network):
    entry = mock_config_entry
    named = "https://proxy.example:8787"
    network.up = {named}
    register(hass, entry, bid, named)
    assert await hass.config_entries.async_setup(entry.entry_id)
    network.up = {NEW}
    await announce(hass, bid, "192.0.2.2")
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == named


async def test_moved_while_home_assistant_was_off(
    hass, mock_config_entry, bid, network
):
    entry = mock_config_entry
    register(hass, entry, bid)
    network.up = {NEW}
    await announce(hass, bid, "192.0.2.2")  # Before the entry is set up.
    assert entry.data["bridges"][bid]["address"] == OLD
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.data["bridges"][bid]["address"] == NEW
    assert entry.runtime_data.bridges[bid].last_update_success


async def test_name_does_not_depend_on_the_address(
    hass, mock_config_entry, bid, network
):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    name = f"Bluadio {bid[:8]}"
    device = find_device(entry.runtime_data, bid)
    assert device.name == name + " - Demo adapter"
    assert entry.runtime_data.proxy_name(bid) == name
    assert proxy_choice(hass, entry, bid) == f"{name} - Demo adapter (192.0.2.1)"
    dr.async_get(hass).async_update_device(device.id, name_by_user="Living room")
    assert entry.runtime_data.proxy_name(bid) == "Living room"
    assert proxy_choice(hass, entry, bid) == "Living room (192.0.2.1)"


async def test_proxy_radio_name_changes(hass, mock_config_entry, bid, network):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    rt = entry.runtime_data
    bridge = rt.bridges[bid]
    device = find_device(rt, bid)
    base = f"Bluadio {bid[:8]}"
    radio = bridge.data["adapters"][0]
    pi = dict(radio, name="pi")
    local = dict(radio, adapter_id="wired", transport="local", name="HDMI")
    bridge.async_set_updated_data(dict(bridge.data, adapters=[local, pi]))
    assert find_device(rt, bid).name == base + " - pi"
    assert rt.proxy_choice(bid) == base + " - pi (192.0.2.1)"
    assert rt.proxy_choice(bid, adapter="pi") == base + " (192.0.2.1) · pi"
    dr.async_get(hass).async_update_device(device.id, name_by_user="Living room")
    other = dict(pi, adapter_id="second", name="homeassistant")
    bridge.async_set_updated_data(
        dict(bridge.data, adapters=[other, pi, dict(pi, adapter_id="third")])
    )
    assert find_device(rt, bid).name == base + " - homeassistant, pi"
    assert rt.proxy_name(bid) == "Living room"
    bridge.async_set_updated_data(dict(bridge.data, adapters=[local]))
    assert find_device(rt, bid).name == base
    assert find_device(rt, bid).id == device.id


def hold(monkeypatch, address):
    """Let requests to one address wait, as they do for a host that is gone."""
    reached, resume = asyncio.Event(), asyncio.Event()
    inner = Client.request

    async def request(self, *args, **kwargs):
        if self.base.startswith(address):
            reached.set()
            await resume.wait()
        return await inner(self, *args, **kwargs)

    monkeypatch.setattr(Client, "request", request)
    return reached, resume


@pytest.mark.parametrize("held", [OLD, NEW])
@pytest.mark.parametrize("change", ["host name", "token", "removed"])
async def test_a_change_during_the_check_wins(
    hass, mock_config_entry, bid, network, monkeypatch, held, change
):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    bridge = entry.runtime_data.bridges[bid]
    hass.data[FOUND] = {bid: [NEW]}
    network.up = {NEW}
    reached, resume = hold(monkeypatch, held)
    check = hass.async_create_task(bridge.async_refresh())
    await asyncio.wait_for(reached.wait(), 2)
    config = entry.data["bridges"][bid]
    bridges = {
        "host name": {bid: {**config, "address": "https://proxy.example:8787"}},
        "token": {bid: {**config, "token": "new"}},
        "removed": {},
    }[change]
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "bridges": bridges}
    )
    resume.set()
    await check
    assert entry.data["bridges"] == bridges
    assert bridge.client.base == OLD + "/v1/"
    assert not bridge.last_update_success
    # Do not let the unload talk to a proxy that this test removed.
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "bridges": {bid: config}}
    )


async def test_container_networks_do_not_hide_the_address(
    hass, mock_config_entry, bid, network
):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    network.up = {NEW}
    containers = [f"172.{n}.0.1" for n in range(28, 16, -1)]
    await announce(hass, bid, *containers, "fd00::1", "192.0.2.2")
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == NEW


async def test_silent_addresses_share_one_time_limit(
    hass, mock_config_entry, bid, network, monkeypatch
):
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    hass.data[FOUND] = {bid: [f"https://198.51.100.{n}:8787" for n in range(8)]}
    hold(monkeypatch, "https://198.51.100.")
    monkeypatch.setattr("custom_components.bluadio.coordinator.PROBE_TIMEOUT", 0.1)
    network.up = set()
    async with asyncio.timeout(0.5):  # One after another they would need 0.8.
        await entry.runtime_data.bridges[bid].async_refresh()
    # One that answers is used without waiting for the silent ones.
    monkeypatch.setattr("custom_components.bluadio.coordinator.PROBE_TIMEOUT", 60)
    hass.data[FOUND][bid].append(NEW)
    network.up = {NEW}
    async with asyncio.timeout(2):
        await entry.runtime_data.bridges[bid].async_refresh()
    assert entry.data["bridges"][bid]["address"] == NEW


async def test_announcement_before_registration_is_kept(
    hass, mock_config_entry, bid, network
):
    """Home Assistant does not repeat an announcement that did not change."""
    await announce(hass, bid, "192.0.2.1", "192.0.2.2", known=False)
    entry = mock_config_entry
    register(hass, entry, bid)
    assert await hass.config_entries.async_setup(entry.entry_id)
    network.up = {NEW}
    await refresh(hass, entry, bid)
    assert entry.data["bridges"][bid]["address"] == NEW


async def test_move_replays_nothing(hass, old, monkeypatch):  # noqa: F811
    """A session with an unknown command stays owned and is not sent again."""
    entry, peer, bid = old.entry, old.peer, old.bid
    config = dict(entry.data["bridges"][bid], address=OLD)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "bridges": {bid: config}}
    )
    up, used = {OLD}, []
    inner = Client.request

    async def request(self, method, path, *args, **kwargs):
        address = self.base.removesuffix("/v1/")
        if address not in up:
            raise BridgeError.translated("connection")
        used.append((address, method, path))
        return await inner(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", request)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = await play(old)
    key = old.record["device_key"]
    owner = runtime.owners[key]
    peer.state["leases"] = [dict(peer.lease)]
    up.clear()
    with pytest.raises(BridgeError):
        await runtime.command(key, "play_url", {"url": "https://example.com/a.mp3"})
    assert key in runtime.uncertain

    up.add(NEW)
    used.clear()
    hass.data[FOUND] = {bid: [NEW]}
    await runtime.bridges[bid].async_refresh()
    await hass.async_block_till_done()
    assert entry.data["bridges"][bid]["address"] == NEW
    assert runtime.owners[key] is owner and key in runtime.uncertain
    assert not [u for u in used if u[1] == "POST"]
    # Stop still works, and only at the new address.
    peer.state["leases"] = []
    await runtime.release(key)
    assert key not in runtime.owners
    assert {address for address, _, _ in used} == {NEW}


async def test_existing_device_gets_the_new_name(hass, mock_config_entry, bid, network):
    entry = mock_config_entry
    register(hass, entry, bid)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("bluadio", bid)},
        name="192.0.2.1",
    )
    sensor = er.async_get(hass).async_get_or_create(
        "sensor",
        "bluadio",
        f"{bid}-address",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="192_0_2_1_address",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert find_device(entry.runtime_data, bid).id == device.id
    assert (
        find_device(entry.runtime_data, bid).name == f"Bluadio {bid[:8]} - Demo adapter"
    )
    assert hass.states.get(sensor.entity_id).state == "192.0.2.1"


def certificate(path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "bluadio")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(path)
    der = cert.public_bytes(serialization.Encoding.DER)
    return context, hashlib.sha256(der).hexdigest()


async def test_token_is_only_sent_to_the_pinned_certificate(
    hass, tmp_path, socket_enabled
):
    """Real TLS: an announced server with another certificate learns nothing."""
    bid = "bridge"
    entry = MockConfigEntry(domain="bluadio")
    entry.add_to_hass(hass)
    state = {"bridge_id": bid, "api_major": 1, "seq": 1, "epoch": "e"}
    state |= {key: [] for key in ("speakers", "candidates", "leases", "adapters")}
    seen = {"real": [], "fake": []}
    servers, pins = {}, {}
    for name, tokens in seen.items():

        async def answer(request, tokens=tokens):
            tokens.append(request.headers.get("Authorization"))
            return web.json_response(state)

        app = web.Application()
        app.router.add_get("/v1/state", answer)
        context, pins[name] = await hass.async_add_executor_job(
            certificate, tmp_path / name
        )
        servers[name] = TestServer(app, scheme="https")
        await servers[name].start_server(ssl=context)
    config = {"address": OLD, "fingerprint": pins["real"], "token": "secret"}
    urls = {name: f"https://127.0.0.1:{s.port}" for name, s in servers.items()}
    try:
        async with aiohttp.ClientSession() as session:
            bridge = Bridge(hass, entry, bid, Client(session, **config))
            hass.data[FOUND] = {bid: [urls["fake"]]}
            assert await bridge.probe(config) is None
            hass.data[FOUND] = {bid: [urls["fake"], urls["real"]]}
            assert await bridge.probe(config) == (urls["real"], state)
    finally:
        for server in servers.values():
            await server.close()
    assert seen == {"real": ["Bearer secret"], "fake": []}
