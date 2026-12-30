"""Write ownership before network I/O. An unknown outcome never permits failover."""

import asyncio
from collections import defaultdict
from copy import deepcopy
from uuid import uuid4

from homeassistant.components import persistent_notification
from homeassistant.helpers.storage import Store

from .api import BridgeError
from .const import DOMAIN


class Sessions:
    def __init__(self, hass, entry, bridges):
        self.hass = hass
        self.entry = entry
        self.bridges = bridges
        self.store = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True, atomic_writes=True
        )
        self.locks = defaultdict(asyncio.Lock)
        self.writer = asyncio.Lock()
        self.renewals = {}
        self.uncertain = set()
        self.syncing = set()
        self.closed = False
        self.notified = None
        self.expiration = None

    def candidates(self):
        now = self.hass.loop.time()
        return {
            f"{bid}/{c['scan_id']}/{c['candidate_id']}": (bid, c)
            for bid, b in self.bridges.items()
            if b.last_update_success
            for c in b.data["candidates"]
            if c["capability"] == "a2dp_sink"
            and b.observed_at + c["expires_in_s"] > now
        }

    def stop_notifications(self):
        if self.expiration:
            self.expiration.cancel()
        persistent_notification.async_dismiss(self.hass, DOMAIN)

    def notify(self):
        registered = {s["device_key"] for s in self.entry.data["speakers"].values()}
        if self.expiration:
            self.expiration.cancel()
        candidates = self.candidates().values()
        if candidates:
            deadline = min(
                self.bridges[bid].observed_at + c["expires_in_s"]
                for bid, c in candidates
            )
            self.expiration = self.hass.loop.call_at(deadline, self.notify)
        fresh = (
            {c["device_key"] for _, c in candidates} - registered - self.ignored.keys()
        )
        if fresh == self.notified:
            return
        self.notified = fresh
        if fresh:
            message = (
                f"스피커 {len(fresh)}개를 발견했습니다. Bluadio 구성에서 페어링 승인을 여세요."
                if self.hass.config.language == "ko"
                else f"Found {len(fresh)} speakers. Open Bluadio configuration and select Approve pairing."
            )
            persistent_notification.async_create(
                self.hass, message, title="Bluadio", notification_id=DOMAIN
            )
        else:
            persistent_notification.async_dismiss(self.hass, DOMAIN)

    async def load(self):
        self.data = await self.store.async_load() or {
            "generations": {},
            "owners": {},
            "pending": {},
        }
        self.ignored = self.data.setdefault("ignored", {})
        self.levels = self.data.setdefault("levels", {})
        self.updates = self.data.setdefault("updates", {})
        self.owners = self.data["owners"]
        for owner in self.owners.values():
            owner.setdefault("accepted", True)
        self.uncertain.update(self.owners)
        await self.cleanup()
        for key in list(self.data["pending"]):
            try:
                await self.recover_pair(key)
            except BridgeError:
                continue

    async def recover_pair(self, key):
        """Resolve only the previously authorized job. Never reissue it."""
        pending = self.data["pending"][key]
        if owner := self.owners.get(key):
            if (
                owner["purpose"] != "pair"
                or owner["bridge_id"] != pending["bridge_id"]
                or owner["speaker_id"] != pending["speaker_id"]
                or owner["lease_id"] != pending.get("lease_id")
            ):
                raise BridgeError("Finish the other session before recovering pairing.")
            await self.release(key)
        sid = pending["speaker_id"]
        bid = pending["bridge_id"]
        client = self.bridges[bid].client
        if pending.get("submitted") and not pending.get("route_id"):
            if not pending.get("job_id"):
                lookup = await client.lookup(pending["request_id"])
                if not lookup.get("job_id"):
                    if lookup.get("status") in ("failed", "cancelled"):
                        del self.data["pending"][key]
                        await self.save()
                        return
                    raise BridgeError("Pairing result is unknown.")
                pending["job_id"] = lookup["job_id"]
            job = await client.request("GET", "pairings/" + pending["job_id"])
            if job["status"] == "succeeded" and job["speaker_id"] == sid:
                pending["route_id"] = job["route_id"]
            elif job["status"] not in ("failed", "cancelled"):
                raise BridgeError("Pairing is unresolved.")
        if pending.get("cancelled") and pending.get("route_id"):
            await client.request("DELETE", "speakers/" + sid, route=pending["route_id"])
        elif pending.get("route_id"):
            speakers = dict(self.entry.data["speakers"])
            speaker = speakers.get(
                sid,
                {
                    "name": pending["name"],
                    "device_key": key,
                    "revision": 1,
                    "routes": {},
                },
            )
            if (
                speaker.get("deleting")
                or speaker["device_key"] != key
                or speaker["routes"].get(bid, pending["route_id"])
                != pending["route_id"]
            ):
                raise BridgeError("Check registered routes.")
            first = sid not in speakers
            speakers[sid] = dict(
                speaker, routes={**speaker["routes"], bid: pending["route_id"]}
            )
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, "speakers": speakers}
            )
            if first and hasattr(self, "add"):
                self.add(sid)
        del self.data["pending"][key]
        await self.save()

    async def save(self):
        async with self.writer:
            await self.store.async_save(deepcopy(self.data))

    def client(self, owner):
        return self.bridges[owner["bridge_id"]].client

    async def cleanup(self):
        async def release_one(key):
            try:
                async with self.locks[key]:
                    await self.release(key)
            except BridgeError:
                self.uncertain.add(key)

        await asyncio.gather(*(release_one(key) for key in list(self.owners)))

    async def release(self, key):
        if not (owner := self.owners.get(key)):
            return
        self.uncertain.add(key)
        if task := self.renewals.pop(key, None):
            task.cancel()
        result = await self.client(owner).request(
            "DELETE",
            "leases/" + owner["lease_id"],
            params={"device_key": key, "generation": str(owner["generation"])},
        )
        if result and result.get("status") == "draining":
            result = await self.client(owner).request(
                "GET", "leases/" + owner["lease_id"]
            )
        if (
            not self.confirmed(owner, result)
            or result.get("status") != "released"
            or result.get("termination_confirmed") is not True
        ):
            raise BridgeError(
                "Output termination is unconfirmed. Restore the previous bridge."
            )
        await self.forget(key, owner)

    async def forget(self, key, owner):
        if self.owners.get(key) is not owner:
            return
        if task := self.renewals.pop(key, None):
            task.cancel()
        del self.owners[key]
        await self.save()
        self.uncertain.discard(key)

    async def reconcile(self, key):
        """Only accept a positive release from the current bridge."""
        owner = self.owners.get(key)
        if not owner or owner["purpose"] != "playback" or not owner.get("accepted"):
            return
        bridge = self.bridges[owner["bridge_id"]]
        if not bridge.last_update_success or any(
            l["lease_id"] == owner["lease_id"] for l in bridge.data["leases"]
        ):
            return
        result = await self.client(owner).request("GET", "leases/" + owner["lease_id"])
        if (
            self.confirmed(owner, result)
            and result.get("status") == "released"
            and result.get("termination_confirmed") is True
        ):
            await self.forget(key, owner)

    @staticmethod
    def confirmed(owner, result):
        # A cancellation that reached the bridge before creation has no route.
        required = ("lease_id", "bridge_id", "generation", "device_key")
        optional = ("speaker_id", "adapter_id", "route_id", "purpose", "controller_id")
        return (
            bool(result)
            and all(result.get(k) == owner[k] for k in required)
            and all(result[k] == owner.get(k) for k in optional if k in result)
            and (not owner.get("accepted") or Sessions.matches(owner, result))
        )

    @staticmethod
    def matches(owner, result):
        return bool(result) and all(
            result.get(k) == owner[k]
            for k in (
                "lease_id",
                "device_key",
                "generation",
                "bridge_id",
                "speaker_id",
                "adapter_id",
            )
        )

    async def renew(self, key, owner):
        try:
            while self.owners.get(key) is owner:
                await asyncio.sleep(5)
                path = "leases/" + owner["lease_id"]
                result = await self.client(owner).request(
                    "PUT",
                    path,
                    {
                        k: owner[k]
                        for k in ("controller_id", "device_key", "generation")
                    },
                )
                if not self.matches(owner, result) or result.get("status") != "active":
                    break
        except BridgeError:
            pass
        if self.owners.get(key) is owner:
            self.uncertain.add(key)
            async with self.locks[key]:
                if self.owners.get(key) is owner:
                    self.renewals.pop(key, None)
                    try:
                        await self.release(key)
                    except BridgeError:
                        pass

    async def acquire(self, key, speaker_id, bridge_id, adapter_id, route=None):
        if self.closed or key in self.owners:
            raise BridgeError("Stop the previous session first.")
        generation = self.data["generations"].get(key, 0) + 1
        self.data["generations"][key] = generation
        owner = {
            "controller_id": self.entry.data["controller_id"],
            "bridge_id": bridge_id,
            "adapter_id": adapter_id,
            "device_key": key,
            "speaker_id": speaker_id,
            "generation": generation,
            "lease_id": str(uuid4()),
            "request_id": str(uuid4()),
            "purpose": "playback" if route else "pair",
        }
        if route:
            owner["route_id"] = route
        else:
            self.data["pending"][key]["lease_id"] = owner["lease_id"]
        self.owners[key] = owner
        owner["accepted"] = False
        self.uncertain.add(key)
        await self.save()
        result = await self.client(owner).request(
            "POST", "leases", {k: v for k, v in owner.items() if k != "accepted"}
        )
        if (
            not self.matches(owner, result)
            or result.get("status") != "active"
            or result.get("purpose") != owner["purpose"]
            or result.get("route_id") != route
            or self.closed
        ):
            raise BridgeError("Lease was not confirmed. Stop before trying again.")
        owner["accepted"] = True
        await self.save()
        self.uncertain.discard(key)
        self.renewals[key] = self.entry.async_create_background_task(
            self.hass, self.renew(key, owner), "Bluadio lease"
        )
        return owner

    async def switch(self, old_key, lease_id, target_id):
        target = self.entry.data["speakers"].get(target_id)
        if not target or target["device_key"] == old_key:
            raise BridgeError("Select another speaker.")
        key = target["device_key"]
        first, second = sorted((key, old_key))
        async with self.locks[first], self.locks[second]:
            owner = self.owners.get(old_key)
            if (
                not owner
                or owner["lease_id"] != lease_id
                or key in self.owners
                or key in self.data["pending"]
                or self.entry.data["speakers"].get(target_id) != target
                or target.get("deleting")
            ):
                raise BridgeError("Output changed. Select the speakers again.")
            bid = owner["bridge_id"]
            bridge = self.bridges[bid]
            await bridge.async_refresh()
            route = target["routes"].get(bid)
            if (
                not route
                or not bridge.last_update_success
                or bridge.data["maintenance"]
                or target.get("fixed") not in (None, bid)
                or not any(
                    s["speaker_id"] == target_id
                    and s["device_key"] == key
                    and s["route_id"] == route
                    and s["adapter_id"] == owner["adapter_id"]
                    and s["bond_state"] == "paired"
                    for s in bridge.data["speakers"]
                )
            ):
                raise BridgeError("Check the target route.")
            await self.command(
                old_key, "switch_to", {"expected_active_id": owner["speaker_id"]}
            )
            await self.release(old_key)
            await self.acquire(key, target_id, bid, owner["adapter_id"], route)
            await self.command(key, "connect", {})
            await bridge.async_refresh()

    async def command(self, key, command, args):
        owner = self.owners[key]
        if self.closed or key in self.uncertain or owner["purpose"] != "playback":
            raise BridgeError("Restore the previous bridge and stop the session.")
        owner["command_seq"] = owner.get("command_seq", 0) + 1
        owner["command_id"] = str(uuid4())
        await self.save()
        body = {k: owner[k] for k in ("command_seq", "lease_id", "generation")}
        body.update(request_id=owner["command_id"], command=command, args=args)
        client = self.client(owner)
        try:
            response = await client.request(
                "POST", f"speakers/{owner['speaker_id']}/commands", body
            )
            if not response or response.get("request_id") != owner["command_id"]:
                raise BridgeError("Command receipt is unknown.")
        except asyncio.CancelledError:
            self.uncertain.add(key)
            raise
        except BridgeError:
            self.uncertain.add(key)
            result = await client.lookup(owner["command_id"])
            if (
                result.get("lease_id") != owner["lease_id"]
                or result.get("status") != "succeeded"
            ):
                raise BridgeError(
                    "Command outcome unknown. Stop before trying again."
                ) from None
            self.uncertain.discard(key)
