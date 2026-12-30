"""Opt-in pytest exercise with an isolated Bluadio CLI on PATH, no Bluetooth."""

import asyncio
import json
import os
import shutil
import subprocess
import zipfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import device_registry as dr


@contextmanager
def start_service(tmp_path):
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


@pytest.fixture
def services(tmp_path):
    with ExitStack() as stack:
        yield [stack.enter_context(start_service(tmp_path / str(i))) for i in range(3)]


async def test_live(tmp_path, services):
    service = services[0]
    setup = service("enroll")
    port = service("status")["address"][0][1]
    config = tmp_path / "ha"
    if archive := os.getenv("BLUADIO_ZIP"):
        with zipfile.ZipFile(archive) as bundle:
            assert not bundle.testzip()
            assert {"manifest.json", "__init__.py", "translations/ko.json"} <= set(
                bundle.namelist()
            )
            bundle.extractall(config / "custom_components" / "bluadio")
    else:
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
        invalid = await hass.config_entries.flow.async_init(
            "bluadio",
            context={"source": "user"},
            data={
                "address": f"https://127.0.0.1:{port}",
                "code": setup["code"],
                "fingerprint": "00" * 32,
            },
        )
        assert invalid["errors"]["base"] == "cannot_connect"
        hass.config_entries.flow.async_abort(invalid["flow_id"])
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
        for cli in services[1:]:
            info = await asyncio.to_thread(cli, "enroll")
            port = (await asyncio.to_thread(cli, "status"))["address"][0][1]
            result = await hass.config_entries.flow.async_init(
                "bluadio",
                context={"source": "user"},
                data={
                    "address": f"https://127.0.0.1:{port}",
                    "code": info["code"],
                    "fingerprint": info["fingerprint"],
                },
            )
            assert result.get("reason") == "added"
            await hass.async_block_till_done()
        assert len(hass.config_entries.async_entries("bluadio")) == 1
        assert (
            len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id))
            == 3
        )
        assert len(entry.runtime_data.bridges) == 3
        assert all(b.last_update_success for b in entry.runtime_data.bridges.values())
        await hass.config_entries.async_remove(entry.entry_id)
        for cli in services[1:]:
            assert not (await asyncio.to_thread(cli, "status"))["registered"]
        assert not (await asyncio.to_thread(service, "status"))["registered"]
    finally:
        await hass.async_stop(force=True)
