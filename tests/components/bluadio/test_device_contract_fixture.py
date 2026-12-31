"""Check examples pinned from the service's proposed Bluetooth device contract."""

import json
from pathlib import Path

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())


def test_device_registration_examples_preserve_identity_and_safe_defaults():
    """Registration uses the scanned candidate and does not enable other features."""
    http = V1["devices"]["http"]
    registration = http["POST /v1/devices"]
    device = http["GET /v1/devices/{device_id}"]["response"]
    assert registration["status"] == 202
    assert registration["response"]["request_id"] == registration["body"]["request_id"]
    scan = V1["http"]["GET /v1/scans/{scan_id}"]["response"]
    candidate = scan["candidates"][0]
    job = http["GET /v1/pairings/{job_id} (device)"]["response"]
    assert registration["body"]["scan_id"] == scan["scan_id"]
    assert scan["scan_id"] == http["POST /v1/scans (devices)"]["response"]["scan_id"]
    assert candidate["scan_id"] == scan["scan_id"]
    assert registration["body"]["candidate_id"] == candidate["candidate_id"]
    assert registration["body"]["device_key"] == candidate["device_key"]
    assert registration["body"]["adapter_id"] == candidate["adapter_id"]
    assert registration["response"]["job_id"] == job["job_id"]
    assert job["device_id"] == device["device_id"]
    assert registration["body"]["device_key"] == device["device_key"]
    assert registration["body"]["adapter_id"] == device["adapter_id"]
    assert registration["body"]["enabled_features"] == ["battery"]
    assert registration["body"]["reconnect_policy"] == "off"
    assert http["GET /v1/devices"]["response"]["devices"] == [device]
    assert device["avrcp_volume"]["write_enabled"] is False
    assert device["same_headset_switching"] is False


def test_disconnect_and_removal_examples_preserve_shared_pairing():
    """Disconnected observations are unavailable and shared pairing is retained."""
    http = V1["devices"]["http"]
    device = http["GET /v1/devices/{device_id}"]["response"]
    disconnected = http["POST /v1/devices/{device_id}/disconnect"]["response"]
    assert disconnected["device_id"] == device["device_id"]
    assert disconnected["connected"] is False
    assert disconnected["connection_epoch"] is None
    assert disconnected["battery"]["available"] is False
    assert disconnected["battery"]["percentage"] is None
    assert (
        http["DELETE /v1/devices/{device_id}"]["response"]["unpair_status"]
        == "shared_preserved"
    )
