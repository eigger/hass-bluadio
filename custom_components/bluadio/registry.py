"""Keep device groups separate from speaker registration and removal.

The records in entry.data are the only source of routes. Home Assistant drops a
subentry and its data without asking the integration, so a subentry holds nothing
that is needed to clean up a proxy.
"""

from types import MappingProxyType

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from yarl import URL

from .api import BridgeError
from .const import DOMAIN

SPEAKER = "speaker"
LEGACY_DEVICE = "bluetooth_device"
PROXY = "proxy"
AUDIO = "audio"
INPUT = "input"

# Everything on a speaker's device page, as platform and unique ID suffix.
MEMBERS = (
    ("media_player", ""),
    ("switch", "-keep-connected"),
    ("select", "-proxy"),
    ("select", "-output-preference"),
    ("binary_sensor", "-bluetooth"),
    ("sensor", "-error"),
    ("sensor", "-last-error-at"),
    ("sensor", "-output-audio"),
    ("sensor", "-output-comparison"),
    ("sensor", "-delay_reporting"),
    ("sensor", "-bluetooth_delay"),
    ("sensor", "-sendspin"),
    ("sensor", "-buffer_ms"),
    ("sensor", "-late_chunks"),
    ("sensor", "-cache_pauses"),
)
DEVICE_MEMBERS = (
    ("binary_sensor", "-device-connection"),
    ("binary_sensor", "-physical-mute"),
    ("binary_sensor", "-microphone-capturing"),
    ("sensor", "-battery"),
    ("sensor", "-last-error-at"),
    ("sensor", "-physical-volume"),
    ("event", "-avrcp"),
    ("event", "-hid"),
    ("switch", "-hid"),
    ("switch", "-microphone"),
    ("switch", "-physical-volume-verified"),
    ("switch", "-physical-volume-sync"),
    ("button", "-device-connect"),
    ("button", "-device-disconnect"),
    ("button", "-device-restore-output"),
    ("button", "-assist-start"),
    ("assist_satellite", "-assist"),
)
PROXY_MEMBERS = (
    ("update", ""),
    ("button", "-check-update"),
    ("binary_sensor", "-status"),
    ("sensor", "-address"),
    ("sensor", "-last-error-at"),
    ("sensor", "-adapter"),
    ("sensor", "-active"),
    ("sensor", "-ble-proxy"),
)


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


def group(entry, kind):
    return next(
        (
            sub
            for sub in entry.subentries.values()
            if sub.subentry_type == kind and sub.unique_id == "group:" + kind
        ),
        None,
    )


def ensure_group(runtime, kind):
    entry = runtime.entry
    if not (sub := group(entry, kind)):
        korean = runtime.hass.config.language == "ko"
        title = {
            PROXY: "프록시" if korean else "Proxies",
            AUDIO: "오디오 장치" if korean else "Audio devices",
            INPUT: "입력 장치" if korean else "Input devices",
        }[kind]
        sub = ConfigSubentry(
            data=MappingProxyType({}),
            subentry_type=kind,
            title=title,
            unique_id="group:" + kind,
        )
        runtime.hass.config_entries.async_add_subentry(entry, sub)
    return sub.subentry_id


def device_uses_speaker(runtime, record):
    sid = record.get("speaker_id")
    speaker = runtime.entry.data.get("speakers", {}).get(sid, {})
    return bool(
        speaker.get("device_key") == record.get("device_key")
        and record["bridge_id"] in speaker.get("routes", {})
    )


def device_group(runtime, record):
    """Keep a headset and its controls with its player, even when offline."""
    if device_uses_speaker(runtime, record):
        return AUDIO
    if record.get("group") in (AUDIO, INPUT):
        return record["group"]
    key = f"{record['bridge_id']}/{record['device_id']}"
    if (
        key in runtime.data.get("audio_assist", {})
        or runtime.data.get("audio_input_enabled", {}).get(key)
        or record.get("speaker_id")
    ):
        return AUDIO
    return INPUT


