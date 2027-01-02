"""Write ownership before network I/O. An unknown outcome never permits failover."""

import asyncio
import math
import time
from collections import defaultdict
from copy import deepcopy
from uuid import uuid4

from homeassistant.exceptions import ConfigEntryError, UnsupportedStorageVersionError
from homeassistant.helpers.storage import Store

from .api import BridgeError
from .const import DOMAIN
from .registry import (
    DEVICE_MEMBERS,
    PROXY,
    SPEAKER,
    link,
    mark_deleted,
    proxy_choice,
    proxy_name,
)

DEVICE_CLEANUP_INTERVAL = 15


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
        self.lease_deadlines = {}  # Runtime-only confirmations, scoped to owner identity.
        self.playlists = {}  # Runtime only. Never persist media URLs.
        self.players = {}
        self.error_listeners = {}
        self.adders = {SPEAKER: [], PROXY: []}  # Sensor platforms, by device kind.
        self.uncertain = set()
        self.syncing = set()
        self.removing = set()  # Proxies being removed. Nothing may start there.
        self.unchecked = set(bridges)
        self.seen = set()
        self.device_removal_tasks = set()
        self.device_disable_tasks = set()
        self.closed = False
        self.retired = False

    def restart_device_stream(self, bridge_id):
        """Reopen the stream to obtain an authoritative post-registration snapshot."""
        if self.closed:
            return
        if task := self.device_stream_tasks.get(bridge_id):
            task.cancel()
        stream = self.device_streams[bridge_id]
        stream.invalidate()
        self.device_stream_tasks[bridge_id] = self.entry.async_create_background_task(
            self.hass, stream.watch(), "Bluadio device events"
        )

    def device_changed(self):
        """Notify device entities and discovery after a confirmed state change."""
        if audio := getattr(self, "audio_input", None):
            audio.device_changed()
        if volume_sync := getattr(self, "volume_sync", None):
            volume_sync.schedule()
        for callback in tuple(self.device_callbacks):
            callback()
        self.schedule_device_cleanup()

    def schedule_device_cleanup(self):
        if self.closed:
            return
        for key in tuple(self.data.get("device_disable", {})):
            if key not in self.device_disable_tasks:
                self.device_disable_tasks.add(key)
                self.entry.async_create_background_task(
                    self.hass,
                    self.process_device_disable(key),
                    "Bluadio device cleanup",
                )
        for key in tuple(self.data.get("device_removals", {})):
            if key not in self.device_removal_tasks:
                self.device_removal_tasks.add(key)
                self.entry.async_create_background_task(
                    self.hass,
                    self.process_device_removal(key, notify=True),
                    "Bluadio device removal",
                )

    async def watch_device_cleanup(self):
        """Periodically look up uncertain outcomes; never replay a sent request."""
        while not self.closed:
            self.schedule_device_cleanup()
            for key in tuple(self.data.get("device_actions", {})):
                if self.closed:
                    return
                try:
                    await self.device_registrations.check_connection_action(key)
                except BridgeError:
                    continue
            await asyncio.sleep(DEVICE_CLEANUP_INTERVAL)

    async def process_device_disable(self, key):
        try:
            await self.device_registrations.process_disable(key)
        except BridgeError:
            pass
        finally:
            self.device_disable_tasks.discard(key)

    async def process_device_removal(self, key, *, notify=False):
        operation = self.data.get("device_removals", {}).get(key, {})
        try:
            if await self.device_registrations.process_remove(key):
                from homeassistant.helpers import device_registry as dr
                from homeassistant.helpers import entity_registry as er

                registry = er.async_get(self.hass)
                for platform, suffix in DEVICE_MEMBERS:
                    entity_id = registry.async_get_entity_id(
                        platform, DOMAIN, key + suffix
                    )
                    if (
                        entity_id
                        and registry.async_get(entity_id).config_entry_id
                        == self.entry.entry_id
                    ):
                        registry.async_remove(entity_id)
                devices = dr.async_get(self.hass)
                device = devices.async_get_device_by_identifier(
                    (DOMAIN, "bluetooth:" + key), self.entry.entry_id
                )
                if (
                    device
                    and device.identifiers == {(DOMAIN, "bluetooth:" + key)}
                    and device.config_entries == {self.entry.entry_id}
                ):
                    devices.async_remove_device(device.id)
                if notify and operation.get("unpair") is True:
                    self._notify_unpair(operation.get("unpair_status", "unknown"))
        except BridgeError:
            pass  # Keep the pending record for a later lookup.
        finally:
            self.device_removal_tasks.discard(key)

    def _notify_unpair(self, status):
        from homeassistant.components import persistent_notification

        ko = self.hass.config.language == "ko"
        messages = {
            "succeeded": (
                "Bluetooth pairing removed.",
                "Bluetooth 페어링을 제거했습니다.",
            ),
            "shared_preserved": (
                "Pairing kept because it may be shared.",
                "공유 가능성이 있어 페어링을 유지했습니다.",
            ),
            "not_owned": (
                "Pairing kept because the proxy did not claim ownership.",
                "프록시가 소유한 페어링이 아니어서 유지했습니다.",
            ),
            "failed": (
                "Pairing removal failed. Check Bluetooth settings on the proxy.",
                "페어링 제거에 실패했습니다. 프록시 Bluetooth 설정을 확인하세요.",
            ),
            "unknown": (
                "Check pairing in the proxy Bluetooth settings.",
                "프록시 Bluetooth 설정에서 페어링 여부를 확인하세요.",
            ),
        }
        persistent_notification.async_create(
            self.hass,
            messages[status][int(ko)],
            title="Bluadio · 장치 등록 삭제 완료"
            if ko
            else "Bluadio · Device registration deleted",
        )

    def candidates(self, *, candidate_ids=None):
        """Return one entry per device and adapter, taken from the latest scan.

        The keys stay the same across scans, so a choice made in an open form
        survives the next one. Devices that do not announce their profile
        before pairing are "unknown". The service checks them while pairing.
        """
        now = self.hass.loop.time()
        found = {}
        for bid, b in self.bridges.items():
            if not b.last_update_success or bid in self.removing:
                continue
            for c in b.data["candidates"]:
                if candidate_ids is not None and c["candidate_id"] not in candidate_ids:
                    continue
                if (
                    c["capability"] not in ("a2dp_sink", "unknown", "local_output")
                    or (
                        c["capability"] == "local_output"
                        and c.get("output_type") not in ("USB DAC", "AUX", "HDMI")
                    )
                    or b.observed_at + c["expires_in_s"] <= now
                ):
                    continue
                key = f"{bid}/{c['adapter_id']}/{c['device_key']}"
                old = found.get(key, (bid, c))[1]
                latest = max(c, old, key=lambda i: i["expires_in_s"])
                if "a2dp_sink" in (c["capability"], old["capability"]):
                    latest = dict(latest, capability="a2dp_sink")
                if c.get("paired") or old.get("paired"):
                    latest = dict(latest, paired=True)
                found[key] = bid, latest
        return found

    def proxy_name(self, bid, *, include_adapters=False):
        return proxy_name(self.hass, self.entry, bid, include_adapters=include_adapters)

    def proxy_choice(self, bid, *, adapter=None):
        return proxy_choice(self.hass, self.entry, bid, adapter=adapter)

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
        self.sendspin_config = self.data.setdefault("sendspin", {})
        self.owners = self.data["owners"]
        self.uncertain.update(self.owners)
        self.seen.update(o["lease_id"] for o in self.owners.values())
        # Without records, a proxy that has not answered yet may still be playing.
        held = self.bridges if lost else self.data.get("held", [])
        self.data["held"] = sorted(set(held) & self.bridges.keys())
        # Deleted while not running. Decide before a pairing could be confirmed.
        if any((self.adopt(), mark_deleted(self), lost)):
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
                    k: lease[k]
                    for k in (
                        *text,
                        "generation",
                        "route_id",
                        "source",
                        "source_request_id",
                    )
                    if k in lease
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
            await self.release(key, disconnect=bool(pending.get("cancelled")))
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
        mark_deleted(self)
        if self.entry.data["speakers"].get(sid, {}).get("deleting"):
            pending["cancelled"] = True
        if pending.get("cancelled") and pending.get("route_id"):
            await client.request(
                "DELETE",
                "speakers/" + sid,
                route=pending["route_id"],
                params={"unpair": "true"},
            )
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
                    "keep_connected": (
                        False
                        if pending.get("output_type")
                        else pending.get("keep_connected", True)
                    ),
                    **(
                        {"output_type": pending["output_type"]}
                        if pending.get("output_type")
                        else {}
                    ),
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
            link(self, sid)
            if first and hasattr(self, "add"):
                self.add(sid)
            if first:
                for add in self.adders[SPEAKER]:
                    add(sid)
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
        if (sendspin := getattr(self, "sendspin", None)) is not None:
            await sendspin.close()
        if (ble := getattr(self, "ble", None)) is not None:
            await ble.close()
        busy = [key for key, lock in self.locks.items() if lock.locked()]
        try:
            async with asyncio.timeout(self.close_timeout):
                await self.cleanup({*self.owners, *busy}, wait=True)
        except TimeoutError:
            pass  # The next load resolves the saved records.
        # Keep the last user intent, such as a cancellation, across the reload.
        await self.save()
        self.retired = True

    async def cleanup(self, keys, *, wait=False):
        async def release_one(key):
            try:
                async with self.locks[key]:
                    await self.release(key, wait=wait)
            except BridgeError:
                self.uncertain.add(key)

        await asyncio.gather(*(release_one(key) for key in list(keys)))

    async def release(self, key, *, wait=False, disconnect=False):
        if not (owner := self.owners.get(key)):
            return
        self.lease_deadlines.pop(key, None)
        self.uncertain.add(key)
        if task := self.renewals.pop(key, None):
            task.cancel()
        params = {"device_key": key, "generation": str(owner["generation"])}
        if disconnect:
            params["disconnect"] = "true"
        result = await self.client(owner).request(
            "DELETE",
            "leases/" + owner["lease_id"],
            params=params,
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
        self.lease_deadlines.pop(key, None)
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
        optional = (
            "speaker_id",
            "adapter_id",
            "route_id",
            "purpose",
            "controller_id",
            "source",
            "source_request_id",
        )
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

    def confirm_lease_deadline(self, key, owner, result, started):
        """Retain only a fully identified active lease's conservative deadline."""
        fields = (
            "lease_id",
            "generation",
            "controller_id",
            "bridge_id",
            "device_key",
            "speaker_id",
            "adapter_id",
            "route_id",
            "purpose",
        )
        ttl = result.get("ttl_s") if isinstance(result, dict) else None
        if (
            isinstance(result, dict)
            and self.owners.get(key) is owner
            and result.get("status") == "active"
            and all(result.get(field) == owner.get(field) for field in fields)
            and type(ttl) in (int, float)
            and math.isfinite(ttl)
            and 1 < ttl <= self.lease_time + 1
        ):
            self.lease_deadlines[key] = (owner, started + min(self.lease_time, ttl - 1))
        elif self.lease_deadlines.get(key, (None,))[0] is owner:
            self.lease_deadlines.pop(key, None)

    async def renew(self, key, owner, until):
        """Extend the lease. One late or lost reply must not end the playback.

        The lease outlives a few failed attempts, counted from the last request
        that is known to have arrived. Renewing twice is safe. A clear refusal or
        the end of the lease goes to release, never to a new lease.
        """
        path = "leases/" + owner["lease_id"]
        body = {k: owner[k] for k in ("controller_id", "device_key", "generation")}
        clock = self.hass.loop.time
        # A slow grant leaves little time. Always try before the lease ends.
        left = until - clock() - self.renew_timeout
        delay = max(0, min(self.renew_interval, left))
        while self.owners.get(key) is owner:
            await asyncio.sleep(delay)
            start = clock()
            if start >= until:
                break
            # A reply may be slow every time. Wait for the last one to the end.
            left = until - start
            limit = left if left < 2 * self.renew_timeout else self.renew_timeout
            try:
                async with asyncio.timeout(limit):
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
            self.confirm_lease_deadline(key, owner, result, start)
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
                    else:
                        if not self.closed and (
                            bridge := self.bridges.get(owner["bridge_id"])
                        ):
                            bridge.async_update_listeners()

    async def handoff(self, key, target_source, target_request_id=None):
        """Conditionally release an active playback lease to switch sources.

        Must be called under self.locks[key]. If the service explicitly rejects
        handoff (409) while the lease remains active, renewal resumes so the
        protected playback continues undisturbed.
        """
        owner = self.owners.get(key)
        if (
            not owner
            or owner.get("purpose") != "playback"
            or not owner.get("accepted")
            or key in self.uncertain
        ):
            raise BridgeError.translated("sendspin_preemption_blocked")
        if target_source not in ("mpv", "sendspin"):
            raise BridgeError.translated("sendspin_preemption_blocked")
        if target_source == "sendspin" and not target_request_id:
            raise BridgeError.translated("sendspin_preemption_blocked")
        req_id = str(uuid4())
        body = {
            "request_id": req_id,
            "controller_id": owner["controller_id"],
            "device_key": key,
            "generation": owner["generation"],
            "target_source": target_source,
        }
        if target_source == "sendspin":
            body["target_request_id"] = target_request_id
        elif manager := getattr(self, "sendspin", None):
            state = manager.speaker_stream_state(owner["speaker_id"]) or {}
            if state.get("group_id"):
                body["group_id"] = state["group_id"]
        owner["handoff_request_id"] = req_id
        self.uncertain.add(key)
        await self.save()
        if task := self.renewals.pop(key, None):
            task.cancel()
        client = self.client(owner)
        try:
            result = await client.request(
                "POST", f"leases/{owner['lease_id']}/handoff", body
            )
        except BridgeError as err:
            if err.status == 409:
                # Re-check lease before resuming renewal; only resume if still active.
                try:
                    current = await client.request("GET", "leases/" + owner["lease_id"])
                except BridgeError:
                    current = None
                if (
                    self.confirmed(owner, current)
                    and current.get("status") == "active"
                    and not self.closed
                ):
                    owner.pop("handoff_request_id", None)
                    await self.save()
                    self.uncertain.discard(key)
                    ttl = current.get("ttl_s")
                    until = self.hass.loop.time() + (
                        max(0.0, float(ttl))
                        if isinstance(ttl, (int, float)) and not isinstance(ttl, bool)
                        else self.lease_time
                    )
                    self.confirm_lease_deadline(
                        key, owner, current, self.hass.loop.time()
                    )
                    self.renewals[key] = self.entry.async_create_background_task(
                        self.hass, self.renew(key, owner, until), "Bluadio lease"
                    )
                    raise BridgeError.translated("sendspin_preemption_blocked") from err
            raise BridgeError.translated("termination") from err
        if result and result.get("status") in ("draining", "pending"):
            try:
                async with asyncio.timeout(self.confirm_timeout):
                    delay = 0
                    while True:
                        await asyncio.sleep(delay)
                        state = await client.request(
                            "GET", "leases/" + owner["lease_id"]
                        )
                        if not state or state.get("status") != "draining":
                            result = {**result, **(state or {})}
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
        link_preserved = result.get("link_preserved") is True
        await self.forget(key, owner)
        return link_preserved

    async def acquire(
        self,
        key,
        speaker_id,
        bridge_id,
        adapter_id,
        route=None,
        *,
        guard=None,
        source="mpv",
        source_request_id=None,
    ):
        if self.closed or key in self.owners or bridge_id in self.removing:
            raise BridgeError.translated("stop_first")
        if source not in ("mpv", "sendspin"):
            raise BridgeError.translated("lease")
        if source == "sendspin" and (not route or not source_request_id):
            raise BridgeError.translated("lease")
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
            if source == "sendspin":
                owner["source"] = "sendspin"
                owner["source_request_id"] = source_request_id
            # Unlike last_played, this includes attempts that never started.
            self.data.setdefault("last_tried", {})[speaker_id] = bridge_id
        else:
            self.data["pending"][key]["lease_id"] = owner["lease_id"]
        self.owners[key] = owner
        self.seen.add(owner["lease_id"])
        owner["accepted"] = False
        self.uncertain.add(key)
        await self.save()
        if guard is not None and not guard():
            if self.owners.get(key) is owner:
                self.owners.pop(key, None)
                self.uncertain.discard(key)
                await self.save()
            return None
        until = self.hass.loop.time() + self.lease_time
        result = await self.client(owner).request(
            "POST", "leases", {k: v for k, v in owner.items() if k != "accepted"}
        )
        if (
            not self.matches(owner, result)
            or result.get("status") != "active"
            or result.get("purpose") != owner["purpose"]
            or result.get("route_id") != route
            or (
                source == "sendspin"
                and (
                    result.get("source") != "sendspin"
                    or result.get("source_request_id") != source_request_id
                )
            )
            or self.closed
        ):
            raise BridgeError.translated("lease")
        owner["accepted"] = True
        self.confirm_lease_deadline(key, owner, result, until - self.lease_time)
        await self.save()
        self.uncertain.discard(key)
        self.renewals[key] = self.entry.async_create_background_task(
            self.hass, self.renew(key, owner, until), "Bluadio lease"
        )
        return owner

    async def command(self, key, command, args, *, guard=None):
        owner = self.owners[key]
        if self.closed or key in self.uncertain or owner["purpose"] != "playback":
            raise BridgeError.translated("restore")
        previous_seq = owner.get("command_seq")
        previous_id = owner.get("command_id")
        owner["command_seq"] = (previous_seq or 0) + 1
        owner["command_id"] = str(uuid4())
        reserved_id = owner["command_id"]
        reserved_seq = owner["command_seq"]
        await self.save()
        if guard is not None and not guard():
            if (
                self.owners.get(key) is owner
                and owner.get("command_id") == reserved_id
                and owner.get("command_seq") == reserved_seq
            ):
                if previous_seq is None:
                    owner.pop("command_seq", None)
                else:
                    owner["command_seq"] = previous_seq
                if previous_id is None:
                    owner.pop("command_id", None)
                else:
                    owner["command_id"] = previous_id
                try:
                    await self.save()
                except BaseException:
                    self.uncertain.add(key)
                    raise
            return False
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
            if command == "seek":
                # The caller checks the original request even after a lost receipt.
                return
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
        return True

    @staticmethod
    async def seek_result(client, lease, request_id):
        """Poll only the original receipt. Never replay an unconfirmed seek."""
        try:
            async with asyncio.timeout(8):
                delay = 0.1
                while True:
                    try:
                        result = await client.lookup(request_id)
                    except BridgeError:
                        break
                    if (
                        not result
                        or result.get("kind") != "command"
                        or result.get("lease_id") != lease
                    ):
                        break
                    status = result.get("status")
                    if status == "succeeded":
                        return
                    if status == "cancelled":
                        raise BridgeError.translated("seek_changed")
                    if status == "failed":
                        key = (
                            "seek_range"
                            if result.get("error_code") == "seek_range"
                            else "seek_failed"
                        )
                        raise BridgeError.translated(key)
                    if status != "pending":
                        break
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 1)
        except TimeoutError:
            pass
        raise BridgeError.translated("seek_failed")
