"""Register explicitly trusted bridges."""

import asyncio
import base64
import secrets
from uuid import uuid4

import voluptuous as vol
from yarl import URL
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import get_url, NoURLAvailableError
from .api import Client, BridgeError
from .const import DOMAIN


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


class Flow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    address = ""
    expected = None

    async def async_step_zeroconf(self, discovery_info):
        self.expected = discovery_info.properties.get("bridge_id")
        if not self.expected or str(discovery_info.properties.get("api_major")) != "1":
            return self.async_abort(reason="unsupported")
        if any(
            self.expected in e.data["bridges"] for e in self._async_current_entries()
        ):
            return self.async_abort(reason="already_configured")
        self.address = str(
            URL.build(
                scheme="https", host=discovery_info.host, port=discovery_info.port
            )
        )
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
        return self.async_show_form(
            step_id="user",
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
        entries = self._async_current_entries()
        entry = entries[0] if entries else None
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
        if any(b["fingerprint"] == fingerprint for b in data["bridges"].values()):
            return self.async_abort(reason="already_configured")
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
        key = reply["bridge_id"]
        if (
            not key
            or (self.expected and self.expected != key)
            or reply["api_major"] != 1
            or "control" not in reply["scopes"]
            or not reply["token"]
        ):
            raise ValueError
        if key in data["bridges"]:
            return self.async_abort(reason="already_configured")
        config = dict(address=address, fingerprint=fingerprint, token=reply["token"])
        await Client(session, **config).state(key)
        data["scopes"] = {**data.get("scopes", {}), key: reply["scopes"]}
        data["bridges"] = {**data["bridges"], key: config}
        if entry:
            self.hass.config_entries.async_update_entry(entry, data=data)
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="added")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Bluadio", data=data)
