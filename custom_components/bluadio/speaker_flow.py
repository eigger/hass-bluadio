"""Add speakers and change their settings from the integration page."""

import asyncio
import logging
import math
from collections import Counter
from functools import partial
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .api import BridgeError
from .picker import FLOWS, SpeakerSelector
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


class SpeakerFlow(config_entries.ConfigSubentryFlow):
    scan_interval = 1
    scan_timeout = 60  # Manual scans end within 30 seconds.
    scan_full = 10  # A joined scan that ends sooner than this is repeated once.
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

    async def async_step_user(self, user_input=None):
        """Submitting a choice is the approval. Nothing connects before that."""
        if not self.loaded or (self.rt and not self.current):
            return self.async_abort(reason="not_loaded")
        if not self.rt:
            rt = self.runtime
            for key in list(rt.data["pending"]):
                if not rt.locks[key].locked():
                    await rt.settle(key)
            if rt.closed:
                return self.async_abort(reason="not_loaded")
            self.rt = rt
            self.hass.data.setdefault(FLOWS, {})[self.flow_id] = self
            self.unsubscribe = [
                b.async_add_listener(partial(self.updated, b))
                for b in rt.bridges.values()
            ]
            self.offer()
            self.start_scan()
        if user_input is None:
            return self.form()
        if not (pick := user_input.get("candidate")):
            return self.form("choose")
        if pick not in self.options():
            return self.form("expired")
        bid, c = self.rt.candidates()[pick]
        self.approved = self.prior  # Stopping publishes, which renews prior.
        self.stop_search()
        # Deleting a scan expires its finds. Keep the chosen proxy's.
        self.cancel_scans(keep=self.rt.bridges[bid])
        self.picked = pick
        self.pair_task = self.entry.async_create_background_task(
            self.hass, self.run_pair(bid, c, c["name"]), "Bluadio pairing"
        )
        return await self.async_step_pairing()

    def form(self, reason=None):
        return self.async_show_form(
            step_id="user",
            # Home Assistant selects the first item of a required list by itself.
            data_schema=vol.Schema(
                {vol.Optional("candidate"): SpeakerSelector({"flow_id": self.flow_id})}
            ),
            errors={"base": reason} if reason else {},
            description_placeholders={"code": self.pair_code or ""},
        )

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

    def options(self):
        """Name each choice by what the user can tell apart, nothing more."""
        rt = self.runtime
        online = [b for b in rt.bridges.values() if b.last_update_success]
        known = {s["device_key"]: s for s in self.speakers.values()}
        options = {}
        for key, (bid, c) in rt.candidates().items():
            if key not in self.found and key not in self.fresh:
                continue  # Seen earlier. The proxy may have forgotten it.
            speaker = known.get(c["device_key"])
            deleting = speaker and speaker.get("deleting")
            if speaker and not deleting and bid in speaker["routes"]:
                continue
            label = f"{c['name']} ({c['address_suffix']})"
            if c["capability"] == "local_output":
                label = f"{c['output_type']} · {label}"
            elif c["capability"] != "a2dp_sink":
                label += self.text(
                    " [not confirmed as a speaker]", " [스피커인지 미확인]"
                )
            if c.get("paired"):
                label += self.text(" · already paired", " · 이미 페어링됨")
            adapters = rt.bridges[bid].data["adapters"]
            place = [rt.proxy_name(bid)] if len(online) > 1 else []
            if len(adapters) > 1 and c["capability"] != "local_output":
                place += [
                    a.get("name") or a["adapter_id"]
                    for a in adapters
                    if a["adapter_id"] == c["adapter_id"]
                ]
            if place:
                label += " — " + " / ".join(place)
            if deleting:
                names = ", ".join(rt.proxy_name(b) for b in speaker["routes"])
                label += self.text(
                    f" · still being deleted on {names}", f" · {names}에서 삭제 정리 중"
                )
            elif speaker:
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
        bridges = [b for b in self.rt.bridges.values() if b.last_update_success]
        reasons = await asyncio.gather(*(self.scan_one(b) for b in bridges))
        self.failed = all(reasons)  # Also when no proxy responds.
        default = "nothing_found" if bridges else "offline"
        self.reason = next((r for r in reasons if r), default)

    async def scan_one(self, bridge, again=True):
        reason = None
        finished = False
        start = self.hass.loop.time()
        # After Stop this joins the proxy's older scan, which ends early.
        joined = again and bridge in self.open.values()
        # The service may first switch on an adapter, which takes a while.
        post = self.hass.async_create_background_task(
            bridge.client.request("POST", "scans", {}), "Bluadio scan request"
        )
        post.add_done_callback(lambda t: t.cancelled() or t.exception())
        self.open[post] = bridge
        try:
            path = "scans/" + (await asyncio.shield(post))["scan_id"]
            self.scanning[bridge] = start
            self.deadline = self.hass.loop.time() + SCAN_SECONDS
            self.collect(bridge)  # An automatic scan may have just seen some.
            self.publish()
            async with asyncio.timeout(self.scan_timeout):
                while True:
                    result = await bridge.client.request("GET", path)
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

    async def run_pair(self, bid, c, name):
        """Show progress while the job runs separately and always cleans up."""
        rt = self.runtime
        job = self.pair_job = {}

        async def attempt():
            try:
                await self.pair(bid, c, name, job)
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
                    "DELETE", "scans/" + (await post)["scan_id"]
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

    async def async_step_pairing(self, user_input=None):
        if not self.pair_task.done():
            return self.async_show_progress(
                step_id="pairing", progress_action="pair", progress_task=self.pair_task
            )
        return self.async_show_progress_done(next_step_id="finish_pair")

    async def async_step_finish_pair(self, user_input=None):
        if self.pair_task.cancelled() or not self.loaded:
            return self.async_abort(reason="not_loaded")
        reason = self.pair_task.result()
        # The runtime registers the device with the shared group. That way a
        # pairing confirmed after this dialog has closed is not lost.
        if reason in (None, "confirming"):
            return self.async_abort(reason=reason or "added")
        if reason in GONE:  # Only a new scan can list it again.
            self.found.discard(self.picked)
            self.fresh.discard(self.picked)
            self.reason = None  # The pairing error says what happened.
        return self.form(reason)

    async def pair(self, bid, c, name, pending=None):
        shown = self.prior if self.approved is None else self.approved
        await pair_candidate(self.runtime, bid, c, name, shown, pending)

    async def async_step_reconfigure(self, user_input=None):
        if not self.loaded:
            return self.async_abort(reason="not_loaded")
        try:
            self._get_reconfigure_subentry()
        except config_entries.UnknownSubEntry:
            return self.async_abort(reason="gone")
        choices = {
            sid: s["name"] for sid, s in self.speakers.items() if not s.get("deleting")
        }
        if not choices:
            return self.async_abort(reason="empty")
        if user_input is None:
            counts = Counter(choices.values())
            labels = {
                sid: (name if counts[name] == 1 else f"{name} ({sid[:8]})")
                for sid, name in choices.items()
            }
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=vol.Schema({vol.Required("speaker"): vol.In(labels)}),
            )
        self.sid = user_input["speaker"]
        return await self.async_step_settings()

    def output_choices(self, speaker):
        result = {"auto": self.text("Automatic", "자동")}
        available = set()
        for bid, rid in speaker["routes"].items():
            if speaker.get("fixed") and speaker["fixed"] != bid:
                continue
            bridge = self.runtime.bridges.get(bid)
            if not bridge or not bridge.last_update_success:
                continue
            for state in bridge.data["speakers"]:
                if (
                    state["speaker_id"] == self.sid
                    and state["route_id"] == rid
                    and state.get("output_preferences") == 1
                    and isinstance(state.get("output_options"), list)
                ):
                    available.update(
                        item
                        for item in state["output_options"]
                        if isinstance(item, str)
                    )
        if kind := speaker.get("output_type"):
            for rate in ("44100", "48000", "88200", "96000", "192000"):
                for suffix, label in (
                    ("", ""),
                    ("/S16LE", " · 16-bit PCM"),
                    ("/S24LE", " · 24-bit PCM (3 B)"),
                    ("/S24_32LE", " · 24-bit PCM (4 B)"),
                    ("/S32LE", " · 32-bit PCM"),
                    ("/F32LE", " · 32-bit float"),
                ):
                    if rate + suffix in available:
                        result[rate + suffix] = (
                            f"{kind} · {int(rate) / 1000:g} kHz{label}"
                        )
        else:
            labels = {
                "quality": self.text("Prefer quality", "음질 우선"),
                "ldac": "LDAC",
                "aptx_hd": "aptX HD",
                "aptx": "aptX",
                "aac": "AAC",
                "sbc_xq": "SBC-XQ",
                "sbc": "SBC",
            }
            result.update({k: v for k, v in labels.items() if k in available})
        return result

    async def async_step_settings(self, user_input=None):
        if not self.loaded:
            return self.async_abort(reason="not_loaded")
        speaker = self.speakers.get(self.sid)
        if not speaker or speaker.get("deleting"):
            return self.async_abort(reason="gone")
        reason = None
        if user_input is None:
            self.original = speaker
        else:
            async with self.runtime.locks[speaker["device_key"]]:
                reason, synced = await self.edit(user_input)
            if not reason:
                return self.async_abort(
                    reason="reconfigure_successful" if synced else "deferred"
                )
            speaker = self.original = self.speakers.get(self.sid)
            if not speaker:
                return self.async_abort(reason="gone")
        fields = {
            vol.Required("name", default=speaker["name"]): str,
        }
        choices = self.output_choices(speaker)
        saved = speaker.get("output_preference", "auto")
        field = "wired_rate" if speaker.get("output_type") else "bt_codec"
        # A missing default must not silently clear a saved preference on rename.
        key = (
            vol.Required(field, default=saved)
            if saved in choices
            else vol.Optional(field)
        )
        fields[key] = vol.In(choices)
        if not speaker.get("output_type"):
            fields[
                vol.Required(
                    "keep_connected", default=speaker.get("keep_connected", True)
                )
            ] = bool
        if len(speaker["routes"]) > 1:
            names = {bid: self.runtime.proxy_name(bid) for bid in speaker["routes"]}
            auto = {"auto": self.text("Automatic", "자동"), **names}
            none = {"auto": self.text("No preference", "선호 없음"), **names}
            fields |= {
                vol.Required("proxy", default=speaker.get("fixed") or "auto"): vol.In(
                    auto
                ),
                vol.Required(
                    "preferred", default=speaker.get("preferred") or "auto"
                ): vol.In(none),
                vol.Optional("remove_route"): vol.In(names),
            }
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(fields),
            errors={"base": reason} if reason else {},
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
        drop = values.get("remove_route")
        selected = values.get("wired_rate" if s.get("output_type") else "bt_codec")
        if (
            selected
            and selected != s.get("output_preference")
            and selected
            not in self.output_choices(
                {
                    **s,
                    "fixed": fixed,
                    "routes": {
                        bid: rid for bid, rid in s["routes"].items() if bid != drop
                    },
                }
            )
        ):
            return "changed", False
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
        keep = bool(values.get("keep_connected", s.get("keep_connected", True)))
        sync_needed = (
            name != s["name"]
            or keep != s.get("keep_connected", True)
            or fixed != s.get("fixed")
            or bool(drop)
        )
        waiting = routes if sync_needed else s.get("rename_pending", {})
        save_speaker(
            rt,
            sid,
            dict(
                s,
                name=name,
                output_preference=values.get(
                    "wired_rate" if s.get("output_type") else "bt_codec",
                    s.get("output_preference", "auto"),
                ),
                keep_connected=keep,
                fixed=fixed,
                preferred=None if preferred == drop else preferred,
                revision=s["revision"] + int(sync_needed),
                routes=routes,
                rename_pending={b: r for b, r in waiting.items() if b in routes},
            ),
        )
        synced = await synchronize(rt, sid)
        if drop:
            await bridge.async_refresh()
        return None, synced


async def pair_candidate(rt, bid, c, name, shown, pending=None):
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
        sid = next(
            (i for i, s in speakers.items() if s["device_key"] == key),
            str(uuid4()),
        )
        if shown.get(key) != (sid if sid in speakers else None):
            raise BridgeError("Registration changed. Review the new route.")
        speaker = speakers.get(
            sid,
            {
                "name": name,
                "device_key": key,
                "routes": {},
                "revision": 1,
                "keep_connected": not c.get("output_type"),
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
