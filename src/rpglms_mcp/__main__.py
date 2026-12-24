"""Serves over HTTP, to people who signed in with RPGLMS. The settings:

RPGLMS_URL    where RPGLMS answers, like https://api.example.com
RPGLMS_KEY    this server's own key to it
ISSUER        where people sign in, exactly as the tokens name it
ADDRESS       this server's own address, exactly as an assistant connects to it

Put it behind a proxy that passes on whole requests. One copy takes 50 connections, and one that
says nothing still counts.
"""

import asyncio
import os
from urllib.parse import urlsplit

import httpx2
import uvicorn
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.routing import Route

from rpglms_mcp.limits import FairShare
from rpglms_mcp.logs import set_up_logs
from rpglms_mcp.rpglms import MAX_DRAFT_CHARS, Rpglms
from rpglms_mcp.server import build_server
from rpglms_mcp.signin import COURSES, DRAFTS, Keys, SayWhenKeysAreMissing, Tokens

# A slow answer is worth waiting for. An RPGLMS that isn't there should fail fast.
TIMEOUT = httpx2.Timeout(20.0, connect=5.0)

# Claude gives up on a sign-in after ten seconds, so a token's check can't wait that long for a key.
KEYS_TIMEOUT = httpx2.Timeout(5.0)

# RPGLMS turns callers away when it's busy, so past two calls the next one waits its turn here.
LIMITS = httpx2.Limits(max_connections=2)

# Room for the longest draft, even if a client escapes every character.
MAX_BODY_BYTES = MAX_DRAFT_CHARS * 6 + 10_000

MAX_CALLERS = 50

METADATA = "/.well-known/oauth-protected-resource"


def open_rpglms(url: str) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(base_url=url, timeout=TIMEOUT, limits=LIMITS)


def build_app(rpglms: Rpglms, keys: Keys, *, issuer: str, address: str) -> Starlette:
    """Stateless, so any copy can answer any request and none of them keeps a draft.

    The tools answer only to the name in `address`. No origin is allowed, so a web page can't call
    them from a visitor's browser. Assistants call it from their own servers and send no origin.
    """
    own = urlsplit(address)
    if own.scheme not in ("http", "https") or not own.netloc or len(own.path) < 2:
        raise ValueError("ADDRESS has to be a whole address, like https://mcp.example.com/mcp")
    server = build_server(
        rpglms,
        # Validated from text, because a ready-made URL would gain a slash that the issuer lacks.
        auth=AuthSettings.model_validate(
            {
                "issuer_url": issuer,
                "resource_server_url": address,
                "required_scopes": [DRAFTS],
                "scopes_supported": [DRAFTS, COURSES],
                "validate_token_resource": True,
            }
        ),
        tokens=Tokens(keys, issuer, address),
    )
    app = server.streamable_http_app(
        streamable_http_path=own.path,
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_BODY_BYTES,
        transport_security=TransportSecuritySettings(allowed_hosts=_names(own.netloc, own.scheme)),
    )
    # The library puts this page at METADATA plus the path. Some clients look without the path.
    page = next(r for r in app.routes if isinstance(r, Route) and r.path == METADATA + own.path)
    app.router.routes.append(Route(METADATA, page.endpoint, methods=["GET", "OPTIONS"]))
    app.user_middleware.append(Middleware(FairShare))  # Last, so the token check comes first.
    app.add_middleware(SayWhenKeysAreMissing)
    return app


def _names(netloc: str, scheme: str) -> list[str]:
    """Some clients name the port even when it's the usual one."""
    usual = {"http": 80, "https": 443}[scheme]
    return [netloc] if ":" in netloc else [netloc, f"{netloc}:{usual}"]


def read_setting(name: str) -> str:
    """A secret saved with a line break at its end would spoil every request."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} isn't set")
    return value


def read_address(name: str) -> str:
    """Tokens are matched to these letter for letter, so there's one way to write each. Over plain
    http, anyone on the way could read a token or swap the keys."""
    given = read_setting(name)
    usual = str(AnyHttpUrl(given)).rstrip("/")
    if given != usual:
        raise ValueError(f"{name} has to be written as {usual}")
    at = urlsplit(given)
    if at.scheme != "https" and at.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError(f"{name} has to start with https://")
    return given


async def serve() -> None:
    url = read_address("RPGLMS_URL")
    async with (
        open_rpglms(url) as http,
        # Its own connections, so a slow check never holds up everybody's tokens.
        httpx2.AsyncClient(base_url=url, timeout=KEYS_TIMEOUT) as for_keys,
    ):
        # No access log: the one line per check says enough, and holds no address.
        config = uvicorn.Config(
            build_app(
                Rpglms(http, read_setting("RPGLMS_KEY")),
                Keys(for_keys),
                issuer=read_address("ISSUER"),
                address=read_address("ADDRESS"),
            ),
            host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "8000")),
            access_log=False,
            log_config=None,  # Its lines go through set_up_logs too.
            limit_concurrency=MAX_CALLERS + 1,  # It refuses the one that reaches this number.
        )
        await uvicorn.Server(config).serve()


if __name__ == "__main__":
    set_up_logs()
    asyncio.run(serve())
