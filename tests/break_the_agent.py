"""Takes one rule out of the agent at a time, and checks that a test fails for each.

`just break-agent` runs it. It changes a file, runs the agent's tests, and puts the file back, so
don't edit `agent/` while it runs.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
LOOP, TOOLS, COST = "agent/loop.py", "agent/tools.py", "agent/cost.py"
CLAUDE, MAIN = "agent/claude.py", "agent/__main__.py"

# What breaks, the file, the line as it is, and the line without its rule.
BREAKS = [
    (
        "Tools run on a reply that was cut off",
        LOOP,
        'case "tool_use":',
        'case "tool_use" | "max_tokens":',
    ),
    (
        "Nobody looks at whether the draft passed",
        LOOP,
        "missing = draft.not_ready()",
        "missing: list[str] = []",
    ),
    ("The model is told more than once", LOOP, "if missing and told:", "if missing and False:"),
    (
        "One call past the limit on calls",
        LOOP,
        "if len(steps) >= settings.max_steps:",
        "if len(steps) >= settings.max_steps + 1:",
    ),
    (
        "A call is made with no room left under the cap",
        LOOP,
        "if room < LEAST_USEFUL_TOKENS:",
        "if room < -(10**9):",
    ),
    (
        "A call's output isn't shrunk to fit the cap",
        LOOP,
        'sent["max_tokens"] = room',
        'sent["max_tokens"] = 16_000',
    ),
    (
        "More input than the ceiling is let through",
        LOOP,
        "if input_tokens(usage) > most_input_tokens(sent):",
        "if False:",
    ),
    (
        "A call that died is counted as free",
        LOOP,
        'step["cost"] = round(budget.charge_the_most(sent), 6)\n'
        '            return Stop.MODEL_ERROR, f"{error} {_DIED}", None',
        'step["cost"] = 0.0\n            return Stop.MODEL_ERROR, f"{error} {_DIED}", None',
    ),
    ("A yes with no person", LOOP, "match await person(review):", "match Yes():"),
    (
        "A server call that works doesn't clear the failures before it",
        LOOP,
        "failures = failures + 1 if result.server_failed else 0",
        "failures = failures + 1",
    ),
    ("The server can fail forever", LOOP, "if failures >= FAILURES_IN_A_ROW:", "if False:"),
    (
        "Thinking blocks are dropped from the history",
        LOOP,
        'messages.append({"role": "assistant", "content": said})',
        'messages.append({"role": "assistant", "content": said[1:]})',
    ),
    ("A yes writes over a file", LOOP, 'out.open("x")', 'out.open("w")'),
    ("A refusal isn't its own stop", LOOP, 'case "refusal":', 'case "refusal_":'),
    (
        "A check takes any course id",
        TOOLS,
        "isinstance(course_id, str) and course_id in draft.courses",
        "isinstance(course_id, str)",
    ),
    (
        "A later check can leave the course out",
        TOOLS,
        "course = draft.course or (course_id if isinstance(course_id, str) else None)",
        "course = course_id if isinstance(course_id, str) else None",
    ),
    (
        "A check can move to another course",
        TOOLS,
        "if draft.course is not None and course_id not in (None, draft.course):",
        "if False:",
    ),
    (
        "A pass outlives a change to the draft",
        TOOLS,
        "elif self.checked.text != self.text:",
        "elif False:",
    ),
    ("A failed check counts as a pass", TOOLS, "elif not self.checked.ready:", "elif False:"),
    (
        "A rejected answer reaches the person",
        TOOLS,
        "if answer.math and answer.math.status is ClaimStatus.REJECTED",
        "if False",
    ),
    ("A check that says nothing clears a rejection", TOOLS, "stands = (", "stands = False and ("),
    (
        "A math check needn't be in the question's words",
        TOOLS,
        "stem=question.stem",
        "stem=None",
    ),
    ("An edit may change several places", TOOLS, "if times > 1:", "if False:"),
    (
        "The server gets forever to answer",
        TOOLS,
        "with anyio.fail_after(self._seconds):",
        "with anyio.fail_after(None):",
    ),
    (
        "Input is priced at the cheapest rate",
        COST,
        "input_at_most = most_input_tokens(request) * self.price.dearest_input / 1e6",
        "input_at_most = most_input_tokens(request) * self.price.cache_read / 1e6",
    ),
    (
        "A run starts with no sign-in for Claude",
        CLAUDE,
        "        client.models.retrieve(model)\n",
        "        pass\n",
    ),
    (
        "A failed call is tried again",
        CLAUDE,
        "anthropic.Anthropic(max_retries=0)",
        "anthropic.Anthropic()",
    ),
    (
        "The screen says RPGLMS passed what the stand-in passed",
        MAIN,
        "        if standin\n",
        "        if False\n",
    ),
    (
        "The screen prints codes that can clear it",
        MAIN,
        '        hides = unicodedata.category(char) == "Cc" or ord(char) in _TURNS_TEXT_AROUND\n',
        "        hides = False\n",
    ),
    (
        "A yes that wrote nothing counts as approved",
        LOOP,
        "    except FileExistsError:\n        return (\n            Stop.NOT_WRITTEN,",
        "    except FileExistsError:\n        return (\n            Stop.APPROVED,",
    ),
    (
        "A reply is charged before anybody looks at it",
        LOOP,
        "            if not isinstance(usage, dict) or not isinstance(said, list):\n",
        "            budget.charge(usage)\n            if not isinstance(said, list):\n",
    ),
    (
        "A cap of any size, or none, is taken",
        COST,
        "if not (math.isfinite(cap) and cap >= 0):",
        "if False:",
    ),
    (
        "A model with no price runs",
        COST,
        "if model not in PRICES:\n            raise UnknownModel(model)",
        "if False:\n            raise UnknownModel(model)",
    ),
]
TESTS = [
    sys.executable,
    "-m",
    "pytest",
    "-q",
    "-x",
    "-p",
    "no:cacheprovider",
]
# The tests that hold each file's rules. The command line's are slower, so they run only for it.
HELD_BY = {CLAUDE: "tests/test_agent_cli.py", MAIN: "tests/test_agent_cli.py"}


def failing_test(*files: str, seconds: int = 120) -> str | None:
    """The first test in `files` that fails, or None when they all pass."""
    try:
        ran = subprocess.run(
            [*TESTS, *files], cwd=ROOT, capture_output=True, text=True, timeout=seconds
        )
    except subprocess.TimeoutExpired:
        return "a test that never finished"
    if ran.returncode == 0:
        return None
    failed = [line for line in ran.stdout.splitlines() if line.startswith("FAILED ")]
    return failed[0].split("::")[1].split("[")[0] if failed else "the tests didn't run"


def main() -> int:
    if failing_test("tests/test_agent.py", *set(HELD_BY.values())) is not None:
        print("The tests fail before anything is broken, so this can't say anything.")
        return 1
    green = 0
    for what, file, rule, broken in BREAKS:
        path = ROOT / file
        whole = path.read_text()
        if whole.count(rule) != 1:
            print(f"CAN'T BREAK  {what}: its line isn't in {file} once")
            green += 1
            continue
        path.write_text(whole.replace(rule, broken))
        try:
            failed = failing_test(HELD_BY.get(file, "tests/test_agent.py"))
        finally:
            path.write_text(whole)
        print(f"{'STILL GREEN' if failed is None else 'red'}  {what}: {failed or 'no test fails'}")
        green += failed is None
    print(f"\n{len(BREAKS) - green} of {len(BREAKS)} turned a test red.")
    return 1 if green else 0


if __name__ == "__main__":
    sys.exit(main())
