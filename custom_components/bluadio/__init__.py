"""Bluadio bridge lifecycle."""

import asyncio
import logging

import aiohttp
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import BridgeError, Client
from .const import DOMAIN, PLATFORMS
from .coordinator import Bridge
from .registry import schedule_sync
from .sessions import Sessions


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
    bridges = {
        key: Bridge(hass, entry, key, client)
        for key, client in clients(hass, entry).items()
    }
    await asyncio.gather(*(bridge.async_refresh() for bridge in bridges.values()))
    for bridge in bridges.values():
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, bridge.bridge_id)},
            name="Bluadio " + bridge.bridge_id[:8],
        )

    entry.runtime_data = Sessions(hass, entry, bridges)
    await entry.runtime_data.load()
    for bridge in bridges.values():
        entry.async_on_unload(bridge.async_add_listener(entry.runtime_data.notify))
    entry.async_on_unload(entry.runtime_data.stop_notifications)
    entry.runtime_data.notify()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    schedule_sync(entry.runtime_data)
    for bridge in bridges.values():
        entry.async_on_unload(
            bridge.async_add_listener(lambda: schedule_sync(entry.runtime_data))
        )
        entry.async_create_background_task(hass, bridge.watch(), "Bluadio events")
    return True


async def async_unload_entry(hass, entry):
    runtime = entry.runtime_data
    runtime.closed = True
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        runtime.closed = False
        return False
    await runtime.close()
    return True


async def revoke(client):
    try:
        await client.request("DELETE", "session")
    except BridgeError:
        logging.getLogger(__name__).warning(
            "Session revocation unconfirmed. Run bluadio revoke locally"
        )


async def async_remove_entry(hass, entry):
    await asyncio.gather(
        *(revoke(c) for c in clients(hass, entry).values()),
        return_exceptions=True,
    )
