"""Shows the server at work, with a stand-in for RPGLMS and nothing to sign up for.

`python -m demo` plays the part of an assistant with a draft to fix.
`python -m demo signin` signs a made-up teacher in first, over real HTTP, and uses their courses.
`python -m demo serve` waits for a real assistant on port 8000.
"""

import asyncio
import json
import logging
import re
import socket
import sys
from base64 import urlsafe_b64decode
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx2
import uvicorn
from mcp import Client
from mcp.client.oauth import BrowserAuth, ServerSettings
from mcp.client.streamable_http import streamable_http_client
from starlette.types import ASGIApp

from demo.signin import DEMO_CLIENT
from demo.standin import KEY, PEOPLE, Course, build_standin
from rpglms_mcp.__main__ import build_app, open_rpglms
from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.server import build_server
from rpglms_mcp.signin import Keys

FIRST_DRAFT = """\
Big Idea: An equation stays true when both sides change together.
GQ: How do you find a number you can't see?
Obj: Simplify expressions with like terms.
Obj: Explain why both sides of an equation change together.
"""
SECOND_DRAFT = FIRST_DRAFT.replace("Simplify expressions", "Solve equations")

UNIT = """\
## Path 1: Moving water
> How does water move through a watershed?
### Node 1.1: Explain how slope moves water downhill.
#### Key Terms
- **Watershed** — Land that drains to one river.
- **Runoff** — Water that flows over land.
"""


async def use(assistant: Client, tool: str, **arguments: str) -> dict[str, Any]:
    print(f"\n> {tool} {' '.join(v for k, v in arguments.items() if k != 'draft')}".rstrip())
    result = await assistant.call_tool(tool, arguments)
    if result.is_error:
        print("\n".join(block.text for block in result.content if block.type == "text"))
    return result.structured_content or {}


async def check(assistant: Client, draft: str, **arguments: str) -> None:
    print(draft)
    checked = await use(assistant, "check_draft", draft=draft, **arguments)
    for problem in checked.get("problems", []):
        print(f"line {problem['line']}: {problem['message']} {problem['fix']}")
    print("ready:", checked.get("ready"))
    print("next:", checked.get("next_step"))


async def walk_through() -> None:
    rpglms, _ = build_standin("http://standin", "http://demo/mcp")
    transport = httpx2.ASGITransport(app=rpglms)
    async with (
        httpx2.AsyncClient(transport=transport, base_url="http://standin") as http,
        Client(build_server(Rpglms(http, KEY))) as assistant,
    ):
        print("tools:", ", ".join(t.name for t in (await assistant.list_tools()).tools))
        print((await use(assistant, "get_format", kind="course_map"))["format"])
        for draft in (FIRST_DRAFT, SECOND_DRAFT):
            await check(assistant, draft, kind="course_map")


@asynccontextmanager
async def listening(app: ASGIApp, place: socket.socket) -> AsyncIterator[None]:
    server = uvicorn.Server(uvicorn.Config(app, log_config=None))
    serving = asyncio.create_task(server.serve(sockets=[place]))
    while not server.started and not serving.done():
        await asyncio.sleep(0.01)
    try:
        yield
    finally:
        server.should_exit = True
        await serving


@asynccontextmanager
async def both_servers(
    mcp_port: int, rpglms_port: int, courses: dict[str, Sequence[Course]] | None = None
) -> AsyncIterator[tuple[str, str]]:
    """RPGLMS's stand-in and the MCP server, each at its own address. Port 0 takes a free one.
    `courses` gives the made-up teachers other courses than the stand-in's own."""
    ours, theirs = (socket.create_server(("127.0.0.1", p)) for p in (mcp_port, rpglms_port))
    address = f"http://127.0.0.1:{ours.getsockname()[1]}/mcp"
    issuer = f"http://127.0.0.1:{theirs.getsockname()[1]}"
    rpglms, _ = build_standin(issuer, address, courses)
    async with open_rpglms(issuer) as http:
        app = build_app(Rpglms(http, KEY), Keys(http), issuer=issuer, address=address)
        async with listening(rpglms, theirs), listening(app, ours):
            yield address, issuer


