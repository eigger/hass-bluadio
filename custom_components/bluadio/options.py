"""Approval and route management in the Home Assistant UI."""

import asyncio
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import device_registry as dr

from .api import BridgeError
from .const import DOMAIN
from .registry import save_speaker, synchronize


class Options(config_entries.OptionsFlow):
    @property
    def runtime(self):
        return self.config_entry.runtime_data

    @property
    def speakers(self):
        return self.config_entry.data["speakers"]

    async def async_step_init(self, user_input=None):
        if self.runtime.data["pending"]:
            for key in list(self.runtime.data["pending"]):
                if not self.runtime.locks[key].locked():
                    async with self.runtime.locks[key]:
                        try:
                            await self.runtime.recover_pair(key)
                        except BridgeError:
                            pass
        choices = ["approve", "scan", "discovery", "ignore", "proxy"]
        if self.switches():
            choices.append("switch")
        if self.runtime.ignored:
            choices.append("restore")
        if self.runtime.data["pending"]:
            choices.append("cancel")
        if self.speakers:
            choices.append("manage")
            if any(len(s["routes"]) > 1 for s in self.speakers.values()):
                choices.append("remove_route")
        return self.async_show_menu(step_id="init", menu_options=choices)

    def proxies(self):
        return {
            k: b.client.base.split("/v1/")[0] for k, b in self.runtime.bridges.items()
        }

    async def async_step_proxy(self, user_input=None):
        if not user_input:
            return self.async_show_form(
                step_id="proxy",
                data_schema=vol.Schema(
                    {
                        vol.Required("bridge"): vol.In(self.proxies()),
                        vol.Required("remove", default=False): bool,
                    }
                ),
            )
        bid = user_input["bridge"]
        entry = self.config_entry
        if self.runtime.owners or self.runtime.data["pending"]:
            return self.async_abort(reason="busy")
        if not user_input["remove"]:
            self.hass.async_create_task(
                self.hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={
                        "source": "reauth",
                        "entry_id": entry.entry_id,
                        "bridge_id": bid,
                        "unique_id": DOMAIN,
                    },
                    data=entry.data,
                )
            )
            return self.async_abort(reason="reauth")
        if len(self.runtime.bridges) == 1 or any(
            bid in s["routes"] for s in self.speakers.values()
        ):
            return self.async_abort(reason="in_use")
        try:
            await self.runtime.bridges[bid].client.request("DELETE", "session")
        except BridgeError:
            return self.async_abort(reason="failed")
        data = dict(entry.data)
        for field in ("bridges", "scopes"):
            data[field] = {k: v for k, v in data.get(field, {}).items() if k != bid}
        self.hass.config_entries.async_update_entry(entry, data=data)
        registry = dr.async_get(self.hass)
        if device := registry.async_get_device(identifiers={(DOMAIN, bid)}):
            registry.async_remove_device(device.id)
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data={})

    async def async_step_scan(self, user_input=None):
        if user_input:
            try:
                await self.runtime.bridges[user_input["bridge"]].client.request(
                    "POST", "scans", {}
                )
            except BridgeError:
                return self.async_abort(reason="failed")
            return self.async_abort(reason="scanning")
        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema({vol.Required("bridge"): vol.In(self.proxies())}),
        )

    async def async_step_discovery(self, user_input=None):
        if user_input:
            b = self.runtime.bridges[user_input["bridge"]]
            try:
                await b.client.request(
                    "PUT", "discovery", {"enabled": user_input["enabled"]}
                )
                await b.async_refresh()
            except BridgeError:
                return self.async_abort(reason="failed")
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="discovery",
            data_schema=vol.Schema(
                {
                    vol.Required("bridge"): vol.In(self.proxies()),
                    vol.Required("enabled"): bool,
                }
            ),
        )

    def candidates(self):
        return {
            k: (bid, c)
            for k, (bid, c) in self.runtime.candidates().items()
            if c["device_key"] not in self.runtime.ignored
        }

    async def async_step_ignore(self, user_input=None):
        options = {
            c["device_key"]: f"{c['name']} · {c['address_suffix']}"
            for _, c in self.candidates().values()
            if not any(
                s["device_key"] == c["device_key"] for s in self.speakers.values()
            )
        }
        return await self.visibility("ignore", options, user_input)

    async def async_step_restore(self, user_input=None):
        return await self.visibility("restore", dict(self.runtime.ignored), user_input)

    async def visibility(self, step, options, user_input):
        if not options:
            return self.async_abort(reason="expired")
        if not user_input:
            return self.async_show_form(
                step_id=step,
                data_schema=vol.Schema({vol.Required("speaker"): vol.In(options)}),
            )
        key = user_input["speaker"]
        if key not in options:
            return self.async_abort(reason="expired")
        if step == "restore":
            self.runtime.ignored.pop(key, None)
        else:
            self.runtime.ignored[key] = options[key]
        await self.runtime.save()
        self.runtime.notify()
        return self.async_create_entry(data={})

    async def async_step_approve(self, user_input=None):
        candidates = self.candidates()
        if user_input:
            if user_input["candidate"] not in candidates:
                return self.async_abort(reason="expired")
            bid, c = candidates[user_input["candidate"]]
            try:
                await self.pair(bid, c, user_input.get("name") or c["name"])
            except (BridgeError, TimeoutError):
                return self.async_abort(reason="failed")
            return self.async_create_entry(data={})
        if not candidates:
            return self.async_abort(reason="expired")
        self.prior = {s["device_key"]: sid for sid, s in self.speakers.items()}
        labels = {
            k: f"{c['name']} ({c['address_suffix']}) — {self.proxies()[bid]} / {c['adapter_id']}"
            for k, (bid, c) in candidates.items()
        }
        return self.async_show_form(
            step_id="approve",
            data_schema=vol.Schema(
                {vol.Required("candidate"): vol.In(labels), vol.Optional("name"): str}
            ),
        )

    async def pair(self, bid, c, name):
        rt = self.runtime
        key = c["device_key"]
        async with rt.locks[key]:
            sid = next(
                (i for i, s in self.speakers.items() if s["device_key"] == key),
                str(uuid4()),
            )
            if self.prior.get(key) != (sid if sid in self.speakers else None):
                raise BridgeError("Registration changed. Review the new route.")
            speaker = self.speakers.get(
                sid, {"name": name, "device_key": key, "routes": {}, "revision": 1}
            )
            if bid in speaker["routes"]:
                return
            if speaker.get("deleting") or key in rt.data["pending"] or key in rt.owners:
                raise BridgeError("Resolve the previous operation first.")
            pending = rt.data["pending"][key] = {
                "speaker_id": sid,
                "bridge_id": bid,
                "name": speaker["name"],
                "request_id": str(uuid4()),
            }
            await rt.save()
            client = rt.bridges[bid].client
            try:
                owner = await rt.acquire(key, sid, bid, c["adapter_id"])
                if pending.get("cancelled"):
                    raise BridgeError("Pairing cancelled.")
                pending["submitted"] = True
                await rt.save()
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
                        result = await client.request(
                            "GET", "pairings/" + job["job_id"]
                        )
                        if result["status"] != "pending" or pending.get("cancelled"):
                            break
                        await asyncio.sleep(1)
                if result["status"] != "succeeded" or result["speaker_id"] != sid:
                    raise BridgeError("Pairing failed.")
                pending["route_id"] = result["route_id"]
                await rt.save()
            except (asyncio.CancelledError, TimeoutError):
                pending["cancelled"] = True
                await rt.save()
                raise
            finally:
                await rt.release(key)
            await rt.recover_pair(key)
            await rt.bridges[bid].async_refresh()
            rt.notify()

    def switches(self):
        options = {}
        for key, owner in self.runtime.owners.items():
            if owner["purpose"] != "playback" or key in self.runtime.uncertain:
                continue
            source = self.speakers.get(owner["speaker_id"])
            if not source:
                continue
            bid = owner["bridge_id"]
            b = self.runtime.bridges[bid]
            if not b.last_update_success:
                continue
            for sid, s in self.speakers.items():
                if (
                    s["device_key"] not in self.runtime.owners
                    and s.get("fixed") in (None, bid)
                    and any(
                        r["speaker_id"] == sid
                        and r["route_id"] == s["routes"].get(bid)
                        and r["adapter_id"] == owner["adapter_id"]
                        for r in b.data["speakers"]
                    )
                ):
                    options[owner["lease_id"] + "/" + sid] = (
                        key,
                        f"{source['name']} → {s['name']} · {sid[:8]}",
                    )
        return options

    async def async_step_switch(self, user_input=None):
        choices = self.switches()
        if not user_input:
            return self.async_show_form(
                step_id="switch",
                data_schema=vol.Schema(
                    {
                        vol.Required("target"): vol.In(
                            {i: label for i, (_, label) in choices.items()}
                        )
                    }
                ),
            )
        pick = user_input["target"]
        if pick not in choices:
            return self.async_abort(reason="busy")
        try:
            await self.runtime.switch(choices[pick][0], *pick.split("/"))
        except BridgeError:
            return self.async_abort(reason="failed")
        return self.async_create_entry(data={})

    async def async_step_cancel(self, user_input=None):
        pending = self.runtime.data["pending"]
        if not user_input:
            return self.async_show_form(
                step_id="cancel",
                data_schema=vol.Schema(
                    {
                        vol.Required("job"): vol.In(
                            {p["request_id"]: p["name"] for p in pending.values()}
                        )
                    }
                ),
            )
        for key, p in list(pending.items()):
            if p["request_id"] != user_input["job"]:
                continue
            p["cancelled"] = True
            await self.runtime.save()
            try:
                if p.get("job_id"):
                    await self.runtime.bridges[p["bridge_id"]].client.request(
                        "DELETE", "pairings/" + p["job_id"]
                    )
                async with self.runtime.locks[key]:
                    if pending.get(key) is p:
                        await self.runtime.recover_pair(key)
            except BridgeError:
                return self.async_abort(reason="failed")
            return self.async_create_entry(data={})
        return self.async_abort(reason="expired")

    async def async_step_remove_route(self, user_input=None):
        if not user_input:
            self.removable = {
                rid: (sid, bid)
                for sid, s in self.speakers.items()
                if len(s["routes"]) > 1
                for bid, rid in s["routes"].items()
            }
            labels = {
                rid: f"{self.speakers[sid]['name']} · {self.proxies()[bid]}"
                for rid, (sid, bid) in self.removable.items()
            }
            return self.async_show_form(
                step_id="remove_route",
                data_schema=vol.Schema({vol.Required("route"): vol.In(labels)}),
            )
        rid = user_input["route"]
        sid, bid = self.removable[rid]
        speaker = self.speakers.get(sid)
        if not speaker:
            return self.async_abort(reason="expired")
        key = speaker["device_key"]
        async with self.runtime.locks[key]:
            current = self.speakers.get(sid)
            if (
                not current
                or current.get("deleting")
                or len(current["routes"]) <= 1
                or current["routes"].get(bid) != rid
            ):
                return self.async_abort(reason="expired")
            if (
                key in self.runtime.owners
                or key in self.runtime.data["pending"]
                or current.get("fixed") == bid
            ):
                return self.async_abort(reason="busy")
            try:
                await self.runtime.bridges[bid].client.request(
                    "DELETE", "speakers/" + sid, route=rid
                )
            except BridgeError:
                return self.async_abort(reason="failed")
            save_speaker(
                self.runtime,
                sid,
                dict(
                    current,
                    routes={b: r for b, r in current["routes"].items() if b != bid},
                ),
            )
            await self.runtime.bridges[bid].async_refresh()
            return self.async_create_entry(data={})

    async def async_step_manage(self, user_input=None):
        if user_input:
            self.sid = user_input["speaker"]
            return await self.async_step_edit()
        return self.async_show_form(
            step_id="manage",
            data_schema=vol.Schema(
                {
                    vol.Required("speaker"): vol.In(
                        {i: s["name"] + " · " + i[:8] for i, s in self.speakers.items()}
                    )
                }
            ),
        )

    async def async_step_edit(self, user_input=None):
        sid = self.sid
        if sid not in self.speakers:
            return self.async_abort(reason="expired")
        s = self.speakers[sid]
        if not user_input:
            self.original = s
        if user_input:
            key = s["device_key"]
            async with self.runtime.locks[key]:
                if (
                    key in self.runtime.owners
                    or key in self.runtime.data["pending"]
                    or self.speakers.get(sid) != s
                ):
                    return self.async_abort(reason="busy")
                if self.original != s:
                    return self.async_abort(reason="busy")
                remove = user_input.get("remove", False)
                if s.get("deleting") and not remove:
                    return self.async_abort(reason="busy")
                name = user_input["name"].strip()
                if not name:
                    return self.async_abort(reason="failed")
                changed = name != s["name"]
                fixed = user_input["proxy"]
                if fixed != "auto" and fixed not in s["routes"]:
                    return self.async_abort(reason="expired")
                updated = dict(
                    s,
                    name=name,
                    fixed=None if fixed == "auto" else fixed,
                    revision=s["revision"] + int(changed),
                    deleting=remove,
                    rename_pending=s["routes"]
                    if changed
                    else s.get("rename_pending", {}),
                )
                save_speaker(self.runtime, sid, updated)
                if not await synchronize(self.runtime, sid):
                    return self.async_abort(reason="deferred")
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="edit",
            data_schema=vol.Schema(
                {
                    vol.Required("name", default=s["name"]): str,
                    vol.Required("proxy", default=s.get("fixed") or "auto"): vol.In(
                        ["auto", *s["routes"]]
                    ),
                    vol.Optional("remove", default=False): bool,
                }
            ),
        )
