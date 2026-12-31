"""Register explicitly trusted bridges."""

import asyncio
import base64
import secrets
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from yarl import URL

from . import revoke
from .api import BridgeError, Client
from .ble_manager import (
    BLE_OPTION_KEY,
    VALID_ROLES,
    format_approved_devices,
    parse_approved_devices,
)
from .const import DOMAIN
from .registry import PROXY, SPEAKER, proxy_label
from .speaker_flow import SpeakerFlow


def origin(value):
    url = URL(value if "://" in value else "https://" + value)
    if (
        url.scheme != "https"
        or not url.host
        or url.user is not None
        or url.password is not None
        or url.path != "/"
        or url.query_string
        or url.fragment
    ):
        raise ValueError
    return str(url.origin() if url.explicit_port else url.origin().with_port(8787))


class Enrollment:
    """Use the same trust and enrollment checks from either HA entry point."""

    address = ""
    expected = None
    replacing = False

    async def async_step_reconfigure(self, user_input=None):
        """Register one of the proxies again, for example after a new address."""
        entry = self.reconfigure_entry()
        bridges = entry.data["bridges"]
        if user_input is None and len(bridges) > 1:
            devices = dr.async_get(self.hass)
            names = {}
            for bid, config in bridges.items():
                names[bid] = proxy_label(config["address"])
                device = devices.async_get_device_by_identifier(
                    (DOMAIN, bid), entry.entry_id
                )
                if device and device.name_by_user:
                    names[bid] = f"{device.name_by_user} ({names[bid]})"
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=vol.Schema({vol.Required("bridge"): vol.In(names)}),
            )
        self.replacing = True
        self.expected = user_input["bridge"] if user_input else next(iter(bridges))
        self.address = bridges[self.expected]["address"]
        return await self.async_step_user()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input:
            lock = self.hass.data.setdefault("bluadio_registration", asyncio.Lock())
            async with lock:
                try:
                    return await self.enroll(user_input)
                except (ValueError, KeyError, TypeError, NoURLAvailableError):
                    errors["base"] = "invalid"
                except BridgeError:
                    errors["base"] = "cannot_connect"
        readme = "README.ko.md" if self.hass.config.language == "ko" else "README.md"
        return self.async_show_form(
            step_id="user",
            description_placeholders={
                "readme_url": (
                    f"https://github.com/eigger/hass-bluadio/blob/main/{readme}"
                    "#proxy-registration"
                )
            },
            data_schema=vol.Schema(
                {
                    vol.Required("address", default=self.address): str,
                    vol.Required("fingerprint"): str,
                    vol.Required("code"): str,
                }
            ),
            errors=errors,
        )

    async def enroll(self, values):
        entry = self.enrollment_entry()
        data = (
            dict(entry.data)
            if entry
            else {
                "controller_id": str(uuid4()),
                "device_key_secret": base64.b64encode(secrets.token_bytes(32)).decode(),
                "bridges": {},
                "speakers": {},
            }
        )
        address = origin(values["address"])
        fingerprint = bytes.fromhex(values["fingerprint"].replace(":", "")).hex()
        if len(bytes.fromhex(fingerprint)) != 32:
            raise ValueError
        if entry and getattr(entry, "runtime_data", None) and entry.runtime_data.owners:
            raise BridgeError("Stop active sessions before enrollment.")
        if self.replacing and self.expected not in data["bridges"]:
            raise ValueError
        if any(
            b["fingerprint"] == fingerprint
            and not (self.replacing and k == self.expected)
            for k, b in data["bridges"].items()
        ):
            return self.async_abort(reason="already_configured")
        if not entry:
            await self.async_set_unique_id(DOMAIN)
        session = async_get_clientsession(self.hass)
        reply = await Client(session, address, fingerprint).request(
            "POST",
            "enroll",
            {
                "code": values["code"],
                "controller_id": data["controller_id"],
                "device_key_secret": data["device_key_secret"],
                "media_origins": [str(URL(get_url(self.hass)).origin())],
            },
        )
        token = reply["token"]
        if not isinstance(token, str) or not token:
            raise ValueError
        config = {"address": address, "fingerprint": fingerprint, "token": token}
        client = Client(session, **config)
        committed = False
        try:
            key = reply["bridge_id"]
            if (
                not isinstance(key, str)
                or not key
                or (self.expected and self.expected != key)
                or reply["api_major"] != 1
                or not isinstance(reply["scopes"], list)
                or "control" not in reply["scopes"]
            ):
                raise ValueError
            if key in data["bridges"] and not self.replacing:
                return self.async_abort(reason="already_configured")
            await client.state(key)
            if entry:
                if getattr(entry, "runtime_data", None) and entry.runtime_data.owners:
                    raise BridgeError("Stop active sessions before adding a proxy.")
                data = dict(entry.data)
            data["scopes"] = {**data.get("scopes", {}), key: reply["scopes"]}
            data["bridges"] = {**data["bridges"], key: config}
            if entry:
                self.hass.config_entries.async_update_entry(entry, data=data)
                committed = True
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(
                    reason="reconfigure_successful" if self.replacing else "added"
                )
            self._abort_if_unique_id_configured()
            result = self.async_create_entry(title="Bluadio", data=data)
            committed = True
            return result
        finally:
            if not committed:
                await revoke(client)


