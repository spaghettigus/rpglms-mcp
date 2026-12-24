"""RPGLMS's public keys: when they're asked for, and what happens when they don't come."""

import json
import logging
import time

import anyio
import anyio.lowlevel
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from demo.signin import ACCESS_LASTS
from rpglms_mcp.__main__ import build_app
from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.signin import (
    ASK_AGAIN_AFTER,
    CLOCK_SKEW,
    KEYS_LAST,
    SPARE_TIME,
    Keys,
    NoKeys,
    Tokens,
)


class KeyPage:
    """RPGLMS's key page, and how often it was read."""

    def __init__(self, *names: str) -> None:
        self.names = names
        self.asked = 0
        self.down = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/oauth/jwks"
        assert "authorization" not in request.headers, "a public page needs no key"
        self.asked += 1
        if self.down:
            return httpx2.Response(503)
        return httpx2.Response(200, json={"keys": [public_key(name) for name in self.names]})

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self), base_url="http://rpglms")


def public_key(name: str) -> dict[str, object]:
    public = ec.generate_private_key(ec.SECP256R1()).public_key()
    return ECAlgorithm.to_jwk(public, as_dict=True) | {"kid": name}


async def test_a_crowd_at_the_door_asks_once_and_everybody_gets_the_key() -> None:
    """Some of them come while the answer is on its way."""
    now = 1000.0
    page = KeyPage("old")
    slow = anyio.Event()

    async def answer(request: httpx2.Request) -> httpx2.Response:
        await slow.wait()
        return page(request)

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(answer), base_url="http://rpglms"
    ) as http:
        keys = Keys(http, clock=lambda: now)
        for name, later in (("old", 0.0), ("old", float(KEYS_LAST)), ("new", ASK_AGAIN_AFTER)):
            now += later
            page.names, page.asked, slow = (name,), 0, anyio.Event()
            found: list[bool] = []

            async def ask(name: str = name, found: list[bool] = found) -> None:
                found.append(await keys.named(name) is not None)

            async with anyio.create_task_group() as group:
                for _ in range(20):
                    group.start_soon(ask)
                    await anyio.lowlevel.checkpoint()
                now += ASK_AGAIN_AFTER  # However long it takes, those who waited don't ask again.
                slow.set()
            assert found == [True] * 20
            assert page.asked == 1


async def test_made_up_names_barely_reach_rpglms() -> None:
    now = 1000.0
    page = KeyPage("a")
    async with page.client() as http:
        keys = Keys(http, clock=lambda: now)
        for second in range(60):
            now = 1000.0 + second
            for guess in range(5):
                assert await keys.named(f"guess-{second}-{guess}") is None
        assert page.asked == 60 / ASK_AGAIN_AFTER


async def test_a_new_key_is_found_and_an_old_one_forgotten() -> None:
    now = 1000.0
    page = KeyPage("old")
    async with page.client() as http:
        keys = Keys(http, clock=lambda: now)
        assert await keys.named("old")
        page.names = ("new",)
        now += ASK_AGAIN_AFTER
        assert await keys.named("new")
        assert await keys.named("old") is None

        page.names = ("newer",)
        now += KEYS_LAST - 1
        assert await keys.named("new"), "still good, and nobody asked for another"
        now += 1
        assert await keys.named("new") is None, "taken back, so it stops working"


async def test_a_crowd_waits_out_a_slow_failure_once() -> None:
    """Each of them used to wait for its own try, one after another."""
    now = 1000.0
    page = KeyPage("old")
    slow = anyio.Event()

    async def answer(request: httpx2.Request) -> httpx2.Response:
        await slow.wait()
        return page(request)

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(answer), base_url="http://rpglms"
    ) as http:
        keys = Keys(http, clock=lambda: now)
        for name, works in (("old", False), ("old", True), ("new", False)):
            page.down, page.asked, slow = not works, 0, anyio.Event()
            told: list[bool] = []

            async def ask(name: str = name, told: list[bool] = told) -> None:
                try:
                    told.append(await keys.named(name) is not None)
                except NoKeys:
                    told.append(False)

            async with anyio.create_task_group() as group:
                for _ in range(20):
                    group.start_soon(ask)
                    await anyio.lowlevel.checkpoint()
                now += ASK_AGAIN_AFTER + 1
                slow.set()
            assert told == [works] * 20
            assert page.asked == 1
            now += ASK_AGAIN_AFTER
        with pytest.raises(NoKeys):  # It might be a new key, and there's no way to tell.
            await keys.named("new")
        assert await keys.named("old"), "nobody else is held up"


