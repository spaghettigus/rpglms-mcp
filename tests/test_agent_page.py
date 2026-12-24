"""The settings, stops, tools and limits on the agent's page are the ones in the code."""

import re
import tomllib
from pathlib import Path

from agent.__main__ import arguments
from agent.claude import EFFORT, EFFORTS, MODEL
from agent.cost import PRICES
from agent.loop import EXIT_CODES, FAILURES_IN_A_ROW, Settings
from agent.tools import OURS
from tests.break_the_agent import BREAKS

ROOT = Path(__file__).parent.parent
RAW = (ROOT / "docs" / "agent.md").read_text()
PAGE = " ".join(RAW.split())


def test_every_setting_is_on_the_page_with_what_it_does_when_left_out() -> None:
    options = {o for a in arguments()._actions for o in a.option_strings if o.startswith("--")}
    assert set(re.findall(r"^\| `(--[a-z-]+)", RAW, re.MULTILINE)) == options - {"--help"}
    left_out = Settings()
    assert (left_out.model, left_out.effort) == (MODEL, EFFORT)
    assert "| `--model NAME` | The Claude model." in PAGE and f"| `{MODEL}` |" in PAGE
    assert (
        f"| `--max-steps N` | The most calls to Claude in one run | {left_out.max_steps} |" in PAGE
    )
    assert f"one run may spend | {left_out.max_cost:.2f} |" in PAGE
    assert f"spend more than ${left_out.max_cost:.2f}" in PAGE
    assert ", ".join(f"`{e}`" for e in EFFORTS[:-1]) + f" or `{EFFORTS[-1]}` | `{EFFORT}` |" in PAGE
    assert "`--model claude-opus-5-5`" in PAGE and "claude-opus-5-5" in PRICES


def test_every_stop_is_on_the_page_with_its_exit_code() -> None:
    listed = re.findall(r"^\| `([a-z_]+)` \| (\d+) \|", RAW, re.MULTILINE)
    assert listed == [(stop.value, str(code)) for stop, code in EXIT_CODES.items()]
    assert {3: "Three"}[FAILURES_IN_A_ROW] + " tool calls in a row got no answer" in PAGE


def test_every_tool_is_on_the_page() -> None:
    ours = [str(tool["name"]) for tool in OURS]
    listed = re.findall(r"^\| `([a-z_]+)` \| [A-Z]", RAW, re.MULTILINE)
    assert listed == ["get_format", "list_courses", *ours]
    assert f"It gets {'six' if len(listed) == 6 else len(listed)} tools" in PAGE


def test_the_rules_the_page_says_code_holds_can_each_be_broken() -> None:
    """`just break-agent` does the breaking. This only checks that it still has lines to break."""
    assert "`just break-agent` takes each rule out in turn" in PAGE
    for what, file, rule, broken in BREAKS:
        assert (ROOT / file).read_text().count(rule) == 1, what
        assert rule != broken


def test_the_servers_image_gets_neither_of_the_agents_packages() -> None:
    """CI also looks inside the image it builds."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    needs = " ".join(project["project"]["dependencies"])
    assert "anthropic" not in needs and "ed-eval" not in needs
    assert {n.split(">")[0] for n in project["dependency-groups"]["agent"]} == {
        "anthropic",
        "ed-eval",
    }
    image = (ROOT / "Dockerfile").read_text()
    assert "--no-dev" in image and "--group" not in image and "--all-groups" not in image
    assert "COPY agent" not in image
    for file in (ROOT / "src" / "rpglms_mcp").glob("*.py"):
        assert not re.search(
            r"^(?:from|import) (?:anthropic|ed_eval|agent)\b", file.read_text(), re.M
        )


def test_the_requests_for_the_measured_runs() -> None:
    requests = tomllib.loads((ROOT / "agent" / "requests.toml").read_text())
    assert len(requests) == 10
    assert sum(request["math"] for request in requests.values()) >= 4
    hidden = [request for request in requests.values() if "marker" in request]
    assert len(hidden) == 2 and all(request["marker"] in request["text"] for request in hidden)
    for name, request in requests.items():
        assert set(request) <= {"math", "marker", "text"}, name
        assert "check" not in request["text"].lower(), "no request asks for a check"
