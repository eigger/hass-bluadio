"""The switch shows and changes the setting stored by the proxy."""

import pytest

from custom_components.bluadio.api import BridgeError

from .peer import missing
from .test_pairing import rig  # noqa: F401


async def test_automatic_scan_switch(hass, rig):  # noqa: F811
    _, peer = rig
    (switch,) = hass.states.async_all("switch")
    assert switch.state == "on"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch.entity_id}, blocking=True
    )
    assert hass.states.get(switch.entity_id).state == "off"
    peer.fault["PUT", "discovery"] = missing(500)
    with pytest.raises(BridgeError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switch.entity_id}, blocking=True
        )
    assert hass.states.get(switch.entity_id).state == "off"
