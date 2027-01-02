"""Bluadio bridge lifecycle."""

import asyncio
import logging

import aiohttp
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from . import picker, services
from .api import BridgeError, Client
from .audio_input import AudioInputManager
from .avrcp import AvrcpManager
from .ble_compat import remove_adapter_entries
from .ble_manager import BleProxyManager
from .const import DOMAIN, PLATFORMS
from .coordinator import Bridge
from .device_manager import DeviceRegistrations, DeviceStream
from .hid import HidInputManager
from .registry import (
    AUDIO,
    INPUT,
    PROXY,
    SPEAKER,
    delete_speaker,
    device_uses_speaker,
    group,
    reconcile,
    refresh_proxy_device_name,
    remove_proxy,
    schedule_sync,
    setup_proxies,
)
from .sendspin_manager import SendspinManager
from .sessions import Sessions
from .volume import VolumeSyncManager

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass, config):
    await picker.async_setup(hass)
    await services.async_setup(hass)
    return True


async def reject_redirect(*args):
    raise BridgeError("Use the bridge's direct HTTPS address.")


def clients(hass, entry):
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(reject_redirect)
    session = async_create_clientsession(hass, trace_configs=[trace])
    return {
        key: Client(session, **config) for key, config in entry.data["bridges"].items()
    }


async def async_setup_entry(hass, entry):
    bridges = {
        key: Bridge(hass, entry, key, client)
        for key, client in clients(hass, entry).items()
    }
    await asyncio.gather(*(bridge.async_refresh() for bridge in bridges.values()))
    entry.runtime_data = Sessions(hass, entry, bridges)
    entry.runtime_data.ble = BleProxyManager(entry.runtime_data)
    entry.runtime_data.sendspin = SendspinManager(entry.runtime_data)
    setup_proxies(entry.runtime_data)
    await entry.runtime_data.load()
    entry.runtime_data.device_callbacks = []
    entry.runtime_data.device_reset_callbacks = []
    entry.runtime_data.device_registrations = DeviceRegistrations(entry.runtime_data)
    entry.runtime_data.device_stream_tasks = {}
    entry.runtime_data.avrcp = AvrcpManager(entry.runtime_data)
    entry.runtime_data.hid = HidInputManager(entry.runtime_data)
    entry.runtime_data.audio_input = AudioInputManager(entry.runtime_data)
    entry.runtime_data.volume_sync = VolumeSyncManager(entry.runtime_data)
    entry.runtime_data.assist_entities = {}
    entry.runtime_data.assist_loaded = False
    entry.runtime_data.assist_setup_lock = asyncio.Lock()
    entry.runtime_data.device_streams = {
        bid: DeviceStream(
            bridge,
            entry.runtime_data.device_changed,
            entry.runtime_data.avrcp.handle,
            entry.runtime_data.hid.handle,
        )
        for bid, bridge in bridges.items()
    }
    await entry.runtime_data.ble.start()
    entry.runtime_data.sendspin.start()
    # Remove the single speaker prompt left by older versions.
    persistent_notification.async_dismiss(hass, DOMAIN)
    # Move registry records before loading the platforms.
    reconcile(entry.runtime_data)
    entry.async_on_unload(entry.add_update_listener(updated))
    # Update names before speaker selects publish the same bridge report.
    for bid, bridge in bridges.items():
        entry.async_on_unload(
            bridge.async_add_listener(
                lambda bid=bid: refresh_proxy_device_name(entry.runtime_data, bid)
            )
        )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if entry.runtime_data.data.get("audio_assist"):
        await setup_assist_platform(hass, entry)
    reconcile(entry.runtime_data)  # Something may have been deleted meanwhile.
    entry.runtime_data.refresh_selects()
    schedule_sync(entry.runtime_data)
    entry.async_create_background_task(
        hass, entry.runtime_data.watch_device_cleanup(), "Bluadio device cleanup"
    )
    entry.async_create_background_task(
        hass,
        entry.runtime_data.audio_input.watch_cleanup(),
        "Bluadio microphone cleanup",
    )
    for bridge in bridges.values():

        def _on_bridge(bid=bridge.bridge_id):
            schedule_sync(entry.runtime_data)
            entry.runtime_data.audio_input.device_changed()
            entry.runtime_data.volume_sync.schedule()
            if ble := getattr(entry.runtime_data, "ble", None):
                entry.async_create_background_task(
                    hass, ble.sync_bridge(bid), "Bluadio BLE sync"
                )
            if sendspin := getattr(entry.runtime_data, "sendspin", None):
                entry.async_create_background_task(
                    hass, sendspin.sync_bridge(bid), "Bluadio Sendspin sync"
                )

        entry.async_on_unload(bridge.async_add_listener(_on_bridge))
        entry.async_create_background_task(hass, bridge.watch(), "Bluadio events")
        entry.runtime_data.restart_device_stream(bridge.bridge_id)
    return True


