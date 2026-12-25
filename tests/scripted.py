"""A Claude whose replies are written by hand, and what else the agent's tests share.

The MCP server and the stand-in for RPGLMS are the real code, in memory. Only Claude is scripted.
"""

import copy
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from itertools import count
from pathlib import Path
from typing import Any

import httpx2
from ed_eval.harness import Json, JsonObject
from mcp import Client

from agent.loop import No, Note, Outcome, Review, Settings, Yes, run
from agent.tools import Server
from demo.standin import KEY, build_standin
from rpglms_mcp.rpglms import Rpglms
from rpglms_mcp.server import build_server

GOOD = """\
## Path 1: Solving equations
> How do you find a number you can't see?
### Node 1.1: Solve one-step equations.
#### Key Terms
- **Equation** — A statement that two amounts are equal.
#### Questions
**Q1.** (Multiple Choice) What value of x makes 2x + 5 = 11 true?
- **A.** x = 3
- **B.** x = 8
- **C.** x = 16
**Answer Key:** A. x = 3
"""
# The stand-in doesn't list this verb, so the check stops the import at line 3.
BAD = GOOD.replace("Solve one-step", "Simplify one-step")
QUESTION_LINE = 7
RIGHT = {"line": QUESTION_LINE, "relation": "solution", "given": "2x + 5 = 11"}

USAGE: JsonObject = {"input_tokens": 100, "output_tokens": 50}

type Reply = JsonObject | Callable[[JsonObject], JsonObject]

_ids = count(1)


def uses(*calls: tuple[str, dict[str, Any]], **more: Json) -> JsonObject:
    """A reply that calls tools."""
    # The harness has to send the thinking block back exactly as it came.
    content: list[Json] = [{"type": "thinking", "thinking": "", "signature": f"sig-{next(_ids)}"}]
    for name, given in calls:
        content.append(
            {"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name, "input": given}
        )
    reply: JsonObject = {"content": content, "stop_reason": "tool_use", "usage": USAGE}
    return reply | more


def says(text: str = "Here's the unit.", **more: Json) -> JsonObject:
    """A reply that calls nothing, which is how the model says it's done."""
    reply: JsonObject = {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    return reply | {"usage": USAGE} | more


class Scripted:
    """Gives its replies in order, and keeps each request it was sent."""

    def __init__(self, *replies: Reply) -> None:
        self._replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: JsonObject) -> JsonObject:
        self.requests.append(copy.deepcopy(request))
        assert self._replies, "the loop asked Claude for more than the script has"
        reply = self._replies.pop(0)
        return copy.deepcopy(reply(request) if callable(reply) else reply)

    @property
    def left(self) -> int:
        return len(self._replies)


class Forever:
    """Gives the same reply to every request."""

    def __init__(self, reply: Reply) -> None:
        self._reply = reply
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: JsonObject) -> JsonObject:
        self.requests.append(copy.deepcopy(request))
        return copy.deepcopy(self._reply(request) if callable(self._reply) else self._reply)


class Person:
    """Answers in order, and keeps what they were shown. With no answers left, nobody's there."""

    def __init__(self, *answers: Yes | No | Note) -> None:
        self._answers = list(answers)
        self.shown: list[Review] = []

    async def __call__(self, review: Review) -> Yes | No | Note | None:
        self.shown.append(review)
        return self._answers.pop(0) if self._answers else None


async def never_asked(review: Review) -> None:
    raise AssertionError("a person was asked about a draft that hadn't passed")


@asynccontextmanager
async def standin() -> AsyncIterator[Client]:
    """The real MCP server over the real protocol, with the stand-in behind it. Nobody is signed
    in, so it has no courses."""
    rpglms, _ = build_standin("http://standin", "http://demo/mcp")
    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=rpglms), base_url="http://standin"
        ) as http,
        Client(build_server(Rpglms(http, KEY))) as client,
    ):
        yield client


async def go(
    folder: Path,
    ask: Callable[[JsonObject], JsonObject],
    person: Any = never_asked,
    *,
    server: Server | None = None,
    request: str = "A unit on one-step equations for Algebra 1.",
    **settings: Any,
) -> Outcome:
    """One run in `folder`, which is where its `runs` and its `unit.md` would go."""

    async def with_server(server: Server) -> Outcome:
        return await run(
            request,
            ask=ask,
            server=server,
            person=person,
            out=folder / "unit.md",
            runs=folder / "runs",
            settings=Settings(**settings),
            say=lambda _: None,
        )

    if server is not None:
        return await with_server(server)
    async with standin() as client:
        return await with_server(client)


def files_in(folder: Path) -> set[str]:
    return {str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()}


# The way a run goes when nothing goes wrong: one failed check, one fix, and the math.
WHOLE_RUN = (
    uses(("get_format", {})),
    uses(("write_draft", {"text": BAD})),
    uses(("check_draft", {})),
    uses(("edit_draft", {"old": "Simplify one-step", "new": "Solve one-step"})),
    uses(("check_draft", {}), ("check_answer", RIGHT)),
    says(),
)
