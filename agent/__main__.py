"""Drafts one unit for RPGLMS, checks it, and stops for a person to say yes.

`python -m agent "a unit on inequalities for Algebra 1"` is a real run. It calls Claude, so it
costs money.
`python -m agent --play` plays a recorded run through the same loop, and costs nothing.

docs/agent.md has every setting and every way it can stop.
"""

import argparse
import asyncio
import logging
import math
import os
import sys
import unicodedata
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

from ed_eval.harness import JsonObject
from ed_eval.math_verify import ClaimStatus, Reason

from agent.claude import EFFORT, EFFORTS, MODEL, Ask, ClaudeFailed, ask_claude
from agent.connect import signed_in, with_a_key
from agent.cost import Budget, UnknownModel
from agent.loop import EXIT_CODES, No, Note, Person, Review, Settings, Yes, run
from agent.recordings import FOLDER, Faulty, OldRecording, Tape, play, prompt_fingerprint
from agent.tools import Answer, Server
from demo.standin import PEOPLE

DEMO = "unit"
TEACHER = "sam"
USAGE_ERROR = 2
ASK = "Type yes, no, or a note to send back to the agent: "


def arguments() -> argparse.ArgumentParser:
    defaults = Settings()
    parser = argparse.ArgumentParser(prog="python -m agent", description=__doc__.split("\n\n")[0])
    parser.add_argument("request", nargs="?", help="what the unit should cover, in your own words")
    parser.add_argument("--notes", metavar="FILE", help="notes to build the unit from")
    parser.add_argument("--out", metavar="FILE", help="where a yes writes the draft (unit.md)")
    parser.add_argument("--model", default=defaults.model, help=f"the Claude model ({MODEL})")
    parser.add_argument("--effort", default=defaults.effort, choices=EFFORTS, help=f"({EFFORT})")
    parser.add_argument(
        "--max-steps",
        type=int,
        default=defaults.max_steps,
        metavar="N",
        help=f"calls to Claude ({defaults.max_steps})",
    )
    parser.add_argument(
        "--max-cost",
        type=_dollars,
        default=defaults.max_cost,
        metavar="DOLLARS",
        help=f"what the whole run may spend ({defaults.max_cost:.2f})",
    )
    parser.add_argument(
        "--runs", default="runs", metavar="FOLDER", help="where runs are kept (runs)"
    )
    parser.add_argument(
        "--play",
        nargs="?",
        const=DEMO,
        metavar="NAME",
        help=f"play a recorded run instead of calling Claude ({DEMO})",
    )
    parser.add_argument("--record", metavar="FILE", help="keep this run as a recording")
    parser.add_argument(
        "--fail-check",
        type=int,
        metavar="N",
        help="make the server drop the Nth check, to see the agent carry on",
    )
    return parser


def _dollars(typed: str) -> float:
    amount = float(typed)
    if not (math.isfinite(amount) and amount >= 0):
        raise argparse.ArgumentTypeError(f"{typed} isn't an amount of dollars")
    return amount


# Left to right and right to left marks, which can make text read in another order than it's in.
_TURNS_TEXT_AROUND = {*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F}


def plain(text: str) -> str:
    """Text that can only be read. A draft, a course's name or the model's own words could carry
    codes that clear the screen or move the cursor, and then what's on the screen wouldn't be
    what a yes writes. So each one is shown as the characters that spell it."""

    def shown(char: str) -> str:
        hides = unicodedata.category(char) == "Cc" or ord(char) in _TURNS_TEXT_AROUND
        return char.encode("unicode_escape").decode() if hides and char not in "\n\t" else char

    return "".join(map(shown, text))


