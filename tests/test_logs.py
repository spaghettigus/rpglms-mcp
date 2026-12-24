"""What a caller sent stays out of the log, whoever writes the line."""

import io
import logging
from collections.abc import Iterator

import pytest

from rpglms_mcp.logs import set_up_logs
from rpglms_mcp.rpglms import Counts
from spec.signin.target import standin_target

SAID = "Dana in period 3"


@pytest.fixture
def log() -> Iterator[io.StringIO]:
    """The log as the hosted server sets it up, after something else has set one up first."""
    root = logging.getLogger()
    before = root.handlers[:], root.level
    earlier, ours = io.StringIO(), io.StringIO()
    # Closing pytest's own handlers would break it, so they step aside first.
    root.handlers[:] = [logging.StreamHandler(earlier)]
    set_up_logs(ours)
    yield ours
    root.handlers[:], root.level = before
    assert earlier.getvalue() == ""


async def test_a_library_error_keeps_the_request_out_of_the_log(log: io.StringIO) -> None:
    """An extra argument makes the MCP library log an error that quotes it."""
    async with standin_target() as target:
        token = (await target.connect())["access_token"]
        target.http.headers.update(
            {
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {token}",
                "MCP-Protocol-Version": "2025-06-18",
            }
        )
        for method, params in (
            ("prompts/get", {"name": "draft_unit", "arguments": {"topics": "x", "y": SAID}}),
            ("prompts/get", {"name": SAID}),
            ("tools/call", {"name": SAID, "arguments": {}}),
        ):
            body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            await target.http.post(target.address, json=body)
        await target.http.post(target.address, json={}, headers={"Origin": f"https://{SAID}"})
        await target.call(token[:-4] + "AAAA")
    lines = log.getvalue()
    assert SAID not in lines
    assert token[:-4] not in lines
    assert "ERROR:mcp." in lines, "the error itself still shows"
    assert "WARNING:mcp.server.transport_security:a problem at transport_security:" in lines


def test_the_log_says_where_an_error_was_raised(log: io.StringIO) -> None:
    try:
        int("Dana in period 3")
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    logging.getLogger("rpglms_mcp").info("check kind=unit_guide")
    error, own = log.getvalue().splitlines()
    assert error.startswith("ERROR:uvicorn.error:a problem at test_logs:")
    assert error.endswith("(ValueError)")
    assert own == "INFO:rpglms_mcp:check kind=unit_guide"


def test_the_log_points_past_the_line_that_wrote_it(log: io.StringIO) -> None:
    try:
        Counts.model_validate_json("[")
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    assert "a problem at main:" in log.getvalue(), "inside the library that raised it"
