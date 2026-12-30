"""Verify stream cursor handling."""

from custom_components.bluadio.coordinator import changed


def test_gap(contract):
    start, event = contract["gap"]
    assert changed(start, event)
    assert not changed(start, start)
    assert changed(start, dict(start, epoch="new"))