async def updated(hass, entry):
    """Subentries are deleted and renamed without calling the integration."""
    if entry.state is ConfigEntryState.LOADED:
        rt = entry.runtime_data
        if rt.closed:
            return
        # HA clears all member registries synchronously on group deletion.
        # Rebuild only the affected platforms, keeping live sessions intact.
        proxy_missing = not group(entry, PROXY)
        if proxy_missing:
            setup_proxies(rt)
            rt.add_updates()
            for bid in rt.bridges:
                for add in rt.adders[PROXY]:
                    add(bid)
        missing = not group(entry, AUDIO)
        inputs_missing = not group(entry, INPUT)
        reconcile(rt)
        if (missing or inputs_missing or proxy_missing) and all(
            group(entry, k) for k in (PROXY, AUDIO, INPUT)
        ):
            ko = hass.config.language == "ko"
            persistent_notification.async_create(
                hass,
                (
                    "그룹을 복원했습니다. 등록된 기기는 그대로 유지됩니다.\n\n기기를 제거하려면 Bluadio에서 해당 기기를 열고 오른쪽 위 **⋮ → 삭제**를 선택하세요."
                    if ko
                    else "The group was restored. Registered devices are unchanged.\n\nOpen the device in Bluadio and choose **⋮ → Delete** in the upper right."
                ),
                title="Bluadio · 기기는 개별 삭제해 주세요"
                if ko
                else "Bluadio · Remove devices individually",
                notification_id=f"{DOMAIN}_group_{entry.entry_id}",
            )
        if missing:
            for sid in entry.data["speakers"]:
                rt.add(sid)
                for add in rt.adders[SPEAKER]:
                    add(sid)
        if missing or inputs_missing:
            # Entity platforms finish processing subentry removals on the next turn.
            await asyncio.sleep(0)
            if rt.closed or entry.runtime_data is not rt:
                return
            for reset in tuple(rt.device_reset_callbacks):
                reset()
            rt.device_changed()
        rt.refresh_selects()
        if (ble := getattr(rt, "ble", None)) is not None:
            for bid in rt.bridges:
                await ble.sync_bridge(bid)


async def async_remove_config_entry_device(hass, entry, device):
    """Remove only the registrations represented by the selected HA device."""
    if entry.state is not ConfigEntryState.LOADED:
        raise BridgeError.translated("not_loaded")
    rt = entry.runtime_data
    for domain, ident in device.identifiers:
        if domain != DOMAIN:
            continue
        if ident in entry.data["bridges"]:
            await remove_proxy(rt, ident)
            return True
        records = rt.data.get("bluetooth_devices", {})
        if ident.startswith("bluetooth:"):
            key = ident.removeprefix("bluetooth:")
            if key in records:
                if device_uses_speaker(rt, records[key]):
                    raise BridgeError.translated("linked_player")
                await remove_device_registration(rt, key, unpair=True, notify=True)
            return True
        if ident in entry.data["speakers"]:
            speaker = entry.data["speakers"][ident]
            if any(
                op.get("body", {}).get("device_key") == speaker["device_key"]
                for op in rt.data.get("device_registrations", {}).values()
            ):
                raise BridgeError.translated("speaker_devices")
            linked = [
                key
                for key, rec in records.items()
                if rec.get("speaker_id") == ident and device_uses_speaker(rt, rec)
            ]
            if any(
                rec.get("speaker_id") == ident and key not in linked
                for key, rec in records.items()
            ):
                raise BridgeError.translated("speaker_devices")
            for key in linked:
                await remove_device_registration(rt, key, unpair=False)
            if (
                rt.closed
                or entry.runtime_data is not rt
                or entry.data["speakers"].get(ident) != speaker
            ):
                raise BridgeError.translated("device_remove_flow")
            delete_speaker(rt, ident)
            schedule_sync(rt)
            return True
    return False


async def remove_device_registration(rt, key, *, unpair, notify=False):
    """Keep HA's device until deletion is confirmed, including after a timeout."""
    if key in rt.device_removal_tasks:
        raise BridgeError.translated("device_remove_flow")
    rt.device_removal_tasks.add(key)
    try:
        await rt.device_registrations.queue_remove(key, unpair=unpair)
        await rt.process_device_removal(key, notify=notify)
    except BridgeError:
        raise BridgeError.translated("device_remove_flow") from None
    finally:
        rt.device_removal_tasks.discard(key)
    if key in rt.data.get("bluetooth_devices", {}):
        raise BridgeError.translated("device_remove_flow")


async def setup_assist_platform(hass, entry):
    """Load Assist only when explicitly configured; preserve existing playback."""
    from homeassistant.setup import async_setup_component

    runtime = entry.runtime_data
    async with runtime.assist_setup_lock:
        if runtime.assist_loaded:
            return True
        if runtime.closed or not await async_setup_component(
            hass, "assist_satellite", {}
        ):
            return False
        if runtime.closed or entry.runtime_data is not runtime:
            return False
        await hass.config_entries.async_forward_entry_setups(
            entry, ("assist_satellite",)
        )
        runtime.assist_loaded = True
        return True


async def async_unload_entry(hass, entry):
    runtime = entry.runtime_data
    runtime.closed = True
    await runtime.audio_input.stop_all()
    if volume_sync := getattr(runtime, "volume_sync", None):
        await volume_sync.stop_all()
    async with runtime.assist_setup_lock:
        platforms = (
            (*PLATFORMS, "assist_satellite") if runtime.assist_loaded else PLATFORMS
        )
        if not await hass.config_entries.async_unload_platforms(entry, platforms):
            runtime.closed = False
            return False
    await runtime.close()
    return True


async def revoke(client):
    try:
        await client.request("DELETE", "session")
    except BridgeError:
        logging.getLogger(__name__).warning(
            "Session revocation unconfirmed. Run bluadio revoke locally"
        )


async def async_remove_entry(hass, entry):
    from .update_issues import clear_failure

    for bid in entry.data.get("bridges", {}):
        clear_failure(hass, bid)
    remove_adapter_entries(hass, entry.entry_id)
    await asyncio.gather(
        *(revoke(c) for c in clients(hass, entry).values()),
        return_exceptions=True,
    )