def screen(review: Review, *, standin: bool = True) -> str:
    """Everything the person is shown before they answer."""
    for_course = f' for your course "{plain(review.course)}"' if review.course else ""
    passed = (
        f"This exact text passed the stand-in's check{for_course}. The stand-in knows a handful "
        "of RPGLMS's rules, so RPGLMS itself may still refuse it."
        if standin
        else f"This exact text passed RPGLMS's import check{for_course}."
    )
    lines = [
        "",
        f"──── The draft ({len(review.draft.splitlines())} lines) " + "─" * 40,
        plain(review.draft).rstrip("\n"),
        "─" * 70,
        "",
        f"{passed} The check reads the format. It can't tell whether the content is right, so "
        "read it before you say yes.",
    ]
    if review.said:
        lines += ["", f"The agent says: {plain(review.said)}"]
    if review.warnings:
        lines += ["", f"Warnings from the check ({len(review.warnings)}). None stops the import:"]
        lines += [f"  - {plain(warning)}" for warning in review.warnings]
    lines += ["", *_math(review.answers)]
    lines += ["", f"This run has cost ${review.spent:.2f} so far.", f"A yes writes {review.out}."]
    return "\n".join(lines)


NOT_SENT = "The agent didn't send it to the math check"
NOT_READ = {
    Reason.GIVEN_NOT_IN_STEM: "It was checked against something that isn't in the question's words",
    Reason.KEY_SKIPPED: "The math check can't read the problem or its marked answer",
    Reason.OPTION_SKIPPED: "The math check can't read one of the other choices",
}


def _math(answers: tuple[Answer, ...]) -> list[str]:
    """One line for each reason an answer wasn't checked, so a long quiz stays short here."""
    if not answers:
        return ["The draft has no multiple-choice questions, so there was no math to check."]
    right = sum(a.math is not None and a.math.status is ClaimStatus.VERIFIED for a in answers)
    if right == len(answers):
        return [f"The math check found all {right} answer keys right."]
    why: dict[str, list[int]] = {}
    for answer in answers:
        if answer.math is None:
            why.setdefault(NOT_SENT, []).append(answer.line)
        elif answer.math.status is ClaimStatus.SKIPPED and answer.math.reason is not None:
            reason = NOT_READ.get(answer.math.reason, answer.math.reason.value)
            why.setdefault(reason, []).append(answer.line)
    count = len(answers)
    lines = [
        f"The math check found {right} of {count} answer keys right. It didn't check the rest:"
        if right
        else f"The math check didn't check any of the {count} answer keys:"
    ]
    for reason, where in why.items():
        on = "line" if len(where) == 1 else "lines"
        lines.append(f"  - {reason}: {on} {', '.join(map(str, where))}")
    return [*lines, "An answer in this list may well be right. Nobody has checked it."]


def answer_from(typed: str) -> Yes | No | Note | None:
    """None for a blank line, which asks again."""
    said = typed.strip()
    match said.lower():
        case "":
            return None
        case "yes" | "y":
            return Yes()
        case "no" | "n":
            return No()
        case _:
            return Note(said)


def at_the_terminal(
    read: Callable[[str], str] | None, *, takes_notes: bool = True, standin: bool = True
) -> Person:
    """`read` is None when nobody can type. Then the answer is None too, and the run waits.
    There's no setting that says yes for you."""

    async def person(review: Review) -> Yes | No | Note | None:
        print(screen(review, standin=standin))
        if not takes_notes:
            print("That cost is the recorded run's. Playing it back costs nothing.")
        while read is not None:
            try:
                answer = answer_from(read(ASK))
            except EOFError:
                break
            if isinstance(answer, Note) and not takes_notes:
                print("A recording can't answer a note, because Claude isn't here. Type yes or no.")
            elif answer is not None:
                return answer
        return None

    return person


@asynccontextmanager
async def _server() -> AsyncIterator[Server]:
    if url := os.environ.get("RPGLMS_URL"):
        print(f"Using the RPGLMS at {url}, with its key and no sign-in. There are no courses.")
        async with with_a_key(url, os.environ.get("RPGLMS_KEY", "")) as server:
            yield server
    else:
        print(
            f"Signing in to the stand-in for RPGLMS as {PEOPLE[TEACHER]}, a made-up teacher. "
            "It runs on this computer."
        )
        async with signed_in(TEACHER) as server:
            yield server


