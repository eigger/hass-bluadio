"""Isolate each bridge's availability and event cursor."""

import asyncio
import logging
from datetime import timedelta
from ipaddress import ip_address

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from yarl import URL

from .api import BridgeError, Client
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
FOUND = f"{DOMAIN}_found"  # The last announced addresses, by bridge ID.
# A proxy also announces its container networks, so leave room for the real one.
MAX_FOUND = 16
PROBE_TIMEOUT = 5  # For all announced addresses together.


def is_ip(host):
    try:
        ip_address(host or "")
    except ValueError:
        return False
    return True


def remember(hass, bridge_id, info):
    """Keep where a proxy says it is. An announcement proves nothing.

    The address is only tried, and verified, once the registered one fails.
    Home Assistant does not repeat an unchanged announcement, so this includes
    proxies that are not registered yet.
    """
    hosts = dict.fromkeys(
        str(h) for h in (info.host, *getattr(info, "ip_addresses", ()))
    )
    found = [
        str(URL.build(scheme="https", host=h, port=info.port))
        for h in hosts
        if is_ip(h)
    ][:MAX_FOUND]
    hass.data.setdefault(FOUND, {})[bridge_id] = found


def check_address(hass, entry, bridge_id):
    """Look at a registered proxy now instead of at the next poll."""
    if entry.state is not ConfigEntryState.LOADED:
        return
    bridge = entry.runtime_data.bridges.get(bridge_id)
    found = hass.data.get(FOUND, {}).get(bridge_id, ())
    if bridge and any(address + "/v1/" != bridge.client.base for address in found):
        entry.async_create_background_task(
            hass, bridge.async_refresh(), "Bluadio address check"
        )


def changed(cursor, event):
    """Duplicates are harmless. Any advance, gap or restart needs authoritative state."""
    return event["epoch"] != cursor["epoch"] or event["seq"] > cursor["seq"]


class Bridge(DataUpdateCoordinator):
    def __init__(self, hass, entry, bridge_id, client):
        super().__init__(
            hass,
            _LOGGER,
            name="Bluadio",
            config_entry=entry,
            update_interval=timedelta(seconds=30),
        )
        self.enrolled_scopes = entry.data.get("scopes", {}).get(bridge_id, [])
        self.can_update = "update" in self.enrolled_scopes
        self.observed_at = 0.0
        self.state_latency_ms = None
        self.client = client
        self.bridge_id = bridge_id
        self.update_stale = False
        self.last_offer = None  # The newest release the service last confirmed.
        # The last confirmed check when a requested check got no answer.
        self.lost_check = False

    async def _async_update_data(self):
        try:
            started = self.hass.loop.time()
            config = self.config_entry.data["bridges"].get(self.bridge_id)
            try:
                state = await self.client.state(self.bridge_id)
            except BridgeError as err:
                # A proxy that answered with an HTTP status has not moved.
                if err.status is not None:
                    raise
                if not (state := await self.relocate(config)):
                    raise
            self.state_latency_ms = round((self.hass.loop.time() - started) * 1000)
            self.observed_at = started
            # Services since 0.3.1 let every registered controller update them.
            self.can_update = "update" in (state.get("scopes") or self.enrolled_scopes)
            if state.get("deployment") == "standalone" and "self_update" in state.get(
                "capabilities", []
            ):
                try:
                    state = {
                        **state,
                        "update": await self.client.request("GET", "update"),
                    }
                    self.update_stale = False
                    if offer := state["update"].get("latest_version"):
                        self.last_offer = offer
                except BridgeError:
                    self.update_stale = True
                    if self.data and self.data.get("update"):
                        state = {**state, "update": self.data["update"]}
            return state
        except BridgeError as err:
            raise UpdateFailed(str(err)) from err

    async def relocate(self, config):
        """Find the proxy at an announced address and return its state.

        `config` is the registration from before the registered address failed.
        The pinned certificate is checked before the token is sent, and the
        reply must carry the same bridge ID. A registered host name stays as it is,
        because the user's name service already follows the proxy.
        """
        client = self.client
        old = client.base
        # After Reconfigure this client is outdated. The reload replaces it.
        if (
            not config
            or config["address"] + "/v1/" != old
            or not is_ip(URL(old).host)
            or not (found := await self.probe(config))
        ):
            return None
        address, state = found
        bridges = self.config_entry.data["bridges"]
        # Registered again or removed meanwhile.
        if bridges.get(self.bridge_id) != config or client.base != old:
            return None
        # Everything on this bridge shares the client and uses the new address.
        client.base = address + "/v1/"
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **self.config_entry.data,
                "bridges": {**bridges, self.bridge_id: {**config, "address": address}},
            },
        )
        _LOGGER.info("Proxy %s moved to a new address", self.bridge_id[:8])
        return state

    async def probe(self, config):
        """Try all announced addresses at once. Return the first verified one."""

        async def check(address):
            client = Client(self.client.session, **{**config, "address": address})
            return address, await client.state(self.bridge_id)

        tasks = [
            asyncio.create_task(check(address))
            for address in self.hass.data.get(FOUND, {}).get(self.bridge_id, ())
            if address != config["address"]
        ]
        try:
            async with asyncio.timeout(PROBE_TIMEOUT):
                for task in asyncio.as_completed(tasks):
                    try:
                        return await task
                    except BridgeError:
                        continue
        except TimeoutError:
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return None

    async def check_release(self):
        """Ask the service to look for a release now. It allows itself 30 seconds."""
        before = self.data["update"].get("checked_at")
        try:
            await self.client.request("POST", "update/check", {}, timeout=40)
            self.lost_check = False
        except BridgeError:
            self.lost_check = before
        await self.async_refresh()

    @property
    def check_status(self):
        report = self.data.get("update") or {}
        if self.update_stale:
            return "failed"
        if "checked_at" not in report:
            return "unknown"  # Services up to 0.5.0 do not report it.
        checked = report["checked_at"]
        if report.get("check_error") or (
            self.lost_check is not False and self.lost_check == checked
        ):
            return "failed"
        return "ok" if checked else "not_checked"

    async def watch(self):
        delay = 1
        while True:
            try:
                async for event in self.client.events():
                    if (
                        self.last_update_success
                        and event["type"] != "snapshot"
                        and (
                            event["epoch"] != self.data["epoch"]
                            or event["seq"] > self.data["seq"] + 1
                        )
                    ):
                        await self.async_refresh()
                        break
                    if not self.last_update_success or changed(self.data, event):
                        await self.async_refresh()
                    delay = 1
            except (
                aiohttp.ClientError,
                ValueError,
                TypeError,
                KeyError,
                OSError,
                TimeoutError,
                BridgeError,
            ):
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
