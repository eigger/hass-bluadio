"""Isolate each bridge's availability and event cursor."""

import asyncio
import logging
from datetime import timedelta

import aiohttp
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import BridgeError

_LOGGER = logging.getLogger(__name__)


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
        self.client = client
        self.bridge_id = bridge_id
        self.update_stale = False
        self.last_offer = None  # The newest release the service last confirmed.
        # The last confirmed check when a requested check got no answer.
        self.lost_check = False

    async def _async_update_data(self):
        try:
            started = self.hass.loop.time()
            state = await self.client.state(self.bridge_id)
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
