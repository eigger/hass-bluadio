"""Keep speaker records, their subentries and the proxies in step.

The records in entry.data are the only source of routes. Home Assistant drops a
subentry and its data without asking the integration, so a subentry holds nothing
that is needed to clean up a proxy.
"""

from types import MappingProxyType

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .api import BridgeError
from .const import DOMAIN

SPEAKER = "speaker"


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


def find_subentry(entry, sid):
    return next(
        (
            s
            for s in entry.subentries.values()
            if s.subentry_type == SPEAKER and s.unique_id == sid
        ),
        None,
    )


def set_title(runtime, sid, name):
    subentry = find_subentry(runtime.entry, sid)
    if subentry and subentry.title != name:
        runtime.hass.config_entries.async_update_subentry(
            runtime.entry, subentry, title=name
        )


def link(runtime, sid):
    """Show a recorded speaker as a subentry. Safe to repeat after any step."""
    entry = runtime.entry
    speaker = entry.data["speakers"][sid]
    if not (subentry := find_subentry(entry, sid)):
        subentry = ConfigSubentry(
            data=MappingProxyType({}),
            subentry_type=SPEAKER,
            title=speaker["name"],
            unique_id=sid,
        )
        runtime.hass.config_entries.async_add_subentry(entry, subentry)
    target = subentry.subentry_id
    if speaker.get("subentry_id") != target:
        save_speaker(runtime, sid, dict(speaker, subentry_id=target))
    # Move the entity first. Home Assistant deletes entities that still belong to
    # a subentry their device has left.
    entities = er.async_get(runtime.hass)
    entity_id = entities.async_get_entity_id("media_player", DOMAIN, sid)
    if entity_id and entities.async_get(entity_id).config_subentry_id != target:
        entities.async_update_entity(entity_id, config_subentry_id=target)
    if device := find_device(runtime, sid):
        move_device(dr.async_get(runtime.hass), device, entry, target)


def move_device(devices, device, entry, target):
    """Make the device belong to this subentry only."""
    if hasattr(device, "config_subentry_id"):
        # Newer Home Assistant versions allow one owner and move it in one step.
        if device.config_subentry_id != target:
            devices.async_update_device(device.id, new_config_subentry_id=target)
        return
    owned = device.config_entries_subentries[entry.entry_id]
    if target not in owned:
        devices.async_update_device(
            device.id,
            add_config_entry_id=entry.entry_id,
            add_config_subentry_id=target,
        )
    for old in owned - {target}:
        devices.async_update_device(
            device.id,
            remove_config_entry_id=entry.entry_id,
            remove_config_subentry_id=old,
        )


def mark_deleted(runtime):
    """Find speakers whose own subentry the user deleted. Return whether any.

    A record without a subentry_id has never been shown, so it is not deleted.
    This runs before anything that could link or confirm a route, because the
    subentry may have been deleted while the integration was not running.
    """
    entry = runtime.entry
    deleted = False
    for sid, speaker in list(entry.data["speakers"].items()):
        if (
            speaker.get("deleting")
            or not speaker.get("subentry_id")
            or find_subentry(entry, sid)
        ):
            continue
        save_speaker(runtime, sid, dict(speaker, deleting=True))
        if pending := runtime.data["pending"].get(speaker["device_key"]):
            pending["cancelled"] = True
        deleted = True
    return deleted


def reconcile(runtime):
    """Apply what the user did to subentries on the integration page.

    A subentry without a record is left alone.
    """
    if runtime.closed:
        return
    entry = runtime.entry
    deleted = mark_deleted(runtime)
    for sid, speaker in list(entry.data["speakers"].items()):
        if speaker.get("deleting"):
            continue
        link(runtime, sid)
        if find_subentry(entry, sid).title != speaker["name"]:
            entry.async_create_background_task(
                runtime.hass, rename(runtime, sid), "Bluadio rename"
            )
    if deleted:
        schedule_sync(runtime)


async def rename(runtime, sid):
    """Take over a title changed on the integration page."""
    entry = runtime.entry
    async with runtime.locks[entry.data["speakers"][sid]["device_key"]]:
        speaker = entry.data["speakers"].get(sid)
        subentry = find_subentry(entry, sid)
        if runtime.closed or not speaker or speaker.get("deleting") or not subentry:
            return
        name = subentry.title.strip()
        if not name:
            set_title(runtime, sid, speaker["name"])
        elif name != speaker["name"]:
            speaker = dict(
                speaker,
                name=name,
                revision=speaker["revision"] + 1,
                rename_pending=speaker["routes"],
            )
            save_speaker(runtime, sid, speaker)
            set_title(runtime, sid, name)
            await synchronize(runtime, sid)


