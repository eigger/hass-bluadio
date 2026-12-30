"""Write ownership before network I/O. An unknown outcome never permits failover."""

import asyncio
import time
from collections import defaultdict
from copy import deepcopy
from uuid import uuid4

from homeassistant.components import persistent_notification
from homeassistant.exceptions import ConfigEntryError, UnsupportedStorageVersionError
from homeassistant.helpers.storage import Store

from .api import BridgeError
from .const import DOMAIN


def newer_records():
    return ConfigEntryError(
        "Saved records come from a newer Bluadio version. "
        "Update Bluadio or restore a matching backup.",
        translation_domain=DOMAIN,
        translation_key="newer_records",
    )


class Records(Store):
    """Generations, ownership and pairing jobs. Losing them must stay safe."""

    def __init__(self, hass, key):
        super().__init__(
            hass, 1, key, private=True, atomic_writes=True, minor_version=2
        )

    async def _async_migrate_func(self, major, minor, data):
        # HA rejects newer major versions but rewrites newer minor versions.
        if major == self.version and minor > self.minor_version:
            raise newer_records()
        if minor < 2:
            for owner in data["owners"].values():
                # The service may never have seen a lease saved before its request.
                owner.setdefault("accepted", False)
            for key, pending in data["pending"].items():
                # Early builds did not record these. Assume the job was sent, so
                # recovery asks the service instead of dropping a real route.
                pending.setdefault("submitted", True)
                owner = data["owners"].get(key, {})
                if owner.get("purpose") == "pair":
                    pending.setdefault("lease_id", owner["lease_id"])
        return data