class ProxyFlow(Enrollment, config_entries.ConfigSubentryFlow):
    def reconfigure_entry(self):
        return self._get_entry()

    def enrollment_entry(self):
        return self._get_entry()


class Flow(Enrollment, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def reconfigure_entry(self):
        return self._get_reconfigure_entry()

    def enrollment_entry(self):
        entries = self._async_current_entries(include_ignore=False)
        return entries[0] if entries else None

    def second_hub(self):
        # Not manifest single_config_entry: HA would then abort discovery flows too.
        return (
            self.source == config_entries.SOURCE_USER
            and self.enrollment_entry() is not None
        )

    async def async_step_user(self, user_input=None):
        if self.second_hub():
            return self.async_abort(reason="use_add_proxy")
        return await super().async_step_user(user_input)

    async def enroll(self, values):
        # Again under the lock: another flow may have created the entry meanwhile.
        if self.second_hub():
            return self.async_abort(reason="use_add_proxy")
        return await super().enroll(values)

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        return {PROXY: ProxyFlow, SPEAKER: SpeakerFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BluadioOptionsFlow()

    async def async_step_zeroconf(self, discovery_info):
        self.expected = discovery_info.properties.get("bridge_id")
        if not self.expected or str(discovery_info.properties.get("api_major")) != "1":
            return self.async_abort(reason="unsupported")
        if any(
            self.expected in e.data["bridges"]
            for e in self._async_current_entries(include_ignore=False)
        ):
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id("bridge-" + self.expected)
        self._abort_if_unique_id_configured()  # Ignored discoveries.
        # Discovery cards are otherwise identical when several proxies are found.
        self.context["title_placeholders"] = {"name": discovery_info.host}
        self.address = str(
            URL.build(
                scheme="https", host=discovery_info.host, port=discovery_info.port
            )
        )
        return await self.async_step_user()


class BluadioOptionsFlow(config_entries.OptionsFlow):
    """Per-proxy optional BLE proxy settings. Defaults to OFF everywhere."""

    def __init__(self):
        self._bridge_id = None
        self._adapter_ids = []
        self._enabled = False
        self._adapters_cfg = {}

    def _bridges(self):
        return self.config_entry.data.get("bridges", {})

    def _ble_state(self, bid):
        rt = getattr(self.config_entry, "runtime_data", None)
        if not rt:
            return None
        bridge = rt.bridges.get(bid)
        if not bridge or not bridge.last_update_success or not bridge.data:
            return None
        caps = bridge.data.get("capabilities")
        ble = bridge.data.get("ble_proxy")
        if (
            isinstance(caps, list)
            and "ble_proxy" in caps
            and isinstance(ble, dict)
            and ble.get("version") == 1
        ):
            return ble
        return None

    async def async_step_init(self, user_input=None):
        bridges = self._bridges()
        if not bridges:
            return self.async_abort(reason="no_proxies")
        if user_input is not None:
            self._bridge_id = user_input["bridge"]
            return await self.async_step_ble_proxy()
        if len(bridges) == 1:
            self._bridge_id = next(iter(bridges))
            return await self.async_step_ble_proxy()
        devices = dr.async_get(self.hass)
        names = {}
        for bid, cfg in bridges.items():
            label = proxy_label(cfg["address"])
            device = devices.async_get_device_by_identifier(
                (DOMAIN, bid), self.config_entry.entry_id
            )
            if device and device.name_by_user:
                label = f"{device.name_by_user} ({label})"
            names[bid] = label
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required("bridge"): vol.In(names)}),
        )

    async def async_step_ble_proxy(self, user_input=None):
        bid = self._bridge_id
        current_all = dict(self.config_entry.options.get(BLE_OPTION_KEY, {}))
        current = dict(current_all.get(bid, {}))
        ble_state = self._ble_state(bid)
        adapters = (ble_state or {}).get("adapters", [])
        self._adapter_ids = [
            a["adapter_id"] for a in adapters if isinstance(a.get("adapter_id"), str)
        ]
        errors = {}
        if user_input is not None:
            enabled = bool(user_input.get("use_bluetooth_proxy", False))
            self._enabled = enabled
            saved_adapters = dict(current.get("adapters", {}))
            if not enabled:
                return await self._commit(
                    bid, {"enabled": False, "adapters": saved_adapters}, adapters
                )
            if not adapters:
                errors["base"] = "ble_unsupported"
            else:
                self._adapters_cfg = saved_adapters
                for adapter in adapters:
                    aid = adapter["adapter_id"]
                    prefix = aid
                    role = user_input.get(f"{prefix}_role", "audio_only")
                    supported_modes = list(
                        adapter.get("supported_scan_modes") or ["active"]
                    )
                    scan_mode = user_input.get(
                        f"{prefix}_scan_mode", supported_modes[0]
                    )
                    if role not in VALID_ROLES:
                        errors["base"] = "invalid_role"
                        break
                    if scan_mode not in supported_modes:
                        errors["base"] = "unsupported_scan_mode"
                        break
                    connect_enabled = bool(
                        user_input.get(f"{prefix}_connect_enabled", False)
                    )
                    try:
                        approved = parse_approved_devices(
                            user_input.get(f"{prefix}_approved_devices", "")
                        )
                    except ValueError:
                        errors[f"{prefix}_approved_devices"] = "invalid_address"
                        continue
                    self._adapters_cfg[aid] = {
                        "role": role,
                        "scan_mode": scan_mode,
                        "connect_enabled": connect_enabled,
                        "max_slots": 1,
                        "approved_devices": approved,
                    }
                if not errors:
                    return await self._commit(
                        bid,
                        {"enabled": True, "adapters": self._adapters_cfg},
                        adapters,
                    )

        return self._render_ble_form(current, adapters, errors)

    def _render_ble_form(self, current, adapters, errors):
        fields = {
            vol.Required(
                "use_bluetooth_proxy",
                default=bool(current.get("enabled", False)),
            ): bool
        }
        cur_adapters = current.get("adapters", {})
        for adapter in adapters:
            aid = adapter["adapter_id"]
            acfg = cur_adapters.get(aid, {})
            supported_modes = list(adapter.get("supported_scan_modes") or ["active"])
            default_mode = acfg.get("scan_mode", supported_modes[0])
            if default_mode not in supported_modes:
                default_mode = supported_modes[0]
            fields[
                vol.Required(f"{aid}_role", default=acfg.get("role", "audio_only"))
            ] = vol.In(list(VALID_ROLES))
            fields[vol.Required(f"{aid}_scan_mode", default=default_mode)] = vol.In(
                supported_modes
            )
            fields[
                vol.Required(
                    f"{aid}_connect_enabled",
                    default=bool(acfg.get("connect_enabled", False)),
                )
            ] = bool
            fields[
                vol.Optional(
                    f"{aid}_approved_devices",
                    default=format_approved_devices(acfg.get("approved_devices", [])),
                )
            ] = str
        return self.async_show_form(
            step_id="ble_proxy",
            data_schema=vol.Schema(fields),
            description_placeholders={
                "compatibility": (
                    "experimental (unverified — dual mode may cause audio stutter; turn off here to restore audio only)"
                )
            },
            errors=errors,
        )

    async def _commit(self, bid, config, adapters):
        all_opts = dict(self.config_entry.options.get(BLE_OPTION_KEY, {}))
        all_opts[bid] = config
        new_options = {**self.config_entry.options, BLE_OPTION_KEY: all_opts}
        rt = getattr(self.config_entry, "runtime_data", None)
        ble = getattr(rt, "ble", None) if rt else None
        if ble is not None and config.get("enabled"):
            try:
                await ble.push_config(bid, config)
            except BridgeError:
                return self._render_ble_form(
                    config, adapters, {"base": "ble_apply_failed"}
                )
        result = self.async_create_entry(data=new_options)
        if ble is not None and not config.get("enabled"):
            await ble.async_apply_options(bid, config)
        return result
