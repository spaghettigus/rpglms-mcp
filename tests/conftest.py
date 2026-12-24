import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx2
from mcp import Client

from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.server import build_server

CONTRACT = Path(__file__).parent.parent / "spec" / "contract"

type Handler = Callable[[httpx2.Request], httpx2.Response]


def contract_cases() -> dict[str, dict[str, Any]]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(CONTRACT.glob("*.json"))}


@asynccontextmanager
async def assistant(rpglms: httpx2.AsyncBaseTransport, key: str = "k") -> AsyncIterator[Client]:
    """A client talking to the real server over the real protocol, in memory."""
    async with (
        httpx2.AsyncClient(transport=rpglms, base_url="http://rpglms") as http,
        Client(build_server(Rpglms(http, key))) as client,
    ):
        yield client


def answers(status: int, body: object) -> httpx2.MockTransport:
    return httpx2.MockTransport(lambda _: httpx2.Response(status, json=body))


def text_of(result: Any) -> str:
    return "\n".join(block.text for block in result.content)
