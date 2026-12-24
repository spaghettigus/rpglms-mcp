"""Real runs, kept as files, and played back with no key and no cost.

A recording holds what Claude was sent and what it said. Playing one puts those replies through
the real loop again: the sign-in, the MCP server, the checks and the limits all run now. A replay
fails if the loop would send Claude a request of another shape, so a change to the loop can't hide
behind an old file.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

from ed_eval.harness import (
    Fixture,
    FixtureExhausted,
    FixtureMismatch,
    Json,
    JsonObject,
    Mode,
    Recorder,
    Replayer,
    Turn,
)
from mcp.types import CallToolResult, ListToolsResult

from agent.claude import Ask, ClaudeFailed
from agent.loop import SYSTEM
from agent.tools import Draft, Server, Tools

FOLDER = Path(__file__).parent
LABEL = "claude"


class OldRecording(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"{name} was recorded with another prompt or another list of tools, so it no longer "
            "shows what this agent does. It has to be recorded again, which costs money: "
            "docs/agent.md says how."
        )


async def prompt_fingerprint(server: Server) -> str:
    """Changes when the system prompt or any tool's name, description or schema does."""
    tools = await Tools(server, Draft(), 30).definitions()
    said = json.dumps({"system": SYSTEM, "tools": tools}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(said.encode()).hexdigest()[:16]


def scrub(value: Json) -> Json:
    """A copy without thinking signatures or message ids. Neither means anything outside the
    conversation that made it."""
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if not isinstance(value, dict):
        return value
    clean = {key: scrub(item) for key, item in value.items()}
    if "signature" in clean and clean.get("type") == "thinking":
        clean["signature"] = "<signature>"
    if clean.get("type") == "redacted_thinking" and "data" in clean:
        clean["data"] = "<data>"
    if isinstance(clean.get("id"), str) and str(clean["id"]).startswith("msg_"):
        clean["id"] = "<message id>"
    return clean


def _shape(request: JsonObject) -> JsonObject:
    """What a replay compares. `max_tokens` follows from how long the server's messages are, and
    a reworded message shouldn't make a recording old."""
    return request | {"max_tokens": 0}


class Tape:
    """Wraps Claude, and keeps each request and reply."""

    def __init__(self, ask: Ask) -> None:
        self._recorder = Recorder(ask)

    def __call__(self, request: JsonObject) -> JsonObject:
        return self._recorder(LABEL, request)

    def save(self, file: Path, about: JsonObject) -> None:
        kept: Json = scrub(self._recorder.fixture.to_json())
        assert isinstance(kept, dict)
        text = json.dumps({"about": about} | kept, indent=1, ensure_ascii=False)
        file.write_text(text + "\n")


def play(file: Path) -> tuple[Ask, dict[str, Any]]:
    """Claude's part from a recording, and what the file says about itself."""
    read = json.loads(file.read_text())
    turns = Fixture.from_json(read).turns
    replies = Replayer(
        Fixture(tuple(Turn(t.label, _shape(t.request), t.response) for t in turns)),
        Mode.STRUCTURAL,
    )

    def ask(request: JsonObject) -> JsonObject:
        sent = scrub(request)
        assert isinstance(sent, dict)
        try:
            return replies(LABEL, _shape(sent))
        except FixtureExhausted:
            raise ClaudeFailed("The recording has no more replies. It ends here.") from None
        except FixtureMismatch as different:
            raise ClaudeFailed(
                f"This run went another way than {file.name} did, so the recording can't answer. "
                f"It has to be recorded again.\n{different.diff}"
            ) from None

    about: dict[str, Any] = read["about"]
    return ask, about


class Faulty:
    """A server whose check fails once, on the call a recording names. It's how a run shows what
    the agent does when RPGLMS drops a call, the same way each time."""

    def __init__(self, real: Server, failing_check: int) -> None:
        self._real = real
        self._failing = failing_check
        self._checks = 0

    async def list_tools(self) -> ListToolsResult:
        return await self._real.list_tools()

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        if name == "check_draft":
            self._checks += 1
            if self._checks == self._failing:
                raise ConnectionError("made to fail")
        return await self._real.call_tool(name, arguments)
