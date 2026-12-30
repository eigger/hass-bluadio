"""Apply user-approved changes only to the original speaker routes."""

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .api import BridgeError
from .const import DOMAIN


def save_speaker(runtime, sid, speaker):
    entry = runtime.entry
    speakers = dict(entry.data["speakers"])
    if speaker is None:
        speakers.pop(sid, None)
    else:
        speakers[sid] = speaker
    runtime.hass.config_entries.async_update_entry(
        entry, data={**entry.data, "speakers": speakers}
    )


def find_device(runtime, identifier):
    """Look only at this entry's devices, which works on every supported HA."""
    devices = dr.async_get(runtime.hass)
    return next(
        (
            d
            for d in dr.async_entries_for_config_entry(devices, runtime.entry.entry_id)
            if (DOMAIN, identifier) in d.identifiers
        ),
        None,
    )


async def synchronize(runtime, sid):
    """Called under the device lock. A failed route cannot block its peers."""
    speaker = runtime.entry.data["speakers"][sid]
    key = speaker["device_key"]
    deleting = speaker.get("deleting")
    pending = dict(speaker["routes"] if deleting else speaker.get("rename_pending", {}))
    routes = dict(speaker["routes"])
    pending = {b: r for b, r in pending.items() if routes.get(b) == r}
    owner = runtime.owners.get(key)
    for bid, rid in list(pending.items()):
        bridge = runtime.bridges.get(bid)
        if not bridge or not bridge.last_update_success or routes.get(bid) != rid:
            continue
        if owner and owner["bridge_id"] != bid:
            continue  # Never delay Stop behind an unrelated bridge.
        remote = next(
            (s for s in bridge.data["speakers"] if s["speaker_id"] == sid), None
        )
        if remote and (remote["route_id"] != rid or remote["device_key"] != key):
            continue
        try:
            if deleting:
                await bridge.client.request("DELETE", "speakers/" + sid, route=rid)
                del routes[bid]
            else:
                revision = speaker["revision"]
                if remote and remote["name_revision"] > revision:
                    continue
                if (
                    not remote
                    or remote.get("display_name") != speaker["name"]
                    or remote["name_revision"] != revision
                ):
                    await bridge.client.request(
                        "PATCH",
                        "speakers/" + sid,
                        {"display_name": speaker["name"], "name_revision": revision},
                        route=rid,
                    )
            del pending[bid]
        except BridgeError:
            continue
    if (
        runtime.closed
        or runtime.entry.runtime_data is not runtime
        or runtime.entry.data["speakers"].get(sid) != speaker
    ):
        return False
    registry = dr.async_get(runtime.hass)
    device = find_device(runtime, sid)
    if deleting and not routes:
        runtime.ignored[key] = speaker["name"]
        await runtime.save()
        save_speaker(runtime, sid, None)
        entities = er.async_get(runtime.hass)
        if entity_id := entities.async_get_entity_id("media_player", DOMAIN, sid):
            entities.async_remove(entity_id)
        if device:
            registry.async_remove_device(device.id)
        runtime.notify()
    else:
        updated = dict(
            speaker, routes=routes, rename_pending={} if deleting else pending
        )
        for field in ("preferred", "fixed"):
            if updated.get(field) and updated[field] not in routes:
                updated[field] = None
        if updated != speaker:
            save_speaker(runtime, sid, updated)
        if device and device.name != speaker["name"]:
            registry.async_update_device(device.id, name=speaker["name"])
    return not pending


def schedule_sync(runtime):
    """Resume interrupted edits after reload or a bridge refresh."""

    async def resume(sid, key):
        try:
            async with runtime.locks[key]:
                if (
                    not runtime.closed
                    and sid in runtime.entry.data["speakers"]
                    and (
                        key not in runtime.owners
                        or not runtime.entry.data["speakers"][sid].get("deleting")
                    )
                    and key not in runtime.data["pending"]
                ):
                    await synchronize(runtime, sid)
        finally:
            runtime.syncing.discard(sid)

    async def settle(key, bid):
        try:
            if await runtime.settle(key) and not runtime.closed:
                runtime.notify()
                runtime.bridges[bid].async_update_listeners()
        finally:
            runtime.syncing.discard(("session", key))

    if not runtime.closed and runtime.adopt():
        runtime.entry.async_create_background_task(
            runtime.hass, runtime.save(), "Bluadio records"
        )
    interrupted = {k: o for k, o in runtime.owners.items() if runtime.abandoned(k)}
    interrupted.update(runtime.data["pending"])
    for key, record in interrupted.items():
        if (
            not runtime.closed
            and not runtime.locks[key].locked()
            and ("session", key) not in runtime.syncing
            and runtime.online(record)
        ):
            runtime.syncing.add(("session", key))
            runtime.entry.async_create_background_task(
                runtime.hass, settle(key, record["bridge_id"]), "Bluadio recovery"
            )
    for sid, s in runtime.entry.data["speakers"].items():
        if (
            s.get("deleting") or s.get("rename_pending")
        ) and sid not in runtime.syncing:
            runtime.syncing.add(sid)
            runtime.entry.async_create_background_task(
                runtime.hass, resume(sid, s["device_key"]), "Bluadio route sync"
            )
