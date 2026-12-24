"""The server the way it is hosted: stateless HTTP, behind a named host."""

import asyncio
import json
import logging
import socket
import sys
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from typing import cast

import httpx2
import jwt
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.types import ASGIApp

from rpglms_mcp.__main__ import (
    MAX_BODY_BYTES,
    MAX_CALLERS,
    build_app,
    open_rpglms,
    read_setting,
    serve,
)
from rpglms_mcp.limits import REQUESTS_A_MINUTE
from rpglms_mcp.rpglms import MAX_DRAFT_CHARS, Rpglms
from rpglms_mcp.signin import CLAIMS, Keys
from spec.signin.target import Target, standin_target

ADDRESS = "https://mcp.example/mcp"


@dataclass
class Signed:
    """The hosted server, and a client that signed in to it."""

    http: httpx2.AsyncClient
    target: Target
    token: str


@pytest.fixture
async def signed() -> AsyncIterator[Signed]:
    async with standin_target() as target:
        token = (await target.connect())["access_token"]
        target.http.headers["Authorization"] = f"Bearer {token}"
        yield Signed(target.http, target, token)


async def test_what_a_token_says(signed: Signed) -> None:
    said = jwt.decode(signed.token, options={"verify_signature": False})
    assert set(said) == {*CLAIMS, "jti"}, "and no name or email"
    assert said["exp"] - said["iat"] == 600


async def test_a_client_can_use_it(signed: Signed) -> None:
    transport = streamable_http_client(ADDRESS, http_client=signed.http)
    async with Client(transport) as client:
        result = await client.call_tool("check_draft", {"kind": "course_map", "draft": "Obj: Go."})
        courses = await client.call_tool("list_courses", {})
    assert result.structured_content is not None
    assert result.structured_content["ready"] is False
    assert courses.structured_content is not None
    assert [c["id"] for c in courses.structured_content["courses"]] == ["c-rivers", "c-water"]


def request(tool: str, **arguments: object) -> dict[str, object]:
    params = {"name": tool, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}