def optional_control(registry, domain, uid, active):
    """Keep temporary controls out of the device page when there is no action."""
    entity_id = registry.async_get_entity_id(domain, DOMAIN, uid)
    if not entity_id:
        # An add may still be queued. Its completion rechecks availability.
        return True if active else None
    item = registry.async_get(entity_id)
    if not active and not item.translation_key:
        # Leave migrated registry entries untouched until first actual use.
        return False
    if item.hidden_by is er.RegistryEntryHider.INTEGRATION:
        item = registry.async_update_entity(entity_id, hidden_by=None)
    if active:
        return True
    if (
        item.disabled_by
        or item.hidden_by
        or item.name
        or item.icon
        or any(isinstance(alias, str) for alias in item.aliases)
        or item.labels
        or item.area_id
        or item.categories
        or item.options
    ):
        # A customized control keeps its registry identity and availability checks.
        return True
    registry.async_remove(entity_id)
    return False


def device_subentry(runtime, record):
    """Group by device family, independently of enabled roles."""
    return ensure_group(runtime, device_group(runtime, record))


def link_device(runtime, key, record):
    """Migrate a Bluetooth device's entities and device entry to its new group."""
    target = device_subentry(runtime, record)
    ident = (
        record["speaker_id"]
        if device_uses_speaker(runtime, record)
        else "bluetooth:" + key
    )
    move_members(
        runtime,
        ident,
        target,
        [(domain, key + suffix) for domain, suffix in DEVICE_MEMBERS],
    )


def move_members(runtime, ident, target, members):
    # Move the entities before the device. HA clears any left on the old owner.
    entities = er.async_get(runtime.hass)
    for domain, uid in members:
        entity_id = entities.async_get_entity_id(domain, DOMAIN, uid)
        if (
            entity_id
            and (record := entities.async_get(entity_id))
            and record.config_entry_id == runtime.entry.entry_id
            and record.config_subentry_id != target
        ):
            entities.async_update_entity(entity_id, config_subentry_id=target)
    if device := find_device(runtime, ident):
        move_device(dr.async_get(runtime.hass), device, runtime.entry, target)


def proxy_label(address):
    """Display only the host and nonstandard port, including IPv6 brackets."""
    url = URL(address)
    host = f"[{url.host}]" if ":" in url.host else url.host
    return host if url.port == 8787 else f"{host}:{url.port}"


def default_name(bid):
    """Name a proxy by its identity. Its address may change at any time."""
    return "Bluadio " + bid[:8]


