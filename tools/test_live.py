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
    hass = await prepare(tmp_path)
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


async def prepare(tmp_path):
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
    from homeassistant.auth import auth_manager_from_config
    from homeassistant.components.network import async_get_network

    hass.auth = await auth_manager_from_config(hass, [], [])
    await async_get_network(hass)
    hass.config.internal_url = "http://ha.example:8123"
    return hass


@pytest.mark.skipif(
    not os.getenv("BLUADIO_SOURCE"), reason="Requires isolated Bluadio service source"
)
async def test_proxy(tmp_path):
    import runpy
    import time

    from aiohttp.test_utils import TestServer
    from bluadio.api import Control
    from bluadio.runtime import Database, Runtime
    from bluadio.tls import server_context

    fake = runpy.run_path(
        str(Path(os.environ["BLUADIO_SOURCE"]) / "tests/test_proxy.py")
    )["Fake"]()
    db = Database(tmp_path / "proxy.db")
    api = Control(Runtime(db, time.monotonic, fake, fake))
    tls, pin = server_context(tmp_path, None)
    server = TestServer(api.app())
    await server.start_server(ssl=tls)
    hass = await prepare(tmp_path)
    try:
        result = await hass.config_entries.flow.async_init(
            "bluadio",
            context={"source": "user"},
            data={
                "address": str(server.make_url("/")),
                "fingerprint": pin,
                "code": api.issue(),
            },
        )
        assert result["type"] == "create_entry", result.get("errors")
        entry = result["result"]
        await hass.async_block_till_done()
        (b,) = entry.runtime_data.bridges.values()
        async with asyncio.timeout(8):
            while not b.data["candidates"]:
                await asyncio.sleep(0.1)
                await b.async_refresh()
        assert not fake.pairs and not fake.plays and not api.proxy.book.live()
        candidate = b.data["candidates"][0]
        flow = hass.config_entries.options
        fid = (await flow.async_init(entry.entry_id))["flow_id"]
        await flow.async_configure(fid, {"next_step_id": "approve"})
        result = await flow.async_configure(
            fid,
            {
                "candidate": "/".join(
                    [b.bridge_id, candidate["scan_id"], candidate["candidate_id"]]
                )
            },
        )
        assert result["type"] == "create_entry", result.get("reason")
        await hass.async_block_till_done()
        (player,) = hass.states.async_all("media_player")
        assert len(fake.pairs) == 1 and not fake.plays
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": player.entity_id,
                "media_content_type": "music",
                "media_content_id": "http://ha.example:8123/audio.wav",
            },
            blocking=True,
        )
        async with asyncio.timeout(5):
            while hass.states.get(player.entity_id).state != "playing":
                await asyncio.sleep(0.1)
                await b.async_refresh()
        await asyncio.sleep(6)
        assert api.proxy.book.live()[0]["ttl_s"] >= 12
        assert len(fake.plays) == 1
        await hass.services.async_call(
            "media_player", "media_stop", {"entity_id": player.entity_id}, blocking=True
        )
        assert not api.proxy.book.live()
        await hass.config_entries.async_remove(entry.entry_id)
    finally:
        await hass.async_stop(force=True)
        await server.close()
        db.db.close()