async def test_one_request_needs_nothing_before_it(signed: Signed) -> None:
    """No session to open first, so two copies of the server can share the work."""
    response = await signed.http.post(
        ADDRESS,
        json=request("get_format", kind="course_map"),
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "mcp-session-id" not in response.headers
    assert "Obj:" in response.json()["result"]["structuredContent"]["format"]


async def test_health(signed: Signed) -> None:
    assert (await signed.http.get("https://mcp.example/health")).text == "ok"


async def test_another_host_name_is_refused(signed: Signed) -> None:
    """A page on another site can't point a name it owns at this server."""
    response = await signed.http.post(ADDRESS, json={}, headers={"Host": "evil.example"})
    assert response.status_code == 421


async def test_a_web_page_cannot_call_it(signed: Signed) -> None:
    response = await signed.http.post(ADDRESS, json={}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


async def test_a_draft_stays_out_of_every_log(
    signed: Signed, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "Dana in period 3"
    async with Client(streamable_http_client(ADDRESS, http_client=signed.http)) as client:
        await client.call_tool("check_draft", {"kind": "course_map", "draft": secret})
        await client.call_tool("check_draft", {"kind": "essay", "draft": secret})
        unit = {"kind": "unit_guide", "draft": secret}
        await client.call_tool("check_draft", unit | {"course_id": "c-rivers"})
        await client.call_tool("check_draft", unit | {"course_id": secret})
        await client.call_tool("list_courses", {})
    assert "check kind=course_map" in caplog.text
    ours = [r for r in caplog.records if not r.name.startswith("mcp.client")]
    lines = " ".join(logging.Formatter().format(r) for r in ours)
    for private in (secret, signed.token, "Rivers", "Watershed", "Sam"):
        assert private not in lines


async def test_a_body_too_big_for_any_draft_is_refused(signed: Signed) -> None:
    response = await signed.http.post(ADDRESS, content=b" " * (MAX_BODY_BYTES + 1))
    assert response.status_code == 413


async def test_the_longest_draft_fits(signed: Signed) -> None:
    """Even from a client that writes each dash as six characters of JSON."""
    longest = "Obj: Explain “rivers”.\n".ljust(MAX_DRAFT_CHARS, "—")
    response = await signed.http.post(
        ADDRESS,
        content=json.dumps(
            request(
                "check_draft",
                kind="course_map",
                draft=longest,
            )
        ),
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is False


@pytest.mark.parametrize("address", ["", "mcp.example.com/mcp", "https://mcp.example.com", "/mcp"])
def test_a_server_that_does_not_know_its_own_address_does_not_start(address: str) -> None:
    http = httpx2.AsyncClient()
    with pytest.raises(ValueError, match="ADDRESS"):
        build_app(Rpglms(http, "k"), Keys(http), issuer="https://rpglms.example", address=address)


@pytest.mark.parametrize(
    ("host", "status"), [("mcp.example", 200), ("mcp.example:443", 200), ("mcp.example:80", 421)]
)
async def test_it_answers_to_its_own_name_with_or_without_the_port(
    signed: Signed, host: str, status: int
) -> None:
    headers = {"Accept": "application/json, text/event-stream", "Host": host}
    body = request("get_format", kind="course_map")
    assert (await signed.http.post(ADDRESS, json=body, headers=headers)).status_code == status


async def test_a_stranger_is_turned_away_before_the_body_is_read(signed: Signed) -> None:
    del signed.http.headers["Authorization"]
    huge = await signed.http.post(ADDRESS, content=b"x" * (MAX_BODY_BYTES + 1))
    assert huge.status_code == 401, "for having no token, and not for the size"
    for method in ("GET", "HEAD", "OPTIONS", "PUT", "DELETE"):
        assert (await signed.http.request(method, ADDRESS)).status_code == 401
    for path in ("/", "//mcp", "/health/../mcp/x", "/docs"):
        assert (await signed.http.get(f"https://mcp.example{path}")).status_code == 404


async def test_a_burst_waits_here_instead_of_filling_rpglms() -> None:
    """RPGLMS turns callers away when it's busy, so this server never sends it more than two."""
    now = most = 0

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal now, most
        with suppress(asyncio.IncompleteReadError):  # The caller hung up.
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).lower()
                await reader.readexactly(int(head.split(b"content-length:")[1].split()[0]))
                now += 1
                most = max(most, now)
                await asyncio.sleep(0.02)
                now -= 1
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 13\r\n\r\n" + b'{"format":""}')
        writer.close()

    listener = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = listener.sockets[0].getsockname()[1]
    async with open_rpglms(f"http://127.0.0.1:{port}") as http:
        await asyncio.gather(*(Rpglms(http, "k").draft_format("unit_guide") for _ in range(8)))
    listener.close()
    assert most == 2


def test_a_key_saved_with_a_line_break_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPGLMS_KEY", "the-key\n")
    assert read_setting("RPGLMS_KEY") == "the-key"


async def test_a_flood_from_one_connection_leaves_room_for_another(signed: Signed) -> None:
    other = (await signed.target.connect())["access_token"]
    statuses = [
        (await signed.target.call(signed.token)).status_code for _ in range(REQUESTS_A_MINUTE + 1)
    ]
    assert statuses == [200] * REQUESTS_A_MINUTE + [429]
    assert (await signed.target.call(other)).status_code == 200
    assert (await signed.target.call("a-guess")).status_code == 401, "and a stranger is a stranger"


SETTINGS = {
    "RPGLMS_URL": "https://api.rpglms.example",
    "RPGLMS_KEY": "k",
    "ISSUER": "https://rpglms.example",
    "ADDRESS": ADDRESS,
}


async def test_the_real_server_asks_who_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = []

    async def one_request(server: uvicorn.Server) -> None:
        # Its own log would go around the filter, and its access log would hold addresses.
        assert (server.config.log_config, server.config.access_log) == (None, False)
        transport = httpx2.ASGITransport(app=cast(ASGIApp, server.config.app))
        async with httpx2.AsyncClient(transport=transport) as http:
            answers.append((await http.post(ADDRESS, json={})).status_code)

    ways: list[httpx2.AsyncClient] = []

    def keys(http: httpx2.AsyncClient) -> Keys:
        ways.append(http)
        return Keys(http)

    def rpglms(http: httpx2.AsyncClient, key: str) -> Rpglms:
        ways.append(http)
        return Rpglms(http, key)

    monkeypatch.setattr(uvicorn.Server, "serve", one_request)
    monkeypatch.setattr("rpglms_mcp.__main__.Keys", keys)
    monkeypatch.setattr("rpglms_mcp.__main__.Rpglms", rpglms)
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    await serve()
    assert answers == [401]
    [for_checks, for_keys] = ways
    assert for_checks is not for_keys, "a slow check would hold up everybody's tokens"
    assert for_keys.timeout.read is not None and for_keys.timeout.read <= 5


async def test_how_many_connections_one_copy_takes(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = []
    real_serve = uvicorn.Server.serve

    async def with_a_crowd(server: uvicorn.Server) -> None:
        place = socket.create_server(("127.0.0.1", 0))
        serving = asyncio.create_task(real_serve(server, sockets=[place]))
        silent: list[asyncio.StreamWriter] = []
        async with httpx2.AsyncClient(timeout=5) as http:
            for how_many in (MAX_CALLERS - 1, MAX_CALLERS):
                while len(silent) < how_many:
                    silent.append((await asyncio.open_connection(*place.getsockname()))[1])
                while len(server.server_state.connections) < how_many:
                    await asyncio.sleep(0.01)
                asked = await http.get(
                    f"http://127.0.0.1:{place.getsockname()[1]}/health",
                    headers={"Connection": "close"},
                )
                answers.append(asked.status_code)
        for writer in silent:
            writer.close()
        server.should_exit = True
        await serving

    monkeypatch.setattr(uvicorn.Server, "serve", with_a_crowd)
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    await serve()
    assert answers == [200, 503], "the last one there's room for, and one too many"


@pytest.mark.parametrize("name", SETTINGS)
async def test_a_server_missing_a_setting_does_not_start(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for other, value in SETTINGS.items():
        monkeypatch.setenv(other, value)
    monkeypatch.setenv(name, " \n")
    with pytest.raises(ValueError, match=f"{name} isn't set"):
        await serve()
    monkeypatch.delenv(name)
    with pytest.raises(ValueError, match=f"{name} isn't set"):
        await serve()


@pytest.mark.parametrize("name", ["RPGLMS_URL", "ISSUER", "ADDRESS"])
@pytest.mark.parametrize(
    "written",
    [
        "http://api.example.com/x",
        "https://API.example.com/x",
        "https://api.example.com:443/x",
        "https://api.example.com/x/",
        "api.example.com/x",
        "ftp://api.example.com/x",
    ],
)
async def test_an_address_is_written_one_way_and_kept_private(
    name: str, written: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def it_started(_: uvicorn.Server) -> None:
        pass

    monkeypatch.setattr(uvicorn.Server, "serve", it_started)
    for other, value in SETTINGS.items():
        monkeypatch.setenv(other, value)
    monkeypatch.setenv(name, written)
    with pytest.raises(ValueError):
        await serve()


async def test_how_fast_it_starts_and_answers() -> None:
    """Claude gives up after ten seconds, and a sleeping server has to wake up inside them."""
    began = time.monotonic()
    python = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import rpglms_mcp.__main__"
    )
    assert await python.wait() == 0
    async with standin_target() as target:
        assert (await target.call(None)).status_code == 401
    assert time.monotonic() - began < 5