def proxy_name(hass, entry, bid, *, include_adapters=False):
    """The name the user gave the proxy, or its default name."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, bid), entry.entry_id
    )
    if device and device.name_by_user:
        return device.name_by_user
    base = default_name(bid)
    if include_adapters and device and (device.name or "").startswith(base + " - "):
        return device.name
    return base


def proxy_choice(hass, entry, bid, *, adapter=None):
    """The name in a form, with the address that tells the devices apart."""
    name = proxy_name(hass, entry, bid, include_adapters=adapter is None)
    config = entry.data["bridges"].get(bid)
    if config:
        name = f"{name} ({proxy_label(config['address'])})"
    return f"{name} · {adapter}" if adapter else name


def proxy_device_name(bridge, previous=None):
    """Show radio names on the device without duplicating them in pickers."""
    base = default_name(bridge.bridge_id)
    if not bridge.last_update_success or not bridge.data:
        return previous if previous and previous.startswith(base + " - ") else base
    names = sorted(
        {
            name.strip()
            for adapter in bridge.data.get("adapters", [])
            if adapter.get("transport") != "local"
            and isinstance(name := adapter.get("name"), str)
            and name.strip()
        }
    )
    return base + " - " + ", ".join(names) if names else base


def refresh_proxy_device_name(runtime, bid):
    bridge = runtime.bridges.get(bid)
    if not bridge or not bridge.last_update_success:
        return
    registry = dr.async_get(runtime.hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, bid), runtime.entry.entry_id
    )
    if device and device.name != (name := proxy_device_name(bridge, device.name)):
        registry.async_update_device(device.id, name=name)


def setup_proxies(runtime):
    target = ensure_group(runtime, PROXY)
    entities = er.async_get(runtime.hass)
    for bid in runtime.bridges.keys() & runtime.entry.data["bridges"].keys():
        if entity_id := entities.async_get_entity_id(
            "switch", DOMAIN, bid + "-automatic-scan"
        ):
            entities.async_remove(entity_id)
        move_members(
            runtime,
            bid,
            target,
            [(domain, bid + suffix) for domain, suffix in PROXY_MEMBERS],
        )
        existing = find_device(runtime, bid)
        dr.async_get(runtime.hass).async_get_or_create(
            config_entry_id=runtime.entry.entry_id,
            config_subentry_id=target,
            identifiers={(DOMAIN, bid)},
            model="Proxy",
            name=proxy_device_name(runtime.bridges[bid], existing and existing.name),
        )


def legacy(entry, sid):
    return next(
        (
            s
            for s in entry.subentries.values()
            if s.subentry_type == SPEAKER and s.unique_id == sid
        ),
        None,
    )


def link(runtime, sid):
    """Migrate an individual speaker without treating a group as its owner record."""
    entry = runtime.entry
    speaker = entry.data["speakers"][sid]
    old = legacy(entry, sid)
    target = ensure_group(runtime, AUDIO)
    if not find_device(runtime, sid):
        for key, rec in runtime.data.get("bluetooth_devices", {}).items():
            if rec.get("speaker_id") == sid and device_uses_speaker(runtime, rec):
                device = find_device(runtime, "bluetooth:" + key)
                if device and device.identifiers == {(DOMAIN, "bluetooth:" + key)}:
                    dr.async_get(runtime.hass).async_update_device(
                        device.id, new_identifiers={(DOMAIN, sid)}
                    )
                    break
    members = [(domain, sid + suffix) for domain, suffix in MEMBERS]
    data = getattr(runtime, "data", None)
    if isinstance(data, dict):
        for key, rec in data.get("bluetooth_devices", {}).items():
            if rec.get("speaker_id") == sid and device_uses_speaker(runtime, rec):
                registry = er.async_get(runtime.hass)
                existing = registry.async_get_entity_id(
                    "sensor", DOMAIN, key + "-last-error-at"
                )
                if existing and not registry.async_get_entity_id(
                    "sensor", DOMAIN, sid + "-last-error-at"
                ):
                    registry.async_update_entity(
                        existing, new_unique_id=sid + "-last-error-at"
                    )
                    if sensor := getattr(runtime, "error_listeners", {}).get(key):
                        sensor.promote(sid)
                members.extend(
                    (domain, key + suffix) for domain, suffix in DEVICE_MEMBERS
                )
    move_members(runtime, sid, target, members)
    show_proxy(runtime, sid)
    if old or "subentry_id" in speaker:
        updated = dict(speaker)
        updated.pop("subentry_id", None)
        if old and (name := old.title.strip()) and name != speaker["name"]:
            updated.update(
                name=name,
                revision=speaker["revision"] + 1,
                rename_pending=speaker["routes"],
            )
        if updated != speaker:
            save_speaker(runtime, sid, updated)
        if old:
            runtime.hass.config_entries.async_remove_subentry(entry, old.subentry_id)


def home(speaker):
    """The one proxy that can play this speaker. None if there is a choice."""
    routes = speaker["routes"]
    if speaker.get("fixed") in routes:
        return speaker["fixed"]
    return next(iter(routes)) if len(routes) == 1 else None


def parent_id(runtime, speaker):
    """Device ID of the only proxy that can play this speaker, or None."""
    bid = home(speaker)
    proxy = find_device(runtime, bid) if bid else None
    return proxy.id if proxy else None


def speaker_device(runtime, sid):
    """Describe a speaker's device, below its proxy if only one can play it."""
    speaker = runtime.entry.data["speakers"][sid]
    via = parent_id(runtime, speaker)
    return DeviceInfo(
        model="Speaker",
        identifiers={(DOMAIN, sid)},
        name=speaker["name"],
        **({"via_device_id": via} if via else {}),
    )