async def approve_as(person: str, page: str) -> str:
    """Does what a click on the page does. Returns where the browser goes next."""
    async with httpx2.AsyncClient() as browser:
        origin = page.partition("/connect?")[0]
        signed_in = await browser.post(f"{origin}/connect/session", json={"person": person})
        answered = await browser.post(
            f"{origin}/connect/answer",
            json={"request": urlsplit(page).query, "allow": True},
            headers={"Authorization": f"Bearer {signed_in.json()['session']}"},
        )
    return str(answered.json()["redirect"])


async def sign_in() -> None:
    async with both_servers(0, 0) as (address, issuer):
        print("1. The assistant knocks, and is told where to sign in.\n")
        async with httpx2.AsyncClient() as stranger:
            knock = await stranger.post(address, json={})
            print(
                f"HTTP {knock.status_code}\nWWW-Authenticate: {knock.headers['www-authenticate']}"
            )
            where = re.findall('resource_metadata="([^"]+)"', knock.headers["www-authenticate"])
            print(json.dumps((await stranger.get(where[0])).json(), indent=2))

        async def open_browser(start: str) -> None:
            async with httpx2.AsyncClient() as browser:
                page = str((await browser.get(start)).headers["location"])
                print("\n2. It opens RPGLMS's page in the browser, with this request:\n")
                for name, value in parse_qsl(urlsplit(page).query):
                    print(f"  {name}: {value}")
                back = await approve_as("sam", page)
                print(
                    f"\n3. {PEOPLE['sam']}, who is made up, says yes. The browser goes back to:\n"
                )
                print(re.sub(r"(code|state)=[^&]+", r"\1=...", back))
                await browser.get(back)

        # Port 0 takes a free one, which is why the list ignores the port on this computer.
        come_back = ServerSettings(
            redirect_uri="http://127.0.0.1:0/callback", allow_fixed_redirect_uri=True
        )
        signing_in = BrowserAuth(
            DEMO_CLIENT.name,
            client_metadata_url=DEMO_CLIENT.client_id,
            server_settings={address: come_back},
            open_url=open_browser,
        )
        async with (
            httpx2.AsyncClient(auth=signing_in) as http,
            Client(streamable_http_client(address, http_client=http)) as assistant,
        ):
            await assistant.list_tools()
            tokens = await signing_in.for_server(address).get_tokens()
            assert tokens is not None and tokens.refresh_token is not None
            print("\n4. The code becomes a token that lasts ten minutes. All it says is:\n")
            claims = tokens.access_token.split(".")[1]
            print(json.dumps(json.loads(urlsafe_b64decode(claims + "==")), indent=2))

            print("\n5. The assistant can see the teacher's courses, and checks a unit for one.")
            courses = (await use(assistant, "list_courses"))["courses"]
            for course in courses:
                print(f"{course['id']}: {course['title']}, {course['units']} units")
            print()
            rivers = courses[0]["id"]
            await check(assistant, UNIT, kind="unit_guide", course_id=rivers)
            without = "\n".join(line for line in UNIT.splitlines() if "Watershed**" not in line)
            await check(assistant, without, kind="unit_guide", course_id=rivers)

            print("\n6. The teacher signs the assistant out, and the courses are shut at once.")
            ended = {"token": tokens.refresh_token, "client_id": DEMO_CLIENT.client_id}
            async with httpx2.AsyncClient() as anyone:
                await anyone.post(f"{issuer}/oauth/revoke", data=ended)
            await use(assistant, "list_courses")


async def serve() -> None:
    async with both_servers(8000, 8001) as (address, issuer):
        print(f"Connect an assistant to {address}\nIt signs in at {issuer}. Ctrl-C stops both.")
        await asyncio.Event().wait()


if __name__ == "__main__":
    logging.disable()
    asked_for = "".join(sys.argv[1:2])
    with suppress(KeyboardInterrupt):  # Ctrl-C is how `serve` ends.
        asyncio.run({"": walk_through, "signin": sign_in, "serve": serve}[asked_for]())
