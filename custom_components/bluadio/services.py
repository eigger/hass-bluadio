"""Administrative actions for one Bluadio device at a time."""

import asyncio
import io
import math
import wave

import voluptuous as vol
from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service

from .api import BridgeError
from .const import DOMAIN
from .registry import delete_speaker, find_device, schedule_sync
from .speaker_flow import pair_candidate


class Tone(HomeAssistantView):
    """Serve a short, faded test signal through HA's signed media URL."""

    url = "/api/bluadio/test.wav"
    name = "api:bluadio:test"

    async def get(self, request):
        return web.Response(body=self.audio, content_type="audio/wav")


def make_tone():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 1, 16000, 0, "NONE", ""))
        out.writeframes(
            bytes(
                round(
                    128
                    + 24
                    * min(1, i / 800, (32000 - i) / 800)
                    * math.sin(math.tau * 440 * i / 16000)
                )
                for i in range(32000)
            )
        )
    return buf.getvalue()


def resolve(hass, device_id, speaker):
    device = dr.async_get(hass).async_get(device_id)
    if device:
        for eid in device.config_entries:
            entry = hass.config_entries.async_get_entry(eid)
            if (
                not entry
                or entry.domain != DOMAIN
                or entry.state is not ConfigEntryState.LOADED
            ):
                continue
            rt = entry.runtime_data
            rt.check_open()
            for ident, record in entry.data[
                "speakers" if speaker else "bridges"
            ].items():
                if (DOMAIN, ident) not in device.identifiers:
                    continue
                if speaker and not record.get("deleting"):
                    return rt, ident
                if not speaker and ident in rt.bridges and ident not in rt.removing:
                    return rt, ident
    raise ServiceValidationError(
        "Select a registered Bluadio speaker."
        if speaker
        else "Select a registered Bluadio proxy."
    )


async def scan(rt, bid):
    bridge = rt.bridges[bid]
    client = bridge.client
    path = "scans/" + (await client.request("POST", "scans", {}))["scan_id"]
    try:
        async with asyncio.timeout(60):
            while True:
                result = await client.request("GET", path)
                if result["status"] != "running":
                    break
                await asyncio.sleep(1)
    except TimeoutError as err:
        raise BridgeError("Scan timed out. Check the proxy and scan again.") from err
    if result["status"] != "completed":
        raise BridgeError("Scan failed. Check Bluetooth and scan again.")
    await bridge.async_refresh()
    rt.check_open()
    if not bridge.last_update_success:
        raise BridgeError("Proxy offline. Reconnect and scan again.")
    seen = {c["candidate_id"] for c in result["candidates"]}
    return {
        "candidates": [
            {
                k: c[k]
                for k in (
                    "candidate_id",
                    "name",
                    "address_suffix",
                    "adapter_id",
                    "capability",
                    "paired",
                )
                if k in c
            }
            for proxy, c in rt.candidates(candidate_ids=seen).values()
            if proxy == bid
        ]
    }


async def handle(call):
    hass = call.hass
    data = call.data
    action = call.service
    rt, ident = resolve(hass, data["device_id"], action in ("test", "remove"))
    speakers = rt.entry.data["speakers"]
    if action == "remove":
        delete_speaker(rt, ident)
        schedule_sync(rt)
        return None
    if action == "test":
        entity = er.async_get(hass).async_get_entity_id("media_player", DOMAIN, ident)
        if not entity or not hass.states.get(entity):
            raise ServiceValidationError("Enable the speaker's media player first.")
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": entity,
                "media_content_type": "music",
                "media_content_id": Tone.url,
                "announce": True,
            },
            blocking=True,
            context=call.context,
        )
        return None
    if action == "list_speakers":
        return {
            "speakers": [
                {"device_id": device.id, "name": s["name"]}
                for sid, s in speakers.items()
                if ident in s["routes"]
                and not s.get("deleting")
                and (device := find_device(rt, sid))
            ]
        }
    if action == "scan":
        return await scan(rt, ident)
    bridge = rt.bridges[ident]
    await bridge.async_refresh()
    rt.check_open()
    if action == "diagnose":
        if not bridge.last_update_success:
            return {"online": False}
        state = bridge.data
        ble = getattr(rt, "ble", None)
        return {
            "online": True,
            "service_version": state.get("service_version"),
            "adapters": [
                {
                    "available": a.get("available", a.get("powered")),
                    "error_code": a.get("error_code"),
                    "active_speakers": len(a.get("active_speaker_ids", [])),
                }
                for a in state["adapters"]
            ],
            "speaker_count": len(state["speakers"]),
            "errors": [
                s["error_code"] for s in state["speakers"] if s.get("error_code")
            ],
            **({"ble_proxy": ble.diagnostics(ident)} if ble is not None else {}),
        }
    matches = [
        c
        for bid, c in rt.candidates(candidate_ids={data["candidate_id"]}).values()
        if bid == ident
    ]
    if len(matches) != 1:
        raise ServiceValidationError(
            "Candidate unavailable. Scan this proxy again and check the candidate ID."
        )
    c = matches[0]
    shown = {s["device_key"]: sid for sid, s in speakers.items()}
    task = rt.entry.async_create_background_task(
        hass, pair_candidate(rt, ident, c, c["name"], shown), "Bluadio service pairing"
    )
    await asyncio.shield(task)


async def async_setup(hass):
    view = Tone()
    view.audio = await hass.async_add_executor_job(make_tone)
    hass.http.register_view(view)
    for action in ("scan", "pair", "list_speakers", "test", "remove", "diagnose"):
        fields = {vol.Required("device_id"): str}
        if action == "pair":
            fields[vol.Required("candidate_id")] = vol.All(str, vol.Length(min=1))
        response = (
            SupportsResponse.ONLY
            if action in ("scan", "list_speakers", "diagnose")
            else SupportsResponse.NONE
        )
        async_register_admin_service(
            hass, DOMAIN, action, handle, vol.Schema(fields), supports_response=response
        )
