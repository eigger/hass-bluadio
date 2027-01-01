"""Explicit, separate-output Assist satellites for approved microphones."""

import asyncio
import logging
from contextlib import suppress

from homeassistant.components.assist_pipeline import (
    PipelineEventType,
    async_get_pipeline,
)
from homeassistant.components.assist_satellite import (
    AssistSatelliteConfiguration,
    AssistSatelliteEntity,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .api import BridgeError
from .binary_sensor import DeviceConnection
from .const import DOMAIN
from .hid import MEDIA_CONTROLS
from .registry import device_subentry

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    sessions = entry.runtime_data
    sessions.assist_entities = {}
    added = set()

    def discover():
        for key in sessions.data.get("audio_assist", {}):
            record = sessions.data.get("bluetooth_devices", {}).get(key)
            if record and key not in added:
                added.add(key)
                entity = BluadioSatellite(sessions, key)
                sessions.assist_entities[key] = entity
                async_add_entities(
                    [entity], config_subentry_id=device_subentry(sessions, record)
                )

    def reset():
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        added.intersection_update(
            key
            for key in added
            if registry.async_get_entity_id("assist_satellite", DOMAIN, key + "-assist")
        )

    sessions.device_callbacks.append(discover)
    sessions.device_reset_callbacks.append(reset)
    entry.async_on_unload(lambda: sessions.device_callbacks.remove(discover))
    entry.async_on_unload(lambda: sessions.device_reset_callbacks.remove(reset))
    discover()


class BluadioSatellite(AssistSatelliteEntity):
    """Run one bounded conversation on a user-pinned output."""

    _attr_has_entity_name = True
    _attr_translation_key = "assist"

    def __init__(self, sessions, key):
        self.sessions = sessions
        self.key = key
        self._attr_unique_id = key + "-assist"
        self._attr_device_info = DeviceConnection(sessions, key).device_info
        self.run_task = None
        self.capture_task = None
        self.run_config = None
        self.queue = None
        self.response_media = None
        self.failed = False
        self.ptt_held = False
        self.ptt_run = False
        self.capture_stopping = False

    def async_get_configuration(self):
        return AssistSatelliteConfiguration([], [], 0)

    async def async_set_configuration(self, config):
        if config.active_wake_words:
            raise HomeAssistantError("Wake words are not supported.")

    @callback
    def _resolve_pipeline(self):
        return self.run_config["pipeline_id"] if self.run_config else None

    def valid(self, config):
        current = self.sessions.data.get("audio_assist", {}).get(self.key)
        speaker = self.sessions.entry.data.get("speakers", {}).get(
            config.get("output_id")
        )
        return bool(
            current == config
            and isinstance(speaker, dict)
            and speaker.get("device_key") == config.get("output_key")
            and speaker.get("fixed") == config.get("bridge_id")
            and speaker.get("routes", {}).get(config.get("bridge_id"))
            == config.get("route_id")
            and self.sessions.audio_input.valid(self.key, config.get("output_id"))
        )

    @property
    def available(self):
        config = self.sessions.data.get("audio_assist", {}).get(self.key)
        return bool(isinstance(config, dict) and self.valid(config))

    async def start(self, *, ptt=False):
        if self.run_task and not self.run_task.done():
            raise HomeAssistantError("Assist is already active.")
        config = self.sessions.data.get("audio_assist", {}).get(self.key)
        if (
            not isinstance(config, dict)
            or not self.valid(config)
            or (ptt and (not self.ptt_held or not self.ptt_valid(config)))
        ):
            raise HomeAssistantError(
                "Assist is unavailable. Check microphone permission and pinned output."
            )
        try:
            pipeline = async_get_pipeline(self.hass, config["pipeline_id"])
            if not pipeline.stt_engine or not pipeline.tts_engine:
                raise ValueError("Pipeline needs STT and TTS")
        except Exception as err:
            raise HomeAssistantError("Choose an available Assist pipeline.") from err
        self.run_config = dict(config)
        self.ptt_run = ptt
        self.run_task = self.sessions.entry.async_create_background_task(
            self.hass, self._run(), "Bluadio Assist"
        )
        self.run_task.add_done_callback(lambda _: self.sessions.device_changed())
        self.sessions.device_changed()

    def _transition_valid(self, transition, *, sequence=None):
        player, owner = transition["player"], transition["owner"]
        return bool(
            self.valid(transition["config"])
            and self.sessions.audio_input.valid(
                self.key, transition["config"]["output_id"], transition["epoch"]
            )
            and self.sessions.players.get(transition["config"]["output_id"]) is player
            and self.sessions.owners.get(player.key) is owner
            and player.key not in self.sessions.uncertain
            and owner.get("bridge_id") == transition["config"]["bridge_id"]
            and owner.get("route_id") == transition["config"]["route_id"]
            and owner.get("lease_id") == transition["lease_id"]
            and owner.get("generation") == transition["generation"]
            and owner.get("command_seq")
            == (transition["seq"] if sequence is None else sequence)
            and player.playlist.play == transition["track"]
            and player.playlist.receipt == transition["track_id"]
            and player.playlist.intent == transition["intent"]
            and not self.failed
            and (not self.ptt_run or self.ptt_valid(transition["config"]))
        )

    async def _prepare_active(self, config, epoch):
        player = self.sessions.players.get(config["output_id"])
        if not player:
            return None
        owner = self.sessions.owners.get(player.key)
        if not owner:
            return None
        bridge = self.sessions.bridges.get(config["bridge_id"])
        if not bridge or "finite_headset_resume" not in bridge.data.get(
            "capabilities", []
        ):
            raise HomeAssistantError(
                "Stop playback before using this headset for Assist."
            )
        intent = player.playlist.intent
        async with self.sessions.locks[player.key]:
            await bridge.async_refresh()
            report = player._reported()
            track, track_id = player.playlist.play, player.playlist.receipt
            if (
                self.sessions.owners.get(player.key) is not owner
                or (self.ptt_run and not self.ptt_held)
                or not bridge.last_update_success
                or player.playlist.intent != intent
                or owner.get("purpose") != "playback"
                or owner.get("bridge_id") != config["bridge_id"]
                or owner.get("route_id") != config["route_id"]
                or player.key in self.sessions.uncertain
                or not isinstance(track, tuple)
                or len(track) < 2
                or track[0] != owner.get("lease_id")
                or not isinstance(track_id, str)
                or type(owner.get("command_seq")) is not int
                or not isinstance(epoch, str)
                or not epoch
                or not isinstance(report, dict)
                or report.get("command_seq") != owner.get("command_seq")
                or report.get("playback") not in ("playing", "paused")
                or report.get("finite_headset_ready") is not True
                or not self.valid(config)
            ):
                raise HomeAssistantError(
                    "Playback changed. Stop playback and try Assist again."
                )
            transition = {
                "player": player,
                "owner": owner,
                "config": config,
                "epoch": epoch,
                "lease_id": owner["lease_id"],
                "generation": owner["generation"],
                "seq": owner["command_seq"],
                "track": track,
                "track_id": track_id,
                "intent": player.playlist.intent,
                "resume": report["playback"] == "playing",
            }
            if transition["resume"]:
                seq = transition["seq"] + 1
                sent = await self.sessions.command(
                    player.key,
                    "pause",
                    {},
                    guard=lambda: self._transition_valid(transition, sequence=seq),
                )
                if not sent:
                    raise HomeAssistantError("Playback changed. Try Assist again.")
                transition["seq"] = seq
                await self.sessions.seek_result(
                    self.sessions.client(owner), owner["lease_id"], owner["command_id"]
                )
                if not self._transition_valid(transition):
                    raise HomeAssistantError("Playback changed. Try Assist again.")
            old_seq = transition["seq"]
            seq = old_seq + 1
            record = self.sessions.data["bluetooth_devices"][self.key]
            try:
                sent = await self.sessions.command(
                    player.key,
                    "finite_suspend",
                    {
                        "device_id": record["device_id"],
                        "connection_epoch": epoch,
                        "expected_command_seq": old_seq,
                        "play_request_id": track_id,
                        "resume_after": transition["resume"],
                    },
                    guard=lambda: self._transition_valid(transition, sequence=seq),
                )
                if not sent:
                    raise HomeAssistantError("Playback changed. Try Assist again.")
                transition["seq"] = seq
                request_id = owner["command_id"]
                await self.sessions.seek_result(
                    self.sessions.client(owner), owner["lease_id"], request_id
                )
            except BaseException:
                # If a suspension may have succeeded, release rather than replay it.
                if (
                    self.sessions.owners.get(player.key) is owner
                    and owner.get("command_seq") == seq
                    and player.playlist.intent == transition["intent"]
                ):
                    try:
                        result = await self.sessions.client(owner).lookup(
                            owner["command_id"]
                        )
                    except BridgeError:
                        result = None
                    if (
                        (
                            not result
                            or result.get("status") not in ("failed", "cancelled")
                        )
                        and self.sessions.owners.get(player.key) is owner
                        and owner.get("lease_id") == transition["lease_id"]
                        and owner.get("generation") == transition["generation"]
                        and owner.get("command_seq") == seq
                        and player.playlist.intent == transition["intent"]
                    ):
                        with suppress(Exception):
                            await self.sessions.release(player.key)
                raise
            if not self._transition_valid(transition):
                if (
                    self.sessions.owners.get(player.key) is owner
                    and owner.get("command_seq") == seq
                ):
                    with suppress(Exception):
                        await self.sessions.release(player.key)
                raise HomeAssistantError("Playback changed. Try Assist again.")
            transition["proof"] = {
                field: owner[field]
                for field in ("lease_id", "generation", "command_seq")
            }
            return transition

    async def _finish_active(self, transition, media_id):
        player, owner = transition["player"], transition["owner"]
        async with self.sessions.locks[player.key]:
            if not self._transition_valid(transition):
                return False
            url = await player._resolve(media_id)
            if not self._transition_valid(transition):
                return False
            seq = transition["seq"] + 1
            sent = await self.sessions.command(
                player.key,
                "finite_finish",
                {
                    "suspend_seq": transition["seq"],
                    "url": url,
                    "resume": transition["resume"],
                },
                guard=lambda: self._transition_valid(transition, sequence=seq),
            )
            if not sent:
                return False
            transition["seq"] = seq
            request_id = owner["command_id"]
        client = self.sessions.client(owner)
        async with asyncio.timeout(130):
            while self._transition_valid(transition):
                result = await client.lookup(request_id)
                if not self._transition_valid(transition):
                    return False
                if (
                    result.get("kind") != "command"
                    or result.get("lease_id") != owner["lease_id"]
                ):
                    return False
                if result.get("status") == "succeeded":
                    return True
                if result.get("status") in ("failed", "cancelled"):
                    return False
                if result.get("status") != "pending":
                    return False
                await asyncio.sleep(0.5)
        return False

    async def _cleanup_transition(self, transition):
        if not transition:
            return
        player, owner = transition["player"], transition["owner"]
        async with self.sessions.locks[player.key]:
            if (
                self.sessions.owners.get(player.key) is owner
                and owner.get("lease_id") == transition["lease_id"]
                and owner.get("generation") == transition["generation"]
                and owner.get("command_seq") == transition["seq"]
            ):
                with suppress(Exception):
                    await self.sessions.release(player.key)

    async def _run(self):
        if self.ptt_run and not self.ptt_held:
            self.run_config = None
            self.ptt_run = False
            return
        self.queue = asyncio.Queue(maxsize=25)
        queue = self.queue
        self.capture_stopping = False
        self.response_media = None
        self.failed = False
        config = self.run_config
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key, {})
        stream = getattr(self.sessions, "device_streams", {}).get(
            record.get("bridge_id")
        )
        initial = stream.devices.get(record.get("device_id"), {}) if stream else {}
        capture_epoch = initial.get("connection_epoch")
        original_player = self.sessions.players.get(config["output_id"])
        original_intent = (
            original_player.playlist.intent
            if config.get("same_headset") and original_player
            else None
        )
        transition = None
        if config.get("same_headset"):
            try:
                transition = await self._prepare_active(config, capture_epoch)
            except asyncio.CancelledError:
                self.queue = None
                self.run_config = None
                self.ptt_held = False
                self.ptt_run = False
                self.tts_response_finished()
                raise
            except Exception:  # noqa: BLE001 - do not log playback URLs
                _LOGGER.warning(
                    "Assist could not safely suspend playback. Check the headset and try again."
                )
                self.queue = None
                self.run_config = None
                self.ptt_held = False
                self.ptt_run = False
                self.tts_response_finished()
                return

        async def on_frame(frame):
            if not self.valid(config) or (self.ptt_run and not self.ptt_valid(config)):
                raise HomeAssistantError("Assist connection changed.")
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull as err:
                raise HomeAssistantError("Assist audio could not keep up.") from err

        async def produce():
            try:
                if transition:
                    await self.sessions.audio_input.capture(
                        self.key,
                        config["output_id"],
                        on_frame,
                        proof=transition["proof"],
                    )
                else:
                    await self.sessions.audio_input.capture(
                        self.key, config["output_id"], on_frame
                    )
            except asyncio.CancelledError:
                if not self.capture_stopping:
                    self.failed = True
                    if self.run_task and not self.run_task.done():
                        self.run_task.cancel()
            except Exception:  # noqa: BLE001 - never log audio or recognition data
                self.failed = True
                if self.run_task and not self.run_task.done():
                    self.run_task.cancel()
            finally:
                while queue.full():
                    queue.get_nowait()
                queue.put_nowait(None)

        async def audio_stream():
            while (frame := await queue.get()) is not None:
                yield frame

        self.capture_task = asyncio.create_task(produce())

        # Cancellation before produce starts cannot execute its finally block.
        def producer_done(task):
            if task.cancelled():
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(None)

        self.capture_task.add_done_callback(producer_done)
        if self.ptt_run and not self.ptt_held:
            self.capture_stopping = True
            self.capture_task.cancel()
        try:
            async with asyncio.timeout(60):
                await self.async_accept_pipeline_from_satellite(audio_stream())
            if (
                self.capture_task
                and not self.capture_task.done()
                and not self.capture_task.cancelling()
            ):
                self.capture_stopping = True
                self.capture_task.cancel()
            if self.capture_task:
                with suppress(asyncio.CancelledError):
                    await self.capture_task
            if (
                not self.failed
                and self.response_media
                and self.valid(config)
                and (not self.ptt_run or self.ptt_valid(config))
                and self.key not in self.sessions.data.get("audio_input_pending", {})
            ):
                if config.get("same_headset"):
                    record = self.sessions.data["bluetooth_devices"][self.key]
                    stream = self.sessions.device_streams[record["bridge_id"]]
                    from urllib.parse import quote

                    async with asyncio.timeout(15):
                        while True:
                            device = await stream.bridge.client.request(
                                "GET", "devices/" + quote(record["device_id"], safe="")
                            )
                            if (
                                device.get("device_id") != record["device_id"]
                                or device.get("device_key") != record["device_key"]
                                or device.get("adapter_id") != record["adapter_id"]
                                or not capture_epoch
                                or device.get("connection_epoch") != capture_epoch
                                or device.get("profile_transition") == "restore_failed"
                                or not self.valid(config)
                                or (
                                    transition is None
                                    and record["device_key"] in self.sessions.owners
                                )
                                or (
                                    transition is not None
                                    and not self._transition_valid(transition)
                                )
                                or not original_player
                                or self.sessions.players.get(config["output_id"])
                                is not original_player
                                or original_player.playlist.intent != original_intent
                            ):
                                raise HomeAssistantError(
                                    "Restore the original headset output and try again."
                                )
                            if (
                                device.get("profile_transition") == "idle"
                                and device.get("output_ready") is True
                            ):
                                break
                            if device.get("profile_transition") != "restoring":
                                raise HomeAssistantError(
                                    "Headset output could not be confirmed."
                                )
                            await asyncio.sleep(0.5)
                player = self.sessions.players.get(config["output_id"])
                if transition:
                    if await self._finish_active(transition, self.response_media):
                        transition = None
                elif player and player.key == config["output_key"]:
                    receipt = await player.async_play_assist(
                        self.response_media,
                        config["bridge_id"],
                        config["route_id"],
                        lambda: (
                            self.valid(config)
                            and (
                                not config.get("same_headset")
                                or self.key
                                not in self.sessions.data.get("audio_input_pending", {})
                            )
                            and not self.failed
                            and (
                                not config.get("same_headset")
                                or (
                                    self.sessions.players.get(config["output_id"])
                                    is original_player
                                    and original_player.playlist.intent
                                    == original_intent
                                )
                            )
                            and (not self.ptt_run or self.ptt_valid(config))
                        ),
                        require_idle=config.get("same_headset") is True,
                    )
                    if isinstance(receipt, tuple):
                        await player.async_wait_assist(
                            receipt, lambda: self.valid(config) and not self.failed
                        )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - never log pipeline text, URLs or audio
            _LOGGER.warning(
                "Assist failed. Check the microphone, pipeline and pinned output."
            )
        finally:
            if transition:
                await self._cleanup_transition(transition)
            if self.capture_task:
                if not self.capture_task.done() and not self.capture_task.cancelling():
                    self.capture_stopping = True
                    self.capture_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self.capture_task
            self.capture_task = None
            self.queue = None
            self.response_media = None
            self.run_config = None
            self.ptt_held = False
            self.ptt_run = False
            self.tts_response_finished()

    @callback
    def on_pipeline_event(self, event):
        if event.type in (
            PipelineEventType.STT_VAD_END,
            PipelineEventType.STT_END,
            PipelineEventType.ERROR,
        ):
            if event.type == PipelineEventType.ERROR:
                self.failed = True
            if (
                self.capture_task
                and not self.capture_task.done()
                and not self.capture_task.cancelling()
            ):
                self.capture_stopping = True
                self.capture_task.cancel()
        if event.type == PipelineEventType.TTS_END and isinstance(event.data, dict):
            output = event.data.get("tts_output")
            if isinstance(output, dict) and isinstance(output.get("media_id"), str):
                self.response_media = output["media_id"]

    @callback
    def on_ptt(self, action, control):
        config = self.sessions.data.get("audio_assist", {}).get(self.key, {})
        if not config.get("ptt_control") or control != config["ptt_control"]:
            return
        if (
            action == "press"
            and not self.ptt_held
            and not (self.run_task and not self.run_task.done())
        ):
            self.ptt_held = True
            self.hass.async_create_task(self._start_ptt())
        elif action == "release" and self.ptt_held:
            self.ptt_held = False
            if (
                self.ptt_run
                and self.capture_task
                and not self.capture_task.done()
                and not self.capture_task.cancelling()
            ):
                self.capture_stopping = True
                self.capture_task.cancel()

    async def _start_ptt(self):
        try:
            await self.start(ptt=True)
        except HomeAssistantError:
            self.ptt_held = False

    def ptt_valid(self, config):
        record = self.sessions.data.get("bluetooth_devices", {}).get(self.key)
        stream = (
            self.sessions.device_streams.get(record["bridge_id"]) if record else None
        )
        device = (
            stream.devices.get(record["device_id"])
            if stream and stream.available and stream.supported()
            else None
        )
        control = config.get("ptt_control")
        return bool(
            control
            and self.sessions.data.get("hid_enabled", {}).get(self.key) is True
            and self.key not in self.sessions.hid.revoking
            and self.key not in self.sessions.hid.learning_pending
            and not (
                (
                    learning := getattr(self.sessions, "hid_learning_tasks", {}).get(
                        self.key
                    )
                )
                and not learning.done()
            )
            and control in self.sessions.data.get("hid_controls", {}).get(self.key, [])
            and isinstance(device, dict)
            and device.get("connected") is True
            and "hid_input" in device.get("enabled_features", [])
            and control in device.get("input_allowlist", [])
            and control not in device.get("gesture_controls", [])
            and not (
                control in MEDIA_CONTROLS
                and device.get("media_input_source") == "avrcp"
                and "avrcp" in device.get("enabled_features", [])
            )
            and isinstance(device.get("hid"), dict)
            and device["hid"].get("state") == "connected"
        )

    @callback
    def changed(self):
        if (
            self.run_task
            and not self.run_task.done()
            and self.run_config
            and (
                not self.valid(self.run_config)
                or (self.ptt_run and not self.ptt_valid(self.run_config))
            )
        ):
            self.run_task.cancel()
        self.async_write_ha_state()

    async def async_added_to_hass(self):
        self.sessions.device_callbacks.append(self.changed)
        listeners = self.sessions.hid.ptt_listeners.setdefault(self.key, [])
        listeners.append(self.on_ptt)
        self.async_on_remove(
            lambda: self.sessions.device_callbacks.remove(self.changed)
        )
        self.async_on_remove(lambda: listeners.remove(self.on_ptt))

    async def async_will_remove_from_hass(self):
        if self.run_task and not self.run_task.done():
            self.run_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.run_task
        if self.sessions.assist_entities.get(self.key) is self:
            self.sessions.assist_entities.pop(self.key, None)
