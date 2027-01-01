"""Opt-in pytest exercise with an isolated Bluadio CLI on PATH, no Bluetooth."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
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
            result = await hass.config_entries.subentries.async_init(
                (entry.entry_id, "proxy"),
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
    # The repository has a custom_components package too. It would hide the ZIP.
    root = Path(__file__).resolve().parents[1]
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != root]
    hass = core.HomeAssistant(str(config))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config.internal_url = "http://ha.example:8123"
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    integration = await loader.async_get_integration(hass, "bluadio")
    assert integration.file_path.is_relative_to(config)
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

    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from bluadio.api import Control
    from bluadio.runtime import Database, Runtime
    from bluadio.tls import server_context
    from homeassistant.helpers import entity_registry as er

    fake_type = runpy.run_path(
        str(Path(os.environ["BLUADIO_SOURCE"]) / "tests/test_proxy.py")
    )["Fake"]
    from tools import acceptance

    joint = os.getenv("BLUADIO_H5") == "1"
    extended = joint or os.getenv("BLUADIO_H4") == "1"

    class Radio(fake_type):
        offline = False
        drop_receipt = False
        lost_request = None
        lookups = 0
        elapsed = 0

        def clock(self):
            return time.monotonic() + self.elapsed

        @web.middleware
        async def partition(self, request, handler):
            if joint:
                acceptance.measure(self, request)
            if self.offline:
                if request.path == f"/v1/requests/{self.lost_request}":
                    self.lookups += 1
                raise web.HTTPServiceUnavailable()
            response = await handler(request)
            if self.drop_receipt and request.path.endswith("/commands"):
                self.lost_request = (await request.json())["request_id"]
                self.offline = True
                raise web.HTTPServiceUnavailable()
            return response

        scan_time = None

        async def scan(self, a, observe):
            if extended:
                observe({"name": "Desk", "address": "12:34:56:78:90:AC", "sink": True})
            try:
                async with asyncio.timeout(self.scan_time):
                    await super().scan(a, observe)
            except TimeoutError:
                pass  # Ends early, as a real scan does when BlueZ stops it.

        async def command(self, sid, a, address, cmd, args, valid, report):
            if cmd == "play_url":
                self.last_url = args["url"]
            changes = await super().command(sid, a, address, cmd, args, valid, report)
            if extended:
                if cmd == "play_url":
                    changes.update(volume=args["volume"], muted=args["muted"])
                elif cmd in ("pause", "resume"):
                    changes["playback"] = "paused" if cmd == "pause" else "playing"
                elif cmd == "mute_set":
                    changes["muted"] = args["muted"]
            return changes

    hass = await prepare(tmp_path)
    peers = {}
    media_server = None
    try:
        if extended:
            await setup_tts(hass)
            if joint:
                await acceptance.setup_automation(hass)
            media_server = TestServer(hass.http.app)
            await media_server.start_server()
            hass.config.internal_url = str(media_server.make_url("/").origin())
        entry = None
        for i in range(3):
            folder = tmp_path / str(i)
            folder.mkdir()
            fake = Radio()
            if extended:
                fake.available = ["onboard"]
            db = Database(folder / "proxy.db")
            api = Control(Runtime(db, fake.clock, fake, fake))
            tls, pin = server_context(folder, None)
            app = api.app()
            if extended:
                app.middlewares.insert(0, fake.partition)
            server = TestServer(app)
            await server.start_server(ssl=tls)
            peers[db.identity()] = (fake, api, server, db)
            if joint:
                result = await acceptance.enroll(hass, server, api, db.identity(), pin)
            else:
                values = {
                    "address": str(server.make_url("/")),
                    "fingerprint": pin,
                    "code": api.issue(),
                }
                context = {"source": "user"}
                if i:
                    result = await hass.config_entries.subentries.async_init(
                        (entry.entry_id, "proxy"), context=context, data=values
                    )
                else:
                    result = await hass.config_entries.flow.async_init(
                        "bluadio", context=context, data=values
                    )
            if not i:
                assert result["type"] == "create_entry"
                entry = result["result"]
            else:
                assert result.get("reason") == "added"
            await hass.async_block_till_done()
        rt = entry.runtime_data
        assert len(rt.bridges) == 3
        flow = hass.config_entries.subentries
        speaker = (entry.entry_id, "audio")

        async def add(bid=None):
            form = await flow.async_init(speaker, context={"source": "user"})
            if form.get("step_id") == "discover":
                bid = bid or next(iter(peers))
                aid = rt.bridges[bid].data["candidates"][0]["adapter_id"]
                form = await flow.async_configure(
                    form["flow_id"], {"adapter": bid + "/" + aid}
                )
            assert form["step_id"] == "user", form
            await listed(form["flow_id"])
            return form["flow_id"]

        async def listed(fid):
            dialog = hass.data["bluadio_speaker_flows"][fid]
            async with asyncio.timeout(40):
                while dialog.running:
                    await asyncio.sleep(0.05)
            state = dialog.state()
            assert state["options"] and not state["reason"], state

        async def configure(fid, values):
            result = await flow.async_configure(fid, values)
            async with asyncio.timeout(40):
                while result["type"] == "progress":
                    await asyncio.sleep(0.05)
                    result = await flow.async_configure(fid)
            return result

        async def edit(sid, **values):
            (sub,) = [
                s for s in entry.subentries.values() if s.unique_id == "group:audio"
            ]
            context = {"source": "reconfigure", "subentry_id": sub.subentry_id}
            form = await flow.async_init(speaker, context=context)
            form = await flow.async_configure(form["flow_id"], {"device": sid})
            result = await flow.async_configure(form["flow_id"], values)
            assert result["reason"] == "reconfigure_successful", result

        async with asyncio.timeout(10):
            while not all(b.data["candidates"] for b in rt.bridges.values()):
                await asyncio.sleep(0.1)
                await asyncio.gather(*(b.async_refresh() for b in rt.bridges.values()))
        assert len(rt.notified) == (2 if extended else 1)
        assert all(
            not f.pairs and not f.plays and not a.proxy.book.live()
            for f, a, _, _ in peers.values()
        )

        async def approve(bid, name):
            b = rt.bridges[bid]
            candidate = next(
                c for c in b.data["candidates"] if not extended or c["name"] == name
            )
            fid = await add(bid)
            pick = "/".join([bid, candidate["adapter_id"], candidate["device_key"]])
            result = await configure(fid, {"candidate": pick})
            if result.get("step_id") == "approve":
                result = await configure(fid, {"speaker": True, "features": False})
            assert result.get("reason") == "added", result
            await hass.async_block_till_done()

        # Scan again runs on the selected proxy and keeps the list.
        fid = await add()
        for fake, _, _, _ in peers.values():
            fake.scan_time = 1
        hass.data["bluadio_speaker_flows"][fid].start_scan()
        await listed(fid)
        flow.async_abort(fid)
        assert not any(f.pairs or f.plays for f, _, _, _ in peers.values())

        first = await acceptance.race_approval(hass, rt, peers, add) if joint else None
        for bid in peers:
            if bid != first:
                await approve(bid, "Room")
            (player,) = hass.states.async_all("media_player")
            assert len(peers[bid][0].pairs) == 1
        (sid,) = entry.data["speakers"]
        assert len(entry.data["speakers"][sid]["routes"]) == 3
        assert er.async_get(hass).async_get(player.entity_id).unique_id == sid
        target = list(peers)[1]
        settings = {"name": "Studio", "proxy": target}
        if extended:
            settings.update(proxy="auto", preferred=target)
        await edit(sid, **settings)
        b = rt.bridges[target]
        fake, api, _, _ = peers[target]
        if extended:
            await approve(target, "Desk")
            for action, args in (
                ("volume_set", {"volume_level": 0.2}),
                ("volume_mute", {"is_volume_muted": True}),
            ):
                await hass.services.async_call(
                    "media_player",
                    action,
                    {"entity_id": player.entity_id, **args},
                    blocking=True,
                )
            assert not any(
                p[0].connections or p[1].proxy.book.live() for p in peers.values()
            )
            if joint:
                hass.bus.async_fire("bluadio_test_speech", {"player": player.entity_id})
            else:
                await hass.services.async_call(
                    "tts",
                    "speak",
                    {
                        "entity_id": "tts.demo",
                        "media_player_entity_id": player.entity_id,
                        "message": "hello",
                        "cache": False,
                    },
                    blocking=True,
                )
        else:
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
        if extended:
            attrs = hass.states.get(player.entity_id).attributes
            assert attrs["volume_level"] == 0.2 and attrs["is_volume_muted"]
            await control_and_wait(hass, b, player.entity_id, "media_pause", "paused")
        await asyncio.sleep(6)
        assert api.proxy.book.live()[0]["ttl_s"] >= 12
        assert len(fake.plays) == 1
        assert sum(len(p[0].plays) for p in peers.values()) == 1
        output = player.entity_id
        if extended:
            await control_and_wait(hass, b, player.entity_id, "media_play", "playing")
            await verify_tts(hass, fake, api)
            (dest,) = set(entry.data["speakers"]) - {sid}
            output = er.async_get(hass).async_get_entity_id(
                "media_player", "bluadio", dest
            )
            # Changing speakers is a stop and a new request, never implicit.
            for entity, action, data in (
                (player.entity_id, "media_stop", {}),
                (
                    output,
                    "play_media",
                    {
                        "media_content_type": "music",
                        "media_content_id": f"{hass.config.internal_url}/next.wav",
                    },
                ),
            ):
                await hass.services.async_call(
                    "media_player",
                    action,
                    {"entity_id": entity, **data},
                    blocking=True,
                )
            async with asyncio.timeout(5):
                while len(fake.connections) < 2 or len(fake.plays) < 2:
                    await asyncio.sleep(0.05)
            assert fake.connections[-1] == ("onboard", "12:34:56:78:90:AC")
            assert sum(len(p[0].connections) for p in peers.values()) == 2
            assert sum(len(p[0].plays) for p in peers.values()) == 2
            (active,) = api.proxy.book.live()
            assert active["speaker_id"] == dest
            assert sum(len(p[1].proxy.book.live()) for p in peers.values()) == 1
        await hass.services.async_call(
            "media_player", "media_stop", {"entity_id": output}, blocking=True
        )
        assert not api.proxy.book.live()
        if extended:
            await verify_partition(hass, player.entity_id, rt, peers, target)
        other = next(iter(peers))
        rid = entry.data["speakers"][sid]["routes"][other]
        await edit(sid, remove_route=other)
        assert len(entry.data["speakers"][sid]["routes"]) == 2
        if joint:
            await approve(other, "Room")
            await approve(other, "Desk")
            desk = entry.data["speakers"][dest]["routes"][other]
            replacement = entry.data["speakers"][sid]["routes"][other]
            assert replacement != rid
            await rt.bridges[other].client.request(
                "DELETE", "speakers/" + sid, route=rid
            )
            await rt.bridges[other].async_refresh()
            kept = {s["route_id"] for s in rt.bridges[other].data["speakers"]}
            assert kept == {replacement, desk}
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert er.async_get(hass).async_get(player.entity_id).unique_id == sid
        assert len(hass.states.async_all("media_player")) == (2 if extended else 1)
        from custom_components.bluadio import async_remove_config_entry_device
        from custom_components.bluadio.registry import find_device

        assert await async_remove_config_entry_device(
            hass, entry, find_device(entry.runtime_data, sid)
        )
        async with asyncio.timeout(10):
            while sid in entry.data["speakers"]:
                await asyncio.sleep(0.05)
        rt = entry.runtime_data
        await asyncio.gather(*(x.async_refresh() for x in rt.bridges.values()))
        assert not any(
            r["speaker_id"] == sid
            for x in rt.bridges.values()
            for r in x.data["speakers"]
        )
        assert not er.async_get(hass).async_get(player.entity_id)
        await hass.config_entries.async_remove(entry.entry_id)
        if joint:
            assert all(
                not p[1].session or not p[1].session.token_hash for p in peers.values()
            )
            acceptance.check_counts(peers)
    finally:
        await hass.async_stop(force=True)
        if media_server:
            await media_server.close()
        for _, _, server, db in peers.values():
            await server.close()
            db.db.close()


async def control_and_wait(hass, bridge, entity, service, state):
    await hass.services.async_call(
        "media_player", service, {"entity_id": entity}, blocking=True
    )
    async with asyncio.timeout(5):
        while hass.states.get(entity).state != state:
            await asyncio.sleep(0.05)
            await bridge.async_refresh()


async def setup_tts(hass):
    """Use HA's resolver and stream manager, with a local test provider."""
    from homeassistant.components.tts import TextToSpeechEntity
    from homeassistant.components.tts.const import DATA_COMPONENT
    from homeassistant.setup import async_setup_component

    class Demo(TextToSpeechEntity):
        _attr_default_language = "en"
        _attr_name = "Demo"

        @property
        def supported_languages(self):
            return ["en"]

        async def async_get_tts_audio(self, message, language, options=None):
            assert message == "hello"
            wav = await asyncio.to_thread(
                subprocess.check_output, ["espeak-ng", "--stdout", message], timeout=10
            )
            audio = await asyncio.to_thread(
                subprocess.check_output,
                [
                    "ffmpeg",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-f",
                    "mp3",
                    "pipe:1",
                ],
                input=wav,
                timeout=10,
            )
            return "mp3", audio

    assert await async_setup_component(hass, "media_player", {})
    assert await async_setup_component(hass, "media_source", {})
    assert await async_setup_component(hass, "tts", {})
    await hass.data[DATA_COMPONENT].async_add_entities([Demo()])


