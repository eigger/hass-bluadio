"""Public Bluetooth API integration and source isolation."""

from types import SimpleNamespace

from custom_components.bluadio import ble_compat


def test_public_bluetooth_apis_and_source_guard(monkeypatch):
    hass = object()
    own = SimpleNamespace(address="AA:BB:CC:DD:EE:01", source="own")
    other = SimpleNamespace(address="AA:BB:CC:DD:EE:02", source="other")
    local = SimpleNamespace(source="AA:BB:CC:DD:EE:03", adapter="hci0")
    cleared = []

    class Bluetooth:
        @staticmethod
        def async_scanner_by_source(given_hass, source):
            assert given_hass is hass
            return local if source == local.source else None

        @staticmethod
        def async_current_scanners(given_hass):
            assert given_hass is hass
            return [local]

        @staticmethod
        def async_last_service_info(given_hass, address, connectable):
            assert given_hass is hass and connectable
            return {own.address: own, other.address: other}.get(address)

        @staticmethod
        def async_discovered_service_info(given_hass, connectable):
            assert given_hass is hass and connectable
            return [own, other]

        @staticmethod
        def async_clear_advertisement_history(given_hass, address):
            assert given_hass is hass
            cleared.append(address)

    monkeypatch.setattr(ble_compat, "_load_ha_bluetooth", lambda: Bluetooth)
    assert ble_compat.source_registered(hass, local.source)
    assert not ble_compat.source_registered(hass, "missing")
    import hashlib

    adapter = "bt-" + hashlib.sha256(local.source.encode()).hexdigest()[:24]
    assert ble_compat.is_local_controller_conflict(hass, adapter)
    ble_compat.clear_source_history(hass, "own", {other.address})
    assert cleared == []
    ble_compat.clear_source_history(hass, "own", {own.address, other.address})
    assert cleared == [own.address]
    cleared.clear()
    ble_compat.clear_source_history(hass, "own")
    assert cleared == [own.address]
