"""Fixtures for the example integration."""

# <!-- hass-standards:domain-fixtures:start -->
# Use pytest_homeassistant_custom_component.common.MockConfigEntry for
# mock_config_entry when the integration uses config entries.
# Define mock_client only when an external communication client is present.
# Mock external communication boundaries, never Home Assistant core modules.
# Keep integration-specific fixtures below this managed block.
# <!-- hass-standards:domain-fixtures:end -->

import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluadio.api import Client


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
