"""How much one connection may ask for, and how many times something may happen in a minute."""

import time
from collections import deque
from collections.abc import Callable

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

type Clock = Callable[[], float]

# Half of what the server takes from everybody, so one connection can't use it all up.
REQUESTS_A_MINUTE = 30
# An assistant may send a few at the same time. More than this would leave others waiting in line.
REQUESTS_AT_ONCE = 5


class PerMinute:
    def __init__(self, most: int, clock: Clock = time.monotonic) -> None:
        self._most = most
        self._clock = clock
        self._times: deque[float] = deque()

    def allows_one_more(self) -> bool:
        """Counts this one, unless the last minute is already full."""
        if self.so_far() >= self._most:
            return False
        self._times.append(self._clock())
        return True

    def so_far(self) -> int:
        now = self._clock()
        while self._times and now - self._times[0] >= 60:
            self._times.popleft()
        return len(self._times)


class _Turns:
    """One connection's share of the server."""

    def __init__(self, clock: Clock) -> None:
        self.this_minute = PerMinute(REQUESTS_A_MINUTE, clock)
        self.running = 0

    def in_use(self) -> bool:
        return self.running > 0 or self.this_minute.so_far() > 0


class FairShare:
    """Gives every connection the same share.

    It runs after the token check, so a stranger never uses up anybody's turns. A connection is one
    person's yes to one assistant, and RPGLMS gives it a random id. Somebody with two gets two
    shares, because nothing in a token says they're the same person.
    """

    def __init__(self, app: ASGIApp, clock: Clock = time.monotonic) -> None:
        self._app = app
        self._clock = clock
        self._turns: dict[str | None, _Turns] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        user = scope.get("user")
        if not isinstance(user, AuthenticatedUser):  # The token check answers this one.
            return await self._app(scope, receive, send)
        turns = self._turns_of(user.access_token.subject)
        if turns.running >= REQUESTS_AT_ONCE or not turns.this_minute.allows_one_more():
            wait = JSONResponse(
                {"error": "That's a lot of requests. Try again in a minute."},
                status_code=429,
                headers={"Retry-After": "60"},
            )
            return await wait(scope, receive, send)
        turns.running += 1
        try:
            await self._app(scope, receive, send)
        finally:
            turns.running -= 1

    def _turns_of(self, connection: str | None) -> _Turns:
        if connection not in self._turns:
            # A good time to forget the ones who left.
            self._turns = {who: turns for who, turns in self._turns.items() if turns.in_use()}
            self._turns[connection] = _Turns(self._clock)
        return self._turns[connection]
