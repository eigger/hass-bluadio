"""A stateful stand-in for the service, shared by tests."""

import asyncio
from copy import deepcopy

from homeassistant.helpers import device_registry as dr

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.picker import FLOWS
from custom_components.bluadio.registry import (
    delete_speaker,
    find_device,
    schedule_sync,
)


def missing(status):
    err = BridgeError(f"Bluadio HTTP {status}.")
    err.status = status
    return err


class Peer:
    """Leases, one pairing job and routes, with injectable pauses and faults."""

    def __init__(self, contract):
        http = contract["http"]
        self.state = http["GET /v1/state"]["response"]
        self.template = self.state["speakers"].pop()
        self.candidate = http["GET /v1/scans/{scan_id}"]["response"]["candidates"][0]
        self.candidate["expires_in_s"] = 600  # Seen just now.
        self.state["candidates"] = [self.candidate]
        self.update = http["GET /v1/update"]["response"]
        self.calls = []
        self.requests = []
        self.lease = {}
        self.job = None
        self.finish = True
        self.scan_starts = "completed"
        self.scanned = []  # What the scan itself reports.
        self.fault = {}
        self.drains = 0
        self.gates = {}

    def pause(self, method, prefix):
        gate = self.gates[(method, prefix)] = (asyncio.Event(), asyncio.Event())
        return gate

    def count(self, method, prefix):
        return sum(m == method and p.startswith(prefix) for m, p in self.calls)

    async def request(self, client, method, path, body=None, *, route=None, **kw):
        self.calls.append((method, path))
        self.requests.append((method, path, kw.get("params")))
        result = self.respond(method, path, body, route)
        for (m, prefix), (reached, resume) in list(self.gates.items()):
            if m == method and path.startswith(prefix):
                reached.set()
                await resume.wait()
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)

    def respond(self, method, path, body, route):
        for (m, prefix), err in self.fault.items():
            if m == method and path.startswith(prefix):
                return err
        if path == "state":
            return self.state
        if path in ("update", "update/check"):
            return self.update
        if path == "leases":
            self.lease = dict(body, status="active")
            return self.lease
        if path.startswith("leases/"):
            if method == "DELETE" and self.job and self.job["status"] == "pending":
                self.job["status"] = "cancelled"
            if self.drains:
                self.drains -= 1
                return dict(self.lease, status="draining", termination_confirmed=False)
            return dict(self.lease, status="released", termination_confirmed=True)
        if path == "pairings":
            self.job = {"status": "pending", "speaker_id": body["speaker_id"]}
            if self.finish:
                self.succeed()
            return {"job_id": "job"}
        if path == "pairings/job":
            if method == "DELETE" and self.job["status"] == "pending":
                self.job["status"] = "cancelled"
            return self.job
        if path == "scans":
            self.scan = self.scan_starts
            return {"scan_id": "scan"}
        if path == "scans/scan":
            if method == "DELETE":  # The service expires the scan's finds.
                mine = ("scan", self.candidate["scan_id"])
                self.state["candidates"] = [
                    c for c in self.state["candidates"] if c["scan_id"] not in mine
                ]
                self.scanned = []
            return {"status": self.scan, "candidates": self.scanned}
        if path == "discovery":
            self.state["discovery_enabled"] = body["enabled"]
            return {}
        if path == "session":
            return None
        if path.startswith("requests/"):
            return missing(404)
        if path.startswith("speakers/") and method == "DELETE":
            self.state["speakers"] = []
            return {"unpair_status": "not_requested"}
        if path.startswith("speakers/") and method == "PATCH":
            return {}
        raise AssertionError((method, path))

    def succeed(self):
        sid = self.job["speaker_id"]
        self.job.update(status="succeeded", route_id=self.template["route_id"])
        self.state["speakers"] = [dict(self.template, speaker_id=sid)]


async def add(hass, entry):
    """Open "Add speaker". One screen lists what a scan finds as it runs."""
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "audio"), context={"source": "user"}
    )
    return result.get("flow_id"), result


def dialog(hass, fid):
    return hass.data[FLOWS][fid]


def choices(hass, fid):
    """The rows the dialog shows now."""
    return {o["value"]: o["label"] for o in dialog(hass, fid).state()["options"]}


async def scanned(hass, fid):
    """Wait for the running scan to end."""
    await until(lambda: not dialog(hass, fid).running)


async def search(hass, entry):
    """Open "Add speaker" and let the scan finish."""
    fid, result = await add(hass, entry)
    if fid is not None and result["type"] == "form":
        await scanned(hass, fid)
    return fid, result


async def approve(hass, entry, peer):
    fid, _ = await search(hass, entry)
    c = peer.candidate
    pick = "/".join((peer.state["bridge_id"], c["adapter_id"], c["device_key"]))
    flow = hass.config_entries.subentries
    return fid, await flow.async_configure(fid, {"candidate": pick})


async def finish(hass, fid, result):
    async with asyncio.timeout(5):
        while result["type"] == "progress":
            await asyncio.sleep(0.01)
            result = await hass.config_entries.subentries.async_configure(fid)
    return result


async def edit(hass, entry, sid, **values):
    """Reconfigure a speaker. Unset fields keep the form's defaults."""
    (subentry,) = [s for s in entry.subentries.values() if s.unique_id == "group:audio"]
    flow = hass.config_entries.subentries
    form = await flow.async_init(
        (entry.entry_id, "audio"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )
    form = await flow.async_configure(form["flow_id"], {"device": sid})
    if form["type"] == "menu":
        form = await flow.async_configure(
            form["flow_id"], {"next_step_id": "device_settings"}
        )
    section_names = {str(k) for k in form["data_schema"].schema}
    payload = {name: {} for name in section_names}
    for key, val in values.items():
        if key in section_names and isinstance(val, dict):
            payload[key] = val
        elif (
            key in ("name", "proxy", "preferred", "remove_route")
            and "output" in payload
        ):
            payload["output"][key] = val
        elif key == "keep_connected" and "connection" in payload:
            payload["connection"][key] = val
        else:
            payload[key] = val
    return await flow.async_configure(form["flow_id"], payload)


def delete(hass, entry, sid):
    """Request cleanup for a single speaker, including interrupted removal tests."""
    delete_speaker(entry.runtime_data, sid)
    if device := find_device(entry.runtime_data, sid):
        dr.async_get(hass).async_remove_device(device.id)
    if not entry.runtime_data.closed:
        schedule_sync(entry.runtime_data)


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


async def settled(hass, entry):
    """Wait for update listeners and the cleanup they start."""
    await hass.async_block_till_done()
    await until(lambda: not entry.runtime_data.syncing)
    await hass.async_block_till_done()