def show_proxy(runtime, sid):
    """Update the link of an existing device after its routes or pin changed."""
    if not (device := find_device(runtime, sid)):
        return  # The first entity creates it with the link.
    via = parent_id(runtime, runtime.entry.data["speakers"][sid])
    if device.via_device_id != via:
        dr.async_get(runtime.hass).async_update_device(device.id, via_device_id=via)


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


def speaker_has_bluetooth(runtime, sid):
    speaker = runtime.entry.data.get("speakers", {}).get(sid, {})
    return any(
        item.get("speaker_id") == sid
        for item in runtime.data.get("bluetooth_devices", {}).values()
    ) or any(
        item.get("body", {}).get("device_key") == speaker.get("device_key")
        for item in runtime.data.get("device_registrations", {}).values()
    )


def delete_speaker(runtime, sid):
    """Record exactly one removal before starting asynchronous cleanup."""
    if speaker_has_bluetooth(runtime, sid):
        raise BridgeError.translated("speaker_devices")
    speaker = runtime.entry.data["speakers"][sid]
    if not speaker.get("deleting"):
        save_speaker(runtime, sid, dict(speaker, deleting=True))
    if pending := runtime.data["pending"].get(speaker["device_key"]):
        pending["cancelled"] = True


def mark_deleted(runtime):
    """Only pre-group versions used a missing personal subentry as deletion."""
    deleted = False
    for sid, speaker in list(runtime.entry.data["speakers"].items()):
        if (
            speaker.get("subentry_id")
            and not speaker.get("deleting")
            and not legacy(runtime.entry, sid)
            and not speaker_has_bluetooth(runtime, sid)
        ):
            delete_speaker(runtime, sid)
            deleted = True
    return deleted


def reconcile(runtime):
    if runtime.closed:
        return
    entry = runtime.entry
    ensure_group(runtime, AUDIO)
    ensure_group(runtime, INPUT)
    for sid, speaker in list(entry.data["speakers"].items()):
        if not speaker.get("deleting"):
            link(runtime, sid)
    data = getattr(runtime, "data", None)
    if isinstance(data, dict):
        for key, record in list(data.get("bluetooth_devices", {}).items()):
            link_device(runtime, key, record)
    for old_kind in (SPEAKER, LEGACY_DEVICE):
        if old_sub := group(entry, old_kind):
            runtime.hass.config_entries.async_remove_subentry(
                entry, old_sub.subentry_id
            )


def keep_connected(speaker, bid):
    if not speaker.get("keep_connected", True):
        return False
    return len({*speaker["routes"], bid}) <= 1 or speaker.get("fixed") == bid


def mismatched_keep(runtime, sid, speaker):
    """Return route IDs whose online proxy reports a stale keep_connected value."""
    key = speaker["device_key"]
    revision = speaker["revision"]
    out = {}
    for bid, rid in speaker["routes"].items():
        bridge = runtime.bridges.get(bid)
        if not bridge or not bridge.last_update_success:
            continue
        remote = next(
            (s for s in bridge.data["speakers"] if s["speaker_id"] == sid), None
        )
        if (
            remote
            and remote["route_id"] == rid
            and remote["device_key"] == key
            and remote["name_revision"] <= revision
            and "keep_connected" in remote
            and remote["keep_connected"] != keep_connected(speaker, bid)
        ):
            out[bid] = rid
    return out


async def change(runtime, sid, **fields):
    """Save an edit from the device page and send it. Called under the lock."""
    speaker = runtime.entry.data["speakers"][sid]
    save_speaker(
        runtime,
        sid,
        {
            **speaker,
            **fields,
            "revision": speaker["revision"] + 1,
            "rename_pending": dict(speaker["routes"]),
        },
    )
    await synchronize(runtime, sid)
    for bid in speaker["routes"]:
        bridge = runtime.bridges.get(bid)
        if bridge and bridge.last_update_success:
            await bridge.async_refresh()


