"""Sendspin automatic switching and Music Assistant delegation manager.

Default OFF everywhere. Never calls `/v1/sendspin/*` unless the proxy explicitly
advertises `"sendspin"` in `capabilities`. Never connects or starts output
without explicit user approval, single-route binding, and persisted ownership.
"""

import asyncio
import logging
from copy import deepcopy
from urllib.parse import quote
from uuid import uuid4

import aiohttp
from homeassistant.helpers import entity_registry as er

from .api import BridgeError

_LOGGER = logging.getLogger(__name__)


class SendspinStream:
    """Dedicated authenticated event stream for one Sendspin-capable proxy."""

    def __init__(self, bridge, changed, on_start_requested):
        self.bridge = bridge
        self.changed = changed
        self.on_start_requested = on_start_requested
        self.available = False
        self.epoch = None
        self.sequence = 0
        self.enabled = False
        self.server_id = None
        self.speakers = {}

    def supported(self):
        return bool(
            self.bridge.last_update_success
            and self.bridge.data
            and isinstance(self.bridge.data.get("capabilities"), list)
            and "sendspin" in self.bridge.data["capabilities"]
            and isinstance(self.bridge.data.get("scopes"), list)
            and "control" in self.bridge.data["scopes"]
        )

    def invalidate(self):
        self.available = False
        self.epoch = None
        self.sequence = 0
        self.speakers = {}
        self.changed()

    def _apply_snapshot(self, data):
        if not isinstance(data, dict):
            raise TypeError("Invalid sendspin snapshot")
        speakers = data.get("speakers", [])
        if not isinstance(speakers, list):
            raise TypeError("Invalid sendspin speakers")
        self.enabled = bool(data.get("enabled", False))
        self.server_id = data.get("server_id")
        self.speakers = {
            item["speaker_id"]: item
            for item in speakers
            if isinstance(item, dict) and isinstance(item.get("speaker_id"), str)
        }
        self.available = True
        self.changed()

    async def process(self, event):
        if not isinstance(event, dict):
            return False
        epoch = event.get("epoch")
        seq = event.get("sequence")
        kind = event.get("type")
        if not isinstance(epoch, str) or not epoch or type(seq) is not int or seq < 1:
            return False
        if self.epoch is None:
            if kind != "sendspin.snapshot":
                return False
            self._apply_snapshot(event.get("data"))
            self.epoch = epoch
            self.sequence = seq
            return True
        if epoch != self.epoch:
            return False
        if seq <= self.sequence:
            return True
        if seq != self.sequence + 1:
            return False
        self.sequence = seq
        data = event.get("data")
        if kind == "sendspin.snapshot":
            self._apply_snapshot(data)
            return True
        if kind == "sendspin.state_changed" and isinstance(data, dict):
            if "speakers" in data and isinstance(data["speakers"], list):
                self._apply_snapshot(data)
            elif isinstance(data.get("speaker_id"), str):
                self.speakers[data["speaker_id"]] = data
                self.changed()
            return True
        if kind == "sendspin.stream_ended" and isinstance(data, dict):
            sid = data.get("speaker_id")
            if sid in self.speakers:
                updated = dict(self.speakers[sid])
                updated["state"] = "idle"
                updated["metadata"] = None
                updated["pending_request"] = None
                self.speakers[sid] = updated
                self.changed()
            return True
        if kind == "sendspin.error" and isinstance(data, dict):
            sid = data.get("speaker_id")
            if sid in self.speakers:
                updated = dict(self.speakers[sid])
                updated["failure_reason"] = data.get("error_code")
                if "last_error" in data:
                    updated["last_error"] = data["last_error"]
                self.speakers[sid] = updated
                self.changed()
            return True
        if kind == "sendspin.start_requested" and isinstance(data, dict):
            self.on_start_requested(self.bridge.bridge_id, data)
            return True
        return True

    async def watch(self):
        delay = 1
        while True:
            if not self.supported():
                self.invalidate()
                await asyncio.sleep(30)
                continue
            try:
                async for event in self.bridge.client.sendspin_events():
                    if not self.supported() or not await self.process(event):
                        break
                    delay = 1
            except (
                aiohttp.ClientError,
                BridgeError,
                ValueError,
                TypeError,
                OSError,
                TimeoutError,
            ):
                pass
            self.invalidate()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


