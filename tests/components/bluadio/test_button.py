"""Checking a proxy for a new service version."""

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.bluadio.api import BridgeError, Client
from custom_components.bluadio.registry import group


async def setup(hass, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def press(hass):
    (button,) = hass.states.async_all("button")
    await hass.services.async_call(
        "button", "press", {"entity_id": button.entity_id}, blocking=True
    )


async def test_press_checks_and_shows_the_new_version(
    hass, mock_config_entry, contract, monkeypatch
):
    report = contract["http"]["GET /v1/update"]["response"]
    report["latest_version"] = None
    sent = []
    request = Client.request

    async def answer(self, method, path, *args, **kwargs):
        if path == "update/check":
            sent.append(method)
            report.update(latest_version="0.2.0", checked_at="2026-12-31T00:00:00Z")
        return await request(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", answer)
    await setup(hass, mock_config_entry)
    (button,) = hass.states.async_all("button")
    record = er.async_get(hass).async_get(button.entity_id)
    assert record.entity_category is EntityCategory.CONFIG
    assert record.config_subentry_id == group(mock_config_entry, "proxy").subentry_id
    assert not sent  # Only a press asks for a check.
    await press(hass)
    assert sent == ["POST"]
    (update,) = hass.states.async_all("update")
    assert update.state == "on" and update.attributes["latest_version"] == "0.2.0"


@pytest.mark.parametrize("lost", [True, False])
async def test_failed_check_is_reported(
    hass, mock_config_entry, contract, monkeypatch, lost
):
    report = contract["http"]["GET /v1/update"]["response"]
    report["checked_at"] = "2026-12-30T00:00:00Z"
    request = Client.request

    async def answer(self, method, path, *args, **kwargs):
        if path == "update/check":
            if lost:
                raise BridgeError("No answer.")
            report["check_error"] = "feed_unavailable"
        return await request(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", answer)
    await setup(hass, mock_config_entry)
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == "check_failed"


async def test_no_button_for_services_that_cannot_check(
    hass, mock_config_entry, contract
):
    del contract["http"]["GET /v1/update"]["response"]["checked_at"]
    await setup(hass, mock_config_entry)
    assert not hass.states.async_all("button")
    # The button appears once the service has been updated.
    contract["http"]["GET /v1/update"]["response"]["checked_at"] = None
    (bridge,) = mock_config_entry.runtime_data.bridges.values()
    await bridge.async_refresh()
    await hass.async_block_till_done()
    assert len(hass.states.async_all("button")) == 1


async def test_check_after_failed_download_restores_manual_install(
    hass, mock_config_entry, contract, monkeypatch
):
    from homeassistant.components.update import UpdateEntityFeature

    state = contract["http"]["GET /v1/state"]["response"]
    state["service_version"] = "0.11.0"
    report = contract["http"]["GET /v1/update"]["response"]
    report.update(
        installed_version="0.11.0",
        latest_version="0.13.0",
        status="failed",
        error_code="download_failed",
        request_id="previous",
        checked_at="2027-01-01T07:00:00Z",
        check_error="download_failed",
    )
    original = Client.request
    posts = []

    async def answer(self, method, path, *args, **kwargs):
        if method == "POST":
            posts.append(path)
        if path == "update/check":
            report.update(
                latest_version="0.14.0",
                checked_at="2027-01-01T07:07:03Z",
                check_error=None,
            )
        return await original(self, method, path, *args, **kwargs)

    monkeypatch.setattr(Client, "request", answer)
    await setup(hass, mock_config_entry)
    (entity,) = hass.states.async_all("update")
    assert not entity.attributes["supported_features"] & UpdateEntityFeature.INSTALL
    await press(hass)
    await hass.async_block_till_done()
    attrs = hass.states.get(entity.entity_id).attributes
    assert attrs["latest_version"] == "0.14.0"
    assert attrs["check_status"] == "ok" and attrs["update_status"] == "failed"
    assert attrs["supported_features"] & UpdateEntityFeature.INSTALL
    assert posts == ["update/check"]