async def purge(runtime, sid):
    """Stop a deleted speaker, then remove its routes. Called under the lock."""
    key = runtime.entry.data["speakers"][sid]["device_key"]
    pending = runtime.data["pending"].get(key)
    owner = runtime.owners.get(key)
    if any(record and not runtime.online(record) for record in (pending, owner)):
        return  # The next refresh of that proxy tries again.
    try:
        if owner and owner["purpose"] == "playback":
            await runtime.release(key, wait=True)
        if pending:
            pending["cancelled"] = True
            await runtime.save()
            await runtime.recover_pair(key)
        elif key in runtime.owners:
            await runtime.release(key, wait=True)
    except BridgeError:
        return
    await synchronize(runtime, sid)


async def discard(bridge, sid, route):
    """Delete a route. One the service does not know is already gone."""
    try:
        await bridge.client.request("DELETE", "speakers/" + sid, route=route)
    except BridgeError as err:
        if err.status != 404:
            raise


async def remove_proxy(runtime, bid):
    """Forget one proxy and only its own routes. Speakers stay registered."""
    entry = runtime.entry
    if runtime.owners or runtime.data["pending"]:
        raise BridgeError.translated("proxy_busy")
    if len(entry.data["bridges"]) == 1:
        raise BridgeError.translated("last_proxy")
    speakers = entry.data["speakers"]
    if any(s.get("fixed") == bid and len(s["routes"]) > 1 for s in speakers.values()):
        raise BridgeError.translated("proxy_pinned")
    # From here on nothing may start on this proxy. Its records would be stuck.
    runtime.removing.add(bid)
    try:
        await detach(runtime, bid)
    except BridgeError as err:
        runtime.removing.discard(bid)
        raise BridgeError.translated(
            "proxy_refused" if err.status else "proxy_offline"
        ) from None
    except BaseException:
        runtime.removing.discard(bid)
        raise
    data = dict(entry.data)
    for field in ("bridges", "scopes"):
        data[field] = {k: v for k, v in data.get(field, {}).items() if k != bid}
    runtime.hass.config_entries.async_update_entry(entry, data=data)
    runtime.hass.config_entries.async_schedule_reload(entry.entry_id)


async def detach(runtime, bid):
    """Remove the routes one by one, so that a retry continues where this ends."""
    entry = runtime.entry
    bridge = runtime.bridges[bid]
    for sid in list(entry.data["speakers"]):
        speaker = entry.data["speakers"].get(sid)
        if not speaker or bid not in speaker["routes"]:
            continue
        async with runtime.locks[speaker["device_key"]]:
            try:
                await discard(bridge, sid, speaker["routes"][bid])
            except BridgeError as err:
                if err.status != 401:  # The proxy was reset or revoked locally.
                    raise
            if not (current := entry.data["speakers"].get(sid)):
                continue
            fields = {
                k: {b: r for b, r in current.get(k, {}).items() if b != bid}
                for k in ("routes", "rename_pending")
            }
            for k in ("fixed", "preferred"):
                fields[k] = None if current.get(k) == bid else current.get(k)
            save_speaker(runtime, sid, {**current, **fields})
    try:
        await bridge.client.request("DELETE", "session")
    except BridgeError as err:
        if err.status not in (401, 404):
            raise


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
                await discard(bridge, sid, rid)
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
        if subentry := find_subentry(runtime.entry, sid):
            runtime.hass.config_entries.async_remove_subentry(
                runtime.entry, subentry.subentry_id
            )
        device = find_device(runtime, sid)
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
                speaker = runtime.entry.data["speakers"].get(sid)
                if runtime.closed or not speaker:
                    return
                if not speaker.get("deleting") and key not in runtime.data["pending"]:
                    await synchronize(runtime, sid)
                    # The user may have deleted the speaker in the meantime.
                    speaker = runtime.entry.data["speakers"].get(sid, {})
                if speaker.get("deleting") and not runtime.closed:
                    await purge(runtime, sid)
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