class SendspinManager:
    """Coordinates Sendspin server approvals, per-speaker route binding, and handoffs."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.streams = {}
        self.stream_tasks = {}
        self.handled_requests = set()
        self.callbacks = []
        self._config_lock = asyncio.Lock()
        self._config_epoch = 0

    def _config(self):
        cfg = self.sessions.data.setdefault("sendspin", {})
        cfg.setdefault("servers", {})
        cfg.setdefault("speakers", {})
        cfg.setdefault("pending_disable", {})
        cfg.setdefault("pending_apply", {})
        cfg.setdefault("pending_speaker_disable", {})
        cfg.setdefault("revisions", {})
        return cfg

    @staticmethod
    def _mark_speaker_pending_disable(cfg, speaker_id, bridge_id):
        pending = cfg["pending_speaker_disable"].setdefault(speaker_id, [])
        if bridge_id not in pending:
            pending.append(bridge_id)
        cfg["pending_disable"][bridge_id] = True

    @staticmethod
    def _clear_speaker_pending_disable(cfg, speaker_id, bridge_id):
        pending = cfg["pending_speaker_disable"].get(speaker_id)
        if not pending:
            return
        if bridge_id in pending:
            pending.remove(bridge_id)
        if not pending:
            cfg["pending_speaker_disable"].pop(speaker_id, None)

    @staticmethod
    def _clear_bridge_pending_disables(cfg, bridge_id):
        for sid, bids in list(cfg["pending_speaker_disable"].items()):
            if bridge_id not in bids:
                continue
            scfg = cfg["speakers"].get(sid, {})
            if not scfg.get("enabled") or scfg.get("bridge_id") != bridge_id:
                bids.remove(bridge_id)
                if not bids:
                    cfg["pending_speaker_disable"].pop(sid, None)

    def supported(self, bridge_id):
        bridge = self.sessions.bridges.get(bridge_id)
        return bool(
            bridge
            and bridge.last_update_success
            and bridge.data
            and isinstance(bridge.data.get("capabilities"), list)
            and "sendspin" in bridge.data["capabilities"]
        )

    def discovery_supported(self, bridge_id):
        bridge = self.sessions.bridges.get(bridge_id)
        return bool(
            self.supported(bridge_id)
            and bridge
            and isinstance(bridge.data.get("capabilities"), list)
            and "sendspin_discovery" in bridge.data["capabilities"]
        )

    async def discover_servers(self, bridge_id):
        """Query a proxy for mDNS-discovered Sendspin servers (never connects)."""
        if not self.discovery_supported(bridge_id):
            return []
        bridge = self.sessions.bridges[bridge_id]
        try:
            result = await bridge.client.request("GET", "sendspin/discover", timeout=6)
        except BridgeError:
            return []
        if not isinstance(result, dict):
            return []
        raw = result.get("servers")
        if not isinstance(raw, list):
            return []
        servers = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            sid = item.get("server_id")
            url = item.get("url")
            if (
                not isinstance(sid, str)
                or not sid
                or not isinstance(url, str)
                or not url.startswith(("ws://", "wss://"))
            ):
                continue
            key = (sid, url)
            if key in seen:
                continue
            seen.add(key)
            entry = {
                "server_id": sid,
                "url": url,
                "name": item.get("name")
                if isinstance(item.get("name"), str) and item["name"]
                else "Sendspin Server",
            }
            if isinstance(item.get("host"), str) and item["host"]:
                entry["host"] = item["host"]
            if type(item.get("port")) is int and 1 <= item["port"] <= 65535:
                entry["port"] = item["port"]
            if isinstance(item.get("path"), str) and item["path"].startswith("/"):
                entry["path"] = item["path"]
            servers.append(entry)
            if len(servers) >= 32:
                break
        return servers

    async def probe_server(self, bridge_id, url):
        """Probe a user-supplied Sendspin URL for server_id and friendly name."""
        if not self.discovery_supported(bridge_id):
            raise BridgeError.translated("sendspin_not_supported")
        bridge = self.sessions.bridges[bridge_id]
        try:
            result = await bridge.client.request(
                "POST", "sendspin/probe", {"url": url}, timeout=8
            )
        except BridgeError as err:
            raise BridgeError.translated("sendspin_probe_failed") from err
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("server_id"), str)
            or not result["server_id"]
            or not isinstance(result.get("url"), str)
            or not result["url"].startswith(("ws://", "wss://"))
        ):
            raise BridgeError.translated("sendspin_probe_failed")
        name = result.get("name") if isinstance(result.get("name"), str) else ""
        return {
            "server_id": result["server_id"],
            "url": result["url"],
            "name": name,
        }

    def any_supported(self, speaker_id=None):
        if speaker_id is None:
            return any(self.supported(bid) for bid in self.sessions.bridges)
        routes = (
            self.sessions.entry.data.get("speakers", {})
            .get(speaker_id, {})
            .get("routes", {})
        )
        return any(self.supported(bid) for bid in routes)

    def pairing_target(self, sid):
        """Bind an operator gesture to one confirmed configuration."""
        cfg = self._config()
        sc = self.speaker_config(sid)
        bid = sc.get("bridge_id")
        srv = self.server_config(bid)
        rev = cfg["revisions"].get(bid)
        speaker = self.sessions.entry.data["speakers"].get(sid)
        if (
            not self.supported(bid)
            or not rev
            or not sc.get("enabled")
            or not srv.get("enabled")
            or not speaker
            or speaker.get("deleting")
            or sc.get("route_id") != speaker["routes"].get(bid)
            or bid in cfg["pending_disable"]
            or bid in cfg["pending_apply"]
            or "sendspin_pairing"
            not in self.sessions.bridges[bid].data.get("capabilities", [])
        ):
            return None
        return (bid, sc["route_id"], srv["server_id"], rev)

    async def pairing(self, sid, target, request_id, action):
        async with self._config_lock:
            if not target or self.pairing_target(sid) != target:
                raise BridgeError.translated("sendspin_not_supported")
            bid, route, server, revision = target
            result = await self.sessions.bridges[bid].client.request(
                "POST",
                f"sendspin/speakers/{sid}/pairing",
                {
                    "route_id": route,
                    "server_id": server,
                    "config_revision": revision,
                    "request_id": request_id,
                    "action": action,
                },
            )
            if not isinstance(result, dict) or self.pairing_target(sid) != target:
                raise BridgeError.translated("sendspin_apply_failed")
            return result

    def start(self):
        for bid, bridge in self.sessions.bridges.items():
            stream = SendspinStream(
                bridge,
                self._notify,
                self._schedule_start_requested,
            )
            self.streams[bid] = stream
            self.stream_tasks[bid] = self.sessions.entry.async_create_background_task(
                self.sessions.hass, stream.watch(), "Bluadio Sendspin events"
            )

    async def sync_bridge(self, bridge_id):
        async with self._config_lock:
            if not self.supported(bridge_id):
                return
            cfg = self._config()
            if (
                bridge_id not in cfg["pending_disable"]
                and bridge_id not in cfg["pending_apply"]
            ):
                return
            epoch = self._config_epoch
            rev = cfg["revisions"].get(bridge_id) or str(uuid4())
            cfg["revisions"][bridge_id] = rev
            expected = self._build_proxy_payload(bridge_id, config_revision=rev)
            outcome = await self._reconcile_bridge_config(bridge_id, expected)
            if self._config_epoch != epoch or cfg["revisions"].get(bridge_id) != rev:
                return
            if outcome == "applied":
                cfg["pending_disable"].pop(bridge_id, None)
                cfg["pending_apply"].pop(bridge_id, None)
                self._clear_bridge_pending_disables(cfg, bridge_id)
                await self.sessions.save()
                self._notify()
                return
            try:
                await self._push_bridge_config(bridge_id, expected)
                if (
                    self._config_epoch != epoch
                    or cfg["revisions"].get(bridge_id) != rev
                ):
                    return
                cfg["pending_disable"].pop(bridge_id, None)
                cfg["pending_apply"].pop(bridge_id, None)
                self._clear_bridge_pending_disables(cfg, bridge_id)
                await self.sessions.save()
                self._notify()
            except BridgeError:
                pass

    def _notify(self):
        for cb in tuple(self.callbacks):
            cb()

    def server_config(self, bridge_id):
        return dict(self._config()["servers"].get(bridge_id, {}))

    def speaker_config(self, speaker_id):
        return dict(self._config()["speakers"].get(speaker_id, {}))

    def speaker_stream_state(self, speaker_id):
        cfg = self.speaker_config(speaker_id)
        owner = next(
            (
                o
                for o in self.sessions.owners.values()
                if o.get("speaker_id") == speaker_id and o.get("source") == "sendspin"
            ),
            None,
        )
        bid = owner["bridge_id"] if owner else cfg.get("bridge_id")
        stream = self.streams.get(bid) if bid else None
        if not stream or not stream.available:
            return None
        return stream.speakers.get(speaker_id)

    def idle_levels(self, sid):
        """Only use a connected receiver on the currently approved route."""
        cfg = self.speaker_config(sid)
        bid = cfg.get("bridge_id")
        if not cfg.get("enabled") or not self.supported(bid):
            return None
        state = self.speaker_stream_state(sid)
        if (
            not state
            or state.get("state") != "idle"
            or state.get("lease_id")
            or not state.get("connected_to_server")
            or not state.get("ready")
            or not state.get("connection_epoch")
            or "volume_revision" not in state
            or "mute_revision" not in state
            or not cfg.get("route_id")
            or state.get("route_id") != cfg["route_id"]
            or bid in self._config()["pending_disable"]
            or bid in self._config()["pending_apply"]
        ):
            return None
        return bid, state

    def idle_controller(self, sid):
        """Return an approved idle receiver that accepts controller commands."""
        target = self.idle_levels(sid)
        if not target:
            return None
        bid, state = target
        if (
            state.get("controller_active") is not True
            or not state.get("group_id")
            or not isinstance(state.get("supported_commands"), list)
        ):
            return None
        return bid, state

    async def send_command(self, speaker_id, device_key, command, **kwargs):
        """Forward a supported controller command during active Sendspin playback."""
        owner = self.sessions.owners.get(device_key)
        if (
            not owner
            or owner.get("source") != "sendspin"
            or owner.get("speaker_id") != speaker_id
            or device_key in self.sessions.uncertain
        ):
            raise BridgeError.translated("sendspin_use_ma")
        state = self.speaker_stream_state(speaker_id)
        if (
            not isinstance(state, dict)
            or state.get("controller_active") is not True
            or not state.get("group_id")
            or not state.get("connection_epoch")
            or command not in (state.get("supported_commands") or [])
        ):
            raise BridgeError.translated("sendspin_use_ma")
        await self.sessions.bridges[owner["bridge_id"]].client.request(
            "POST",
            f"sendspin/speakers/{speaker_id}/commands",
            {
                **kwargs,
                "command": command,
                "lease_id": owner["lease_id"],
                "generation": owner["generation"],
                "group_id": state["group_id"],
                "connection_epoch": state["connection_epoch"],
            },
        )

    async def send_idle_command(self, sid, command, **kwargs):
        """Forward a supported controller command to an idle Sendspin receiver."""
        target = self.idle_controller(sid)
        if not target or command not in target[1]["supported_commands"]:
            return False
        bid, state = target
        await self.sessions.bridges[bid].client.request(
            "POST",
            f"sendspin/speakers/{sid}/commands",
            {
                **kwargs,
                "command": command,
                "idle": True,
                "group_id": state["group_id"],
                "route_id": state["route_id"],
                "connection_epoch": state["connection_epoch"],
            },
        )
        return True

    async def set_idle_level(self, sid, command, args):
        target = self.idle_levels(sid)
        if not target:
            return
        bid, state = target
        await self.sessions.bridges[bid].client.request(
            "POST",
            f"sendspin/speakers/{sid}/commands",
            {
                **args,
                "command": command,
                "idle": True,
                "route_id": state["route_id"],
                "connection_epoch": state["connection_epoch"],
            },
        )

    def speaker_status(self, speaker_id):
        """Return diagnostic status string without leaking URLs or metadata."""
        cfg = self.speaker_config(speaker_id)
        bid = cfg.get("bridge_id")
        if not cfg.get("enabled"):
            if self._config().get("pending_speaker_disable", {}).get(speaker_id) or (
                bid and bid in self._config().get("pending_disable", {})
            ):
                return "pending_disable"
            return "disabled"
        if bid and bid in self._config().get("pending_apply", {}):
            return "pending_apply"
        if not self.supported(bid):
            return "not_ready"
        state = self.speaker_stream_state(speaker_id)
        if not state:
            return "not_ready"
        if state.get("failure_reason"):
            return "error"
        if state.get("state") in ("playing", "awaiting_approval", "starting"):
            return state["state"]
        if state.get("ready"):
            return "ready"
        return "not_ready"

    def speaker_paired(self, speaker_id):
        """Return confirmed pairing bool for the approved connected route, else None."""
        cfg = self.speaker_config(speaker_id)
        bid = cfg.get("bridge_id")
        if not cfg.get("enabled") or not bid:
            return None
        srv = self.server_config(bid)
        server_id = srv.get("server_id")
        if not srv.get("enabled") or not isinstance(server_id, str) or not server_id:
            return None
        stream = self.streams.get(bid)
        if not stream or not stream.available or stream.server_id != server_id:
            return None
        state = stream.speakers.get(speaker_id)
        if (
            not isinstance(state, dict)
            or state.get("route_id") != cfg.get("route_id")
            or state.get("connected_to_server") is not True
        ):
            return None
        paired = state.get("paired")
        return paired if type(paired) is bool else None

    def group_scope(self, speaker_id):
        state = self.speaker_stream_state(speaker_id)
        if not state:
            return "unknown"
        scope = state.get("group_scope")
        return scope if scope in ("single", "group") else "unknown"

    def can_local_announce(self, bridge_id):
        bridge = self.sessions.bridges.get(bridge_id)
        caps = bridge.data.get("capabilities", []) if bridge and bridge.data else []
        return isinstance(caps, list) and "sendspin_local_announce" in caps

    def _build_proxy_payload(self, bridge_id, *, config_revision=None):
        cfg = self._config()
        srv = cfg["servers"].get(bridge_id, {})
        enabled = bool(srv.get("enabled") and srv.get("url") and srv.get("server_id"))
        speakers = {}
        entry_speakers = self.sessions.entry.data.get("speakers", {})
        for sid, scfg in cfg["speakers"].items():
            if scfg.get("bridge_id") != bridge_id:
                continue
            speaker = entry_speakers.get(sid)
            if not speaker or speaker.get("deleting"):
                continue
            route_id = speaker.get("routes", {}).get(bridge_id)
            if not route_id or route_id != scfg.get("route_id"):
                continue
            speakers[sid] = {
                "enabled": bool(scfg.get("enabled")),
                "route_id": route_id,
                "allow_ha_preempt_sendspin": bool(
                    scfg.get("allow_ha_preempt_sendspin")
                ),
                "allow_sendspin_preempt_ha": bool(
                    scfg.get("allow_sendspin_preempt_ha")
                ),
            }
        payload = {"enabled": enabled, "speakers": speakers}
        if config_revision is not None:
            payload["config_revision"] = config_revision
        if enabled:
            payload["server"] = {
                "url": srv["url"],
                "server_id": srv["server_id"],
            }
        else:
            payload["server"] = None
        return payload

    async def _push_bridge_config(self, bridge_id, payload=None):
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not self.supported(bridge_id):
            raise BridgeError.translated("sendspin_not_supported")
        if payload is None:
            payload = self._build_proxy_payload(
                bridge_id,
                config_revision=self._config()["revisions"].get(bridge_id),
            )
        resp = await bridge.client.request("PUT", "sendspin/config", payload)
        if not self._config_matches_payload(resp, payload):
            raise BridgeError.translated("sendspin_apply_failed")
        return resp

    def _schedule_start_requested(self, bridge_id, event):
        if self.sessions.closed:
            return
        self.sessions.entry.async_create_background_task(
            self.sessions.hass,
            self.handle_start_requested(bridge_id, event),
            "Bluadio Sendspin start",
        )

    @staticmethod
    def _is_explicit_reject(err):
        return err.status is not None and 400 <= err.status < 500

    @staticmethod
    def _config_matches_payload(actual, payload):
        if not isinstance(actual, dict) or not isinstance(payload, dict):
            return False
        if actual.get("config_status") != "applied":
            return False
        if "enabled" not in actual or bool(actual["enabled"]) != bool(
            payload.get("enabled")
        ):
            return False
        actual_srv = actual.get("server")
        payload_srv = payload.get("server")
        actual_sid = (
            actual_srv.get("server_id") if isinstance(actual_srv, dict) else None
        )
        payload_sid = (
            payload_srv.get("server_id") if isinstance(payload_srv, dict) else None
        )
        if actual_sid != payload_sid:
            return False
        if "config_revision" not in actual:
            return False
        if payload.get("config_revision") is not None and actual.get(
            "config_revision"
        ) != payload.get("config_revision"):
            return False
        actual_speakers = actual.get("speakers")
        payload_speakers = payload.get("speakers")
        if not isinstance(actual_speakers, dict) or not isinstance(
            payload_speakers, dict
        ):
            return False
        return actual_speakers == payload_speakers

    async def _reconcile_bridge_config(
        self, bridge_id, expected_payload, prev_payload=None
    ):
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not self.supported(bridge_id):
            return "unknown"
        try:
            actual = await bridge.client.request("GET", "sendspin/config")
        except BridgeError:
            return "unknown"
        if self._config_matches_payload(actual, expected_payload):
            return "applied"
        if prev_payload is not None and self._config_matches_payload(
            actual, prev_payload
        ):
            return "unchanged"
        return "unknown"

    async def set_server_config(self, bridge_id, *, enabled, url="", server_id=""):
        async with self._config_lock:
            self._config_epoch += 1
            return await self._set_server_config_unlocked(
                bridge_id, enabled=enabled, url=url, server_id=server_id
            )

    async def _set_server_config_unlocked(
        self, bridge_id, *, enabled, url="", server_id=""
    ):
        cfg = self._config()
        prev_server = cfg["servers"].get(bridge_id)
        if not self.supported(bridge_id):
            if enabled or not prev_server:
                raise BridgeError.translated("sendspin_not_supported")
            cfg["servers"][bridge_id] = {**prev_server, "enabled": False}
            cfg["pending_apply"].pop(bridge_id, None)
            cfg["pending_disable"][bridge_id] = True
            cfg["revisions"][bridge_id] = str(uuid4())
            await self.sessions.save()
            self._notify()
            return False
        prev_rev = cfg["revisions"].get(bridge_id)
        prev_payload = self._build_proxy_payload(bridge_id, config_revision=prev_rev)
        candidate = {
            "enabled": bool(enabled),
            "url": url.strip() or (prev_server or {}).get("url", ""),
            "server_id": server_id.strip() or (prev_server or {}).get("server_id", ""),
        }
        new_rev = str(uuid4())
        cfg["servers"][bridge_id] = candidate
        expected_payload = self._build_proxy_payload(bridge_id, config_revision=new_rev)
        try:
            await self._push_bridge_config(bridge_id, expected_payload)
            cfg["revisions"][bridge_id] = new_rev
            cfg["pending_disable"].pop(bridge_id, None)
            cfg["pending_apply"].pop(bridge_id, None)
            self._clear_bridge_pending_disables(cfg, bridge_id)
            await self.sessions.save()
        except BridgeError as err:
            if not self._is_explicit_reject(err):
                outcome = await self._reconcile_bridge_config(
                    bridge_id, expected_payload, prev_payload
                )
                if outcome == "applied":
                    cfg["revisions"][bridge_id] = new_rev
                    cfg["pending_disable"].pop(bridge_id, None)
                    cfg["pending_apply"].pop(bridge_id, None)
                    self._clear_bridge_pending_disables(cfg, bridge_id)
                    await self.sessions.save()
                    self._notify()
                    return
                if outcome == "unknown":
                    cfg["revisions"][bridge_id] = new_rev
                    if enabled:
                        cfg["pending_apply"][bridge_id] = True
                    else:
                        cfg["pending_disable"][bridge_id] = True
                    await self.sessions.save()
                    self._notify()
                    raise
            if enabled:
                # Never persist an unconfirmed enable config on rejection/unchanged state.
                if prev_server is None:
                    cfg["servers"].pop(bridge_id, None)
                else:
                    cfg["servers"][bridge_id] = prev_server
                if prev_rev is None:
                    cfg["revisions"].pop(bridge_id, None)
                else:
                    cfg["revisions"][bridge_id] = prev_rev
            else:
                cfg["revisions"][bridge_id] = new_rev
                cfg["pending_disable"][bridge_id] = True
                await self.sessions.save()
            raise
        self._notify()

    async def set_speaker_config(
        self,
        speaker_id,
        *,
        enabled,
        bridge_id,
        route_id,
        allow_ha_preempt_sendspin=False,
        allow_sendspin_preempt_ha=False,
        ma_announce_entity_id=None,
    ):
        async with self._config_lock:
            self._config_epoch += 1
            return await self._set_speaker_config_unlocked(
                speaker_id,
                enabled=enabled,
                bridge_id=bridge_id,
                route_id=route_id,
                allow_ha_preempt_sendspin=allow_ha_preempt_sendspin,
                allow_sendspin_preempt_ha=allow_sendspin_preempt_ha,
                ma_announce_entity_id=ma_announce_entity_id,
            )

    async def _set_speaker_config_unlocked(
        self,
        speaker_id,
        *,
        enabled,
        bridge_id,
        route_id,
        allow_ha_preempt_sendspin=False,
        allow_sendspin_preempt_ha=False,
        ma_announce_entity_id=None,
    ):
        cfg = self._config()
        prev_entry = deepcopy(cfg["speakers"].get(speaker_id))
        old_cfg = prev_entry or {}
        old_bid = old_cfg.get("bridge_id")
        binding = None
        if not enabled:
            # Keep an unchanged approval dormant. Enabling validates it live again.
            previous = old_cfg.get("ma_announce_binding")
            if (
                previous
                and old_bid == bridge_id
                and old_cfg.get("route_id") == route_id
                and ma_announce_entity_id == old_cfg.get("ma_announce_entity_id")
                and (
                    entity := er.async_get(self.sessions.hass).async_get(
                        ma_announce_entity_id
                    )
                )
                and entity.unique_id == previous.get("unique_id")
            ):
                binding = previous
            else:
                ma_announce_entity_id = None
        elif ma_announce_entity_id:
            binding = self._validate_ma_target(
                speaker_id, ma_announce_entity_id, target_bridge_id=bridge_id
            )
        new_entry = {
            "enabled": bool(enabled),
            "bridge_id": bridge_id,
            "route_id": route_id,
            "allow_ha_preempt_sendspin": bool(allow_ha_preempt_sendspin),
            "allow_sendspin_preempt_ha": bool(allow_sendspin_preempt_ha),
            "ma_announce_entity_id": ma_announce_entity_id or None,
            "ma_announce_binding": binding,
        }
        # Collect every other route with an active or unconfirmed-disable state.
        bridges_to_disable = [
            b
            for b in cfg["pending_speaker_disable"].get(speaker_id, [])
            if b != bridge_id
        ]
        if (
            old_bid
            and old_bid != bridge_id
            and (
                old_cfg.get("enabled")
                or old_bid in cfg["pending_disable"]
                or old_bid in cfg["pending_apply"]
            )
            and old_bid not in bridges_to_disable
        ):
            bridges_to_disable.append(old_bid)

        old_disabled = False
        # Phase 1: Confirm deactivation on EVERY previous/pending proxy before enabling a new one.
        for prev_bid in bridges_to_disable:
            prev_rev_old = cfg["revisions"].get(prev_bid)
            prev_payload_old = self._build_proxy_payload(
                prev_bid, config_revision=prev_rev_old
            )
            cfg["speakers"][speaker_id] = {
                "enabled": False,
                "bridge_id": prev_bid,
                "route_id": old_cfg.get("route_id") if prev_bid == old_bid else None,
                "allow_ha_preempt_sendspin": False,
                "allow_sendspin_preempt_ha": False,
                "ma_announce_entity_id": None,
                "ma_announce_binding": None,
            }
            disable_rev = str(uuid4())
            disable_payload = self._build_proxy_payload(
                prev_bid, config_revision=disable_rev
            )
            if not self.supported(prev_bid):
                self._mark_speaker_pending_disable(cfg, speaker_id, prev_bid)
                cfg["revisions"][prev_bid] = disable_rev
                if enabled:
                    self._restore_speaker_entry(cfg, speaker_id, prev_entry)
                    await self.sessions.save()
                    self._notify()
                    raise BridgeError.translated("sendspin_apply_failed")
                cfg["speakers"][speaker_id] = new_entry
                await self.sessions.save()
                self._notify()
                return False
            try:
                await self._push_bridge_config(prev_bid, disable_payload)
                cfg["revisions"][prev_bid] = disable_rev
                cfg["pending_disable"].pop(prev_bid, None)
                cfg["pending_apply"].pop(prev_bid, None)
                self._clear_speaker_pending_disable(cfg, speaker_id, prev_bid)
                self._clear_bridge_pending_disables(cfg, prev_bid)
                old_disabled = True
            except BridgeError as err:
                outcome = "unchanged"
                if not self._is_explicit_reject(err):
                    outcome = await self._reconcile_bridge_config(
                        prev_bid, disable_payload, prev_payload_old
                    )
                if outcome == "applied":
                    cfg["revisions"][prev_bid] = disable_rev
                    cfg["pending_disable"].pop(prev_bid, None)
                    cfg["pending_apply"].pop(prev_bid, None)
                    self._clear_speaker_pending_disable(cfg, speaker_id, prev_bid)
                    self._clear_bridge_pending_disables(cfg, prev_bid)
                    old_disabled = True
                else:
                    self._mark_speaker_pending_disable(cfg, speaker_id, prev_bid)
                    if outcome == "unknown":
                        cfg["revisions"][prev_bid] = disable_rev
                        if enabled:
                            cfg["pending_apply"][prev_bid] = True
                    if enabled:
                        # Keep previous speaker entry and NEVER activate new bridge.
                        self._restore_speaker_entry(cfg, speaker_id, prev_entry)
                        await self.sessions.save()
                        self._notify()
                        raise
                    cfg["speakers"][speaker_id] = new_entry
                    await self.sessions.save()
                    self._notify()
                    return False

        # Phase 2: Apply the target proxy config.
        prev_rev_new = cfg["revisions"].get(bridge_id)
        prev_payload_new = self._build_proxy_payload(
            bridge_id, config_revision=prev_rev_new
        )
        cfg["speakers"][speaker_id] = new_entry
        target_rev = str(uuid4())
        target_payload = self._build_proxy_payload(
            bridge_id, config_revision=target_rev
        )
        if not self.supported(bridge_id):
            if enabled:
                if old_disabled:
                    new_entry["enabled"] = False
                    await self.sessions.save()
                else:
                    self._restore_speaker_entry(cfg, speaker_id, prev_entry)
                self._notify()
                raise BridgeError.translated("sendspin_not_supported")
            self._mark_speaker_pending_disable(cfg, speaker_id, bridge_id)
            cfg["revisions"][bridge_id] = target_rev
            await self.sessions.save()
            self._notify()
            return False
        try:
            await self._push_bridge_config(bridge_id, target_payload)
            cfg["revisions"][bridge_id] = target_rev
            cfg["pending_disable"].pop(bridge_id, None)
            cfg["pending_apply"].pop(bridge_id, None)
            self._clear_speaker_pending_disable(cfg, speaker_id, bridge_id)
            self._clear_bridge_pending_disables(cfg, bridge_id)
            await self.sessions.save()
        except BridgeError as err:
            outcome = "unchanged"
            if not self._is_explicit_reject(err):
                outcome = await self._reconcile_bridge_config(
                    bridge_id, target_payload, prev_payload_new
                )
            if outcome == "applied":
                cfg["revisions"][bridge_id] = target_rev
                cfg["pending_disable"].pop(bridge_id, None)
                cfg["pending_apply"].pop(bridge_id, None)
                self._clear_speaker_pending_disable(cfg, speaker_id, bridge_id)
                self._clear_bridge_pending_disables(cfg, bridge_id)
                await self.sessions.save()
                self._notify()
                return True
            if outcome == "unknown":
                cfg["revisions"][bridge_id] = target_rev
                if enabled:
                    cfg["pending_apply"][bridge_id] = True
                else:
                    self._mark_speaker_pending_disable(cfg, speaker_id, bridge_id)
                await self.sessions.save()
                self._notify()
                return False
            if enabled:
                if old_disabled:
                    new_entry["enabled"] = False
                    await self.sessions.save()
                else:
                    self._restore_speaker_entry(cfg, speaker_id, prev_entry)
                    if prev_rev_new is None:
                        cfg["revisions"].pop(bridge_id, None)
                    else:
                        cfg["revisions"][bridge_id] = prev_rev_new
                self._notify()
                raise
            self._mark_speaker_pending_disable(cfg, speaker_id, bridge_id)
            cfg["revisions"][bridge_id] = target_rev
            await self.sessions.save()
            self._notify()
            return False
        self._notify()
        return True

    @staticmethod
    def _restore_speaker_entry(cfg, speaker_id, prev_entry):
        if prev_entry is None:
            cfg["speakers"].pop(speaker_id, None)
        else:
            cfg["speakers"][speaker_id] = prev_entry

    def _validate_ma_target(
        self, speaker_id, entity_id, *, expected_binding=None, target_bridge_id=None
    ):
        from homeassistant.components.media_player import (
            MediaPlayerEntityFeature as Feature,
        )

        if not isinstance(entity_id, str) or not entity_id.startswith("media_player."):
            raise BridgeError.translated("sendspin_announce_blocked")
        registry = er.async_get(self.sessions.hass)
        entry = registry.async_get(entity_id)
        if (
            entry is None
            or entry.platform not in ("music_assistant", "mass")
            or not isinstance(entry.unique_id, str)
            or not entry.unique_id
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        bid = target_bridge_id or self.speaker_config(speaker_id).get("bridge_id")
        srv = self.server_config(bid) if bid else {}
        stream = self.streams.get(bid) if bid else None
        ss_state = (
            stream.speakers.get(speaker_id) if stream and stream.available else None
        )
        protocol_client_id = (
            ss_state.get("protocol_client_id") if isinstance(ss_state, dict) else None
        )
        connected = (
            ss_state.get("connected_to_server") if isinstance(ss_state, dict) else False
        )
        server_id = srv.get("server_id")
        if (
            not srv.get("enabled")
            or not isinstance(server_id, str)
            or not server_id
            or not stream
            or not stream.available
            or stream.server_id != server_id
            or connected is not True
            or not isinstance(protocol_client_id, str)
            or not protocol_client_id
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        # Match ONLY the real Sendspin wire protocol ID (identity.peer_id), never SQLite UUID.
        if not (
            entry.unique_id == protocol_client_id
            or entry.unique_id.endswith(f"_{protocol_client_id}")
            or entry.unique_id.endswith(f":{protocol_client_id}")
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        if expected_binding is not None and (
            not isinstance(expected_binding, dict)
            or entry.platform != expected_binding.get("platform")
            or entry.unique_id != expected_binding.get("unique_id")
            or protocol_client_id != expected_binding.get("protocol_client_id")
            or server_id != expected_binding.get("server_id")
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        state = self.sessions.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            raise BridgeError.translated("sendspin_announce_blocked")
        # Require positive server_id proof matching the approved server.
        observed_servers = []
        for raw_sid in (
            state.attributes.get("server_id"),
            state.attributes.get("mass_server_id"),
        ):
            if isinstance(raw_sid, str) and raw_sid:
                observed_servers.append(raw_sid)
        ma_cfg = (
            self.sessions.hass.config_entries.async_get_entry(entry.config_entry_id)
            if entry.config_entry_id
            else None
        )
        if ma_cfg is not None:
            for raw_sid in (
                ma_cfg.data.get("server_id"),
                ma_cfg.options.get("server_id"),
                ma_cfg.unique_id,
            ):
                if isinstance(raw_sid, str) and raw_sid:
                    observed_servers.append(raw_sid)
        if not observed_servers or any(sid != server_id for sid in observed_servers):
            raise BridgeError.translated("sendspin_announce_blocked")
        if state.attributes.get("active_group"):
            raise BridgeError.translated("sendspin_announce_blocked")
        if isinstance(state.attributes.get("entity_id"), (list, tuple)):
            raise BridgeError.translated("sendspin_announce_blocked")
        members = state.attributes.get("group_members")
        if members is not None:
            if not isinstance(members, (list, tuple)):
                raise BridgeError.translated("sendspin_announce_blocked")
            if members and tuple(members) != (entity_id,):
                raise BridgeError.translated("sendspin_announce_blocked")
        features = state.attributes.get("supported_features")
        if type(features) is not int or not (
            features & Feature.PLAY_MEDIA and features & Feature.MEDIA_ANNOUNCE
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        return {
            "platform": entry.platform,
            "unique_id": entry.unique_id,
            "protocol_client_id": protocol_client_id,
            "server_id": server_id,
        }

    def _is_bluadio_only_url(self, media_id):
        """Reject signed/tokenised or proxy-origin URLs before forwarding to MA."""
        from yarl import URL

        if not isinstance(media_id, str) or not media_id:
            return True
        if media_id.startswith("media-source://"):
            return False
        if not media_id.startswith(("http://", "https://")):
            return True
        try:
            url = URL(media_id)
        except ValueError:
            return True
        if url.user is not None or url.password is not None:
            return True
        lower_path = url.path.lower()
        if "/api/tts_proxy/" in lower_path:
            return True
        secret_keys = {"authsig", "access_token", "token", "signature", "sig"}
        if any(k.lower() in secret_keys for k in url.query):
            return True
        origin = str(url.origin())
        for bcfg in self.sessions.entry.data.get("bridges", {}).values():
            addr = bcfg.get("address")
            if isinstance(addr, str) and origin == str(URL(addr).origin()):
                return True
        return False

    async def _reject(self, bridge_id, request_id, reason):
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge or not self.supported(bridge_id):
            return
        try:
            await bridge.client.request(
                "POST",
                f"sendspin/requests/{quote(request_id, safe='')}/reject",
                {"reason": reason},
            )
        except BridgeError:
            pass

    async def handle_start_requested(self, bridge_id, event):
        req_id = event.get("request_id")
        sid = event.get("speaker_id")
        route_id = event.get("route_id")
        adapter_id = event.get("adapter_id")
        device_key = event.get("device_key")
        server_id = event.get("server_id")
        if (
            not all(
                isinstance(v, str) and v
                for v in (req_id, sid, route_id, adapter_id, device_key, server_id)
            )
            or req_id in self.handled_requests
            or self.sessions.closed
        ):
            return
        self.handled_requests.add(req_id)
        srv = self.server_config(bridge_id)
        cfg = self.speaker_config(sid)
        speaker = self.sessions.entry.data.get("speakers", {}).get(sid)
        if (
            not srv.get("enabled")
            or srv.get("server_id") != server_id
            or not cfg.get("enabled")
            or cfg.get("bridge_id") != bridge_id
            or cfg.get("route_id") != route_id
            or not speaker
            or speaker.get("deleting")
            or speaker.get("device_key") != device_key
            or speaker.get("routes", {}).get(bridge_id) != route_id
        ):
            await self._reject(bridge_id, req_id, "sendspin_unapproved")
            return
        expires_in = event.get("expires_in_s")
        lead_time = event.get("lead_time_ms")
        if (isinstance(expires_in, (int, float)) and expires_in <= 0) or (
            isinstance(lead_time, (int, float)) and lead_time <= 0
        ):
            await self._reject(bridge_id, req_id, "sendspin_request_expired")
            return
        if self.sessions.locks[device_key].locked():
            await self._reject(bridge_id, req_id, "busy")
            return
        async with self.sessions.locks[device_key]:
            try:
                await self.sessions.reconcile(device_key)
            except BridgeError:
                await self._reject(bridge_id, req_id, "busy")
                return
            owner = self.sessions.owners.get(device_key)
            if owner is not None:
                if owner.get("source", "mpv") != "mpv":
                    await self._reject(bridge_id, req_id, "busy")
                    return
                if not cfg.get("allow_sendspin_preempt_ha"):
                    await self._reject(bridge_id, req_id, "preemption_disabled")
                    return
                player = self.sessions.players.get(sid)
                if device_key in self.sessions.uncertain or (
                    player is not None and player.state == "paused"
                ):
                    await self._reject(bridge_id, req_id, "preemption_blocked")
                    return
                try:
                    link_ok = await self.sessions.handoff(
                        device_key, "sendspin", req_id
                    )
                except BridgeError:
                    await self._reject(bridge_id, req_id, "preemption_blocked")
                    return
                if player is not None:
                    # Invalidate previous mpv queue auto-advance and pending intents.
                    player.playlist.items.clear()
                    player.playlist.receipt = None
                    player.playlist.intent += 1
                if not link_ok:
                    await self._reject(bridge_id, req_id, "link_lost")
                    return
            try:
                await self.sessions.acquire(
                    device_key,
                    sid,
                    bridge_id,
                    adapter_id,
                    route_id,
                    source="sendspin",
                    source_request_id=req_id,
                )
            except BridgeError as err:
                # Never auto-resume previous playback on switch failure.
                await self._reject(
                    bridge_id,
                    req_id,
                    getattr(err, "code", None) or "sendspin_request_expired",
                )
                return
            self._notify()

    def check_preempt_allowed(self, speaker_id, device_key):
        """Fail fast before media URL resolution when HA preemption is disabled."""
        owner = self.sessions.owners.get(device_key)
        if not owner or owner.get("source") != "sendspin":
            return
        cfg = self.speaker_config(speaker_id)
        if not cfg.get("allow_ha_preempt_sendspin"):
            raise BridgeError.translated("sendspin_active")

    async def preempt_for_ha(self, speaker_id, device_key):
        """Called under sessions.locks[device_key] before HA starts mpv playback."""
        self.check_preempt_allowed(speaker_id, device_key)
        owner = self.sessions.owners.get(device_key)
        if not owner or owner.get("source") != "sendspin":
            return
        link_ok = await self.sessions.handoff(device_key, "mpv")
        if not link_ok:
            raise BridgeError.translated("sendspin_link_lost")

    def announcement_target(self, speaker_id, device_key):
        owner = self.sessions.owners.get(device_key)
        state = self.speaker_stream_state(speaker_id)
        if (
            not owner
            or owner.get("source") != "sendspin"
            or not self.can_local_announce(owner["bridge_id"])
            or not state
            or state.get("state") != "playing"
            or not owner.get("lease_id")
            or state.get("lease_id") != owner["lease_id"]
            or state.get("lease_generation") != owner["generation"]
            or type(state.get("stream_generation")) is not int
            or type(state.get("announce_epoch")) is not int
            or state.get("muted")
        ):
            raise BridgeError.translated("sendspin_announce_blocked")
        return owner["bridge_id"], {
            "lease_id": owner["lease_id"],
            "generation": owner["generation"],
            "stream_generation": state["stream_generation"],
            "announce_epoch": state["announce_epoch"],
        }

    async def local_announce(
        self, speaker_id, device_key, resolve, media_id, announcement_opts, target
    ):
        """Resolve outside the control lock, then recheck the exact output."""
        url = await resolve(media_id)
        if target != self.announcement_target(speaker_id, device_key):
            raise BridgeError.translated("sendspin_announce_blocked")
        bridge_id, identity = target
        bridge = self.sessions.bridges.get(bridge_id)
        if not bridge:
            raise BridgeError.translated("sendspin_announce_blocked")
        opts = announcement_opts or {}
        duck_ratio = (
            0.0 if opts.get("mode") == "pause" else float(opts.get("duck_ratio", 0.2))
        )
        body = {
            "command": "announce",
            **identity,
            "url": url,
            "duck_ratio": duck_ratio,
            "fade_ms": int(opts.get("fade_ms", 300)),
        }
        if "announcement_volume" in opts:
            body["announcement_volume"] = float(opts["announcement_volume"])
        await bridge.client.request(
            "POST",
            f"sendspin/speakers/{speaker_id}/commands",
            body,
            timeout=140,
        )
        return True

    async def get_artwork(self, speaker_id, device_key):
        """Fetch current in-memory album artwork for an active Sendspin session."""
        owner = self.sessions.owners.get(device_key)
        if not owner or owner.get("source") != "sendspin":
            return None, None
        state = self.speaker_stream_state(speaker_id)
        if not state or not state.get("artwork_hash"):
            return None, None
        bridge = self.sessions.bridges.get(owner["bridge_id"])
        if not bridge:
            return None, None
        return await bridge.client.get_bytes(f"sendspin/speakers/{speaker_id}/artwork")

    async def handle_announce(
        self, speaker_id, device_key, media_type, media_id, extra
    ):
        """Handle announce=True during active Sendspin playback.

        Never preempts Sendspin music for TTS, never passes Bluadio-only URLs or
        tokens, never expands to a group, and never retries on uncertain outcome.
        """
        owner = self.sessions.owners.get(device_key)
        if not owner or owner.get("source") != "sendspin":
            return False
        bridge_id = owner["bridge_id"]
        if self.can_local_announce(bridge_id):
            raise BridgeError.translated("sendspin_announce_blocked")
        cfg = self.speaker_config(speaker_id)
        target = cfg.get("ma_announce_entity_id")
        binding = cfg.get("ma_announce_binding")
        if not target or not isinstance(binding, dict):
            raise BridgeError.translated("sendspin_announce_blocked")
        self._validate_ma_target(
            speaker_id,
            target,
            expected_binding=binding,
            target_bridge_id=bridge_id,
        )
        if self._is_bluadio_only_url(media_id):
            raise BridgeError.translated("sendspin_announce_blocked")
        service_data = {
            "entity_id": target,
            "media_content_id": media_id,
            "media_content_type": media_type,
            "announce": True,
        }
        if isinstance(extra, dict):
            safe_extra = {
                k: v
                for k, v in extra.items()
                if k in ("title", "artist", "album_name") and isinstance(v, str)
            }
            if safe_extra:
                service_data["extra"] = safe_extra
        await self.sessions.hass.services.async_call(
            "media_player",
            "play_media",
            service_data,
            blocking=True,
        )
        return True

    async def cleanup_speaker(self, speaker_id):
        """Remove speaker Sendspin mapping without touching MA entities or pairings."""
        async with self._config_lock:
            self._config_epoch += 1
            await self._cleanup_speaker_unlocked(speaker_id)

    async def _cleanup_speaker_unlocked(self, speaker_id):
        cfg = self._config()
        old = cfg["speakers"].pop(speaker_id, None)
        if not old:
            return
        bid = old.get("bridge_id")
        await self.sessions.save()
        if bid and self.supported(bid):
            rev = str(uuid4())
            payload = self._build_proxy_payload(bid, config_revision=rev)
            cfg["revisions"][bid] = rev
            try:
                await self._push_bridge_config(bid, payload)
                cfg["pending_disable"].pop(bid, None)
                cfg["pending_apply"].pop(bid, None)
                cfg["pending_speaker_disable"].pop(speaker_id, None)
                self._clear_bridge_pending_disables(cfg, bid)
            except BridgeError:
                self._mark_speaker_pending_disable(cfg, speaker_id, bid)
            await self.sessions.save()
        self._notify()

    async def cleanup_proxy(self, bridge_id):
        async with self._config_lock:
            self._config_epoch += 1
            await self._cleanup_proxy_unlocked(bridge_id)

    async def _cleanup_proxy_unlocked(self, bridge_id):
        cfg = self._config()
        changed = bool(cfg["servers"].pop(bridge_id, None))
        cfg["pending_disable"].pop(bridge_id, None)
        cfg["pending_apply"].pop(bridge_id, None)
        cfg["revisions"].pop(bridge_id, None)
        for sid, bids in list(cfg["pending_speaker_disable"].items()):
            if bridge_id in bids:
                bids.remove(bridge_id)
                if not bids:
                    cfg["pending_speaker_disable"].pop(sid, None)
                changed = True
        for sid in [
            k for k, v in cfg["speakers"].items() if v.get("bridge_id") == bridge_id
        ]:
            cfg["speakers"].pop(sid, None)
            changed = True
        if changed:
            await self.sessions.save()
        if task := self.stream_tasks.pop(bridge_id, None):
            task.cancel()
        self.streams.pop(bridge_id, None)
        self._notify()

    def diagnostics(self, bridge_id):
        """Allowlisted diagnostics only: no URLs, server IDs, or track metadata."""
        stream = self.streams.get(bridge_id)
        cfg = self._config()
        speakers = [
            s for s in (stream.speakers.values() if stream and stream.available else ())
        ]
        return {
            "supported": self.supported(bridge_id),
            "enabled": bool(cfg["servers"].get(bridge_id, {}).get("enabled")),
            "stream_online": bool(stream and stream.available),
            "ready_speakers": sum(1 for s in speakers if s.get("ready") is True),
            "active_speakers": sum(
                1 for s in speakers if s.get("state") in ("playing", "starting")
            ),
        }

    async def close(self):
        for task in list(self.stream_tasks.values()):
            task.cancel()
        if self.stream_tasks:
            await asyncio.gather(*self.stream_tasks.values(), return_exceptions=True)
        self.stream_tasks.clear()
        self.streams.clear()
