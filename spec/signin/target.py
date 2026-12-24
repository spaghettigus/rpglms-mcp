"""What the attacks are aimed at: the demo's stand-in, or a live server.

    just attack                                             the stand-in
    SIGNIN_ADDRESS=https://mcp.example.com/mcp \\
    SIGNIN_APPROVE=./approve SIGNIN_APPROVE_OTHER=./approve-as-somebody-else \\
    just attack                                              a live one

`SIGNIN_APPROVE` is a program that plays a person who's allowed to connect. It gets the address of
the sign-in page, says yes, and prints where the browser was sent, whether that carries a code or an
error. It prints nothing if the page kept the browser where it was. RPGLMS's import routes have to
be on the same host as its token address.

Some attacks need a key, a click that only the stand-in's page takes, or a clock that jumps ahead by
days. Those skip on a live server, so RPGLMS's own tests have to cover them. The ones that need a
minute wait for it.
"""

import asyncio
import os
import secrets
import time
from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx2
import pytest

from demo.signin import SignIn
from demo.standin import KEY, build_standin
from rpglms_mcp.__main__ import build_app
from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.signin import Keys

# Claude waits this long for an answer.
PATIENCE = 10.0

CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
CALLBACK = "http://localhost:50123/callback"
BOTH = "drafts:check courses:read"

type Json = dict[str, Any]


@dataclass
class Standin:
    """The parts of the stand-in that a live server keeps to itself."""

    signin: SignIn
    late: float = 0.0  # How many seconds its clock is ahead.


@dataclass
class Ask:
    """One sign-in request, right in every way until a test changes it."""

    query: Json
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(32))

    def __post_init__(self) -> None:
        digest = sha256(self.verifier.encode()).digest()
        challenge = urlsafe_b64encode(digest).rstrip(b"=").decode()
        self.query = {"code_challenge": challenge} | self.query


@dataclass
class Target:
    http: httpx2.AsyncClient
    address: str
    issuer: Json
    approve: Callable[[str], Awaitable[str | None]]
    approve_other: Callable[[str], Awaitable[str | None]] | None = None
    standin: Standin | None = None

    async def wait(self, seconds: float) -> None:
        if self.standin:
            self.standin.late += seconds
        elif seconds > 90:
            pytest.skip("needs a clock that jumps ahead by days")
        else:
            await asyncio.sleep(seconds)

    def ask(self, **changes: str | None) -> Ask:
        """A change to None leaves that part out."""
        right: Json = {
            "response_type": "code",
            "client_id": CLAUDE_CODE,
            "redirect_uri": CALLBACK,
            "scope": BOTH,
            "resource": self.address,
            "state": secrets.token_urlsafe(8),
            "code_challenge_method": "S256",
        }
        return Ask(right | changes)

    async def answer(self, ask: Ask) -> dict[str, str] | None:
        """What the browser carries back after a yes, or None if the page itself refused."""
        given = {name: value for name, value in ask.query.items() if value is not None}
        return await self.answer_to(urlencode(given))

    async def answer_to(self, query: str) -> dict[str, str] | None:
        went = await self.approve(f"{self.issuer['authorization_endpoint']}?{query}")
        return dict(parse_qsl(urlsplit(went).query)) if went else None

    async def code(self, ask: Ask | None = None) -> tuple[Ask, Json]:
        """A fresh code, as the form that would spend it."""
        ask = ask or self.ask()
        answer = await self.answer(ask)
        assert answer is not None and "code" in answer, answer
        return ask, {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "client_id": ask.query["client_id"],
            "redirect_uri": ask.query["redirect_uri"],
            "code_verifier": ask.verifier,
            "resource": self.address,
        }

    async def token(self, form: Json) -> httpx2.Response:
        sent = {name: value for name, value in form.items() if value is not None}
        return await self.http.post(self.issuer["token_endpoint"], data=sent)

    async def connect(self) -> Json:
        reply = await self.token((await self.code())[1])
        assert reply.status_code == 200, reply.text
        tokens: Json = reply.json()
        return tokens

    async def refresh(self, refresh_token: str, **changes: str) -> httpx2.Response:
        form = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": CLAUDE_CODE,
            "resource": self.address,
        }
        return await self.token(form | changes)

    async def revoke(self, token: str, client_id: str = CLAUDE_CODE) -> httpx2.Response:
        form = {"token": token, "client_id": client_id}
        return await self.http.post(self.issuer["revocation_endpoint"], data=form)

    async def call(
        self, token: str | None, tool: str = "get_format", **arguments: str
    ) -> httpx2.Response:
        """One call to the MCP server, by hand, so the token can be anything."""
        headers = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        params = {"name": tool, "arguments": arguments or {"kind": "unit_guide"}}
        if tool == "list_courses":
            params["arguments"] = {}
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        return await self.http.post(self.address, json=body, headers=headers)


