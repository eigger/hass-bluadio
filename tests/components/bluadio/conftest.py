"""Fixtures for the example integration."""

# <!-- hass-standards:domain-fixtures:start -->
# Use pytest_homeassistant_custom_component.common.MockConfigEntry for
# mock_config_entry when the integration uses config entries.
# Define mock_client only when an external communication client is present.
# Mock external communication boundaries, never Home Assistant core modules.
# Keep integration-specific fixtures below this managed block.
# <!-- hass-standards:domain-fixtures:end -->

import json
import os
import sys
from pathlib import Path

import pytest
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import Client
from custom_components.bluadio.registry import find_device


def pytest_configure(config):
    """Use one checkout for service modules and fixtures, even in a reused venv."""
    if root := os.getenv("BLUADIO_TEST_SERVICE"):
        source = (Path(root) / "src").resolve()
        expected = source / "bluadio" / "__init__.py"
        if not expected.is_file():
            raise pytest.UsageError(
                "BLUADIO_TEST_SERVICE must point to a service checkout"
            )
        sys.path.insert(0, str(source))
        import bluadio

        if Path(bluadio.__file__).resolve() != expected:
            raise pytest.UsageError("A different bluadio package was already imported")


@pytest.fixture
def contract(monkeypatch):
    data = json.loads(
        Path(__file__).with_name("fixtures").joinpath("v1.json").read_text()
    )

    async def request(self, method, path, *args, **kwargs):
        return data["http"][method + " /v1/" + path]["response"]

    async def events(self):
        yield data["events"][0]

    monkeypatch.setattr(Client, "request", request)
    monkeypatch.setattr(Client, "events", events)
    return data


@pytest.fixture
def mock_config_entry(contract):
    key = contract["http"]["GET /v1/state"]["response"]["bridge_id"]
    return MockConfigEntry(
        domain="bluadio",
        unique_id="bluadio",
        data={
            "bridges": {
                key: {
                    "address": "https://bridge",
                    "fingerprint": "ab" * 32,
                    "token": "test",
                }
            },
            "speakers": {},
            "scopes": {key: ["control", "update"]},
        },
    )


@pytest.fixture
def remove(hass_ws_client):
    """Delete a device the way its page in Home Assistant does."""

    async def run(hass, entry, ident):
        assert await async_setup_component(hass, "config", {})
        client = await hass_ws_client(hass)
        await client.send_json_auto_id(
            {
                "type": "config/device_registry/remove_config_entry",
                "config_entry_id": entry.entry_id,
                "device_id": find_device(entry.runtime_data, ident).id,
            }
        )
        return await client.receive_json()

    return run


@pytest.fixture
def mock_service_boot_id(monkeypatch):
    """Provide a stable boot ID for mocked service tests on non-Linux hosts."""
    original = Path.read_text

    def read_text(path, *args, **kwargs):
        if str(path) == "/proc/sys/kernel/random/boot_id" and not path.exists():
            return "00000000-0000-4000-8000-000000000001"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
