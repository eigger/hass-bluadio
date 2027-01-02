"""Add speakers and change their settings from the integration page."""

import asyncio
import logging
import math
from urllib.parse import quote
from uuid import uuid4

from homeassistant import config_entries
from homeassistant.core import callback

from .api import BridgeError
from .picker import FLOWS
from .registry import discard, keep_connected, save_speaker, synchronize

_LOGGER = logging.getLogger(__name__)

SCAN_SECONDS = 30  # The service ends a requested scan after this.
CANDIDATE_TTL = 600  # Services keep a find this long after last seeing it.
BLUEZ_TTL = 30  # BlueZ forgets an unpaired device this long after a search.

# The service's error codes that tell the user what to do next.
PAIRING_REASONS = {
    "unsupported_profile": "unsupported",
    "pairing_rejected": "rejected",
    "disconnected": "connect_failed",
    "timeout": "timeout",
    "bond_missing": "lost",
    "adapter_unavailable": "adapter_off",
    "candidate_expired": "expired",
    "busy": "busy_proxy",
}
# The proxy no longer knows the speaker after these. Only a new scan helps.
GONE = ("rejected", "connect_failed", "timeout", "lost", "expired")


class SpeakerFlow:
    scan_interval = 1
    scan_timeout = 60  # Manual scans end within 30 seconds.
    scan_full = 10  # A joined scan that ends sooner than this is repeated once.
    bridge_id = None
    rt = None  # The runtime this dialog was opened with.
    task = None  # Polls the running scan.
    deadline = 0.0
    reason = None  # Why the last scan may have listed nothing.
    stopped = False
    failed = False  # No proxy could scan.
    approved = None  # The registrations shown when the choice was submitted.
    pair_task = None
    pair_work = None
    pair_code = None
    picked = None

    def __init__(self):
        self.found = set()  # Listed by an earlier scan of this dialog.
        self.fresh = set()  # Seen by the latest one.
        self.prior = {}
        self.open = {}  # Scan requests whose scan may still run, with their proxy.
        self.scanning = {}  # Proxies being polled, with the time their scan began.
        self.subscribers = set()
        self.unsubscribe = []

    @property
    def entry(self):
        return self._get_entry()

    @property
    def runtime(self):
        return self.entry.runtime_data

    @property
    def speakers(self):
        return self.entry.data["speakers"]

    @property
    def loaded(self):
        return self.entry.state is config_entries.ConfigEntryState.LOADED

    @property
    def current(self):
        """Neither unloaded nor reloaded since the dialog opened."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return (
            entry is not None
            and entry.state is config_entries.ConfigEntryState.LOADED
            and entry.runtime_data is self.rt
        )

    @property
    def running(self):
        return self.task is not None and not self.task.done()

    def text(self, english, korean):
        return korean if self.hass.config.language == "ko" else english

    def offer(self):
        """The choices to show, remembering the registrations their labels tell of."""
        self.prior = {s["device_key"]: sid for sid, s in self.speakers.items()}
        return self.options()

    def state(self):
        """Everything the list in the dialog shows."""
        options = self.offer() if self.current else {}
        running = self.current and self.running
        reason = None if running or (options and not self.failed) else self.reason
        left = self.deadline - self.hass.loop.time()
        return {
            "running": running,
            "remaining": max(0, math.ceil(left)) if running else 0,
            "stopped": self.stopped,
            "reason": reason if self.current else "not_loaded",
            "options": [{"value": k, "label": v} for k, v in options.items()],
        }

    @callback
    def publish(self):
        if self.subscribers:
            state = self.state()
            for send in list(self.subscribers):
                send(state)

    def scan_candidates(self):
        return self.runtime.candidates()

    def options(self):
        """Name each choice by what the user can tell apart, nothing more."""
        rt = self.runtime
        online = [b for b in rt.bridges.values() if b.last_update_success]
        known = {s["device_key"]: s for s in self.speakers.values()}
        options = {}
        for key, (bid, c) in self.scan_candidates().items():
            if key not in self.found and key not in self.fresh:
                continue  # Seen earlier. The proxy may have forgotten it.
            speaker = known.get(c["device_key"])
            deleting = speaker and speaker.get("deleting")
            if (
                speaker
                and not deleting
                and bid in speaker["routes"]
                and not c.get("device_scan")
            ):
                continue
            label = f"{c['name']} ({c['address_suffix']})"
            if c["capability"] == "local_output":
                label = f"{c['output_type']} · {label}"
            elif c["capability"] != "a2dp_sink" and not c.get("device_scan"):
                label += self.text(
                    " [not confirmed as a speaker]", " [스피커인지 미확인]"
                )
            if c.get("device_scan") and speaker and bid in speaker["routes"]:
                label += self.text(
                    " · add Bluetooth features", " · Bluetooth 기능 추가"
                )
            if c.get("paired"):
                label += self.text(" · already paired", " · 이미 페어링됨")
            adapters = rt.bridges[bid].data["adapters"]
            bt_adapters = [a for a in adapters if a.get("transport") != "local"]
            place = (
                [rt.proxy_choice(bid)]
                if len(online) > 1 and self.bridge_id is None
                else []
            )
            if len(bt_adapters) > 1 and c["capability"] != "local_output":
                place += [
                    a.get("name") or a["adapter_id"]
                    for a in bt_adapters
                    if a["adapter_id"] == c["adapter_id"]
                ]
            if place:
                label += " — " + " / ".join(place)
            if deleting:
                names = ", ".join(rt.proxy_name(b) for b in speaker["routes"])
                label += self.text(
                    f" · still being deleted on {names}", f" · {names}에서 삭제 정리 중"
                )
            elif speaker and bid not in speaker["routes"]:
                name = speaker["name"]
                label += self.text(
                    f" · also connect {name} through this proxy",
                    f" · {name}: 이 프록시로도 연결",
                )
            options[key] = label
        return options

    @callback
    def start_scan(self):
        if self.running:
            return
        # Keep the earlier rows until this scan has seen what is still there.
        self.found |= self.fresh
        self.fresh = set()
        self.reason = None
        self.failed = False
        self.stopped = False
        self.deadline = self.hass.loop.time() + SCAN_SECONDS
        # Not eager, so the scan never ends before self.task names it.
        self.task = self.entry.async_create_background_task(
            self.hass, self.scan(), "Bluadio scan", eager_start=False
        )
        self.task.add_done_callback(self.scan_done)
        self.publish()

    @callback
    def stop_search(self):
        """Stop asking. The proxies end their scans by themselves and keep finds."""
        if self.running:
            self.task.cancel()
            self.stopped = True
        self.task = None
        self.scanning.clear()
        self.publish()

    @callback
    def scan_done(self, task):
        if task is self.task:
            self.publish()

    async def scan(self):
        """Scan on every responding proxy. Note why nothing may be listed."""
        bridges = [
            b
            for b in self.rt.bridges.values()
            if b.last_update_success
            and (self.bridge_id is None or b.bridge_id == self.bridge_id)
        ]
        reasons = await asyncio.gather(*(self.scan_one(b) for b in bridges))
        self.failed = all(reasons)  # Also when no proxy responds.
        default = "nothing_found" if bridges else "offline"
        self.reason = next((r for r in reasons if r), default)

    def scan_body(self, bridge):
        return {}

    async def scan_one(self, bridge, again=True):
        reason = None
        finished = False
        start = self.hass.loop.time()
        # After Stop this joins the proxy's older scan, which ends early.
        joined = again and bridge in self.open.values()
        # The service may first switch on an adapter, which takes a while.
        post = self.hass.async_create_background_task(
            bridge.client.request("POST", "scans", self.scan_body(bridge)),
            "Bluadio scan request",
        )
        post.add_done_callback(lambda t: t.cancelled() or t.exception())
        self.open[post] = bridge
        try:
            scan_id = (await asyncio.shield(post))["scan_id"]
            path = "scans/" + quote(scan_id, safe="")
            self.scanning[bridge] = start
            self.deadline = self.hass.loop.time() + SCAN_SECONDS
            self.collect(bridge)  # An automatic scan may have just seen some.
            self.publish()
            async with asyncio.timeout(self.scan_timeout):
                while True:
                    result = await bridge.client.request("GET", path)
                    if self.scan_body(bridge).get("scope") == "devices":
                        if result.get("scan_id") != scan_id or not isinstance(
                            result.get("candidates"), list
                        ):
                            raise BridgeError("Invalid scan")
                        await self.seen(
                            bridge,
                            [
                                c
                                for c in result["candidates"]
                                if isinstance(c, dict)
                                and c.get("scan_id") == result["scan_id"]
                            ],
                        )
                    else:
                        await self.seen(bridge, result.get("candidates", []))
                    if result["status"] != "running":
                        break
                    await asyncio.sleep(self.scan_interval)
            self.open = {p: b for p, b in self.open.items() if b is not bridge}
            finished = result["status"] == "completed"
            if finished and joined and self.hass.loop.time() - start < self.scan_full:
                return await self.scan_one(bridge, again=False)
            if not finished:
                reason = "scan_failed"
        except BridgeError as err:
            reason = "scan_failed"
            if err.code == "adapter_unavailable":
                reason = "adapter_off"
            elif err.status == 409:
                reason = "scan_busy"
        except (AttributeError, KeyError, TypeError, TimeoutError):
            reason = "scan_failed"
        if post.done() and post.exception():
            self.open.pop(post, None)  # No scan was started.
        if not finished:
            self.scanning.pop(bridge, None)
        if self.scan_body(bridge).get("scope") == "devices":
            self.scanning.pop(bridge, None)
            self.publish()
            return reason
        await bridge.async_refresh()
        if finished and bridge.last_update_success:
            # This scan has seen what is still there. Drop the earlier rows.
            prefix = f"{bridge.bridge_id}/"
            self.found = {k for k in self.found if not k.startswith(prefix)}
            self.collect(bridge)
        self.scanning.pop(bridge, None)
        self.publish()
        if not bridge.last_update_success:
            return "offline"
        # Service 0.1.0 reports a disabled adapter as busy.
        if reason and not any(
            a.get("available", a.get("powered")) for a in bridge.data["adapters"]
        ):
            return "adapter_off"
        return reason

    async def seen(self, bridge, candidates):
        """List what the running scan reports, without waiting for its end."""
        keys = {
            f"{bridge.bridge_id}/{c['adapter_id']}/{c['device_key']}"
            for c in candidates
        }
        new = keys - self.fresh
        self.fresh |= keys
        known = {
            f"{bridge.bridge_id}/{c['adapter_id']}/{c['device_key']}"
            for c in bridge.data["candidates"]
        }
        if keys - known:
            await bridge.async_refresh()  # Only listed finds can be chosen.
        if new:
            self.publish()

    def collect(self, bridge):
        """Add what the proxy saw since its scan began."""
        # A scan that joins an automatic one is not told what that one has
        # already seen. Go by when each device was last seen instead.
        since = self.scanning[bridge] - BLUEZ_TTL
        self.fresh.update(
            f"{bridge.bridge_id}/{c['adapter_id']}/{c['device_key']}"
            for c in bridge.data["candidates"]
            if bridge.observed_at - (CANDIDATE_TTL - c["expires_in_s"]) >= since
        )

    @callback
    def updated(self, bridge):
        """A proxy reported news, for example a new find."""
        if not self.current:
            return
        if bridge in self.scanning and bridge.last_update_success:
            self.collect(bridge)
        self.publish()

    async def run_pair(self, bid, c, name, *, keep_connected_opt=True):
        """Show progress while the job runs separately and always cleans up."""
        rt = self.runtime
        job = self.pair_job = {}

        async def attempt():
            try:
                await self.pair(
                    bid, c, name, job, keep_connected_opt=keep_connected_opt
                )
            except BridgeError as err:
                if rt.data["pending"].get(c["device_key"]) is job:
                    return "confirming"
                if reason := getattr(err, "reason", None):
                    return reason
                self.pair_code = err.code
                if not err.code:
                    return "failed"
                # The code holds no address or name, so it is safe to log.
                _LOGGER.warning("Pairing failed: %s", err.code)
                return PAIRING_REASONS.get(err.code, "failed_code")
            return None

        self.pair_runtime = rt
        self.pair_work = self.entry.async_create_background_task(
            self.hass, attempt(), "Bluadio pairing job"
        )
        return await asyncio.shield(self.pair_work)

    @callback
    def cancel_scans(self, keep=None):
        """End scans nobody waits for, even if the request is still on the way."""

        async def cancel(bridge, post):
            try:
                await bridge.client.request(
                    "DELETE", "scans/" + quote((await post)["scan_id"], safe="")
                )
            except (BridgeError, KeyError, TypeError):
                pass  # The scan ends by itself.

        for post, bridge in self.open.items():
            if bridge is not keep:
                self.hass.async_create_background_task(
                    cancel(bridge, post), "Bluadio scan cancellation"
                )
        self.open = {}

    @callback
    def async_remove(self):
        """Cancel when the user closes the dialog, but not when HA stops."""
        self.hass.data.get(FLOWS, {}).pop(self.flow_id, None)
        for unsubscribe in self.unsubscribe:
            unsubscribe()
        self.subscribers.clear()  # The list is gone with the dialog.
        self.stop_search()
        self.cancel_scans()
        if self.pair_work is None or self.pair_work.done():
            return
        self.pair_job["cancelled"] = True

        async def remember():
            # The job may be waiting on the network when Home Assistant stops.
            try:
                await self.pair_runtime.save()
            except BridgeError:
                pass  # Closing this runtime has already saved it.

        self.hass.async_create_task(remember())

    async def pair(self, bid, c, name, pending=None, *, keep_connected_opt=True):
        shown = self.prior if self.approved is None else self.approved
        await pair_candidate(
            self.runtime,
            bid,
            c,
            name,
            shown,
            pending,
            keep_connected_opt=keep_connected_opt,
        )

    async def edit(self, values):
        """Called under the device lock. Return a refusal, or whether it synced."""
        rt, sid, s = self.runtime, self.sid, self.original
        key = s["device_key"]
        if self.speakers.get(sid) != s:
            return "changed", False
        name = values["name"].strip()
        if not name:
            return "name", False
        fixed, preferred = (
            None if v == "auto" else v
            for v in (
                values.get("proxy", s.get("fixed")),
                values.get("preferred", s.get("preferred")),
            )
        )
        keep = (
            False
            if s.get("output_type")
            else bool(values.get("keep_connected", s.get("keep_connected", True)))
        )
        keep_changed = keep != s.get("keep_connected", not s.get("output_type"))
        drop = values.get("remove_route")
        # Renaming and keep_connected never interrupt playback. Other edits need Stop first.
        if key in rt.data["pending"] or (
            key in rt.owners and (drop or fixed != s.get("fixed"))
        ):
            return "busy", False
        routes = s["routes"]
        if drop:
            if drop == fixed:
                return "pinned", False
            bridge = rt.bridges.get(drop)
            try:
                if not bridge:
                    raise BridgeError("Unknown proxy.")
                await discard(bridge, sid, routes[drop])
            except BridgeError:
                return "failed", False
            if rt.closed or self.entry.runtime_data is not rt:
                return "changed", False
            if self.speakers.get(sid) != s:
                return "changed", False
            routes = {b: r for b, r in routes.items() if b != drop}
        sync_needed = (
            name != s["name"] or fixed != s.get("fixed") or keep_changed or bool(drop)
        )
        waiting = routes if sync_needed else s.get("rename_pending", {})
        save_speaker(
            rt,
            sid,
            dict(
                s,
                name=name,
                fixed=fixed,
                preferred=None if preferred == drop else preferred,
                keep_connected=keep,
                revision=s["revision"] + int(sync_needed),
                routes=routes,
                rename_pending={b: r for b, r in waiting.items() if b in routes},
            ),
        )
        synced = await synchronize(rt, sid)
        if drop:
            await bridge.async_refresh()
        elif keep_changed:
            for bid in routes:
                target = rt.bridges.get(bid)
                if target and target.last_update_success:
                    await target.async_refresh()
        return None, synced


async def pair_candidate(
    rt, bid, c, name, shown, pending=None, *, keep_connected_opt=True
):
    """Pair only if the registration still matches the approved selection."""
    entry = rt.entry
    key = c["device_key"]
    pending = {} if pending is None else pending

    def check():
        rt.check_open()
        if pending.get("cancelled"):
            raise BridgeError("Pairing cancelled.")

    async with rt.locks[key]:
        check()
        speakers = entry.data["speakers"]
        reserved = next(
            (
                rec.get("speaker_id")
                for rec in rt.data.get("bluetooth_devices", {}).values()
                if rec["device_key"] == key
                and rec["bridge_id"] == bid
                and rec.get("adapter_id") == c["adapter_id"]
            ),
            None,
        )
        sid = next(
            (i for i, s in speakers.items() if s["device_key"] == key),
            reserved or str(uuid4()),
        )
        if reserved and (
            sid != reserved or (sid in speakers and speakers[sid]["device_key"] != key)
        ):
            raise BridgeError("Device identity changed. Scan again.")
        if shown.get(key) != (sid if sid in speakers else None):
            raise BridgeError("Registration changed. Review the new route.")
        speaker = speakers.get(
            sid,
            {
                "name": name,
                "device_key": key,
                "routes": {},
                "revision": 1,
                "keep_connected": (
                    False if c.get("output_type") else bool(keep_connected_opt)
                ),
            },
        )
        if bid in rt.removing:
            raise BridgeError("The proxy is being removed.")
        if speaker.get("deleting"):
            err = BridgeError("The previous registration is still being removed.")
            err.reason = "cleaning"
            raise err
        if bid in speaker["routes"]:
            return
        if key in rt.data["pending"] or key in rt.owners:
            err = BridgeError("Resolve the previous operation first.")
            err.reason = "busy"
            raise err
        pending.update(
            speaker_id=sid,
            bridge_id=bid,
            name=speaker["name"],
            request_id=str(uuid4()),
            keep_connected=speaker.get("keep_connected", True),
        )
        if c.get("output_type"):
            pending["output_type"] = c["output_type"]
        rt.data["pending"][key] = pending
        client = rt.bridges[bid].client
        failure = BridgeError("Pairing failed.")
        try:
            await rt.save()
            owner = await rt.acquire(key, sid, bid, c["adapter_id"])
            check()
            pending["submitted"] = True
            await rt.save()
            try:
                check()
            except BridgeError:
                pending["submitted"] = False
                await rt.save()
                raise
            job = await client.request(
                "POST",
                "pairings",
                {
                    "scan_id": c["scan_id"],
                    "candidate_id": c["candidate_id"],
                    "device_key": key,
                    "speaker_id": sid,
                    "lease_id": owner["lease_id"],
                    "generation": owner["generation"],
                    "request_id": pending["request_id"],
                    "name_revision": speaker["revision"],
                    "display_name": speaker["name"],
                    "keep_connected": keep_connected(speaker, bid),
                },
            )
            pending["job_id"] = job["job_id"]
            await rt.save()
            async with asyncio.timeout(60):
                while True:
                    try:
                        result = await client.request(
                            "GET", "pairings/" + job["job_id"]
                        )
                    except BridgeError as err:
                        # Asking again is safe. The job runs on the proxy.
                        if err.status and err.status < 500:
                            raise
                    else:
                        if result["status"] != "pending":
                            break
                    check()
                    await asyncio.sleep(1)
            # Services report a cancelled job as if the speaker had refused.
            if result["status"] == "failed":
                code = result.get("error_code")
                failure.code = code if isinstance(code, str) else None
        except TimeoutError:
            pending["cancelled"] = True
            failure.code = "timeout"
        except BridgeError as err:
            failure = err
        except (KeyError, TypeError):
            failure = BridgeError("Check the bridge version. Reply not understood.")
        # Unload releases the lease. The next load resolves the saved job.
        rt.check_open()
        if pending.get("cancelled"):
            await rt.save()
            if job_id := pending.get("job_id"):
                try:
                    await client.request("DELETE", "pairings/" + job_id)
                except BridgeError:
                    pass
        await rt.release(key, wait=True)
        await rt.recover_pair(key)
        if bid not in entry.data["speakers"].get(sid, {}).get("routes", {}):
            raise failure
        await rt.bridges[bid].async_refresh()
