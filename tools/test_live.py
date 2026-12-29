"""Opt-in pytest exercise with an isolated Bluadio CLI on PATH, no Bluetooth."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import device_registry as dr


@pytest.fixture
def service(tmp_path):
    args = ["bluadio", "--data-dir", str(tmp_path / "service")]

    def cli(action):
        return json.loads(subprocess.check_output([*args, action], timeout=10))

    process = subprocess.Popen(
        [*args, "serve", "--host", "127.0.0.1", "--port", "0"], stdout=subprocess.PIPE
    )
    try:
        assert b"ready" in process.stdout.readline()
        yield cli
    finally:
        process.terminate()
        process.wait(timeout=10)


async def test_live(tmp_path, service):
    setup = service("enroll")
    port = service("status")["address"][0][1]
    config = tmp_path / "ha"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "custom_components",
        config / "custom_components",
    )
    hass = core.HomeAssistant(str(config))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config.internal_url = "http://ha.example:8123"
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    await bootstrap.async_load_base_functionality(hass)
    from homeassistant.components.network import async_get_network

    await async_get_network(hass)
    hass.config.internal_url = "http://ha.example:8123"
    try:
        result = await hass.config_entries.flow.async_init(
            "bluadio",
            context={"source": "user"},
            data={
                "address": f"https://127.0.0.1:{port}",
                "code": setup["code"],
                "fingerprint": setup["fingerprint"],
            },
        )
        assert result["type"] == "create_entry", result.get("errors")
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert (
            len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id))
            == 1
        )
        assert not hass.states.async_all("media_player")
        assert not hass.states.async_all("update")
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.config_entries.async_remove(entry.entry_id)
        assert not (await asyncio.to_thread(service, "status"))["registered"]
    finally:
        await hass.async_stop(force=True)
