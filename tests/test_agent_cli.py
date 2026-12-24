"""The agent from the command line: the sign-in, the person's answer, and recordings."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic
import pytest
from ed_eval.math_verify import ClaimStatus, Reason

import agent.__main__ as cli
import agent.recordings as recordings
from agent import tools
from agent.__main__ import answer_from, screen, start
from agent.claude import NO_SIGN_IN, ClaudeFailed, ask_claude
from agent.loop import EXIT_CODES, SYSTEM, No, Note, Review, Stop, Yes
from agent.tools import Draft, Math
from demo import standin
from tests.scripted import BAD, GOOD, RIGHT, WHOLE_RUN, Scripted, says, uses

REQUEST = "A unit on one-step equations for Algebra 1, for my rivers course."
FOR_A_COURSE = (
    uses(("get_format", {}), ("list_courses", {})),
    uses(("write_draft", {"text": BAD})),
    uses(("check_draft", {"course_id": "c-rivers"})),
    uses(("edit_draft", {"old": "Simplify one-step", "new": "Solve one-step"})),
    uses(("check_draft", {}), ("check_answer", RIGHT)),
    says("It's ready.", id="msg_01abc"),
)


def typing(*lines: str) -> Callable[[str], str]:
    """A keyboard. After its last line, whoever was typing has gone."""
    left = list(lines)

    def read(prompt: str) -> str:
        if not left:
            raise EOFError
        return left.pop(0)

    return read


def places(folder: Path) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    return ["--runs", str(folder / "runs"), "--out", str(folder / "unit.md")]


async def test_a_whole_run_with_the_sign_in_and_nobody_to_say_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = Scripted(*FOR_A_COURSE)
    code = await start([REQUEST, *places(tmp_path)], ask=claude)
    assert code == EXIT_CODES[Stop.WAITING] and claude.left == 0
    printed = capsys.readouterr().out
    assert "Signing in to the stand-in for RPGLMS as Sam Rivera, a made-up teacher." in printed
    assert 'passed the stand-in\'s check for your course "Rivers and Deltas"' in printed
    assert "The math check found all 1 answer keys right." in printed
    assert "Stopped: waiting." in printed and "6 calls to Claude, $" in printed
    assert not (tmp_path / "unit.md").exists()
    courses = claude.requests[1]["messages"][-1]["content"][1]["content"]
    assert [course["id"] for course in json.loads(courses)] == ["c-rivers", "c-water"]


async def test_a_yes_at_the_keyboard_writes_the_file(tmp_path: Path) -> None:
    code = await start([REQUEST, *places(tmp_path)], ask=Scripted(*WHOLE_RUN), read=typing("", "y"))
    assert code == 0 and (tmp_path / "unit.md").read_text() == GOOD


async def test_a_no_and_a_note_at_the_keyboard(tmp_path: Path) -> None:
    claude = Scripted(*WHOLE_RUN, says("Looked again."))
    code = await start([REQUEST, *places(tmp_path)], ask=claude, read=typing("More practice", "NO"))
    assert code == EXIT_CODES[Stop.DECLINED]
    assert (
        "They wrote this note:\n\nMore practice" in claude.requests[-1]["messages"][-1]["content"]
    )


def test_only_yes_means_yes() -> None:
    assert [answer_from(typed) for typed in ("yes", " Y ", "no", "N", "", "  ")] == [
        Yes(),
        Yes(),
        No(),
        No(),
        None,
        None,
    ]
    for typed in ("yes please", "ok", "yeah", "sure", "yes.", "y!"):
        assert answer_from(typed) == Note(typed), "anything else goes back as a note"


def test_no_setting_says_yes_for_you() -> None:
    options = {option for action in cli.arguments()._actions for option in action.option_strings}
    assert options == {
        "-h",
        "--help",
        "--notes",
        "--out",
        "--model",
        "--effort",
        "--max-steps",
        "--max-cost",
        "--runs",
        "--play",
        "--record",
        "--fail-check",
    }


async def test_a_file_already_at_out_stops_it_before_it_spends(tmp_path: Path) -> None:
    (tmp_path / "unit.md").write_text("mine")
    claude = Scripted()
    assert await start([REQUEST, *places(tmp_path)], ask=claude) == cli.USAGE_ERROR
    assert claude.requests == [] and (tmp_path / "unit.md").read_text() == "mine"
    assert not (tmp_path / "runs").exists()


async def test_a_model_with_no_price_stops_it_before_it_spends(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await start([REQUEST, "--model", "claude-next", *places(tmp_path)], ask=Scripted())
    assert code == cli.USAGE_ERROR
    assert "no prices here for claude-next" in capsys.readouterr().out


@pytest.fixture
def no_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A computer where nobody has signed in to Claude. A dead address stands in for Claude."""
    for name in list(os.environ):
        if name.startswith(("ANTHROPIC_", "CLAUDE_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home" / ".config"))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")


