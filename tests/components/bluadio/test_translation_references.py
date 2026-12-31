"""Custom integration options use distinct, resolved strings."""

import json
from pathlib import Path


def test_options_are_distinct_and_english_matches_source():
    root = Path(__file__).parents[3] / "custom_components/bluadio"
    strings = json.loads((root / "strings.json").read_text(encoding="utf-8"))
    english = json.loads((root / "translations/en.json").read_text(encoding="utf-8"))
    korean = json.loads((root / "translations/ko.json").read_text(encoding="utf-8"))
    for kind, keys in (
        ("data", ("role", "scan_mode", "connect_enabled", "max_slots")),
        ("data_description", ("scan_mode", "connect_enabled", "max_slots")),
    ):
        for key in keys:
            value = strings["options"]["step"]["ble_proxy"][kind][key]
            assert value == english["options"]["step"]["ble_proxy"][kind][key]
            assert value != strings["options"]["step"]["ble_adapter"][kind][key]
            assert not value.startswith("[%key:")
            assert not korean["options"]["step"]["ble_proxy"][kind][key].startswith(
                "[%key:"
            )
    value = strings["options"]["step"]["init"]["data"]["bridge"]
    assert value == english["options"]["step"]["init"]["data"]["bridge"]
    assert value != strings["config"]["step"]["reconfigure"]["data"]["bridge"]
    assert not value.startswith("[%key:")