async def verify_tts(hass, fake, api):
    from bluadio.media import fetch
    from yarl import URL

    url = URL(fake.last_url)
    assert str(url.origin()) == hass.config.internal_url
    assert url.path.startswith("/api/tts_proxy/")
    chunks = []

    async def write(data):
        chunks.append(data)

    await fetch(fake.last_url, lambda: api.session.origins, write)
    audio = b"".join(chunks)
    assert audio
    # Decode the retrieved bytes without opening an output device.
    await asyncio.to_thread(
        subprocess.run,
        ["mpv", "--no-config", "--no-video", "--ao=null", "--really-quiet", "-"],
        input=audio,
        timeout=10,
        check=True,
    )


async def verify_partition(hass, entity_id, rt, peers, target):
    """Advance the service clock one hour while all HTTP requests fail."""
    from homeassistant.exceptions import HomeAssistantError

    fake, api, _, _ = peers[target]
    bridge = rt.bridges[target]
    fake.drop_receipt = True
    try:
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "media_player",
                "play_media",
                {
                    "entity_id": entity_id,
                    "media_content_type": "music",
                    "media_content_id": f"{hass.config.internal_url}/second.wav",
                },
                blocking=True,
            )
        async with asyncio.timeout(5):
            while len(fake.plays) != 3:
                await asyncio.sleep(0.05)
        (key,) = rt.owners
        assert fake.lookups == 1 and key in rt.uncertain
        assert fake.lost_request == rt.owners[key]["command_id"]
        await bridge.async_refresh()
        assert not bridge.last_update_success
        fake.elapsed += 3600
        # Renewals are repeated until the 15-second lease has surely ended.
        async with asyncio.timeout(20):
            while api.proxy.book.live() or key in rt.renewals:
                await asyncio.sleep(0.1)
        assert key in rt.uncertain and rt.owners[key]["bridge_id"] == target
        assert not any(peer[1].proxy.book.live() for peer in peers.values())
        assert all(
            b.last_update_success for b in rt.bridges.values() if b is not bridge
        )
    finally:
        fake.offline = False
    async with asyncio.timeout(5):
        # The marker clears after the released record has been saved.
        while key in rt.owners or key in rt.uncertain:
            await bridge.async_refresh()
            await asyncio.sleep(0.1)
    assert sum(len(p[0].plays) for p in peers.values()) == 3
    assert sum(len(p[0].connections) for p in peers.values()) == 3