async def start(
    argv: list[str] | None = None,
    *,
    ask: Ask | None = None,
    read: Callable[[str], str] | None = None,
) -> int:
    """`ask` stands in for Claude and `read` for the keyboard. Both are for tests."""
    parser = arguments()
    args = parser.parse_args(argv)
    runs = Path(args.runs)
    now = datetime.now().strftime("%Y%m%d-%H%M%S")
    about: JsonObject
    if args.play is not None:
        file = FOLDER / f"{args.play}.json"
        if not file.exists():
            names = ", ".join(sorted(f.stem for f in FOLDER.glob("*.json")))
            print(f"There's no recording named {args.play}. The recordings: {names}.")
            return USAGE_ERROR
        ask, about = play(file)
        request = str(about["request"])
        settings = Settings(
            model=str(about["model"]),
            effort=str(about["effort"]),
            max_steps=int(about["max_steps"]),  # type: ignore[arg-type]
            max_cost=float(about["max_cost"]),  # type: ignore[arg-type]
        )
        failing = about.get("failing_check")
        out = Path(args.out) if args.out else runs / f"demo-unit-{now}.md"
        print(
            f"Playing a run recorded on {about['recorded']} with {settings.model}. Claude's "
            "replies come from the file. The sign-in, the server, the checks and the limits "
            "run now.\n"
        )
    else:
        if not args.request:
            parser.error("say what the unit should cover, or use --play")
        request = args.request
        if args.notes:
            request += f"\n\nMy notes:\n{Path(args.notes).read_text()}"
        settings = Settings(args.model, args.effort, args.max_steps, args.max_cost)
        failing = args.fail_check
        out = Path(args.out or "unit.md")
    if out.exists():
        print(f"{out} is already there, and a yes never writes over a file. Move it, or use --out.")
        return USAGE_ERROR
    if args.out and not out.parent.is_dir():
        print(f"There's no folder {out.parent} for a yes to write {out.name} into. Make it first.")
        return USAGE_ERROR
    try:
        Budget(settings.model, settings.max_cost)
        ask = ask or ask_claude(settings.model)
    except (UnknownModel, ClaudeFailed) as error:
        print(error)
        return USAGE_ERROR
    tape = Tape(ask) if args.record else None
    if read is None and sys.stdin.isatty():
        read = input

    async with _server() as server:
        fingerprint = await prompt_fingerprint(server)
        if args.play is not None and about.get("prompt") != fingerprint:
            print(OldRecording(file.name))
            return USAGE_ERROR
        print(f'The teacher asks: "{request.splitlines()[0]}"\n')
        ended = await run(
            request,
            ask=tape or ask,
            server=Faulty(server, failing) if isinstance(failing, int) else server,
            person=at_the_terminal(
                read, takes_notes=args.play is None, standin=not os.environ.get("RPGLMS_URL")
            ),
            out=out,
            runs=runs,
            settings=settings,
            say=lambda line: print(plain(line)),
        )
    if tape:
        tape.save(
            Path(args.record),
            {
                "recorded": date.today().isoformat(),
                "request": request,
                "model": settings.model,
                "effort": settings.effort,
                "max_steps": settings.max_steps,
                "max_cost": settings.max_cost,
                "failing_check": failing,
                "prompt": fingerprint,
                "stop": ended.stop.value,
                "calls": ended.calls,
                "spent": round(ended.spent, 4),
            },
        )
    print(f"\nStopped: {ended.stop.value}. {plain(ended.why)}")
    calls = "1 call" if ended.calls == 1 else f"{ended.calls} calls"
    if args.play is None:
        print(f"{calls} to Claude, ${ended.spent:.2f}. The run is kept in {ended.folder}.")
    else:
        print(
            f"The recorded run made {calls} to Claude and cost ${ended.spent:.2f}. Playing it "
            f"cost nothing. What it made is kept in {ended.folder}."
        )
    return EXIT_CODES[ended.stop]


def main() -> int:
    logging.disable()  # The servers it starts would log each request.
    try:
        return asyncio.run(start())
    except KeyboardInterrupt:
        print("\nStopped by Ctrl-C. Nothing was written outside the run's own folder.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
