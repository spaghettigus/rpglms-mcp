"""One server takes only so many calls a minute, and one connection only its share of them."""

import asyncio
import json

import httpx2
import pytest
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from rpglms_mcp.limits import REQUESTS_A_MINUTE, REQUESTS_AT_ONCE, FairShare, PerMinute
from rpglms_mcp.rpglms import CALLS_A_MINUTE, Rpglms, RpglmsError


async def test_a_flood_stops_here_and_ends_after_a_minute() -> None:
    now = 0.0
    reached = 0

    def rpglms(_: httpx2.Request) -> httpx2.Response:
        nonlocal reached
        reached += 1
        return httpx2.Response(200, json={"format": "Obj:"})

    transport = httpx2.MockTransport(rpglms)
    async with httpx2.AsyncClient(transport=transport, base_url="http://rpglms") as http:
        server = Rpglms(http, "k", clock=lambda: now)
        for _ in range(CALLS_A_MINUTE):
            await server.draft_format("unit_guide")

        now = 59.9
        with pytest.raises(RpglmsError, match="again in a minute"):
            await server.draft_format("unit_guide")
        with pytest.raises(RpglmsError, match="again in a minute"):
            await server.check("unit_guide", "x")
        with pytest.raises(RpglmsError, match="again in a minute"):
            await server.check_for_course("unit_guide", "x", "c1", "a-token")
        with pytest.raises(RpglmsError, match="again in a minute"):
            await server.courses("a-token")
        assert reached == CALLS_A_MINUTE, "a refused call never gets to RPGLMS"

        now = 60.0
        assert await server.draft_format("unit_guide") == "Obj:"


def test_the_minute_slides() -> None:
    """Counting by the clock's own minutes would let twice as many through around the hour."""
    now = 0.0
    limit = PerMinute(2, clock=lambda: now)
    taken = []
    for moment in (30.0, 59.0, 61.0, 89.9, 90.0, 118.0, 119.0):
        now = moment
        taken.append(limit.allows_one_more())
    assert taken == [True, True, False, False, True, False, True]


def signed_in(front: ASGIApp) -> ASGIApp:
    """Stands for the token check, which runs first. The header names the connection."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        name = dict(scope["headers"]).get(b"x-connection")
        if name:
            token = AccessToken(token="t", client_id="c", scopes=[], subject=name.decode())
            scope = {**scope, "user": AuthenticatedUser(token)}
        await front(scope, receive, send)

    return app


async def done(scope: Scope, receive: Receive, send: Send) -> None:
    await PlainTextResponse("done")(scope, receive, send)


def knocking(front: FairShare) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=signed_in(front))
    return httpx2.AsyncClient(transport=transport, base_url="http://x")


FIRST, SECOND = {"x-connection": "first"}, {"x-connection": "second"}


async def test_one_connection_cannot_use_up_everybodys_turns() -> None:
    now = 0.0
    async with knocking(FairShare(done, clock=lambda: now)) as http:
        for _ in range(REQUESTS_A_MINUTE):
            assert (await http.get("/", headers=FIRST)).status_code == 200
        refused = await http.get("/", headers=FIRST)
        assert (refused.status_code, refused.headers["retry-after"]) == (429, "60")
        assert "error" in json.loads(refused.text)
        assert (await http.get("/", headers=SECOND)).status_code == 200
        now = 60.0
        assert (await http.get("/", headers=FIRST)).status_code == 200


async def test_one_connection_gets_only_a_few_requests_at_once() -> None:
    release = asyncio.Event()
    running = 0

    async def slow(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal running
        running += 1
        await release.wait()
        await done(scope, receive, send)

    async with (
        asyncio.timeout(5),
        knocking(FairShare(slow)) as http,
        asyncio.TaskGroup() as group,
    ):
        held = [group.create_task(http.get("/", headers=FIRST)) for _ in range(REQUESTS_AT_ONCE)]
        while running < REQUESTS_AT_ONCE:
            await asyncio.sleep(0)
        assert (await http.get("/", headers=FIRST)).status_code == 429
        other = group.create_task(http.get("/", headers=SECOND))
        while running < REQUESTS_AT_ONCE + 1:
            await asyncio.sleep(0)
        release.set()
        assert [(await task).status_code for task in [*held, other]] == [200] * 6
        assert (await http.get("/", headers=FIRST)).status_code == 200


async def test_a_failed_request_gives_its_place_back() -> None:
    broken = True

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if broken:
            raise RuntimeError
        await done(scope, receive, send)

    async with knocking(FairShare(app)) as http:
        for _ in range(REQUESTS_AT_ONCE):
            with pytest.raises(RuntimeError):
                await http.get("/", headers=FIRST)
        broken = False
        assert (await http.get("/", headers=FIRST)).status_code == 200


async def test_a_stranger_uses_up_nobodys_turns_and_is_not_remembered() -> None:
    now = 0.0
    front = FairShare(done, clock=lambda: now)
    async with knocking(front) as http:
        for _ in range(REQUESTS_A_MINUTE + 1):
            assert (await http.get("/")).status_code == 200, "the token check answers it"
        assert front._turns == {}
        await http.get("/", headers=FIRST)
        now = 60.0
        await http.get("/", headers=SECOND)
    assert set(front._turns) == {"second"}, "a connection that left is forgotten"