@pytest.mark.skipif(
    os.getenv("BLUADIO_H4") != "1", reason="Requires Linux service update fixtures"
)
@pytest.mark.parametrize("broken", [False, True])
async def test_proxy_update(tmp_path, tmp_path_factory, monkeypatch, broken):
    """Install a signed test bundle on the service's temporary fake host."""
    import runpy

    from aiohttp.test_utils import TestServer
    from bluadio import api as service_api
    from bluadio.release import Trust
    from bluadio.tls import server_context

    fixture = runpy.run_path(
        str(Path(os.environ["BLUADIO_SOURCE"]) / "tests/test_update.py")
    )
    private, public = fixture["keys"].__wrapped__(tmp_path_factory)[0]
    content = fixture["program"]("2.0.0", "broken" if broken else "healthy")
    hass = await prepare(tmp_path)
    tls, pin = server_context(tmp_path, None)
    async with fixture["Feed"](private, content) as feed:
        lab = fixture["Lab"](tmp_path, Trust(feed.url, (public,)))
        # The test host swaps fixture programs, not the running Python package.
        monkeypatch.setattr(service_api, "version", lambda _: lab.updater.version)
        service = fixture["Service"](lab)
        with service.db.db:
            service.db.db.execute("DELETE FROM session")
            service.db.db.execute("UPDATE identity SET owner_hash=NULL")
        service.api.session = None
        server = TestServer(service.api.app())
        try:
            await service.api.updates.check()
            await server.start_server(ssl=tls)
            port = server.port
            result = await hass.config_entries.flow.async_init(
                "bluadio",
                context={"source": "user"},
                data={
                    "address": str(server.make_url("/")),
                    "fingerprint": pin,
                    "code": service.api.issue(True),
                },
            )
            assert result["type"] == "create_entry"
            entry = result["result"]
            await hass.async_block_till_done()
            (entity,) = hass.states.async_all("update")
            assert entity.state == "on"
            rt = entry.runtime_data
            (bridge,) = rt.bridges.values()
            await hass.services.async_call(
                "update", "install", {"entity_id": entity.entity_id}, blocking=True
            )
            session = service.db.session()
            rid = rt.updates[bridge.bridge_id]
            await service.settled()
            await bridge.async_refresh()
            assert bridge.data["maintenance"]
            assert hass.states.get(entity.entity_id).attributes["in_progress"]
            await server.close()
            service.db.db.close()
            await bridge.async_refresh()
            assert (
                not bridge.last_update_success and rt.updates[bridge.bridge_id] == rid
            )
            await asyncio.to_thread(lab.updater.apply)
            expected = "rolled_back" if broken else "succeeded"
            job = lab.updater.job()
            assert job["status"] == expected and job["request_id"] == rid
            lab.app.verify(lab.app.read())
            assert lab.host.running == lab.app.exe.read_bytes()
            assert ("device", 7) in lab.rows("SELECT * FROM generations")
            lab.updater.version = "1.0.0" if broken else "2.0.0"
            service = fixture["Service"](lab)
            assert service.db.identity() == bridge.bridge_id
            assert service.db.session() == session
            server = TestServer(service.api.app(), port=port)
            await server.start_server(ssl=tls)
            await bridge.async_refresh()
            await hass.async_block_till_done()
            assert bridge.last_update_success and not rt.updates
            attrs = hass.states.get(entity.entity_id).attributes
            assert attrs["installed_version"] == lab.updater.version
            assert attrs["update_status"] == expected and not attrs["in_progress"]
            assert feed.requests.count("/bluadio.tar.gz") == 1
            assert await hass.config_entries.async_unload(entry.entry_id)
        finally:
            await hass.async_stop(force=True)
            await server.close()
            service.db.db.close()
