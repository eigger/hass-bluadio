"""Bluadio bridge lifecycle."""

import asyncio
import aiohttp
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from .api import Client, BridgeError
from .const import PLATFORMS
from .coordinator import Bridge


async def reject_redirect(*args):
    raise BridgeError("Use the bridge's direct HTTPS address.")


def clients(hass, entry):
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(reject_redirect)
    session = async_create_clientsession(hass, trace_configs=[trace])
    return {
        key: Client(session, **config) for key, config in entry.data["bridges"].items()
    }


async def async_setup_entry(hass, entry):
    bridges = entry.runtime_data = {
        key: Bridge(hass, entry, key, client)
        for key, client in clients(hass, entry).items()
    }
    await asyncio.gather(*(bridge.async_refresh() for bridge in bridges.values()))
    for bridge in bridges.values():
        entry.async_on_unload(bridge.async_add_listener(lambda: None))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    for bridge in bridges.values():
        entry.async_create_background_task(hass, bridge.watch(), "Bluadio events")
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await asyncio.gather(
        *(c.request("DELETE", "session") for c in clients(hass, entry).values()),
        return_exceptions=True,
    )
