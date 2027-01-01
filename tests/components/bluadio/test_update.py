"""Bridge version."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.setup import async_setup_component

from custom_components.bluadio.api import BridgeError
from custom_components.bluadio.update import Service


async def test_version(hass, mock_config_entry):
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    (entity,) = hass.states.async_all("update")
    assert entity.attributes["installed_version"] == "0.1.0.dev0"


@pytest.fixture
async def offer(hass, mock_config_entry, contract):
    report = contract["http"]["GET /v1/update"]["response"]
    report["latest_version"] = "0.2.0"
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    rt = mock_config_entry.runtime_data
    (bridge,) = rt.bridges.values()
    return Service(bridge, rt)


@pytest.mark.parametrize("condition", ["supervisor", "capability"])
async def test_no_update_entity(hass, mock_config_entry, contract, condition):
    state = contract["http"]["GET /v1/state"]["response"]
    if condition == "supervisor":
        state["deployment"] = "supervisor"
    else:
        state["capabilities"] = []
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert not hass.states.async_all("update")


async def test_without_permission_shows_but_never_installs(
    hass, mock_config_entry, contract, monkeypatch
):
    bid = contract["http"]["GET /v1/state"]["response"]["bridge_id"]
    mock_config_entry.data["scopes"][bid] = ["control"]
    del contract["http"]["GET /v1/state"]["response"]["scopes"]  # Before 0.3.1.
    contract["http"]["GET /v1/update"]["response"]["latest_version"] = "0.2.0"
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    (entity,) = hass.states.async_all("update")
    assert entity.state == "on" and entity.attributes["latest_version"] == "0.2.0"
    assert "bluadio update" in entity.attributes["release_summary"]
    assert not entity.attributes["supported_features"] & UpdateEntityFeature.INSTALL
    rt = mock_config_entry.runtime_data
    post = AsyncMock()
    monkeypatch.setattr(rt.bridges[bid].client, "request", post)
    with pytest.raises(BridgeError):
        await Service(rt.bridges[bid], rt).async_install(None, False)
    post.assert_not_called()


async def test_updated_service_needs_no_new_enrollment(
    hass, mock_config_entry, contract
):
    bid = contract["http"]["GET /v1/state"]["response"]["bridge_id"]
    mock_config_entry.data["scopes"][bid] = ["control"]
    contract["http"]["GET /v1/update"]["response"]["latest_version"] = "0.2.0"
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    (entity,) = hass.states.async_all("update")
    assert entity.attributes["supported_features"] & UpdateEntityFeature.INSTALL
    assert entity.attributes["release_summary"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"supported_api_majors": [2]},
        {"supported_api_majors": [True]},
        {"installed_version": "0.0.1"},
        {"deployment": "supervisor"},
        {"status": "installing"},
        {"status": "rolled_back"},
    ],
)
async def test_incompatible_or_busy(offer, change, monkeypatch):
    offer.report.update(change)
    post = AsyncMock()
    monkeypatch.setattr(offer.coordinator.client, "request", post)
    assert not offer.supported_features & UpdateEntityFeature.INSTALL
    with pytest.raises(BridgeError):
        await offer.async_install(None, False)
    post.assert_not_called()


@pytest.mark.parametrize("outcome", ["succeeded", "rolled_back", "failed"])
async def test_install_via_ha(hass, offer, monkeypatch, outcome, contract):
    b = offer.coordinator
    rt = offer.sessions
    original = b.client.request
    posted = []

    async def request(method, path, body=None):
        if method == "POST":
            assert path == "update" and body["version"] == "0.2.0"
            rid = body["request_id"]
            assert (await rt.store.async_load())["updates"][b.bridge_id] == rid
            posted.append(rid)
            offer.report.update(request_id=rid, status="pending")
            return {"request_id": rid}
        return await original(method, path)

    monkeypatch.setattr(b.client, "request", request)
    (entity,) = hass.states.async_all("update")
    await hass.services.async_call(
        "update", "install", {"entity_id": entity.entity_id}, blocking=True
    )
    assert len(posted) == 1
    assert hass.states.get(entity.entity_id).attributes["in_progress"]
    offer.report.update(status=outcome, request_id="another")
    await b.async_refresh()
    assert offer.update_status == "unknown"
    assert rt.updates[b.bridge_id] == posted[0]
    offer.report["request_id"] = posted[0]
    if outcome == "succeeded":
        offer.report["installed_version"] = "0.2.0"
        contract["http"]["GET /v1/state"]["response"]["service_version"] = "0.2.0"
    await b.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.get(entity.entity_id).attributes
    assert attrs["update_status"] == outcome and not attrs["in_progress"]
    assert not (await rt.store.async_load())["updates"]
    if outcome == "rolled_back":
        assert attrs["installed_version"] == "0.1.0.dev0"
        assert "Rolled back" in attrs["release_summary"]
    offer.report["status"] = "idle"
    await b.async_refresh()
    assert offer.update_status == "idle" and len(posted) == 1


@pytest.mark.parametrize(
    "mode", ["rejected", "lost", "wrong_id", "disconnect", "cancel"]
)
async def test_update_guard(offer, monkeypatch, mode):
    b = offer.coordinator
    rt = offer.sessions
    posts = []

    async def request(method, path, body=None):
        if method == "GET":
            raise BridgeError("offline")
        posts.append(body)
        if mode == "cancel":
            raise asyncio.CancelledError
        if mode in ("lost", "rejected"):
            error = BridgeError("rejected or unknown")
            error.update_rejected = mode == "rejected"
            raise error
        return {"request_id": "wrong" if mode == "wrong_id" else body["request_id"]}

    monkeypatch.setattr(b.client, "request", request)
    with pytest.raises(asyncio.CancelledError if mode == "cancel" else BridgeError):
        await offer.async_install(None, False)
    saved = (await rt.store.async_load())["updates"]
    assert saved == rt.updates
    if mode == "rejected":
        assert not saved
    else:
        assert saved[b.bridge_id] == posts[0]["request_id"]
        with pytest.raises(BridgeError):
            await offer.async_install(None, False)
    assert len(posts) == 1


@pytest.mark.parametrize("change", ["maintenance", "leases", "offer"])
async def test_change_during_storage(offer, monkeypatch, change):
    b = offer.coordinator
    save = offer.sessions.save

    async def changed():
        await save()
        if change == "offer":
            offer.report["latest_version"] = "0.3.0"
        else:
            b.data[change] = True if change == "maintenance" else [{}]

    monkeypatch.setattr(offer.sessions, "save", changed)
    post = AsyncMock()
    monkeypatch.setattr(b.client, "request", post)
    with pytest.raises(BridgeError):
        await offer.async_install(None, False)
    post.assert_not_called()
    assert not offer.sessions.updates


@pytest.mark.parametrize("kind", ["update", "command", "missing"])
async def test_reloaded_update_only_checks_previous(hass, offer, monkeypatch, kind):
    old = offer.sessions
    bid = offer.coordinator.bridge_id
    old.updates[bid] = "previous"
    await old.save()
    assert await hass.config_entries.async_reload(old.entry.entry_id)
    rt = old.entry.runtime_data
    bridge = rt.bridges[bid]
    lookup = AsyncMock(return_value={"kind": kind, "status": "succeeded"})
    if kind == "missing":
        error = BridgeError("missing")
        error.status = 404
        lookup.side_effect = error
    monkeypatch.setattr(bridge.client, "lookup", lookup)
    monkeypatch.setattr(bridge, "async_refresh", AsyncMock())
    request = AsyncMock()
    monkeypatch.setattr(bridge.client, "request", request)
    with pytest.raises(BridgeError) as err:
        await Service(bridge, rt).async_install(None, False)
    assert err.value.translation_key == "update_review"
    lookup.assert_awaited_once_with("previous")
    request.assert_not_called()
    assert (bid in (await rt.store.async_load())["updates"]) == (kind != "update")


async def refresh(hass):
    (entity,) = hass.states.async_all("update")
    assert await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant",
        "update_entity",
        {"entity_id": entity.entity_id},
        blocking=True,
    )
    return hass.states.get(entity.entity_id)


async def test_unreadable_report_after_upgrade(hass, offer, monkeypatch, contract):
    b = offer.coordinator
    original = b.client.request

    async def request(method, path, *args, **kwargs):
        if path == "update":
            raise BridgeError("lost")
        return await original(method, path, *args, **kwargs)

    monkeypatch.setattr(b.client, "request", request)
    contract["http"]["GET /v1/state"]["response"]["service_version"] = "0.2.0"
    await b.async_refresh()
    attrs = hass.states.async_all("update")[0].attributes
    # Only the read failed. This says nothing about compatibility.
    assert attrs["check_status"] == "failed"
    assert "last result is kept" in attrs["release_summary"]


@pytest.mark.parametrize("mode", ["ok", "github", "lost", "stale", "old"])
async def test_manual_refresh(hass, offer, monkeypatch, mode):
    b = offer.coordinator
    first, second = "2026-12-30T00:00:00+00:00", "2026-12-30T06:00:00+00:00"
    offer.report["checked_at"] = first
    if mode == "old":  # Up to service 0.5.0.
        del offer.report["checked_at"], offer.report["check_error"]
    await b.async_refresh()
    source = offer.report
    original = b.client.request
    posts = []

    async def request(method, path, body=None, **kwargs):
        if method == "POST":
            assert path == "update/check" and body == {} and kwargs["timeout"] > 30
            posts.append(path)
            if mode == "lost":
                raise BridgeError("lost")
            if mode == "github":
                source["check_error"] = "download_failed"
            else:
                source.update(checked_at=second, latest_version="0.3.0")
        elif path == "update" and mode == "stale":
            raise BridgeError("lost")
        return await original(method, path)

    monkeypatch.setattr(b.client, "request", request)
    state = await refresh(hass)
    attrs = state.attributes
    assert len(posts) == (mode != "old") and state.state == "on"
    if mode == "ok":
        assert attrs["latest_version"] == "0.3.0"
        assert (attrs["last_checked"], attrs["check_status"]) == (second, "ok")
        return
    assert attrs["latest_version"] == ("0.3.0" if mode == "stale" else "0.2.0")
    if mode == "old":
        assert (attrs["last_checked"], attrs["check_status"]) == (None, "unknown")
        return
    assert attrs["check_status"] == "failed"
    assert "last result is kept" in attrs["release_summary"]
    # An unreadable report is shown, but never installed from.
    can_install = attrs["supported_features"] & UpdateEntityFeature.INSTALL
    assert bool(can_install) == (mode != "stale")
    monkeypatch.setattr(b.client, "request", original)
    source.update(checked_at=second, check_error=None)
    await b.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.async_all("update")[0].attributes
    assert (attrs["last_checked"], attrs["check_status"]) == (second, "ok")


@pytest.mark.parametrize(
    ("status", "progress", "expected"),
    [
        ("pending", 0, 0),
        ("pending", 45, 45),
        ("installing", 94, 94),
        ("installing", 95, None),
        ("pending", None, None),
        ("pending", -1, None),
        ("pending", 101, None),
        ("pending", True, None),
        ("pending", "50", None),
        ("pending", float("nan"), None),
        ("idle", 50, None),
        ("succeeded", 100, None),
        ("failed", 50, None),
        ("rolled_back", 95, None),
    ],
)
async def test_update_percentage(hass, offer, status, progress, expected):
    b = offer.coordinator
    rid = "req-1"
    if status in ("pending", "installing", "succeeded", "failed", "rolled_back"):
        offer.sessions.updates[b.bridge_id] = rid
        offer.report["request_id"] = rid
    offer.report["status"] = status
    if progress is None:
        offer.report.pop("progress", None)
    else:
        offer.report["progress"] = progress
    await b.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.async_all("update")[0]
    assert state.attributes["update_percentage"] == expected


async def test_new_version_is_current_before_the_first_check(hass, offer, contract):
    """A restarted service reports no latest version for up to 30 seconds."""
    b = offer.coordinator
    (entity,) = hass.states.async_all("update")
    assert entity.state == "on"
    state = contract["http"]["GET /v1/state"]["response"]
    report = contract["http"]["GET /v1/update"]["response"]
    # Restarted without an update. The old version is not called current.
    report["latest_version"] = None
    await b.async_refresh()
    assert hass.states.get(entity.entity_id).state == "unknown"
    # Restarted into the offered version.
    state["service_version"] = report["installed_version"] = "0.2.0"
    await b.async_refresh()
    current = hass.states.get(entity.entity_id)
    assert current.state == "off"
    assert current.attributes["latest_version"] == "0.2.0"
    # The first check finds something newer.
    report["latest_version"] = "0.3.0"
    await b.async_refresh()
    assert hass.states.get(entity.entity_id).state == "on"


@pytest.mark.parametrize("mode", ["confirmed", "changed", "lost", "busy", "replaced"])
async def test_download_failure_allows_only_a_fresh_explicit_install(
    hass, offer, monkeypatch, mode, contract
):
    bridge = offer.coordinator
    state = contract["http"]["GET /v1/state"]["response"]
    state["service_version"] = "0.11.0"
    offer.report["installed_version"] = "0.11.0"
    original = bridge.client.request
    offer.report.update(
        status="failed",
        request_id="old",
        error_code="download_failed",
        checked_at="2027-01-01T07:07:03+00:00",
        latest_version="0.14.0",
    )
    calls = []

    async def request(method, path, body=None, **kwargs):
        if method == "GET":
            return await original(method, path)
        calls.append(path)
        if path == "update/check":
            if mode == "changed":
                offer.report["latest_version"] = "0.15.0"
            if mode == "lost":
                raise BridgeError("offline")
            if mode == "busy":
                state["leases"] = [{}]
            if mode == "replaced":
                offer.report["request_id"] = "other"
            return {}
        assert path == "update" and body["version"] == "0.14.0"
        assert body["request_id"] != "old"
        offer.report.update(
            status="pending", request_id=body["request_id"], error_code=None
        )
        return {"request_id": body["request_id"]}

    monkeypatch.setattr(bridge.client, "request", request)
    await bridge.async_refresh()
    await hass.async_block_till_done()
    (entity,) = hass.states.async_all("update")
    assert entity.attributes["supported_features"] & UpdateEntityFeature.INSTALL
    assert entity.attributes["installed_version"] == "0.11.0"
    assert entity.attributes["latest_version"] == "0.14.0"
    assert entity.attributes["last_update_error"] == "download_failed"
    assert "download failed" in entity.attributes["release_summary"]
    assert not calls
    if mode == "confirmed":
        await hass.services.async_call(
            "update", "install", {"entity_id": entity.entity_id}, blocking=True
        )
        assert calls == ["update/check", "update"]
    else:
        with pytest.raises(BridgeError):
            await offer.async_install(None, False)
        assert calls == ["update/check"]
        assert not offer.sessions.updates


@pytest.mark.parametrize(
    "code", ["restore_failed", "signature_invalid", "secret", None]
)
async def test_other_failures_never_offer_an_immediate_retry(offer, code, monkeypatch):
    offer.report.update(
        status="failed", request_id="old", error_code=code, checked_at="now"
    )
    post = AsyncMock()
    monkeypatch.setattr(offer.coordinator.client, "request", post)
    assert not offer.supported_features & UpdateEntityFeature.INSTALL
    assert "secret" not in str(offer.extra_state_attributes)
    with pytest.raises(BridgeError):
        await offer.async_install(None, False)
    post.assert_not_called()


async def test_error_survives_idle_without_duplicate_alerts(hass, offer, monkeypatch):
    from unittest.mock import Mock

    from homeassistant.helpers import issue_registry as ir

    from custom_components.bluadio import update_issues

    bridge = offer.coordinator
    key = f"bluadio_update_{bridge.bridge_id}"
    registry = ir.async_get(hass)
    notify = Mock()
    monkeypatch.setattr(update_issues.persistent_notification, "async_create", notify)
    offer.report.update(request_id="one", status="failed", error_code="download_failed")
    await bridge.async_refresh()
    await bridge.async_refresh()
    issue = registry.async_get_issue("bluadio", key)
    assert issue.is_persistent and issue.translation_key == "download_failed"
    offer.report.update(status="idle", latest_version="0.14.0")
    await bridge.async_refresh()
    assert registry.async_get_issue("bluadio", key)
    notify.assert_called_once()
    offer.report.update(status="failed", request_id="two", error_code="private-detail")
    await bridge.async_refresh()
    assert notify.call_count == 2
    assert "private-detail" not in str(notify.call_args)
    offer.report.update(status="succeeded", request_id="three", error_code=None)
    await bridge.async_refresh()
    assert registry.async_get_issue("bluadio", key) is None


async def test_manual_rollback_clears_failure_without_another_warning(
    hass, offer, monkeypatch
):
    from unittest.mock import Mock

    from homeassistant.helpers import issue_registry as ir

    from custom_components.bluadio import update_issues

    bridge = offer.coordinator
    key = f"bluadio_update_{bridge.bridge_id}"
    notify = Mock()
    monkeypatch.setattr(update_issues.persistent_notification, "async_create", notify)
    offer.report.update(
        request_id="one", status="rolled_back", error_code="health_check_failed"
    )
    await bridge.async_refresh()
    assert ir.async_get(hass).async_get_issue("bluadio", key)
    offer.report.update(request_id="two", status="rolled_back", error_code=None)
    await bridge.async_refresh()
    assert ir.async_get(hass).async_get_issue("bluadio", key) is None
    offer.report.update(status="idle")
    await bridge.async_refresh()
    notify.assert_called_once()
    assert ir.async_get(hass).async_get_issue("bluadio", key) is None
