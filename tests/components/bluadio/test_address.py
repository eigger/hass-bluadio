"""Follow a proxy to a new address without trusting the announcement."""

from ipaddress import ip_address
from types import SimpleNamespace

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.registry import find_device, proxy_choice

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


async def announce(hass, bid, *hosts):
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
    assert result["reason"] == "already_configured"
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
    assert entry.runtime_data is runtime  # Not reloaded, so sessions survive.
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
        BridgeError.translated("connection"),  # Another certificate.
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
    assert device.name == name
    assert entry.runtime_data.proxy_name(bid) == name
    assert proxy_choice(hass, entry, bid) == f"{name} (192.0.2.1)"
    dr.async_get(hass).async_update_device(device.id, name_by_user="Living room")
    assert entry.runtime_data.proxy_name(bid) == "Living room"
    assert proxy_choice(hass, entry, bid) == "Living room (192.0.2.1)"
