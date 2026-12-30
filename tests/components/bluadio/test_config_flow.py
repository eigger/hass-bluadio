"""Exercise the real HA flow manager."""

from custom_components.bluadio.const import DOMAIN


async def test_user_flow(hass, contract):
    hass.config.internal_url = "https://ha.example"
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    values = {"address": "bridge.local", "fingerprint": "ab" * 32, "code": "once"}
    result = await flow.async_configure(
        result["flow_id"], dict(values, address="http://bridge")
    )
    assert result["errors"]
    result = await flow.async_configure(result["flow_id"], values)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()
    assert "code" not in result["data"]
    again = await flow.async_init(DOMAIN, context={"source": "user"}, data=values)
    assert again["reason"] == "already_configured"
