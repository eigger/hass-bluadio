"""Add speakers and change their settings from the integration page."""

import asyncio
import logging
from collections import Counter
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .api import BridgeError
from .registry import discard, save_speaker, synchronize

_LOGGER = logging.getLogger(__name__)

SCAN_AGAIN = "scan"

CANDIDATE_TTL = 600  # Services keep a find this long after last seeing it.
BLUEZ_TTL = 30  # BlueZ forgets an unpaired device this long after a search.

# The service's error codes that tell the user what to do next.
PAIRING_REASONS = {
    "unsupported_profile": "unsupported",
    "pairing_rejected": "rejected",
    "timeout": "timeout",
    "bond_missing": "lost",
    "adapter_unavailable": "adapter_off",
    "candidate_expired": "expired",
    "busy": "busy_proxy",
}
# The proxy no longer knows the speaker after these. Only a new scan helps.
GONE = ("rejected", "timeout", "lost", "expired")


class SpeakerFlow(config_entries.ConfigSubentryFlow):
    scan_interval = 1
    scan_timeout = 60  # Manual scans end within 30 seconds.
    scan_task = None
    pair_task = None
    pair_work = None
    pair_code = None

    def __init__(self):
        self.scans = {}
        self.found = set()  # Seen around the last scan of this dialog.
        self.prior = {}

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

    def text(self, english, korean):
        return korean if self.hass.config.language == "ko" else english

    async def async_step_user(self, user_input=None):
        if not self.loaded:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            return await self.async_step_scan()
        rt = self.runtime
        for key in list(rt.data["pending"]):
            if not rt.locks[key].locked():
                await rt.settle(key)
        if rt.closed:
            return self.async_abort(reason="not_loaded")
        # Do not offer earlier finds. Proxies forget an unpaired speaker within
        # about 30 seconds, and then approving it fails.
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    def choose(self, reason=None):
        """List what was found, or explain how to find it and offer a scan."""
        errors = {"base": reason} if reason else {}
        if not (options := self.options()):
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({}),
                errors=errors,
                description_placeholders={"code": self.pair_code or ""},
            )
        self.prior = {s["device_key"]: sid for sid, s in self.speakers.items()}
        options[SCAN_AGAIN] = self.text("Scan again", "다시 검색")
        default = SCAN_AGAIN if reason in GONE else vol.UNDEFINED
        # Home Assistant selects the first item of a required list by itself. Then
        # submitting without looking would pair, for example, the television.
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema(
                {vol.Optional("candidate", default=default): vol.In(options)}
            ),
            errors=errors,
            description_placeholders={"code": self.pair_code or ""},
        )

    def options(self):
        """Name each choice by what the user can tell apart, nothing more."""
        rt = self.runtime
        online = [b for b in rt.bridges.values() if b.last_update_success]
        known = {s["device_key"]: s for s in self.speakers.values()}
        options = {}
        for key, (bid, c) in rt.candidates().items():
            if key not in self.found:
                continue  # Seen earlier. The proxy may have forgotten it.
            speaker = known.get(c["device_key"])
            deleting = speaker and speaker.get("deleting")
            if speaker and not deleting and bid in speaker["routes"]:
                continue
            label = f"{c['name']} ({c['address_suffix']})"
            if c["capability"] != "a2dp_sink":
                label += self.text(
                    " [not confirmed as a speaker]", " [스피커인지 미확인]"
                )
            adapters = rt.bridges[bid].data["adapters"]
            place = [rt.proxy_name(bid)] if len(online) > 1 else []
            if len(adapters) > 1:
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

    async def async_step_scan(self, user_input=None):
        if self.scan_task is None:
            if not self.loaded:
                return self.async_abort(reason="not_loaded")
            self.found = set()
            self.scan_task = self.entry.async_create_background_task(
                self.hass, self.scan(), "Bluadio scan"
            )
        # A progress step may only end with async_show_progress_done.
        if not self.scan_task.done():
            return self.async_show_progress(
                step_id="scan", progress_action="scan", progress_task=self.scan_task
            )
        return self.async_show_progress_done(next_step_id="found")

    async def async_step_found(self, user_input=None):
        task, self.scan_task = self.scan_task, None
        if not self.loaded or task is None or task.cancelled():
            return self.async_abort(reason="not_loaded")
        reason = task.result()
        return self.choose(None if self.options() else reason)

    async def scan(self):
        """Scan on every responding proxy. Return why nothing may be listed."""
        bridges = [b for b in self.runtime.bridges.values() if b.last_update_success]
        if not bridges:
            return "offline"
        reasons = await asyncio.gather(*(self.scan_one(b) for b in bridges))
        return next((r for r in reasons if r), "nothing_found")

    async def scan_one(self, bridge):
        reason = None
        finished = False
        start = self.hass.loop.time()
        try:
            # The service may first switch on an adapter, which takes a while.
            post = self.hass.async_create_background_task(
                bridge.client.request("POST", "scans", {}), "Bluadio scan request"
            )
            try:
                reply = await asyncio.shield(post)
            except asyncio.CancelledError:
                self.stop_scan(bridge, post)
                raise
            path = "scans/" + reply["scan_id"]
            self.scans[path] = bridge
            async with asyncio.timeout(self.scan_timeout):
                while True:
                    result = await bridge.client.request("GET", path)
                    if result["status"] != "running":
                        break
                    await asyncio.sleep(self.scan_interval)
            del self.scans[path]
            finished = result["status"] == "completed"
            if not finished:
                reason = "scan_failed"
        except BridgeError as err:
            reason = "scan_failed"
            if err.code == "adapter_unavailable":
                reason = "adapter_off"
            elif err.status == 409:
                reason = "scan_busy"
        except (KeyError, TypeError, TimeoutError):
            reason = "scan_failed"
        await bridge.async_refresh()
        if not bridge.last_update_success:
            return "offline"
        if finished:
            # A scan that joins an automatic one is not told what that one has
            # already seen. Go by when each device was last seen instead.
            age = self.hass.loop.time() - start + BLUEZ_TTL
            self.found.update(
                f"{bridge.bridge_id}/{c['adapter_id']}/{c['device_key']}"
                for c in bridge.data["candidates"]
                if CANDIDATE_TTL - c["expires_in_s"] <= age
            )
        # Service 0.1.0 reports a disabled adapter as busy.
        if reason and not any(
            a.get("available", a.get("powered")) for a in bridge.data["adapters"]
        ):
            return "adapter_off"
        return reason

    async def async_step_pick(self, user_input=None):
        """Submitting a choice is the approval. Nothing connects before that."""
        if not self.loaded:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            return self.choose()
        if not (pick := user_input.get("candidate")):
            return self.choose("choose" if self.options() else "expired")
        if pick == SCAN_AGAIN:
            return await self.async_step_scan()
        if pick not in self.options():
            return self.choose("expired")
        bid, c = self.runtime.candidates()[pick]
        self.pair_task = self.entry.async_create_background_task(
            self.hass, self.run_pair(bid, c, c["name"]), "Bluadio pairing"
        )
        return await self.async_step_pairing()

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
    def stop_scan(self, bridge, post=None, path=None):
        """End a scan nobody waits for, even if its request is still on the way."""

        async def stop():
            try:
                target = path or "scans/" + (await post)["scan_id"]
                await bridge.client.request("DELETE", target)
            except (BridgeError, KeyError, TypeError):
                pass  # The scan ends by itself.

        self.hass.async_create_background_task(stop(), "Bluadio scan cancellation")

    @callback
    def async_remove(self):
        """Cancel when the user closes the dialog, but not when HA stops."""
        if self.scan_task and not self.scan_task.done():
            self.scan_task.cancel()

        for path, bridge in self.scans.items():
            self.stop_scan(bridge, path=path)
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
        return self.choose(reason)

    async def pair(self, bid, c, name, pending=None):
        rt = self.runtime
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
            if self.prior.get(key) != (sid if sid in speakers else None):
                raise BridgeError("Registration changed. Review the new route.")
            speaker = speakers.get(
                sid, {"name": name, "device_key": key, "routes": {}, "revision": 1}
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
                    },
                )
                pending["job_id"] = job["job_id"]
                await rt.save()
                async with asyncio.timeout(45):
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
        fields = {vol.Required("name", default=speaker["name"]): str}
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
        # Renaming never interrupts playback. Other edits need Stop first.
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
        renamed = name != s["name"]
        waiting = routes if renamed else s.get("rename_pending", {})
        save_speaker(
            rt,
            sid,
            dict(
                s,
                name=name,
                fixed=fixed,
                preferred=None if preferred == drop else preferred,
                revision=s["revision"] + int(renamed),
                routes=routes,
                rename_pending={b: r for b, r in waiting.items() if b in routes},
            ),
        )
        synced = await synchronize(rt, sid)
        if drop:
            await bridge.async_refresh()
        return None, synced