async def approve_on_standin(http: httpx2.AsyncClient, page: str, person: str) -> str | None:
    shown = await http.get(page)
    if shown.status_code == 303:
        return str(shown.headers["location"])
    if shown.status_code == 400:
        return None
    assert shown.status_code == 200, "neither a page nor a refusal"
    origin = page.partition("/connect?")[0]
    signed_in = await http.post(f"{origin}/connect/session", json={"person": person})
    answered = await http.post(
        f"{origin}/connect/answer",
        json={"request": page.partition("?")[2], "allow": True},
        headers={"Authorization": f"Bearer {signed_in.json()['session']}"},
    )
    return str(answered.json()["redirect"])


@asynccontextmanager
async def standin_target() -> AsyncIterator[Target]:
    """Both servers in this process, each under a name of its own."""
    rpglms_url, address = "https://rpglms.example", "https://mcp.example/mcp"
    rpglms, signin = build_standin(rpglms_url, address, clock=lambda: time.time() + inside.late)
    inside = Standin(signin)
    to_rpglms = httpx2.ASGITransport(app=rpglms)
    async with httpx2.AsyncClient(transport=to_rpglms, base_url=rpglms_url) as upstream:
        app = build_app(Rpglms(upstream, KEY), Keys(upstream), issuer=rpglms_url, address=address)
        both = {rpglms_url: to_rpglms, "https://mcp.example": httpx2.ASGITransport(app=app)}
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(mounts=both) as http,
        ):
            metadata = await http.get(f"{rpglms_url}/.well-known/oauth-authorization-server")

            def says_yes(person: str) -> Callable[[str], Awaitable[str | None]]:
                return lambda page: approve_on_standin(http, page, person)

            yield Target(http, address, metadata.json(), says_yes("sam"), says_yes("ana"), inside)


@asynccontextmanager
async def live_target(address: str, program: str, other: str | None) -> AsyncIterator[Target]:
    async def run(program: str, page: str) -> str | None:
        run = await asyncio.create_subprocess_exec(program, page, stdout=asyncio.subprocess.PIPE)
        printed, _ = await run.communicate()
        assert run.returncode == 0, "the approving program failed"
        return printed.decode().strip() or None

    at = urlsplit(address)
    async with httpx2.AsyncClient(timeout=PATIENCE) as http:
        page = f"{at.scheme}://{at.netloc}/.well-known/oauth-protected-resource{at.path}"
        [issuer] = (await http.get(page)).json()["authorization_servers"]
        metadata = await http.get(f"{issuer}/.well-known/oauth-authorization-server")
        yield Target(
            http,
            address,
            metadata.json(),
            partial(run, program),
            partial(run, other) if other else None,
        )


@asynccontextmanager
async def chosen_target() -> AsyncIterator[Target]:
    address = os.environ.get("SIGNIN_ADDRESS")
    other = os.environ.get("SIGNIN_APPROVE_OTHER")
    async with (
        live_target(address, os.environ["SIGNIN_APPROVE"], other) if address else standin_target()
    ) as target:
        yield target
