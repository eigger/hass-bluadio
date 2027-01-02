"""Register explicitly trusted bridges."""

import asyncio
import base64
import secrets
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from yarl import URL

from . import revoke
from .api import BridgeError, Client
from .ble_manager import (
    BLE_OPTION_KEY,
    VALID_ROLES,
)
from .const import DOMAIN
from .coordinator import check_address, remember
from .device_flow import AudioFlow, InputFlow
from .registry import AUDIO, INPUT, PROXY, default_name, proxy_choice


def choice(options, key):
    return SelectSelector(
        SelectSelectorConfig(
            options=list(options), translation_key=key, mode=SelectSelectorMode.LIST
        )
    )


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
            names = {bid: proxy_choice(self.hass, entry, bid) for bid in bridges}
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
        return {PROXY: ProxyFlow, AUDIO: AudioFlow, INPUT: InputFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BluadioOptionsFlow()

    async def async_step_zeroconf(self, discovery_info):
        self.expected = discovery_info.properties.get("bridge_id")
        if not self.expected or str(discovery_info.properties.get("api_major")) != "1":
            return self.async_abort(reason="unsupported")
        remember(self.hass, self.expected, discovery_info)
        for entry in self._async_current_entries(include_ignore=False):
            if self.expected in entry.data["bridges"]:
                check_address(self.hass, entry, self.expected)
                return self.async_abort(reason="already_configured")
        await self.async_set_unique_id("bridge-" + self.expected)
        self._abort_if_unique_id_configured()  # Ignored discoveries.
        # Discovery cards are otherwise identical when several proxies are found.
        self.context["title_placeholders"] = {
            "name": f"{default_name(self.expected)} ({discovery_info.host})"
        }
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
        self._adapters = []
        self._index = 0
        self._enabled = False
        self._adapters_cfg = {}
        self._discovered_sendspin = []
        self._probed_sendspin = None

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

    def _sendspin_supported(self, bid):
        rt = getattr(self.config_entry, "runtime_data", None)
        ss = getattr(rt, "sendspin", None) if rt else None
        return bool(ss and (ss.supported(bid) or ss.server_config(bid)))

    async def async_step_init(self, user_input=None):
        bridges = self._bridges()
        if not bridges:
            return self.async_abort(reason="no_proxies")
        if user_input is not None:
            self._bridge_id = user_input["bridge"]
            if self._sendspin_supported(self._bridge_id):
                return await self.async_step_proxy_menu()
            return await self.async_step_ble_proxy()
        if len(bridges) == 1:
            self._bridge_id = next(iter(bridges))
            if self._sendspin_supported(self._bridge_id):
                return await self.async_step_proxy_menu()
            return await self.async_step_ble_proxy()
        names = {
            bid: proxy_choice(self.hass, self.config_entry, bid) for bid in bridges
        }
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required("bridge"): vol.In(names)}),
        )

    async def async_step_proxy_menu(self, user_input=None):
        return self.async_show_menu(
            step_id="proxy_menu",
            menu_options=["ble_proxy", "sendspin"],
        )

    @staticmethod
    def _validate_ws_url(url):
        try:
            parsed = URL(url)
            return (
                parsed.scheme in ("ws", "wss")
                and bool(parsed.host)
                and parsed.user is None
                and parsed.password is None
                and not any(ch.isspace() or ord(ch) < 32 for ch in url)
                and "#" not in url
            )
        except ValueError:
            return False

    async def async_step_sendspin(self, user_input=None):
        bid = self._bridge_id
        rt = getattr(self.config_entry, "runtime_data", None)
        ss = getattr(rt, "sendspin", None) if rt else None
        if not ss or not self._sendspin_supported(bid):
            return self.async_abort(reason="sendspin_not_supported")
        current = ss.server_config(bid)
        if not ss.supported(bid):
            return await self.async_step_sendspin_disable()
        can_discover = ss.discovery_supported(bid)
        if user_input is None:
            self._discovered_sendspin = (
                await ss.discover_servers(bid) if can_discover else []
            )
            self._probed_sendspin = None
        errors = {}
        default_enabled = bool(current.get("enabled", False))
        default_url = current.get("url", "")
        default_server_id = current.get("server_id", "")
        if user_input is not None:
            default_enabled = bool(user_input.get("enabled", False))
            default_url = (user_input.get("server_url") or "").strip()
            default_server_id = (user_input.get("server_id") or "").strip()
            if user_input.get("rescan") and can_discover:
                self._discovered_sendspin = await ss.discover_servers(bid)
                return self._show_sendspin_form(
                    can_discover=can_discover,
                    enabled=default_enabled,
                    url=default_url,
                    server_id=default_server_id,
                    current=current,
                    errors={},
                )
            choice = user_input.get("server")
            selected = None
            if isinstance(choice, str) and choice != "__manual__" and choice.isdigit():
                idx = int(choice)
                if 0 <= idx < len(self._discovered_sendspin):
                    selected = self._discovered_sendspin[idx]
            if selected is not None:
                url = selected["url"]
                server_id = selected["server_id"]
                try:
                    await ss.set_server_config(
                        bid,
                        enabled=default_enabled,
                        url=url,
                        server_id=server_id,
                    )
                    return self.async_create_entry(data=dict(self.config_entry.options))
                except BridgeError:
                    errors["base"] = "sendspin_apply_failed"
            else:
                url = default_url
                server_id = default_server_id
                url_ok = self._validate_ws_url(url) if default_enabled else True
                if default_enabled and url_ok and not server_id and can_discover:
                    try:
                        self._probed_sendspin = await ss.probe_server(bid, url)
                        return await self.async_step_sendspin_confirm()
                    except BridgeError:
                        errors["base"] = "sendspin_probe_failed"
                elif default_enabled and (not url_ok or not server_id):
                    errors["base"] = "sendspin_invalid"
                else:
                    try:
                        await ss.set_server_config(
                            bid,
                            enabled=default_enabled,
                            url=url,
                            server_id=server_id,
                        )
                        return self.async_create_entry(
                            data=dict(self.config_entry.options)
                        )
                    except BridgeError:
                        errors["base"] = "sendspin_apply_failed"
        return self._show_sendspin_form(
            can_discover=can_discover,
            enabled=default_enabled,
            url=default_url,
            server_id=default_server_id,
            current=current,
            errors=errors,
        )

    def _show_sendspin_form(
        self, *, can_discover, enabled, url, server_id, current, errors
    ):
        fields = {vol.Required("enabled", default=enabled): bool}
        if self._discovered_sendspin:
            choices = {}
            default_choice = None
            for idx, srv in enumerate(self._discovered_sendspin):
                key = str(idx)
                if srv.get("host") and srv.get("port"):
                    label = f"{srv['name']} ({srv['host']}:{srv['port']})"
                else:
                    label = f"{srv['name']} ({srv['url']})"
                choices[key] = label
                if (
                    current.get("server_id")
                    and srv["server_id"] == current["server_id"]
                    and (not current.get("url") or srv["url"] == current["url"])
                ):
                    default_choice = key
            choices["__manual__"] = (
                "직접 입력" if self.hass.config.language == "ko" else "Enter manually"
            )
            if default_choice is None:
                default_choice = "__manual__" if url else "0"
            fields[vol.Optional("server", default=default_choice)] = vol.In(choices)
        fields[vol.Optional("server_url", default=url)] = str
        fields[vol.Optional("server_id", default=server_id)] = str
        if can_discover:
            fields[vol.Optional("rescan", default=False)] = bool
        return self.async_show_form(
            step_id="sendspin",
            data_schema=vol.Schema(fields),
            errors=errors,
        )

    async def async_step_sendspin_confirm(self, user_input=None):
        bid = self._bridge_id
        probed = self._probed_sendspin
        rt = getattr(self.config_entry, "runtime_data", None)
        ss = getattr(rt, "sendspin", None) if rt else None
        if not probed or not ss:
            return await self.async_step_sendspin()
        errors = {}
        if user_input is not None:
            try:
                await ss.set_server_config(
                    bid,
                    enabled=True,
                    url=probed["url"],
                    server_id=probed["server_id"],
                )
                self._probed_sendspin = None
                return self.async_create_entry(data=dict(self.config_entry.options))
            except BridgeError:
                errors["base"] = "sendspin_apply_failed"
        return self.async_show_form(
            step_id="sendspin_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": probed.get("name") or "Sendspin",
                "url": probed["url"],
                "server_id": probed["server_id"],
            },
            errors=errors,
        )

    async def async_step_sendspin_disable(self, user_input=None):
        if user_input is None:
            return self.async_show_form(
                step_id="sendspin_disable", data_schema=vol.Schema({})
            )
        ss = self.config_entry.runtime_data.sendspin
        try:
            await ss.set_server_config(self._bridge_id, enabled=False)
        except BridgeError:
            return self.async_abort(reason="sendspin_not_supported")
        return self.async_abort(reason="sendspin_disable_saved")

    async def async_step_ble_proxy(self, user_input=None):
        """The switch and the first adapter. Further adapters get their own page."""
        bid = self._bridge_id
        current = self.config_entry.options.get(BLE_OPTION_KEY, {}).get(bid, {})
        if user_input is None:
            self._enabled = bool(current.get("enabled", False))
            self._adapters_cfg = dict(current.get("adapters", {}))
            self._load_adapters()
            return self._show_adapter("ble_proxy")
        self._enabled = user_input["use_bluetooth_proxy"]
        if self._enabled and not self._adapters:
            self._load_adapters()  # The proxy may be back since the form opened.
            return self._show_adapter(
                "ble_proxy", {} if self._adapters else {"base": "ble_unsupported"}
            )
        return await self._save_adapter("ble_proxy", user_input)

    async def async_step_ble_adapter(self, user_input=None):
        if user_input is None:
            return self._show_adapter("ble_adapter")
        return await self._save_adapter("ble_adapter", user_input)

    def _load_adapters(self):
        self._index = 0
        self._adapters = [
            a
            for a in (self._ble_state(self._bridge_id) or {}).get("adapters", [])
            if isinstance(a.get("adapter_id"), str)
        ]

    async def _save_adapter(self, step, user_input):
        """Keep the values even while the proxy is off, for when it is turned on."""
        stored = self.config_entry.options.get(BLE_OPTION_KEY, {})
        # Turning the proxy off must not wait for more adapter pages.
        turning_off = not self._enabled and stored.get(self._bridge_id, {}).get(
            "enabled", False
        )
        if self._adapters:
            aid = self._adapters[self._index]["adapter_id"]
            adapter = self._adapters[self._index]
            if (
                not turning_off
                and (
                    "allow_all" not in adapter
                    or (self._ble_state(self._bridge_id) or {}).get("enabled")
                )
                and user_input["scan_mode"] == "passive"
                and "passive"
                not in self._adapters[self._index].get("supported_scan_modes", [])
            ):
                return self._show_adapter(
                    step, {"scan_mode": "unsupported_passive"}, user_input
                )
            slots = user_input.get("max_slots", 1)
            if (
                self._enabled
                and "allow_all" not in adapter
                and (
                    user_input["connect_enabled"]
                    or slots > 1
                    or user_input["scan_mode"] == "auto"
                )
            ):
                return self._show_adapter(
                    step, {"base": "update_ble_service"}, user_input
                )
            if not turning_off and (not 1 <= slots <= 8 or slots != int(slots)):
                return self._show_adapter(
                    step, {"max_slots": "invalid_slots"}, user_input
                )
            self._adapters_cfg[aid] = {
                "role": user_input["role"],
                "scan_mode": user_input["scan_mode"],
                "connect_enabled": user_input["connect_enabled"],
                "max_slots": int(slots)
                if not turning_off
                else self._adapters_cfg.get(aid, {}).get("max_slots", 1),
                "allow_all": user_input["connect_enabled"],
            }
            if turning_off and aid in stored[self._bridge_id].get("adapters", {}):
                self._adapters_cfg[aid] = stored[self._bridge_id]["adapters"][aid]
            if not turning_off and self._index + 1 < len(self._adapters):
                self._index += 1
                return self._show_adapter("ble_adapter")
        return await self._commit(
            self._bridge_id,
            {"enabled": self._enabled, "adapters": self._adapters_cfg},
        )

    def _show_adapter(self, step, errors=None, entered=None):
        """Static field names, so that Home Assistant can translate them."""
        fields = {}
        if step == "ble_proxy":
            fields[vol.Required("use_bluetooth_proxy", default=self._enabled)] = bool
        name = "-"
        if self._adapters:
            adapter = self._adapters[self._index]
            name = adapter.get("name") or adapter["adapter_id"]
            saved = self._adapters_cfg.get(adapter["adapter_id"], {})
            values = entered or saved
            modes = ["auto", "active", "passive"]
            mode = values.get("scan_mode", "auto")
            fields.update(
                {
                    vol.Required(
                        "role", default=values.get("role", "audio_only")
                    ): choice(VALID_ROLES, "ble_role"),
                    vol.Required(
                        "scan_mode", default=mode if mode in modes else modes[0]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=modes,
                            translation_key="ble_scan_mode",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        "connect_enabled",
                        default=bool(
                            values.get("connect_enabled")
                            and (entered or values.get("allow_all"))
                        ),
                    ): bool,
                    vol.Required(
                        "max_slots", default=values.get("max_slots", 1)
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1, max=8, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            )
        return self.async_show_form(
            step_id=step,
            data_schema=vol.Schema(fields),
            description_placeholders={"adapter": name},
            errors=errors or {},
            last_step=self._index + 1 >= len(self._adapters),
        )

    async def _commit(self, bid, config):
        all_opts = dict(self.config_entry.options.get(BLE_OPTION_KEY, {}))
        all_opts[bid] = config
        new_options = {**self.config_entry.options, BLE_OPTION_KEY: all_opts}
        rt = getattr(self.config_entry, "runtime_data", None)
        ble = getattr(rt, "ble", None) if rt else None
        if ble is not None and config.get("enabled"):
            try:
                await ble.push_config(bid, config)
            except BridgeError as err:
                self._index = 0
                if err.code == "unsupported_scan_mode":
                    return self._show_adapter(
                        "ble_proxy", {"base": "unsupported_passive"}
                    )
                return self._show_adapter("ble_proxy", {"base": "ble_apply_failed"})
        result = self.async_create_entry(data=new_options)
        if ble is not None and not config.get("enabled"):
            await ble.async_apply_options(bid, config)
        return result