class Sessions:
    renew_interval = 5
    renew_timeout = 3
    renew_retry = 1
    lease_time = 15  # The service ends a lease this long after the last renewal.
    confirm_timeout = 10  # The service allows 8 seconds for a disconnect.
    close_timeout = 15

    def __init__(self, hass, entry, bridges):
        self.hass = hass
        self.entry = entry
        self.bridges = bridges
        self.store = Records(hass, f"{DOMAIN}.{entry.entry_id}")
        self.locks = defaultdict(asyncio.Lock)
        self.writer = asyncio.Lock()
        self.renewals = {}
        self.uncertain = set()
        self.syncing = set()
        self.unchecked = set(bridges)
        self.seen = set()
        self.closed = False
        self.retired = False
        self.notified = None
        self.expiration = None

    def candidates(self):
        """Return one entry per device and adapter, taken from the latest scan.

        The keys stay the same across scans, so a choice made in an open form
        survives the next one. Devices that do not announce their profile
        before pairing are "unknown". The service checks them while pairing.
        """
        now = self.hass.loop.time()
        found = {}
        for bid, b in self.bridges.items():
            if not b.last_update_success:
                continue
            for c in b.data["candidates"]:
                if (
                    c["capability"] not in ("a2dp_sink", "unknown")
                    or b.observed_at + c["expires_in_s"] <= now
                ):
                    continue
                key = f"{bid}/{c['adapter_id']}/{c['device_key']}"
                old = found.get(key, (bid, c))[1]
                latest = max(c, old, key=lambda i: i["expires_in_s"])
                if "a2dp_sink" in (c["capability"], old["capability"]):
                    latest = dict(latest, capability="a2dp_sink")
                found[key] = bid, latest
        return found

    def stop_notifications(self):
        if self.expiration:
            self.expiration.cancel()
        persistent_notification.async_dismiss(self.hass, DOMAIN)

    def notify(self):
        registered = {s["device_key"] for s in self.entry.data["speakers"].values()}
        if self.expiration:
            self.expiration.cancel()
        # Announce confirmed speakers only. Other audio devices nearby, such as
        # televisions and headsets, are listed when approving a pairing.
        candidates = [
            (bid, c)
            for bid, c in self.candidates().values()
            if c["capability"] == "a2dp_sink"
        ]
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
        try:
            self.data = await self.store.async_load()
        except UnsupportedStorageVersionError as err:
            raise newer_records() from err
        lost = self.data is None
        if lost:
            self.data = {"generations": {}, "owners": {}, "pending": {}}
        self.ignored = self.data.setdefault("ignored", {})
        self.levels = self.data.setdefault("levels", {})
        self.updates = self.data.setdefault("updates", {})
        self.owners = self.data["owners"]
        self.uncertain.update(self.owners)
        self.seen.update(o["lease_id"] for o in self.owners.values())
        # Without records, a proxy that has not answered yet may still be playing.
        held = self.bridges if lost else self.data.get("held", [])
        self.data["held"] = sorted(set(held) & self.bridges.keys())
        if self.adopt() or lost:
            await self.save()
        # An unreachable bridge keeps its records until a refresh succeeds.
        await self.cleanup(k for k, o in self.owners.items() if self.online(o))
        for key, pending in list(self.data["pending"].items()):
            if self.online(pending):
                await self.settle(key)

    def adopt(self):
        """Take over our leases that the records do not mention.

        Each bridge is checked after its first successful refresh, and again only
        while another session occupies the device. A lease handled once by this
        runtime is never adopted again, because the snapshot may be outdated.
        Return True if the records changed.
        """
        before = (len(self.owners), len(self.data["held"]))
        text = (
            "controller_id",
            "bridge_id",
            "adapter_id",
            "device_key",
            "speaker_id",
            "lease_id",
            "purpose",
        )
        for bid in list(self.unchecked):
            bridge = self.bridges[bid]
            if not bridge.last_update_success:
                continue
            blocked = False
            for lease in bridge.data["leases"]:
                if (
                    not isinstance(lease, dict)
                    or not all(isinstance(lease.get(k), str) for k in text)
                    or type(lease.get("generation")) is not int
                    or lease["controller_id"] != self.entry.data["controller_id"]
                    or lease["bridge_id"] != bid
                    or lease["lease_id"] in self.seen
                ):
                    continue
                key = lease["device_key"]
                if key in self.owners or key in self.data["pending"]:
                    blocked = True  # Check again once that session has ended.
                    continue
                self.seen.add(lease["lease_id"])
                self.owners[key] = {
                    k: lease[k] for k in (*text, "generation", "route_id") if k in lease
                }
                self.owners[key]["accepted"] = True
                self.uncertain.add(key)
            if not blocked:
                self.unchecked.discard(bid)
                if bid in self.data["held"]:
                    self.data["held"].remove(bid)
        return before != (len(self.owners), len(self.data["held"]))

    def check_held(self, speaker_id):
        speaker = self.entry.data["speakers"].get(speaker_id, {})
        if any(bid in self.data["held"] for bid in speaker.get("routes", {})):
            raise BridgeError.translated("records_lost")

    def online(self, record):
        bridge = self.bridges.get(record["bridge_id"])
        return bool(bridge and bridge.last_update_success)

    async def settle(self, key):
        """Resolve an interrupted pairing or a session that is no longer renewed.

        Return True if this call resolved it. Another task may have done so.
        """
        async with self.locks[key]:
            try:
                if key in self.data["pending"]:
                    await self.recover_pair(key)
                elif not self.closed and self.abandoned(key):
                    await self.release(key)
                else:
                    return False
            except BridgeError:
                return False
            return True

    def abandoned(self, key):
        """An uncertain command keeps renewing and playing. Leave that to Stop."""
        return key in self.owners and key not in self.renewals

    def check_open(self):
        if self.closed:
            raise BridgeError("Bluadio is reloading. Try again afterwards.")

    async def recover_pair(self, key):
        """Resolve only the previously authorized job. Never reissue it.

        Called under the device lock. Every write follows a check that this
        runtime is still current, because a reload may have replaced it.
        """
        self.check_open()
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
            self.check_open()
        sid = pending["speaker_id"]
        bid = pending["bridge_id"]
        client = self.bridges[bid].client
        if pending.get("submitted") and not pending.get("route_id"):
            if not pending.get("job_id"):
                try:
                    lookup = await client.lookup(pending["request_id"])
                except BridgeError as err:
                    if err.status != 404:
                        raise
                    # The lease is confirmed released, so a late request is
                    # rejected too. An unrecorded one never ran and never will.
                    lookup = {"status": "failed"}
                self.check_open()
                if not lookup.get("job_id"):
                    if lookup.get("status") in ("failed", "cancelled"):
                        del self.data["pending"][key]
                        await self.save()
                        return
                    raise BridgeError("Pairing result is unknown.")
                pending["job_id"] = lookup["job_id"]
            job = await client.request("GET", "pairings/" + pending["job_id"])
            self.check_open()
            # A restarted service reports unknown. It stores the route together
            # with the success, so an unknown job has no route to register.
            if job["status"] == "succeeded" and job["speaker_id"] == sid:
                pending["route_id"] = job["route_id"]
            elif job["status"] not in ("failed", "cancelled", "unknown"):
                raise BridgeError("Pairing is unresolved.")
        if pending.get("cancelled") and pending.get("route_id"):
            await client.request("DELETE", "speakers/" + sid, route=pending["route_id"])
            self.check_open()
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
            if self.retired:
                raise BridgeError("Bluadio was reloaded. Try again.")
            await self.store.async_save(deepcopy(self.data))

    def client(self, owner):
        return self.bridges[owner["bridge_id"]].client

    async def close(self):
        """Let running operations settle, then forbid writes from this runtime."""
        self.closed = True
        busy = [key for key, lock in self.locks.items() if lock.locked()]
        try:
            async with asyncio.timeout(self.close_timeout):
                await self.cleanup({*self.owners, *busy})
        except TimeoutError:
            pass  # The next load resolves the saved records.
        # Keep the last user intent, such as a cancellation, across the reload.
        await self.save()
        self.retired = True

    async def cleanup(self, keys):
        async def release_one(key):
            try:
                async with self.locks[key]:
                    await self.release(key)
            except BridgeError:
                self.uncertain.add(key)

        await asyncio.gather(*(release_one(key) for key in list(keys)))

    async def release(self, key, *, wait=False):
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
            try:
                async with asyncio.timeout(self.confirm_timeout):
                    delay = 0
                    while True:
                        await asyncio.sleep(delay)
                        result = await self.client(owner).request(
                            "GET", "leases/" + owner["lease_id"]
                        )
                        if not wait or not result or result.get("status") != "draining":
                            break
                        delay = min(max(delay * 2, 0.1), 1)
            except TimeoutError:
                raise BridgeError.translated("switch_timeout") from None
        if (
            not self.confirmed(owner, result)
            or result.get("status") != "released"
            or result.get("termination_confirmed") is not True
        ):
            raise BridgeError.translated("termination")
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

    async def renew(self, key, owner, until):
        """Extend the lease. One late or lost reply must not end the playback.

        The lease outlives a few failed attempts, counted from the last request
        that is known to have arrived. Renewing twice is safe. A clear refusal or
        the end of the lease goes to release, never to a new lease.
        """
        path = "leases/" + owner["lease_id"]
        body = {k: owner[k] for k in ("controller_id", "device_key", "generation")}
        clock = self.hass.loop.time
        delay = self.renew_interval
        while self.owners.get(key) is owner:
            await asyncio.sleep(delay)
            start = clock()
            if start >= until:
                break
            try:
                async with asyncio.timeout(min(self.renew_timeout, until - start)):
                    result = await self.client(owner).request("PUT", path, body)
            except (BridgeError, TimeoutError) as err:
                status = getattr(err, "status", None)
                if status and status < 500:
                    break
                delay = self.renew_retry
                continue
            if not self.matches(owner, result) or result.get("status") != "active":
                break
            until = start + self.lease_time
            delay = self.renew_interval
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
            raise BridgeError.translated("stop_first")
        self.check_held(speaker_id)
        # Services reject any generation they have already seen. The clock keeps
        # numbers rising even after records are lost or restored from a backup.
        generation = max(self.data["generations"].get(key, 0) + 1, int(time.time()))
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
        self.seen.add(owner["lease_id"])
        owner["accepted"] = False
        self.uncertain.add(key)
        await self.save()
        until = self.hass.loop.time() + self.lease_time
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
            raise BridgeError.translated("lease")
        owner["accepted"] = True
        await self.save()
        self.uncertain.discard(key)
        self.renewals[key] = self.entry.async_create_background_task(
            self.hass, self.renew(key, owner, until), "Bluadio lease"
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
            self.check_held(target_id)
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
            await self.release(old_key, wait=True)
            await self.acquire(key, target_id, bid, owner["adapter_id"], route)
            await self.command(key, "connect", {})
            await bridge.async_refresh()

    async def command(self, key, command, args):
        owner = self.owners[key]
        if self.closed or key in self.uncertain or owner["purpose"] != "playback":
            raise BridgeError.translated("restore")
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
            try:
                result = await client.lookup(owner["command_id"])
            except BridgeError:
                raise BridgeError.translated("unknown_command") from None
            if (
                not result
                or result.get("kind") != "command"
                or result.get("lease_id") != owner["lease_id"]
                or result.get("status") != "succeeded"
            ):
                raise BridgeError.translated("unknown_command") from None
            self.uncertain.discard(key)
