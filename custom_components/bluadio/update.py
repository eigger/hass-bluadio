"""Offer compatible service releases only on explicitly authorized hosts."""

from uuid import uuid4

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BridgeError
from .const import DOMAIN


def eligible(bridge):
    return (
        bridge.last_update_success
        and bridge.data.get("deployment") == "standalone"
        and "self_update" in bridge.data.get("capabilities", [])
    )


async def async_setup_entry(hass, entry, async_add_entities):
    added = set()

    def discover():
        for bid, b in entry.runtime_data.bridges.items():
            if (
                bid not in added
                and "update" in entry.data.get("scopes", {}).get(bid, [])
                and eligible(b)
            ):
                added.add(bid)
                async_add_entities([Service(b, entry.runtime_data)])

    for bridge in entry.runtime_data.bridges.values():
        entry.async_on_unload(bridge.async_add_listener(discover))
    discover()


class Service(CoordinatorEntity, UpdateEntity):
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, bridge, sessions):
        super().__init__(bridge)
        self.sessions = sessions
        self._attr_unique_id = bridge.bridge_id
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, bridge.bridge_id)})
        self.installing = False

    @property
    def available(self):
        return eligible(self.coordinator)

    @property
    def installed_version(self):
        return self.coordinator.data.get("service_version")

    @property
    def latest_version(self):
        status = self.coordinator.data.get("update") or {}
        if 1 in status.get("supported_api_majors", []):
            return status.get("latest_version")
        return None

    @property
    def supported_features(self):
        return (
            UpdateEntityFeature.INSTALL
            if self.latest_version
            else UpdateEntityFeature(0)
        )

    async def async_install(self, version, backup, **kwargs):
        b = self.coordinator
        if (
            not self.available
            or not self.latest_version
            or version not in (None, self.latest_version)
            or self.installing
            or b.data["maintenance"]
            or b.data["leases"]
            or self.sessions.owners
            or b.data["update"].get("status") != "idle"
        ):
            raise BridgeError("Stop playback and check update compatibility.")
        self.installing = True
        try:
            previous = self.sessions.updates.get(b.bridge_id)
            if previous:
                result = await b.client.lookup(previous)
                if result.get("status") in ("failed", "cancelled", "succeeded"):
                    del self.sessions.updates[b.bridge_id]
                    await self.sessions.save()
                await b.async_refresh()
                raise BridgeError("Review the previous update before installing.")
            request_id = str(uuid4())
            self.sessions.updates[b.bridge_id] = request_id
            await self.sessions.save()
            await b.client.request(
                "POST",
                "update",
                {"version": self.latest_version, "request_id": request_id},
            )
            await b.async_refresh()
        finally:
            self.installing = False
