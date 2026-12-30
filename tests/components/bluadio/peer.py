"""A stateful stand-in for the service, shared by tests."""

import asyncio
from copy import deepcopy

from custom_components.bluadio.api import BridgeError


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
        self.state["candidates"] = [self.candidate]
        self.update = http["GET /v1/update"]["response"]
        self.calls = []
        self.lease = {}
        self.job = None
        self.finish = True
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
        if path == "update":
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


async def approve(hass, entry, peer):
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    await flow.async_configure(fid, {"next_step_id": "approve"})
    c = peer.candidate
    pick = "/".join((peer.state["bridge_id"], c["adapter_id"], c["device_key"]))
    return fid, await flow.async_configure(fid, {"candidate": pick})


async def finish(hass, fid, result):
    async with asyncio.timeout(5):
        while result["type"] == "progress":
            await asyncio.sleep(0.01)
            result = await hass.config_entries.options.async_configure(fid)
    return result


async def until(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)