async def test_no_sign_in_for_claude_stops_it_before_it_starts(
    tmp_path: Path, no_sign_in: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await start([REQUEST, *places(tmp_path)]) == cli.USAGE_ERROR
    assert NO_SIGN_IN in capsys.readouterr().out
    assert not (tmp_path / "runs").exists()


async def test_claude_out_of_reach_stops_it_before_it_starts(
    tmp_path: Path,
    no_sign_in: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    assert await start([REQUEST, *places(tmp_path)]) == cli.USAGE_ERROR
    assert "Claude couldn't be reached." in capsys.readouterr().out
    assert not (tmp_path / "runs").exists()


async def test_a_folder_for_out_that_isnt_there_stops_it_before_it_spends(tmp_path: Path) -> None:
    claude = Scripted()
    code = await start(
        [REQUEST, "--runs", str(tmp_path / "runs"), "--out", str(tmp_path / "no" / "unit.md")],
        ask=claude,
    )
    assert code == cli.USAGE_ERROR and claude.requests == [] and not (tmp_path / "runs").exists()


@pytest.mark.parametrize("cap", ["inf", "nan", "-1", "lots"])
async def test_a_cap_that_isnt_an_amount_is_turned_down(tmp_path: Path, cap: str) -> None:
    with pytest.raises(SystemExit) as stopped:
        await start([REQUEST, "--max-cost", cap, *places(tmp_path)], ask=Scripted())
    assert stopped.value.code == cli.USAGE_ERROR and not (tmp_path / "runs").exists()


def test_a_reply_that_breaks_in_a_way_nobody_planned_for_is_a_failed_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Client:
        def __init__(self, **settings: Any) -> None:
            self.models = self.messages = self

        def retrieve(self, model: str) -> None:
            pass

        def stream(self, **request: Any) -> None:
            raise AssertionError("the stream ended before a message began")

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    with pytest.raises(ClaudeFailed, match="AssertionError"):
        ask_claude("claude-opus-5-6")({"model": "claude-opus-5-6"})


def test_the_screen_shows_control_characters_as_text() -> None:
    hidden = "\x1b[2J\x1b[H"
    review = Review(
        GOOD + hidden + "A.\n",
        f"Done.{hidden}\u202eA fake draft.\x07",
        (f"line 2: odd{hidden}",),
        (),
        f"Rivers{hidden}",
        0.1,
        Path("unit.md"),
    )
    shown = screen(review)
    assert "\x1b" not in shown and "\u202e" not in shown and "\x07" not in shown
    assert shown.count("\\x1b[2J\\x1b[H") == 4 and "\\u202eA fake draft.\\x07" in shown
    assert GOOD.rstrip() in shown, "an ordinary draft is shown as it is"


def test_a_failed_call_is_never_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[dict[str, Any]] = []
    looked_up: list[str] = []

    class Client:
        def __init__(self, **settings: Any) -> None:
            made.append(settings)
            self.models = self

        def retrieve(self, model: str) -> None:
            looked_up.append(model)

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    ask_claude("claude-opus-5-6")
    assert made == [{"max_retries": 0}] and looked_up == ["claude-opus-5-6"]


def test_the_screen_says_which_check_the_draft_passed() -> None:
    review = Review(GOOD, "", (), (), "Rivers and Deltas", 0.1, Path("unit.md"))
    with_standin, with_rpglms = screen(review), screen(review, standin=False)
    assert 'passed the stand-in\'s check for your course "Rivers and Deltas"' in with_standin
    assert "RPGLMS itself may still refuse it" in with_standin
    assert "passed RPGLMS's import check" not in with_standin
    assert 'passed RPGLMS\'s import check for your course "Rivers and Deltas"' in with_rpglms
    assert "stand-in" not in with_rpglms


async def test_notes_from_a_file_go_in_the_request(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("Start with balance scales.")
    claude = Scripted(says(), says())
    await start([REQUEST, "--notes", str(tmp_path / "notes.txt"), *places(tmp_path)], ask=claude)
    assert claude.requests[0]["messages"][0]["content"] == (
        f"{REQUEST}\n\nMy notes:\nStart with balance scales."
    )


def test_what_the_person_is_shown() -> None:
    draft = Draft(text=GOOD + GOOD.replace("11 true", "13 true") + GOOD.replace("Q1", "Q9"))
    lines = [answer.line for answer in draft.answers()]
    asked = draft.answers()
    choices = ("x = 3", "x = 8", "x = 16")
    draft.math[(asked[0].stem, choices, 0)] = Math(
        ClaimStatus.VERIFIED, None, "solution", "2x + 5 = 11"
    )
    draft.math[(asked[1].stem, choices, 0)] = Math(
        ClaimStatus.SKIPPED, Reason.KEY_SKIPPED, "value", "2x"
    )
    shown = screen(
        Review(
            draft=draft.text or "",
            said="Three questions.",
            warnings=("line 5: The term is long.",),
            answers=tuple(draft.answers()),
            course=None,
            spent=0.3149,
            out=Path("unit.md"),
        )
    )
    assert draft.text and draft.text.rstrip() in shown
    assert "The agent says: Three questions." in shown
    assert (
        "Warnings from the check (1). None stops the import:\n  - line 5: The term is long."
        in shown
    )
    # The same question twice is the same question, so one check covers both.
    assert "The math check found 2 of 3 answer keys right. It didn't check the rest:" in shown
    assert (
        f"  - The math check can't read the problem or its marked answer: line {lines[1]}\n"
        in shown
    )
    assert "This run has cost $0.31 so far." in shown and "A yes writes unit.md." in shown


# Recordings.


@pytest.fixture
def recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where `--play` looks, for the length of a test."""
    monkeypatch.setattr(cli, "FOLDER", tmp_path)
    return tmp_path / "made.json"


async def record(file: Path, into: Path, *more: str) -> None:
    code = await start(
        [REQUEST, "--record", str(file), *more, *places(into)], ask=Scripted(*FOR_A_COURSE)
    )
    assert code == EXIT_CODES[Stop.WAITING]


async def test_a_recording_plays_back_through_the_real_loop(
    tmp_path: Path, recorded: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    await record(recorded, tmp_path / "first")
    kept = json.loads(recorded.read_text())
    assert kept["about"] | {"recorded": "", "prompt": "", "spent": 0} == {
        "recorded": "",
        "request": REQUEST,
        "model": "claude-opus-5-6",
        "effort": "medium",
        "max_steps": 12,
        "max_cost": 1.0,
        "failing_check": None,
        "prompt": "",
        "stop": "waiting",
        "calls": 6,
        "spent": 0,
    }
    assert len(kept["turns"]) == 6
    assert "sig-" not in recorded.read_text() and "msg_01abc" not in recorded.read_text()
    assert recorded.read_text().count("<signature>") > 5

    capsys.readouterr()
    code = await start(["--play", "made", *places(tmp_path / "again")], read=typing("yes"))
    assert code == 0
    assert (tmp_path / "again" / "unit.md").read_text() == GOOD
    printed = capsys.readouterr().out
    assert "Playing a run recorded on" in printed and "Playing it back costs nothing." in printed


async def test_a_reworded_message_from_the_server_doesnt_make_a_recording_old(
    tmp_path: Path, recorded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await record(recorded, tmp_path / "first")
    monkeypatch.setattr(standin, "SWAPS", {"Simplify": "Explain, or another verb that fits"})
    assert await start(["--play", "made", *places(tmp_path / "again")]) == EXIT_CODES[Stop.WAITING]


async def test_a_changed_prompt_or_tool_makes_a_recording_old(
    tmp_path: Path,
    recorded: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await record(recorded, tmp_path / "first")
    monkeypatch.setattr("agent.recordings.SYSTEM", SYSTEM + " Be brief.")
    assert await start(["--play", "made", *places(tmp_path / "again")]) == cli.USAGE_ERROR
    assert "recorded with another prompt or another list of tools" in capsys.readouterr().out
    assert not (tmp_path / "again" / "runs").exists()

    monkeypatch.undo()
    monkeypatch.setattr(cli, "FOLDER", tmp_path)
    reworded = tools.OURS[0] | {"description": "New."}
    monkeypatch.setattr(tools, "OURS", [reworded, *tools.OURS[1:]])
    assert await start(["--play", "made", *places(tmp_path / "again")]) == cli.USAGE_ERROR


async def test_a_run_that_goes_another_way_cant_use_the_recording(
    tmp_path: Path, recorded: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    await record(recorded, tmp_path / "first")
    kept = json.loads(recorded.read_text())
    kept["about"]["failing_check"] = 1  # The first check now fails, and it didn't when recorded.
    recorded.write_text(json.dumps(kept))
    code = await start(["--play", "made", *places(tmp_path / "again")])
    assert code == EXIT_CODES[Stop.MODEL_ERROR]
    assert "went another way than made.json did" in capsys.readouterr().out


async def test_a_recording_keeps_the_fault_it_was_made_with(tmp_path: Path, recorded: Path) -> None:
    claude = Scripted(
        uses(("write_draft", {"text": GOOD})),
        uses(("check_draft", {})),
        uses(("check_draft", {})),
        says(),
    )
    made = ["--record", str(recorded), "--fail-check", "1"]
    assert await start([REQUEST, *made, *places(tmp_path / "first")], ask=claude) == 11
    failed = claude.requests[2]["messages"][-1]["content"][0]
    assert failed["is_error"] and "did nothing" in failed["content"]
    assert json.loads(recorded.read_text())["about"]["failing_check"] == 1
    assert await start(["--play", "made", *places(tmp_path / "again")]) == EXIT_CODES[Stop.WAITING]


async def test_a_recording_cant_answer_a_note(
    tmp_path: Path, recorded: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    await record(recorded, tmp_path / "first")
    code = await start(["--play", "made", *places(tmp_path / "again")], read=typing("harder", "n"))
    assert code == EXIT_CODES[Stop.DECLINED]
    assert "A recording can't answer a note" in capsys.readouterr().out


async def test_a_recording_that_isnt_there(capsys: pytest.CaptureFixture[str]) -> None:
    assert await start(["--play", "nothing-by-this-name"]) == cli.USAGE_ERROR
    assert "There's no recording named nothing-by-this-name." in capsys.readouterr().out


def test_scrubbing_leaves_the_rest_alone() -> None:
    reply: Any = {
        "id": "msg_1",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "abc"},
            {"type": "redacted_thinking", "data": "xyz"},
            {"type": "tool_use", "id": "toolu_1", "name": "x", "input": {"signature": "kept"}},
        ],
    }
    assert recordings.scrub(reply) == {
        "id": "<message id>",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "<signature>"},
            {"type": "redacted_thinking", "data": "<data>"},
            {"type": "tool_use", "id": "toolu_1", "name": "x", "input": {"signature": "kept"}},
        ],
    }
