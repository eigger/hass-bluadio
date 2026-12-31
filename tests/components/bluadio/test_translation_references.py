"""Custom integration translations keep runtime text resolved."""

import json
from pathlib import Path


def test_reused_options_strings_are_references_with_resolved_translations():
    root = Path(__file__).parents[3] / "custom_components/bluadio"
    strings = json.loads((root / "strings.json").read_text(encoding="utf-8"))
    for name in ("en", "ko"):
        texts = json.loads(
            (root / "translations" / f"{name}.json").read_text(encoding="utf-8")
        )
        proxy = texts["options"]["step"]["ble_proxy"]
        adapter = texts["options"]["step"]["ble_adapter"]
        for kind, keys in (
            ("data", ("role", "scan_mode", "connect_enabled", "max_slots")),
            ("data_description", ("role", "scan_mode", "connect_enabled", "max_slots")),
        ):
            for key in keys:
                if key not in adapter[kind]:
                    continue
                assert (
                    strings["options"]["step"]["ble_proxy"][kind][key]
                    == f"[%key:component::bluadio::options::step::ble_adapter::{kind}::{key}%]"
                )
                assert proxy[kind][key] == adapter[kind][key]
                assert not proxy[kind][key].startswith("[%key:")
        assert (
            texts["options"]["step"]["init"]["data"]["bridge"]
            == texts["config"]["step"]["reconfigure"]["data"]["bridge"]
        )
        assert (
            strings["options"]["step"]["init"]["data"]["bridge"]
            == "[%key:component::bluadio::config::step::reconfigure::data::bridge%]"
        )
