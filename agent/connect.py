"""Where the agent's tools come from: this repo's MCP server, with an RPGLMS behind it."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import httpx2
from mcp import Client
from mcp.client.oauth import BrowserAuth, ServerSettings
from mcp.client.streamable_http import streamable_http_client

from demo.__main__ import approve_as, both_servers
from demo.signin import DEMO_CLIENT
from demo.standin import Course
from rpglms_mcp.__main__ import open_rpglms
from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.server import build_server


@asynccontextmanager
async def signed_in(
    person: str = "sam", courses: dict[str, Sequence[Course]] | None = None
) -> AsyncIterator[Client]:
    """Starts the stand-in for RPGLMS and the MCP server on this computer, then signs a made-up
    teacher in over real HTTP, the way an assistant does.

    The agent signs in as the demo's own assistant, which only the stand-in lists. So it can't
    sign in to a real RPGLMS, and nothing here tries to.
    """
    async with both_servers(0, 0, courses) as (address, _):

        async def say_yes(start: str) -> None:
            async with httpx2.AsyncClient() as browser:
                page = str((await browser.get(start)).headers["location"])
                await browser.get(await approve_as(person, page))

        # Port 0 takes a free one, which is why the list ignores the port on this computer.
        come_back = ServerSettings(
            redirect_uri="http://127.0.0.1:0/callback", allow_fixed_redirect_uri=True
        )
        signing_in = BrowserAuth(
            DEMO_CLIENT.name,
            client_metadata_url=DEMO_CLIENT.client_id,
            server_settings={address: come_back},
            open_url=say_yes,
        )
        async with (
            httpx2.AsyncClient(auth=signing_in) as http,
            Client(streamable_http_client(address, http_client=http)) as assistant,
        ):
            yield assistant


@asynccontextmanager
async def with_a_key(url: str, key: str) -> AsyncIterator[Client]:
    """The MCP server in this process, in front of an RPGLMS at `url` that takes `key`. Nobody
    signs in, so there are no courses: the format and the check of a draft alone still work."""
    async with (
        open_rpglms(url) as http,
        Client(build_server(Rpglms(http, key))) as assistant,
    ):
        yield assistant
