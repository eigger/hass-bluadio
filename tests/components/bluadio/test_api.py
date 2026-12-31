"""Exercise the pinned client across every HTTP example, without external I/O."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.bluadio.api import BridgeError, Client

V1 = json.loads(Path(__file__).with_name("fixtures").joinpath("v1.json").read_text())


@pytest.mark.parametrize(("endpoint", "case"), V1["http"].items())
async def test_transport(endpoint, case):
    session = MagicMock()
    client = Client(session, "https://bridge", "ab" * 32, "test")
    method, path = endpoint.replace("/v1/", "").split()
    if case["status"] == 101:
        ws = session.ws_connect.return_value.__aenter__.return_value
        ws.__aiter__.return_value = [
            aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(e), "")
            for e in V1["events"]
        ]
        assert [e async for e in client.events()] == V1["events"]
        call = session.ws_connect.call_args
    else:
        response = session.request.return_value.__aenter__.return_value
        response.status = case["status"]
        response.json = AsyncMock(return_value=case["response"])
        route = case.get("headers", {}).get("If-Match", "").strip('"') or None
        result = await client.request(
            method, path, case["body"], params=case.get("query"), route=route
        )
        assert result == case["response"]
        call = session.request.call_args
        assert call.args == (method, "https://bridge/v1/" + path)
        assert not call.kwargs["allow_redirects"]
        assert call.kwargs["json"] == case["body"]
        if route:
            assert call.kwargs["headers"]["If-Match"] == case["headers"]["If-Match"]
    assert call.kwargs["ssl"].fingerprint == bytes.fromhex("ab" * 32)


@pytest.mark.parametrize("case", V1["errors"])
async def test_errors(case):
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = case["status"]
    response.json = AsyncMock(return_value=case["response"])
    with pytest.raises(BridgeError, match=str(case["status"])):
        await Client(session, "https://bridge", "ab" * 32).request("POST", "leases")
    session.request.assert_called_once()


@pytest.mark.parametrize(
    ("status", "code", "rejected"),
    [
        (409, "busy", True),
        (409, "version_mismatch", True),
        (409, "request_conflict", False),
        (503, "busy", False),
        (404, "not_found", False),
        (403, "forbidden", True),
    ],
)
async def test_update_rejection(status, code, rejected):
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = status
    response.json = AsyncMock(return_value={"error_code": code})
    with pytest.raises(BridgeError) as err:
        await Client(session, "https://bridge", "ab" * 32).request("POST", "update")
    assert err.value.update_rejected is rejected


async def test_events_handshake_timeout(monkeypatch):
    import asyncio

    session = MagicMock()
    cm = session.ws_connect.return_value
    hung = asyncio.Event()

    async def wait_forever():
        await hung.wait()

    cm.__aenter__ = AsyncMock(side_effect=wait_forever)
    cm.__aexit__ = AsyncMock(return_value=None)
    client = Client(session, "https://bridge", "ab" * 32, "test")
    monkeypatch.setattr(client, "ws_connect_timeout", 0.02)
    with pytest.raises(TimeoutError):
        async for _ in client.events():
            pass
    cm.__aexit__.assert_not_awaited()


@pytest.mark.parametrize(("endpoint", "case"), V1["ble_proxy"]["http"].items())
async def test_ble_proxy_transport(endpoint, case):
    session = MagicMock()
    client = Client(session, "https://bridge", "ab" * 32, "test")
    method, path = endpoint.replace("/v1/", "").split()
    if case["status"] == 101:
        ws = session.ws_connect.return_value.__aenter__.return_value
        ws.__aiter__.return_value = [
            aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(e), "")
            for e in V1["ble_proxy"]["events"]
        ]
        assert [e async for e in client.ble_events()] == V1["ble_proxy"]["events"]
        call = session.ws_connect.call_args
    else:
        response = session.request.return_value.__aenter__.return_value
        response.status = case["status"]
        response.json = AsyncMock(return_value=case["response"])
        result = await client.request(
            method, path, case["body"], params=case.get("query")
        )
        assert result == case["response"]
        call = session.request.call_args
        assert call.args == (method, "https://bridge/v1/" + path)
        assert not call.kwargs["allow_redirects"]
    assert call.kwargs["ssl"].fingerprint == bytes.fromhex("ab" * 32)


@pytest.mark.parametrize("case", V1["ble_proxy"]["errors"])
async def test_ble_proxy_errors(case):
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = case["status"]
    response.json = AsyncMock(return_value=case["response"])
    with pytest.raises(BridgeError) as err:
        await Client(session, "https://bridge", "ab" * 32).request(
            "POST", "ble/connections"
        )
    assert err.value.code == case["response"]["error_code"]
    session.request.assert_called_once()
