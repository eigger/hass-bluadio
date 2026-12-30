"""Exercise the real HA flow manager."""

from types import SimpleNamespace

from custom_components.bluadio.api import Client
from custom_components.bluadio.const import DOMAIN


async def test_user_flow(hass, contract):
    hass.config.internal_url = "https://ha.example"
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    help_url = result["description_placeholders"]["readme_url"]
    assert help_url.endswith("/README.md#proxy-registration")
    values = {"address": "bridge.local", "fingerprint": "ab" * 32, "code": "once"}
    result = await flow.async_configure(
        result["flow_id"], dict(values, address="http://bridge")
    )
    assert result["errors"]
    assert result["description_placeholders"]["readme_url"] == help_url
    result = await flow.async_configure(result["flow_id"], values)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    assert "code" not in result["data"]
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    again = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "proxy"), context={"source": "user"}, data=values
    )
    assert again["reason"] == "already_configured"


def two_proxies(contract, monkeypatch):
    """Answer as whichever proxy was addressed and record the requests."""
    calls = []

    async def request(self, method, path, *args, **kwargs):
        calls.append((method, path))
        data = contract["http"][method + " /v1/" + path]["response"]
        if path in ("enroll", "state"):
            return dict(data, bridge_id=self.base.split("/")[2].split(":")[0])
        return data

    monkeypatch.setattr(Client, "request", request)
    return calls


FIRST = {"address": "one.local", "fingerprint": "ab" * 32, "code": "once"}
SECOND = {"address": "two.local", "fingerprint": "cd" * 32, "code": "once"}


def discovered(bridge):
    return SimpleNamespace(
        host=bridge, port=8787, properties={"bridge_id": bridge, "api_major": "1"}
    )


async def test_only_one_hub(hass, contract, monkeypatch):
    hass.config.internal_url = "https://ha.example"
    calls = two_proxies(contract, monkeypatch)
    flow = hass.config_entries.flow
    # A form left open from before the first setup.
    pending = await flow.async_init(DOMAIN, context={"source": "user"})
    assert pending["type"] == "form"
    form = await flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=discovered("one.local")
    )
    result = await flow.async_configure(form["flow_id"], FIRST)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    calls.clear()
    submitted = await flow.async_configure(pending["flow_id"], SECOND)
    opened = await flow.async_init(DOMAIN, context={"source": "user"})
    for result in (submitted, opened):
        assert result["type"] == "abort"
        assert result["reason"] == "use_add_proxy"
    assert not calls

    # Discovery and Add proxy still put further proxies into the same entry.
    form = await flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=discovered("two.local")
    )
    result = await flow.async_configure(form["flow_id"], SECOND)
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "proxy"),
        context={"source": "user"},
        data={"address": "three.local", "fingerprint": "ef" * 32, "code": "once"},
    )
    assert result["reason"] == "added"
    await hass.async_block_till_done()
    assert list(entry.data["bridges"]) == ["one.local", "two.local", "three.local"]


async def test_ignored_discovery_allows_setup(hass, contract, monkeypatch):
    hass.config.internal_url = "https://ha.example"
    two_proxies(contract, monkeypatch)
    flow = hass.config_entries.flow
    await flow.async_init(
        DOMAIN,
        context={"source": "ignore"},
        data={"unique_id": "bridge-one.local", "title": "one.local"},
    )
    again = await flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=discovered("one.local")
    )
    assert again["reason"] == "already_configured"
    other = await flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=discovered("two.local")
    )
    assert other["type"] == "form"
    flow.async_abort(other["flow_id"])
    form = await flow.async_init(DOMAIN, context={"source": "user"})
    assert form["type"] == "form"
    result = await flow.async_configure(form["flow_id"], SECOND)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
