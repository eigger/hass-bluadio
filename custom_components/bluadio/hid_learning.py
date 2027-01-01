"""Private, single-input learning on a dedicated authenticated stream."""

import asyncio
from urllib.parse import quote

from .api import BridgeError
from .hid import HID_CONTROLS


async def learn_button(sessions, key):
    """Capture one input privately; closing our stream cancels an active learn."""
    record = sessions.data.get("bluetooth_devices", {}).get(key)
    if not record or sessions.data.get("hid_enabled", {}).get(key) is not True:
        raise BridgeError("Enable approved HID input before learning a button.")
    stream = sessions.device_streams.get(record["bridge_id"])
    device = stream.devices.get(record["device_id"]) if stream else None
    if (
        sessions.closed
        or key in sessions.data.get("device_disable", {})
        or key in sessions.data.get("device_removals", {})
        or not stream
        or not stream.available
        or not stream.supported()
        or not isinstance(device, dict)
        or device.get("connected") is not True
        or not isinstance(device.get("connection_epoch"), str)
        or not device["connection_epoch"]
        or device.get("device_key") != record.get("device_key")
        or device.get("adapter_id") != record.get("adapter_id")
        or not isinstance(device.get("enabled_features"), list)
        or "hid_input" not in device["enabled_features"]
    ):
        raise BridgeError("Device unavailable. Reconnect before learning.")
    epoch = device["connection_epoch"]
    events = stream.bridge.client.device_events()
    try:
        async with asyncio.timeout(20):
            snapshot = await anext(events)
            stream_id = (
                snapshot.get("stream_id") if isinstance(snapshot, dict) else None
            )
            if (
                not isinstance(stream_id, str)
                or not stream_id
                or snapshot.get("sequence") != 1
                or snapshot.get("type") != "device.snapshot"
            ):
                raise BridgeError("Device stream unavailable. Try again.")
            snapshot_data = snapshot.get("data")
            snapshot_devices = (
                snapshot_data.get("devices")
                if isinstance(snapshot_data, dict)
                else None
            )
            if not isinstance(snapshot_devices, list):
                raise BridgeError("Device snapshot unavailable. Try again.")
            matching = [
                item
                for item in snapshot_devices
                if isinstance(item, dict)
                and item.get("device_id") == record["device_id"]
            ]
            if (
                len(matching) != 1
                or matching[0].get("device_key") != record.get("device_key")
                or matching[0].get("adapter_id") != record.get("adapter_id")
                or matching[0].get("connected") is not True
                or matching[0].get("connection_epoch") != epoch
                or not isinstance(matching[0].get("enabled_features"), list)
                or "hid_input" not in matching[0]["enabled_features"]
            ):
                raise BridgeError("Device connection changed. Try again.")
            response = await stream.bridge.client.request(
                "POST",
                "devices/" + quote(record["device_id"], safe="") + "/learn",
                {"action": "start", "stream_id": stream_id, "timeout_s": 15},
            )
            learn_id = response.get("learn_id") if isinstance(response, dict) else None
            if (
                not isinstance(learn_id, str)
                or not learn_id
                or response.get("device_id") != record["device_id"]
                or response.get("status") != "waiting"
            ):
                raise BridgeError("Learning outcome unknown. Try again.")
            sequence = 1
            async for event in events:
                if (
                    not isinstance(event, dict)
                    or event.get("stream_id") != stream_id
                    or type(event.get("sequence")) is not int
                    or event["sequence"] != sequence + 1
                ):
                    raise BridgeError("Device stream interrupted. Try again.")
                sequence += 1
                if event.get("device_id") != record["device_id"]:
                    continue
                if event.get("type") in ("device.disconnected", "device.connected"):
                    raise BridgeError("Device connection changed. Try again.")
                if event.get("type") != "hid.learned":
                    continue
                data = event.get("data")
                if not isinstance(data, dict) or data.get("learn_id") != learn_id:
                    continue
                control = data.get("control")
                if (
                    data.get("status") != "captured"
                    or data.get("connection_epoch") != epoch
                    or control not in HID_CONTROLS
                    or not control.startswith(("key_", "btn_"))
                ):
                    raise BridgeError("No supported button captured. Try again.")
                return control, epoch
            raise BridgeError("Device stream closed. Try again.")
    finally:
        await events.aclose()