async def purge(runtime, sid):
    """Stop a deleted speaker, then remove its routes. Called under the lock."""
    key = runtime.entry.data["speakers"][sid]["device_key"]
    pending = runtime.data["pending"].get(key)
    owner = runtime.owners.get(key)
    if any(record and not runtime.online(record) for record in (pending, owner)):
        return  # The next refresh of that proxy tries again.
    try:
        if owner and owner["purpose"] == "playback":
            await runtime.release(key, wait=True, disconnect=True)
        if pending:
            pending["cancelled"] = True
            await runtime.save()
            await runtime.recover_pair(key)
        elif key in runtime.owners:
            await runtime.release(key, wait=True, disconnect=True)
    except BridgeError:
        return
    await synchronize(runtime, sid)


async def discard(bridge, sid, route):
    """Delete a route. One the service does not know is already gone."""
    try:
        await bridge.client.request(
            "DELETE", "speakers/" + sid, route=route, params={"unpair": "true"}
        )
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
    # Serialize against registration before retiring the proxy's credentials.
    manager = getattr(runtime, "device_registrations", None)
    if manager is not None:
        async with manager.lock:
            records = runtime.data.get("bluetooth_devices", {}).values()
            pending_devices = runtime.data.get("device_registrations", {}).values()
            if any(item.get("bridge_id") == bid for item in records) or any(
                item.get("bridge_id") == bid for item in pending_devices
            ):
                raise BridgeError.translated("proxy_devices")
            runtime.removing.add(bid)
    else:
        runtime.removing.add(bid)
    if (ble := getattr(runtime, "ble", None)) is not None:
        ble._unregister_bridge_scanners(bid)
        ble._stop_bridge_ws(bid)
        ble._disconnect_bridge_clients(bid)
    if (sendspin := getattr(runtime, "sendspin", None)) is not None:
        await sendspin.cleanup_proxy(bid)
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
    from .update_issues import clear_failure

    clear_failure(runtime.hass, bid)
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
    routes = dict(speaker["routes"])
    pending = dict(routes if deleting else speaker.get("rename_pending", {}))
    pending = {b: r for b, r in pending.items() if routes.get(b) == r}
    if not deleting:
        for bid, rid in mismatched_keep(runtime, sid, speaker).items():
            pending.setdefault(bid, rid)
    owner = runtime.owners.get(key)
    synced_revision = speaker["revision"]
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
                want_keep = keep_connected(speaker, bid)
                keep_mismatch = bool(
                    remote
                    and "keep_connected" in remote
                    and remote["keep_connected"] != want_keep
                )
                revision = speaker["revision"]
                if remote and remote["name_revision"] > revision:
                    continue
                if remote and remote["name_revision"] == revision and keep_mismatch:
                    revision = remote["name_revision"] + 1
                if (
                    not remote
                    or remote.get("display_name") != speaker["name"]
                    or remote["name_revision"] != revision
                    or keep_mismatch
                ):
                    await bridge.client.request(
                        "PATCH",
                        "speakers/" + sid,
                        {
                            "display_name": speaker["name"],
                            "name_revision": revision,
                            "keep_connected": want_keep,
                        },
                        route=rid,
                    )
                    synced_revision = max(synced_revision, revision)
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
        if (sendspin := getattr(runtime, "sendspin", None)) is not None:
            await sendspin.cleanup_speaker(sid)
        runtime.ignored[key] = speaker["name"]
        await runtime.save()
        runtime.playlists.pop(sid, None)
        save_speaker(runtime, sid, None)
        if subentry := legacy(runtime.entry, sid):
            runtime.hass.config_entries.async_remove_subentry(
                runtime.entry, subentry.subentry_id
            )
        device = find_device(runtime, sid)
        entities = er.async_get(runtime.hass)
        for domain, suffix in MEMBERS:
            if entity_id := entities.async_get_entity_id(domain, DOMAIN, sid + suffix):
                entities.async_remove(entity_id)
        if device:
            registry.async_remove_device(device.id)
    else:
        updated = dict(
            speaker,
            routes=routes,
            revision=synced_revision,
            rename_pending={} if deleting else pending,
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
            s.get("deleting")
            or s.get("rename_pending")
            or mismatched_keep(runtime, sid, s)
        ) and sid not in runtime.syncing:
            runtime.syncing.add(sid)
            runtime.entry.async_create_background_task(
                runtime.hass, resume(sid, s["device_key"]), "Bluadio route sync"
            )
