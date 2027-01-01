"""Device triggers for explicitly learned HID buttons."""

import voluptuous as vol
from homeassistant.components.device_automation import DEVICE_TRIGGER_BASE_SCHEMA
from homeassistant.core import HassJob, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

TRIGGER_SCHEMA = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {
        vol.Required("type"): str,
        vol.Required("subtype"): vol.In(("short_press", "long_press", "double_press")),
        vol.Required("button_id"): str,
    }
)


def _devices(hass, device_id):
    registry = er.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        sessions = getattr(entry, "runtime_data", None)
        if not sessions or sessions.closed:
            continue
        for key, buttons in sessions.data.get("hid_buttons", {}).items():
            entity_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, key + "-device-connection"
            )
            entity = registry.async_get(entity_id) if entity_id else None
            if entity and entity.device_id == device_id and isinstance(buttons, list):
                yield sessions, key, buttons


async def async_get_triggers(hass, device_id):
    """List named triggers using a persistent opaque button identifier."""
    result = []
    for sessions, key, buttons in _devices(hass, device_id):
        if not sessions.data.get("hid_enabled", {}).get(key):
            continue
        approved = sessions.data.get("hid_controls", {}).get(key, [])
        for button in buttons:
            if button.get("control") not in approved:
                continue
            for action in button.get("actions", []):
                if action in ("short_press", "long_press", "double_press"):
                    result.append(
                        {
                            "platform": "device",
                            "domain": DOMAIN,
                            "device_id": device_id,
                            "type": f"{button['name']} · {button['id'][:8]}",
                            "subtype": action,
                            "button_id": button["id"],
                        }
                    )
    return result


async def async_attach_trigger(hass, config, action, trigger_info):
    """Attach without publishing raw HID input on the Home Assistant bus."""
    for sessions, key, buttons in _devices(hass, config["device_id"]):
        if not any(button.get("id") == config["button_id"] for button in buttons):
            continue
        listeners = sessions.hid.trigger_listeners.setdefault(key, [])
        job = HassJob(action)

        @callback
        def receive(gesture, control, sessions=sessions, key=key, job=job):
            current = sessions.data.get("hid_buttons", {}).get(key, [])
            if any(
                button.get("id") == config["button_id"]
                and button.get("control") == control
                and gesture == config["subtype"]
                and gesture in button.get("actions", [])
                for button in current
            ):
                hass.async_run_hass_job(
                    job, {"trigger": {**trigger_info["trigger_data"], **config}}
                )

        listeners.append(receive)

        @callback
        def remove(listeners=listeners):
            listeners.remove(receive)

        return remove
    raise ValueError("Learned button is unavailable")
