"""Approval and route management in the Home Assistant UI."""

import asyncio
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .api import BridgeError
from .const import DOMAIN


class Options(config_entries.OptionsFlow):
    @property
    def runtime(self):
        return self.config_entry.runtime_data

    @property
    def speakers(self):
        return self.config_entry.data["speakers"]

    def save(self, sid, speaker):
        speakers = dict(self.speakers)
        if speaker:
            speakers[sid] = speaker
        else:
            del speakers[sid]
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, "speakers": speakers}
        )

    async def async_step_init(self, user_input=None):
        if self.runtime.data["pending"]:
            for key in list(self.runtime.data["pending"]):
                if not self.runtime.locks[key].locked():
                    async with self.runtime.locks[key]:
                        try:
                            await self.runtime.recover_pair(key)
                        except BridgeError:
                            pass
        choices = ["approve", "scan", "discovery", "proxy"]
        if self.speakers:
            choices.append("manage")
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
            f"{bid}/{c['scan_id']}/{c['candidate_id']}": (bid, c)
            for bid, b in self.runtime.bridges.items()
            if b.last_update_success
            for c in b.data["candidates"]
            if c["expires_in_s"] > 0 and c["capability"] == "a2dp_sink"
        }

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
                        if result["status"] != "pending":
                            break
                        await asyncio.sleep(1)
                if result["status"] != "succeeded" or result["speaker_id"] != sid:
                    raise BridgeError("Pairing failed.")
                pending["route_id"] = result["route_id"]
                await rt.save()
            finally:
                await rt.release(key)
            await rt.recover_pair(key)
            await rt.bridges[bid].async_refresh()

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
        if user_input:
            key = s["device_key"]
            async with self.runtime.locks[key]:
                if key in self.runtime.owners or self.speakers.get(sid) != s:
                    return self.async_abort(reason="busy")
                remove = user_input.get("remove", False)
                if s.get("deleting") and not remove:
                    return self.async_abort(reason="busy")
                updated = dict(
                    s,
                    name=user_input["name"],
                    fixed=user_input["proxy"]
                    if user_input["proxy"] != "auto"
                    else None,
                    revision=s["revision"] + 1,
                    deleting=remove,
                )
                self.save(sid, updated)
                try:
                    for bid, route in s["routes"].items():
                        client = self.runtime.bridges[bid].client
                        if remove:
                            await client.request(
                                "DELETE", "speakers/" + sid, route=route
                            )
                            updated = dict(
                                updated,
                                routes={
                                    k: v
                                    for k, v in updated["routes"].items()
                                    if k != bid
                                },
                            )
                            self.save(sid, updated)
                        elif updated["name"] != s["name"]:
                            await client.request(
                                "PATCH",
                                "speakers/" + sid,
                                {
                                    "display_name": updated["name"],
                                    "name_revision": updated["revision"],
                                },
                                route=route,
                            )
                except BridgeError:
                    return self.async_abort(reason="failed")
                registry = dr.async_get(self.hass)
                device = registry.async_get_device(identifiers={(DOMAIN, sid)})
                if remove:
                    self.save(sid, None)
                    entities = er.async_get(self.hass)
                    if entity_id := entities.async_get_entity_id(
                        "media_player", DOMAIN, sid
                    ):
                        entities.async_remove(entity_id)
                    if device:
                        registry.async_remove_device(device.id)
                elif device:
                    registry.async_update_device(device.id, name=updated["name"])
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
