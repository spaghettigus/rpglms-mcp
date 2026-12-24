"""Checks the token on each request. RPGLMS signs people in and hands the tokens out.

A token is a JWT that RPGLMS signs, so checking one takes its public key and no call to RPGLMS. It
lasts ten minutes, it's for this server's address alone, and it holds no name, email or account id.
"""

import logging
import time

import anyio
import httpx2
import jwt
from mcp.server.auth.provider import AccessToken
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from rpglms_mcp.limits import Clock

DRAFTS = "drafts:check"
COURSES = "courses:read"

ALGORITHM = "ES256"
CLAIMS = ["iss", "aud", "sub", "client_id", "scope", "iat", "exp"]

# RPGLMS's clock may run ahead of this one by this many seconds.
CLOCK_SKEW = 5
# A token counts as used up this many seconds early. If it ran out while a call was waiting, RPGLMS
# would refuse it, and that looks the same as a connection that has ended.
SPARE_TIME = 30

# A key that RPGLMS takes back stops working here within this many seconds.
KEYS_LAST = 600
# Anyone can name a key that doesn't exist. However many do, RPGLMS is asked only this often.
ASK_AGAIN_AFTER = 5

_log = logging.getLogger("rpglms_mcp")


class NoKeys(Exception):
    """RPGLMS didn't hand over its public keys, so no token can be checked."""


class Keys:
    """RPGLMS's public keys, read when they're first needed and kept for a while."""

    def __init__(self, http: httpx2.AsyncClient, clock: Clock = time.monotonic) -> None:
        self._http = http
        self._clock = clock
        self._keys: dict[str, jwt.PyJWK] = {}
        self._good_until = self._ask_after = float("-inf")
        self._last_try_worked = True
        self._one_at_a_time = anyio.Lock()

    async def named(self, name: str) -> jwt.PyJWK | None:
        if self._needs(name):
            async with self._one_at_a_time:  # Whoever comes while it's being read waits for it.
                if self._clock() >= self._ask_after:
                    await self._ask()
        key = self._keys.get(name)
        # After a failed try, a name it doesn't know could be a new key.
        if self._clock() >= self._good_until or (key is None and not self._last_try_worked):
            raise NoKeys
        return key

    def _needs(self, name: str) -> bool:
        return self._clock() >= self._good_until or name not in self._keys

    async def _ask(self) -> None:
        asked = self._clock()
        self._last_try_worked = False
        try:
            response = await self._http.get("/oauth/jwks")
            response.raise_for_status()
            found = jwt.PyJWKSet.from_dict(response.json()).keys
            named = {key.key_id: key for key in found if key.key_id}
            if not named:
                raise LookupError
        except (httpx2.HTTPError, jwt.PyJWTError, LookupError, ValueError, AttributeError) as error:
            _log.warning("RPGLMS's public keys couldn't be read (%s)", type(error).__name__)
            return
        finally:
            # Counted from the end. A slow failure would otherwise send everybody who waited for it
            # to ask again, one after another.
            self._ask_after = self._clock() + ASK_AGAIN_AFTER
        self._keys = named
        self._good_until = asked + KEYS_LAST
        self._last_try_worked = True


class Tokens:
    """Tells the MCP library whether a token is good, and who it's for."""

    def __init__(self, keys: Keys, issuer: str, address: str) -> None:
        self._keys = keys
        self._issuer = issuer
        self._address = address

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != ALGORITHM or header.get("typ") != "at+jwt":
                return None
            name = header.get("kid")
            key = await self._keys.named(name) if name else None
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                audience=self._address,
                leeway=CLOCK_SKEW,
                options={"require": CLAIMS, "strict_aud": True},
            )
        except jwt.PyJWTError:
            return None
        return AccessToken(
            token=token,
            client_id=claims["client_id"],
            scopes=claims["scope"].split(),
            expires_at=claims["exp"] - SPARE_TIME,
            resource=claims["aud"],
            subject=claims["sub"],
        )


class SayWhenKeysAreMissing:
    """A 401 would make an assistant throw a good token away, so this isn't one."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self._app(scope, receive, send)
        except NoKeys:
            sorry = JSONResponse(
                {"error": "RPGLMS can't be reached to check who's asking. Try again soon."},
                status_code=503,
                headers={"Retry-After": str(ASK_AGAIN_AFTER)},
            )
            await sorry(scope, receive, send)