async def test_an_outage_is_not_a_refusal(caplog: pytest.LogCaptureFixture) -> None:
    """A 401 would make the assistant throw its token away and sign in again."""
    caplog.set_level(logging.DEBUG)
    now = 1000.0
    page = KeyPage("a")
    page.down = True
    async with page.client() as http:
        keys = Keys(http, clock=lambda: now)
        app = build_app(
            Rpglms(http, "k"), keys, issuer="https://rpglms.example", address="https://mcp.x/mcp"
        )
        mine = ec.generate_private_key(ec.SECP256R1())
        token = jwt.encode({"sub": "x"}, mine, "ES256", {"typ": "at+jwt", "kid": "a"})
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as caller:
            headers = {"Authorization": f"Bearer {token}"}
            away = await caller.post("https://mcp.x/mcp", json={}, headers=headers)
            assert (away.status_code, away.headers["retry-after"]) == (503, str(ASK_AGAIN_AFTER))
            session = jwt.encode({"sub": "x"}, mine, "ES256", {"typ": "JWT", "kid": "a"})
            by_password = jwt.encode({"sub": "x"}, "p" * 32, "HS256", {"typ": "at+jwt", "kid": "a"})
            nameless = jwt.encode({"sub": "x"}, mine, "ES256", {"typ": "at+jwt"})
            for junk in ("junk", session, by_password, nameless):
                refused = await caller.post(
                    "https://mcp.x/mcp", json={}, headers={"Authorization": f"Bearer {junk}"}
                )
                assert refused.status_code == 401, "that one needs no key to refuse"
            page.down = False
            now += ASK_AGAIN_AFTER
            back = await caller.post("https://mcp.x/mcp", json={}, headers=headers)
            assert back.status_code == 401, "now it can tell that the token is bad"
    assert token not in caplog.text
    assert "public keys couldn't be read" in caplog.text


async def test_rpglms_clock_may_run_a_little_ahead() -> None:
    signer = ec.generate_private_key(ec.SECP256R1())
    public = ECAlgorithm.to_jwk(signer.public_key(), as_dict=True) | {"kid": "a"}
    page = httpx2.MockTransport(lambda _: httpx2.Response(200, json={"keys": [public]}))
    async with httpx2.AsyncClient(transport=page, base_url="http://rpglms") as http:
        tokens = Tokens(Keys(http), "https://rpglms.example", "https://mcp.x/mcp")
        for ahead, good in ((CLOCK_SKEW - 1, True), (CLOCK_SKEW + 5, False)):
            now = int(time.time()) + ahead
            claims = {
                "iss": "https://rpglms.example",
                "aud": "https://mcp.x/mcp",
                "sub": "x",
                "client_id": "c",
                "scope": "drafts:check",
                "iat": now,
                "exp": now + 600,
            }
            token = jwt.encode(claims, signer, "ES256", {"typ": "at+jwt", "kid": "a"})
            read = await tokens.verify_token(token)
            assert (read is not None) is good
            if read:
                assert read.expires_at == now + 600 - SPARE_TIME, "used up a little early"


def test_a_key_that_was_taken_back_dies_with_the_tokens_it_signed() -> None:
    assert KEYS_LAST <= ACCESS_LASTS


async def test_good_keys_outlast_a_short_outage_and_no_longer() -> None:
    now = 1000.0
    page = KeyPage("a")
    async with page.client() as http:
        keys = Keys(http, clock=lambda: now)
        await keys.named("a")
        page.down = True
        now += KEYS_LAST - 1
        with pytest.raises(NoKeys):
            await keys.named("a-guess")
        assert await keys.named("a"), "a guess that fails to find a key costs nobody theirs"
        now += 1
        with pytest.raises(NoKeys):
            await keys.named("a")


NAMELESS = json.dumps({"keys": [{k: v for k, v in public_key("a").items() if k != "kid"}]})


@pytest.mark.parametrize(
    "body", ["", "[]", "{}", '{"keys": []}', '{"keys": [{"kty": "oct"}]}', NAMELESS]
)
async def test_a_page_without_keys_is_an_outage(body: str) -> None:
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, text=body))
    async with httpx2.AsyncClient(transport=transport, base_url="http://rpglms") as http:
        with pytest.raises(NoKeys):
            await Keys(http).named("a")
