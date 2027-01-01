"""Hardware-free cross-project checks for the isolated TLS lab."""

import asyncio
from collections import Counter

from homeassistant.core import CoreState
from homeassistant.setup import async_setup_component


async def setup_automation(hass):
    """Use an HA event trigger and resolve the target through the event data."""
    # Automations attach their triggers only once Home Assistant is running.
    hass.set_state(CoreState.running)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Bluadio test speech",
                    "triggers": [
                        {"trigger": "event", "event_type": "bluadio_test_speech"}
                    ],
                    "actions": [
                        {
                            "action": "tts.speak",
                            "target": {"entity_id": "tts.demo"},
                            "data": {
                                "media_player_entity_id": "{{ trigger.event.data.player }}",
                                "message": "hello",
                                "cache": False,
                            },
                        }
                    ],
                }
            ]
        },
    )


async def enroll(hass, server, api, bid, pin):
    """Use the service's TXT record and HA's actual Zeroconf converter."""
    from bluadio.discovery import record
    from homeassistant.components.zeroconf.discovery import info_from_service

    discovery = info_from_service(record(bid, server.port, ["127.0.0.1"]))
    assert discovery and discovery.properties["bridge_id"] == bid
    flow = hass.config_entries.flow
    form = await flow.async_init(
        "bluadio", context={"source": "zeroconf"}, data=discovery
    )
    assert form["type"] == "form"
    values = form["data_schema"]({"fingerprint": pin, "code": api.issue()})
    assert values["address"] == str(server.make_url("/").origin())
    return await flow.async_configure(form["flow_id"], values)


async def race_approval(hass, rt, peers, add):
    """Two forms opened before either submission. Keep pairing past a full TTL."""
    bids = list(peers)[:2]
    flow = hass.config_entries.subentries
    forms = [await add(bid) for bid in bids]
    for bid in bids:
        peers[bid][0].gate.clear()

    async def submit(fid, bid):
        c = next(c for c in rt.bridges[bid].data["candidates"] if c["name"] == "Room")
        result = await flow.async_configure(
            fid, {"candidate": "/".join([bid, c["adapter_id"], c["device_key"]])}
        )
        if result.get("step_id") == "approve":
            result = await flow.async_configure(
                fid, {"speaker": True, "features": False}
            )
        while result["type"] == "progress":
            await asyncio.sleep(0.1)
            result = await flow.async_configure(fid)
        return result

    async with asyncio.timeout(35), asyncio.TaskGroup() as group:
        jobs = [
            group.create_task(submit(fid, bid))
            for fid, bid in zip(forms, bids, strict=True)
        ]
        try:
            while not any(p[0].pairs for p in peers.values()):
                await asyncio.sleep(0.1)
            await asyncio.sleep(16)
            (winner,) = [bid for bid in bids if peers[bid][0].pairs]
            fake, api, _, _ = peers[winner]
            assert fake.counts["renew"] >= 3 and api.proxy.book.live()[0]["ttl_s"] > 5
        finally:
            for bid in bids:
                peers[bid][0].gate.set()
    # The second approval is refused in its own dialog, which stays open.
    assert sorted(j.result()["type"] for j in jobs) == ["abort", "form"]
    for fid, job in zip(forms, jobs, strict=True):
        result = job.result()
        if result["type"] == "form":
            assert result["errors"]["base"] == "failed"
            flow.async_abort(fid)
        else:
            assert result["reason"] == "added"
    await hass.async_block_till_done()
    assert sum(len(p[0].pairs) for p in peers.values()) == 1
    assert (
        len(rt.entry.data["speakers"])
        == len(hass.states.async_all("media_player"))
        == 1
    )
    return winner


def measure(fake, request):
    if not hasattr(fake, "counts"):
        fake.counts = Counter()
    resource = request.path.split("/")[2]
    key = None
    if request.method == "POST":
        key = "command" if resource == "speakers" else resource
    elif request.method == "PUT" and resource == "leases":
        key = "renew"
    elif request.method == "DELETE":
        key = "delete_" + resource
    elif resource == "events":
        key = "websocket"
    if key:
        fake.counts[key] += 1


def check_counts(peers):
    totals = Counter()
    for index, (fake, _, _, _) in enumerate(peers.values()):
        print(
            "proxy",
            index,
            dict(fake.counts),
            "connections",
            len(fake.connections),
            "plays",
            len(fake.plays),
        )
        totals.update(fake.counts)
        assert fake.counts["websocket"] >= 1
        assert fake.counts["enroll"] == 1
        assert fake.counts["delete_session"] == 1
    assert totals["pairings"] == 6
    assert totals["leases"] == 9
    assert totals["command"] == 5
    assert sum(len(p[0].plays) for p in peers.values()) == 3
