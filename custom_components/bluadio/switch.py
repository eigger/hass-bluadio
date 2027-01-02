"""Per-speaker Bluetooth keep-connected switch."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .api import BridgeError
from .binary_sensor import DeviceConnection
from .const import DOMAIN
from .registry import (
    AUDIO,
    INPUT,
    change,
    device_group,
    device_subentry,
    group,
    optional_control,
    speaker_device,
)


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data

    def add(sid):
        speaker = entry.data["speakers"].get(sid)
        if (
            not speaker
            or speaker.get("output_type")
            or speaker.get("deleting")
            or not (sub := group(entry, AUDIO))
        ):
            return
        async_add_entities(
            [KeepConnected(sessions, sid)],
            config_subentry_id=sub.subentry_id,
        )

    sessions.add_switch = add
    for sid in entry.data["speakers"]:
        add(sid)
    added_hid = set()
    added_audio = set()
    added_volume = set()

    registry = er.async_get(hass)
    for key, record in sessions.data.get("bluetooth_devices", {}).items():
        suffixes = ["-physical-volume-verified"]
        if device_group(sessions, record) == INPUT:
            suffixes.append("-hid")
        for suffix in suffixes:
            if entity_id := registry.async_get_entity_id(
                "switch", DOMAIN, key + suffix
            ):
                registry.async_remove(entity_id)

    def discover_hid():
        for key, record in sessions.data.get("bluetooth_devices", {}).items():
            stream = sessions.device_streams.get(record["bridge_id"])
            device = (
                stream.devices.get(record["device_id"])
                if stream and stream.available and stream.supported()
                else None
            )
            if (
                key not in added_hid
                and device_group(sessions, record) == AUDIO
                and isinstance(device, dict)
                and "hid_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "hid_input" in device["capabilities"]
            ):
                added_hid.add(key)
                async_add_entities(
                    [HidEnabled(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )
            if device_group(sessions, record) == AUDIO and record.get("speaker_id"):
                sync = PhysicalVolumeSync(sessions, key)
                needed = optional_control(
                    registry, "switch", sync.unique_id, sync.available
                )
                if needed is False:
                    added_volume.discard(key)
                elif needed and key not in added_volume:
                    sync.rediscover = discover_hid
                    added_volume.add(key)
                    async_add_entities(
                        [sync],
                        config_subentry_id=device_subentry(sessions, record),
                    )
            if (
                key not in added_audio
                and record.get("group") != INPUT
                and isinstance(device, dict)
                and "audio_input" in stream.bridge.data.get("capabilities", [])
                and isinstance(device.get("capabilities"), list)
                and "audio_input" in device["capabilities"]
            ):
                added_audio.add(key)
                async_add_entities(
                    [MicrophoneEnabled(sessions, key)],
                    config_subentry_id=device_subentry(sessions, record),
                )

    def reset_hid():
        added_hid.intersection_update(
            key
            for key in added_hid
            if registry.async_get_entity_id("switch", DOMAIN, key + "-hid")
        )
        added_volume.intersection_update(
            key
            for key in added_volume
            if registry.async_get_entity_id(
                "switch", DOMAIN, key + "-physical-volume-sync"
            )
        )
        added_audio.intersection_update(
            key
            for key in added_audio
            if registry.async_get_entity_id("switch", DOMAIN, key + "-microphone")
        )

    for bridge in sessions.bridges.values():
        entry.async_on_unload(bridge.async_add_listener(discover_hid))
    sessions.device_callbacks.append(discover_hid)
    sessions.device_reset_callbacks.append(reset_hid)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover_hid))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset_hid))
    discover_hid()


class MicrophoneEnabled(SwitchEntity):
    """Explicit device-specific permission; enabling never starts capture."""

    _attr_has_entity_name = True
    _attr_translation_key = "microphone"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-microphone"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        return (
            self.sessions.data.get("audio_input_enabled", {}).get(self.key) is True
            and self.key not in self.sessions.audio_input.revoking
        )

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record or self.key in self.sessions.data.get("device_removals", {}):
            return False
        if self.is_on:
            return True
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    async def async_turn_on(self, **kwargs):
        if self.key in self.sessions.audio_input.revoking:
            raise BridgeError("Microphone disable is pending. Restore the proxy.")
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        stream = (
            self.sessions.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        if (
            not isinstance(device, dict)
            or type(device.get("config_revision")) is not int
            or not isinstance(device.get("enabled_features"), list)
        ):
            raise BridgeError.translated("connection")
        await self.sessions.device_registrations.configure(
            self.key,
            device["config_revision"],
            "battery" in device["enabled_features"],
            device.get("reconnect_policy") == "auto",
            audio_input_enabled=True,
        )

    async def async_turn_off(self, **kwargs):
        await self.sessions.device_registrations.queue_disable(
            self.key, False, False, audio_input=True
        )

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


class HidEnabled(SwitchEntity):
    """A device-specific, default-off input permission."""

    _attr_has_entity_name = True
    _attr_translation_key = "hid_input"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-hid"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        return (
            self.sessions.data.get("hid_enabled", {}).get(self.key) is True
            and self.key not in self.sessions.hid.revoking
        )

    @property
    def available(self):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record or self.key in self.sessions.data.get("device_removals", {}):
            return False
        if self.is_on:
            return True  # Revocation remains available while the proxy is offline.
        stream = self.sessions.device_streams.get(record["bridge_id"])
        return bool(
            stream
            and stream.available
            and stream.supported()
            and record["device_id"] in stream.devices
        )

    async def async_turn_on(self, **kwargs):
        if self.key in self.sessions.hid.revoking:
            raise BridgeError.translated("hid_disable_pending")
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        if not record:
            raise BridgeError.translated("not_loaded")
        stream = self.sessions.device_streams.get(record["bridge_id"])
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        if (
            not isinstance(device, dict)
            or type(device.get("config_revision")) is not int
        ):
            raise BridgeError.translated("connection")
        features = device.get("enabled_features")
        if not isinstance(features, list):
            raise BridgeError.translated("connection")
        await self.sessions.device_registrations.configure(
            self.key,
            device["config_revision"],
            "battery" in features,
            device.get("reconnect_policy") == "auto",
            hid_enabled=True,
        )

    async def async_turn_off(self, **kwargs):
        self.sessions.hid.revoking.add(self.key)
        # Keep suppression in memory if saving the revocation fails.
        await self.sessions.device_registrations.queue_disable(
            self.key, False, False, hid=True
        )
        self.sessions.hid.revoking.discard(self.key)

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )


class KeepConnected(SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "keep_connected"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, sid):
        self.sessions = sessions
        self.sid = sid
        self._attr_unique_id = sid + "-keep-connected"
        self._attr_device_info = speaker_device(sessions, sid)

    @property
    def speaker(self):
        return self.sessions.entry.data["speakers"].get(self.sid)

    @property
    def available(self):
        return bool(self.speaker and not self.speaker.get("deleting"))

    @property
    def is_on(self):
        return bool(self.speaker and self.speaker.get("keep_connected", True))

    async def async_added_to_hass(self):
        self.async_on_remove(
            self.sessions.entry.add_update_listener(self._entry_updated)
        )

    async def _entry_updated(self, hass, entry):
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def _set(self, enabled):
        speaker = self.speaker
        if not speaker or speaker.get("deleting"):
            return
        key = speaker["device_key"]
        async with self.sessions.locks[key]:
            current = self.speaker
            if (
                self.sessions.closed
                or self.sessions.entry.runtime_data is not self.sessions
                or not current
                or current.get("deleting")
            ):
                return
            if current.get("keep_connected", True) == enabled:
                if self.hass and self.entity_id and self.speaker is not None:
                    self.async_write_ha_state()
                return
            await change(self.sessions, self.sid, keep_connected=enabled)
        if self.hass and self.entity_id and self.speaker is not None:
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)


class PhysicalVolumeSync(SwitchEntity):
    """Select the physical axis only for the confirmed active lease."""

    _attr_has_entity_name = True
    _attr_translation_key = "physical_volume_sync"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-physical-volume-sync"
        self._attr_device_info = DeviceConnection(sessions, key).device_info

    @property
    def is_on(self):
        from .volume import sync_target

        saved = self.sessions.data.get("volume_sync", {}).get(self.key)
        target = sync_target(self.sessions, self.key)
        return bool(
            saved
            and target
            and saved.get("lease_id") == target[2]["lease_id"]
            and saved.get("status") == "active"
            and target[3].get("volume_axis") == "device"
            and saved.get("epoch") == target[3].get("connection_epoch")
        )

    @property
    def available(self):
        from .volume import available_target

        return bool(available_target(self.sessions, self.key))

    @property
    def issue_id(self):
        return "volume_consent_" + self.registry_entry.id

    def clear_consent(self):
        if self.sessions.volume_switches.get(self.key) is self and self.registry_entry:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        self.pending_target = None

    pending_target = None

    async def _change(self, enable, *, approval=None):
        from urllib.parse import quote

        from .volume import available_target, sync_target

        lookup = available_target if approval else sync_target
        target = lookup(self.sessions, self.key)
        if not target:
            raise BridgeError(
                "Physical volume unavailable. Check the active output and connection."
            )
        record, player, owner, report = target
        async with self.sessions.locks[player.key]:
            target = lookup(self.sessions, self.key)
            if not target or target[2] is not owner:
                raise BridgeError(
                    "Output changed. Check the active speaker and try again."
                )
            report = target[3]
            if approval:
                if (
                    self.pending_target is not approval
                    or approval[0] is not owner
                    or approval[1] != report["connection_epoch"]
                    or self.sessions.closed
                ):
                    raise BridgeError.translated("volume_changed")
                self.pending_target = None
                flags = self.sessions.data.setdefault("volume_verified", {})
                flags[self.key] = True
                try:
                    await self.sessions.save()
                except BaseException:
                    flags[self.key] = False
                    raise
                current = sync_target(self.sessions, self.key)
                if (
                    not current
                    or current[2] is not owner
                    or current[3]["connection_epoch"] != approval[1]
                ):
                    raise BridgeError.translated("volume_changed")
                report = current[3]
            saved = self.sessions.data.setdefault("volume_sync", {})
            previous = saved.get(self.key)
            if previous and previous.get("lease_id") == owner["lease_id"]:
                if (
                    previous.get("status") != "active"
                    or previous.get("epoch") != report.get("connection_epoch")
                    or report.get("volume_axis") != "device"
                ):
                    raise BridgeError(
                        "Volume change is unconfirmed. Stop playback before trying again."
                    )
                if enable:
                    return
            elif not enable:
                return
            epoch = report["connection_epoch"]
            operation = {
                "lease_id": owner["lease_id"],
                "epoch": epoch,
                "status": "pending",
            }
            saved[self.key] = operation
            await self.sessions.save()

            def valid():
                current = sync_target(self.sessions, self.key)
                return bool(
                    current
                    and current[2] is owner
                    and current[3].get("connection_epoch") == epoch
                )

            state = player._reported()
            if not enable and owner.get("source") == "sendspin":
                # The normal speaker snapshot can predate a server-side gain change.
                state = player._sendspin_state() or {}
                if state.get("lease_id") != owner["lease_id"] or type(
                    state.get("pcm_volume")
                ) not in (int, float):
                    raise BridgeError(
                        "Sendspin volume unavailable. Stop playback before trying again."
                    )
                state = {"volume": state["pcm_volume"]}
            args = (
                {
                    "volume": report["volume"],
                    "volume_axis": "device",
                    "connection_epoch": epoch,
                }
                if enable
                else {"volume": state["volume"]}
            )
            sent = await self.sessions.command(
                player.key, "volume_set", args, guard=valid
            )
            if not sent:
                raise BridgeError("Output changed. Stop playback before trying again.")
            await self.sessions.seek_result(
                self.sessions.client(owner), owner["lease_id"], owner["command_id"]
            )
            stream = self.sessions.device_streams.get(record["bridge_id"])
            if not valid() or not stream or record["device_id"] not in stream.devices:
                raise BridgeError("Output changed. Stop playback before trying again.")
            before = stream.devices[record["device_id"]].get("avrcp_volume")
            device = await self.sessions.client(owner).request(
                "GET", "devices/" + quote(record["device_id"], safe="")
            )
            observed = device.get("avrcp_volume", {})
            if (
                not valid()
                or self.sessions.device_streams.get(record["bridge_id"]) is not stream
                or device.get("device_key") != record["device_key"]
                or device.get("connection_epoch") != epoch
                or not isinstance(observed, dict)
                or observed.get("connection_epoch") != epoch
                or observed.get("volume_axis") != ("device" if enable else "mpv")
            ):
                raise BridgeError(
                    "Volume change is unconfirmed. Stop playback before trying again."
                )
            from .volume import apply_volume_readback

            apply_volume_readback(stream, record, before, observed)
            if enable:
                operation["status"] = "active"
            else:
                del saved[self.key]
            try:
                await self.sessions.save()
            except BaseException:
                operation["status"] = "pending"
                saved[self.key] = operation
                raise
            self.sessions.device_changed()
            player.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        from .volume import available_target, sync_target

        if not sync_target(self.sessions, self.key):
            target = available_target(self.sessions, self.key)
            if not target:
                raise BridgeError.translated("volume_changed")
            if (
                not self.pending_target
                or self.pending_target[0] is not target[2]
                or self.pending_target[1] != target[3]["connection_epoch"]
            ):
                self.pending_target = (target[2], target[3]["connection_epoch"])
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self.issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="volume_consent",
                translation_placeholders={
                    "device": self.hass.states.get(self.entity_id).name
                },
                data={"entry": self.sessions.entry.entry_id, "key": self.key},
            )
            raise BridgeError.translated("volume_consent")
        await self._change(True)

    async def async_turn_off(self, **kwargs):
        if self.pending_target:
            self.clear_consent()
            return
        await self._change(False)

    rediscover = None

    async def async_added_to_hass(self):
        if self.rediscover and not self.available:
            self.hass.loop.call_soon(self.rediscover)
        self.sessions.volume_switches[self.key] = self

        issue_id = self.issue_id

        def remove_switch():
            self.pending_target = None
            if self.sessions.volume_switches.get(self.key) is self:
                self.sessions.volume_switches.pop(self.key)
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)

        self.async_on_remove(remove_switch)
        for bridge in self.sessions.bridges.values():
            self.async_on_remove(bridge.async_add_listener(self.async_write_ha_state))
        self.sessions.device_callbacks.append(self.async_write_ha_state)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.async_write_ha_state)
        )
