"""The numbers, names and messages in the README and `docs` are the ones in the code."""

import ast
import json
import re
from pathlib import Path

from demo.signin import ACCESS_LASTS, ASK_AGAIN, AT_MOST, CODE_LASTS, TRADED_LASTS
from demo.standin import VERBS
from rpglms_mcp.__main__ import LIMITS, MAX_CALLERS
from rpglms_mcp.limits import REQUESTS_A_MINUTE, REQUESTS_AT_ONCE
from rpglms_mcp.rpglms import CALLS_A_MINUTE, MAX_DRAFT_CHARS
from rpglms_mcp.server import WHERE_TO_IMPORT

ROOT = Path(__file__).parent.parent
README, SECURITY, SETUP = (
    " ".join((ROOT / page).read_text().split())
    for page in ("README.md", "docs/security.md", "docs/setup.md")
)
SOURCE = ROOT / "src" / "rpglms_mcp"


def test_how_long_things_last() -> None:
    assert (ACCESS_LASTS, TRADED_LASTS, CODE_LASTS) == (600, 60, 60)
    assert "gets a token that lasts ten minutes" in README
    assert "one that lasts a minute and opens only the import routes" in README
    assert "It lasts a minute, works once" in SECURITY
    assert f"comes back after {ASK_AGAIN} seconds" in SECURITY
    assert f"used within {ASK_AGAIN} seconds" in README
    assert f"or {AT_MOST // 86400} days pass" in README


def test_how_much_one_connection_gets() -> None:
    at_once = f"Each connection gets {REQUESTS_AT_ONCE} requests at a time"
    a_minute = f"{REQUESTS_A_MINUTE} of the {CALLS_A_MINUTE} a minute that everybody shares"
    assert f"{at_once}, and {a_minute}" in SECURITY
    assert f"One copy takes {MAX_CALLERS} connections" in README


def test_the_stand_in_refuses_the_verbs_the_page_names() -> None:
    named = re.search(r'isn\'t on it, like "(\w+)" or "(\w+)"', README)
    assert named and not set(named.groups()) & set(VERBS)


def test_which_assistants_can_connect() -> None:
    listed = json.loads((ROOT / "spec" / "signin" / "clients.json").read_text())
    assert {client["name"] for client in listed} == {
        "Claude",
        "Claude Code",
        "ChatGPT",
        "Visual Studio Code",
    }
    assert "for Claude, Claude Code, ChatGPT and Visual Studio Code" in SECURITY
    assert "I keep a list of four" in README
    assert "Claude, Claude Code, ChatGPT and Visual Studio Code" in SETUP


def test_every_setting_is_explained() -> None:
    reads = r'(?:read_setting|read_address|environ\.get)\("([A-Z_]+)"'
    settings = set(re.findall(reads, (SOURCE / "__main__.py").read_text()))
    assert set(re.findall(r"\| `([A-Z_]+)` \|", SETUP)) == settings


def test_the_limits_on_the_setup_page() -> None:
    assert f"| Requests a minute | {REQUESTS_A_MINUTE} |" in SETUP
    assert f"| Requests at once | {REQUESTS_AT_ONCE} |" in SETUP
    assert f"| Calls to RPGLMS a minute | {CALLS_A_MINUTE} |" in SETUP
    assert f"| Calls to RPGLMS at once | {LIMITS.max_connections} |" in SETUP
    assert f"| Connections | {MAX_CALLERS} |" in SETUP
    a_minute, at_once = (
        f"more than {REQUESTS_A_MINUTE} in a minute",
        f"more than {REQUESTS_AT_ONCE} at once",
    )
    assert f"{a_minute}, or {at_once}" in SETUP
    assert f"All {MAX_CALLERS} connections are taken" in SETUP
    assert f"| Length of a draft | {MAX_DRAFT_CHARS:,} characters |" in SETUP


def test_the_messages_it_explains_are_ones_the_server_gives() -> None:
    said = " ".join(
        node.value
        for file in SOURCE.glob("*.py")
        for node in ast.walk(ast.parse(file.read_text()))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )
    for message in (
        " isn't set",
        " has to be written as ",
        " has to start with https://",
        "ADDRESS has to be a whole address",
        "That's a lot of requests",
        "RPGLMS can't be reached to check who's asking",
        "This connection to RPGLMS has ended",
        "This connection isn't allowed to see courses",
        "This teacher has no course with that id",
        "RPGLMS is busy",
        "Too many drafts are being checked right now",
        "RPGLMS couldn't be reached",
        "RPGLMS couldn't answer (status ",
    ):
        assert message in SETUP
        assert message in said


def test_where_a_draft_goes() -> None:
    for place in WHERE_TO_IMPORT.values():
        _, _, taps = place.partition("in Map, ")
        assert taps in SETUP


def test_the_links_between_the_pages_work() -> None:
    for page in (
        "README.md",
        "docs/security.md",
        "docs/setup.md",
        "docs/agent.md",
        "study/README.md",
    ):
        text = (ROOT / page).read_text()
        for path, anchor in re.findall(r"\]\((?!https?:)([^)#]*)(?:#([^)]*))?\)", text):
            target = (ROOT / page).parent / path if path else ROOT / page
            assert target.exists(), f"{page}: {path}"
            if anchor:
                titles = re.findall(r"^#+ (.+)$", target.read_text(), re.MULTILINE)
                slugs = {re.sub(r"[^\w\- ]", "", t.lower()).replace(" ", "-") for t in titles}
                assert anchor in slugs, f"{page}: #{anchor}"
