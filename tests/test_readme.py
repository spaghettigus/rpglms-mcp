"""The numbers and names in the README's Security section are the ones in the code."""

import json
from pathlib import Path

from demo.signin import ACCESS_LASTS, ASK_AGAIN, AT_MOST, CODE_LASTS, TRADED_LASTS
from rpglms_mcp.__main__ import MAX_CALLERS
from rpglms_mcp.limits import REQUESTS_A_MINUTE, REQUESTS_AT_ONCE
from rpglms_mcp.rpglms import CALLS_A_MINUTE

ROOT = Path(__file__).parent.parent
README = " ".join((ROOT / "README.md").read_text().split())


def test_how_long_things_last() -> None:
    assert (ACCESS_LASTS, TRADED_LASTS, CODE_LASTS) == (600, 60, 60)
    assert "gets a token that lasts ten minutes" in README
    assert "one that lasts a minute and opens only the import routes" in README
    assert "It lasts a minute, works once" in README
    assert f"comes back after {ASK_AGAIN} seconds" in README
    assert f"used within {ASK_AGAIN} seconds" in README
    assert f"or {AT_MOST // 86400} days pass" in README


def test_how_much_one_connection_gets() -> None:
    at_once = f"Each connection gets {REQUESTS_AT_ONCE} requests at a time"
    a_minute = f"{REQUESTS_A_MINUTE} of the {CALLS_A_MINUTE} a minute that everybody shares"
    assert f"{at_once}, and {a_minute}" in README
    assert f"One copy takes {MAX_CALLERS} connections" in README


def test_which_assistants_can_connect() -> None:
    listed = json.loads((ROOT / "spec" / "signin" / "clients.json").read_text())
    assert {client["name"] for client in listed} == {
        "Claude",
        "Claude Code",
        "ChatGPT",
        "Visual Studio Code",
    }
    assert "for Claude, Claude Code, ChatGPT and Visual Studio Code" in README
    assert "I keep a list of four" in README
