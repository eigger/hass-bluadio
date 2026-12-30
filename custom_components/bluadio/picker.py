"""The live speaker list of "Add speaker".

Home Assistant does not refresh an open form. The list is therefore a selector of
our own, drawn by frontend/speaker-picker.js and fed over the WebSocket API.
"""

import hashlib
from pathlib import Path

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.helpers import selector

SELECTOR = "bluadio_speaker"  # The script defines ha-selector-bluadio_speaker.
FLOWS = "bluadio_speaker_flows"  # Open dialogs by flow_id.
SCRIPT = Path(__file__).parent / "frontend" / "speaker-picker.js"
URL = "/bluadio/speaker-picker.js"


@selector.SELECTORS.register(SELECTOR)
class SpeakerSelector(selector.Selector):
    selector_type = SELECTOR
    CONFIG_SCHEMA = vol.Schema({vol.Required("flow_id"): str})

    def __call__(self, data):
        return vol.Schema(str)(data)


async def async_setup(hass):
    """Serve the script and accept its commands. Once per Home Assistant run."""
    await hass.http.async_register_static_paths(
        [StaticPathConfig(URL, str(SCRIPT), True)]
    )
    if "frontend" in hass.config.components:
        from homeassistant.components.frontend import add_extra_js_url

        content = await hass.async_add_executor_job(SCRIPT.read_bytes)
        add_extra_js_url(hass, f"{URL}?v={hashlib.sha256(content).hexdigest()[:8]}")
    for command in (subscribe, start, stop):
        websocket_api.async_register_command(hass, command)


def dialog(hass, connection, msg):
    flow = hass.data.get(FLOWS, {}).get(msg["flow_id"])
    if not flow:
        connection.send_error(msg["id"], "not_found", "Unknown flow.")
    return flow


def command(name):
    return websocket_api.websocket_command(
        {vol.Required("type"): f"bluadio/scan/{name}", vol.Required("flow_id"): str}
    )


@command("subscribe")
@websocket_api.require_admin
@callback
def subscribe(hass, connection, msg):
    if not (flow := dialog(hass, connection, msg)):
        return

    @callback
    def send(state):
        connection.send_message(websocket_api.event_message(msg["id"], state))

    flow.subscribers.add(send)
    connection.subscriptions[msg["id"]] = lambda: flow.subscribers.discard(send)
    connection.send_result(msg["id"])
    send(flow.state())


@command("start")
@websocket_api.require_admin
@callback
def start(hass, connection, msg):
    if not (flow := dialog(hass, connection, msg)):
        return
    if not flow.current:
        connection.send_error(msg["id"], "not_loaded", "Bluadio was reloaded.")
        return
    flow.start_scan()
    connection.send_result(msg["id"])


@command("stop")
@websocket_api.require_admin
@callback
def stop(hass, connection, msg):
    if flow := dialog(hass, connection, msg):
        flow.stop_search()
        connection.send_result(msg["id"])
