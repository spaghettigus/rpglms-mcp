"""The working draft and the six tools the model gets.

The harness holds the draft. The model writes it once and then replaces pieces of it, and it never
sends the draft to a check: the check reads the draft from here. So the text that was checked is
the text a person sees, and nothing else can be.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import anyio
from ed_eval.harness import JsonObject
from ed_eval.math_verify import ClaimStatus, Reason, Relation, verify_claim
from mcp.types import CallToolResult, ListToolsResult
from pydantic import ValidationError

from rpglms_mcp.rpglms import MAX_DRAFT_CHARS, Problem
from rpglms_mcp.server import CourseList, DraftCheck, DraftFormat

KIND = "unit_guide"
RELATIONS = tuple(relation.value for relation in Relation)

_QUESTION = re.compile(r"\*\*Q\d+\.\*\*\s*(?:\([^)]*\)\s*)?(?P<stem>.*)")
_CHOICE = re.compile(r"- \*\*(?P<letter>[A-H])\.\*\* (?P<text>.+)")
_ANSWER = re.compile(r"\*\*Answer Key:\*\* (?P<letter>[A-H])\.")

OURS: list[JsonObject] = [
    {
        "name": "write_draft",
        "description": "Replace the working draft with this text. Use it for the first draft. "
        "After that, change the draft with edit_draft, which costs far less than writing it again.",
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "The whole unit"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_draft",
        "description": "Replace one piece of the working draft. `old` has to be in the draft "
        "exactly once, so include enough of its line to make it the only one.",
        "input_schema": {
            "type": "object",
            "properties": {
                "old": {"type": "string", "description": "Text that is in the draft now"},
                "new": {"type": "string", "description": "What to put in its place"},
            },
            "required": ["old", "new"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_draft",
        "description": "Run RPGLMS's own import check on the working draft as it is now. It says "
        "whether the draft will import, and lists each problem with its line and a fix. It checks "
        "the format, not whether the content is right. Call it after the draft changes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "course_id": {
                    "type": "string",
                    "description": "The course the unit is for, by its id from list_courses. "
                    "With it, the check also finds terms the course already has.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "check_answer",
        "description": "Check the math in one multiple-choice question's answer key. The check is "
        "exact arithmetic with no model in it. It reads numbers, fractions, and expressions and "
        "equations in lowercase letters. It can't read words, units or square roots, and it skips "
        "what it can't read. Use it on each question whose answer is worked out.",
        "input_schema": {
            "type": "object",
            "properties": {
                "line": {
                    "type": "integer",
                    "description": "The line of the working draft where the question starts",
                },
                "relation": {
                    "type": "string",
                    "enum": list(RELATIONS),
                    "description": "How the right answer relates to `given`. value: the number it "
                    "works out to. equivalent: the same expression in another form. reduced: the "
                    "same fraction in lowest terms. factored: the same expression, fully factored. "
                    "solution: the values that make the equation true.",
                },
                "given": {
                    "type": "string",
                    "description": "The expression or equation the question asks about, copied "
                    "from the question exactly as it's written there, like 3(x + 2) or 2x + 5 = 11",
                },
            },
            "required": ["line", "relation", "given"],
            "additionalProperties": False,
        },
    },
]


class Server(Protocol):
    """The part of an MCP client this needs. `mcp.Client` is one."""

    async def list_tools(self) -> ListToolsResult: ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> CallToolResult: ...


@dataclass(frozen=True)
class Question:
    line: int
    stem: str
    choices: tuple[str, ...]
    key: int | None
    """Which choice the answer key marks, or None when it marks none of them."""


def questions_in(text: str) -> list[Question]:
    """The multiple-choice questions in a unit, as the format lays them out."""
    found: list[tuple[int, str, list[str], list[str], str | None]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if question := _QUESTION.match(line):
            found.append((number, question["stem"].strip(), [], [], None))
        elif found and (choice := _CHOICE.match(line)):
            found[-1][2].append(choice["letter"])
            found[-1][3].append(choice["text"].strip())
        elif found and (answer := _ANSWER.match(line)):
            found[-1] = (*found[-1][:4], answer["letter"])
    return [
        Question(line, stem, tuple(choices), letters.index(key) if key in letters else None)
        for line, stem, letters, choices, key in found
    ]


@dataclass(frozen=True)
class Checked:
    """What the import check said, and the exact text it said it about."""

    text: str
    ready: bool
    problems: tuple[Problem, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Math:
    """What the math check said about one question."""

    status: ClaimStatus
    reason: Reason | None
    relation: str
    given: str


@dataclass(frozen=True)
class Answer:
    """One question in the draft, and whether its answer key was checked."""

    line: int
    stem: str
    math: Math | None


@dataclass
class Draft:
    text: str | None = None
    checked: Checked | None = None
    course: str | None = None
    """The course its checks are for. Once one is named, every later check uses it."""
    courses: dict[str, str] = field(default_factory=dict)
    """The ids `list_courses` gave in this run, each with its title."""
    math: dict[tuple[str, tuple[str, ...], int | None], Math] = field(default_factory=dict)
    """By what the question says, so a result follows it when lines move and is lost when it
    changes."""

    def answers(self) -> list[Answer]:
        return [
            Answer(q.line, q.stem, self.math.get((q.stem, q.choices, q.key)))
            for q in questions_in(self.text or "")
        ]

    def not_ready(self) -> list[str]:
        """Why this exact text can't go to a person yet. Empty when it can."""
        if self.text is None:
            return ["There's no draft yet. Write one with write_draft."]
        why = []
        if self.checked is None:
            why.append("The draft was never checked. Run check_draft.")
        elif self.checked.text != self.text:
            why.append("The draft changed after its last check. Run check_draft again.")
        elif not self.checked.ready:
            why.append(
                "The last check found errors that stop the import. Fix them and check again."
            )
        why += [
            f"The math check rejected the answer key of the question on line {answer.line}. "
            "Fix the question or its key, then check that answer again."
            for answer in self.answers()
            if answer.math and answer.math.status is ClaimStatus.REJECTED
        ]
        return why


@dataclass(frozen=True)
class Result:
    """What one tool call gives back to the model, and what the run's log says about it."""

    text: str
    note: str
    is_error: bool = False
    server_failed: bool | None = None
    """None when the call never went to the server."""


def _mistake(text: str) -> Result:
    return Result(text, "refused", is_error=True)


WHY_SKIPPED = {
    Reason.GIVEN_NOT_IN_STEM: "`given` isn't in the question's own words, so it would be checking "
    "a different problem. Copy it from the question exactly.",
    Reason.KEY_SKIPPED: "the math check can't read this problem or its marked answer.",
    Reason.OPTION_SKIPPED: "the math check can't read one of the other choices, so it can't say "
    "the marked answer is the only right one.",
}
WHY_REJECTED = {
    Reason.KEY_DOES_NOT_MATCH: "the marked answer isn't right for `given`.",
    Reason.SECOND_CORRECT_OPTION: "another choice is right too.",
}


class Tools:
    """`seconds` is how long the server gets to answer one call."""

    def __init__(self, server: Server, draft: Draft, seconds: float) -> None:
        self._server = server
        self._draft = draft
        self._seconds = seconds

    async def definitions(self) -> list[JsonObject]:
        """Six tools, in an order that never changes. The server's two keep its own words."""
        listed = {tool.name: tool for tool in (await self._server.list_tools()).tools}
        theirs: list[JsonObject] = [
            {
                "name": "get_format",
                "description": listed["get_format"].description or "",
                # The server takes a kind. This agent only writes units, so the harness fills it in.
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "list_courses",
                "description": listed["list_courses"].description or "",
                "input_schema": cast(JsonObject, listed["list_courses"].input_schema),
            },
        ]
        return theirs + OURS

    async def call(self, name: str, given: object) -> Result:
        if not isinstance(given, dict):
            return _mistake("The input has to be an object.")
        match name:
            case "get_format":
                return await self._get_format()
            case "list_courses":
                return await self._list_courses()
            case "write_draft":
                return self._write(given.get("text"))
            case "edit_draft":
                return self._edit(given.get("old"), given.get("new"))
            case "check_draft":
                return await self._check(given.get("course_id"))
            case "check_answer":
                return self._check_answer(
                    given.get("line"), given.get("relation"), given.get("given")
                )
            case _:
                return _mistake(f"There's no tool named {name}.")

    # The server's tools.

    async def _ask(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | Result:
        """Its structured answer, or what to tell the model when there isn't one."""
        try:
            with anyio.fail_after(self._seconds):
                answer = await self._server.call_tool(name, arguments)
        except TimeoutError:
            return Result(
                f"The server didn't answer in {self._seconds:g} seconds, so this call did nothing.",
                "no answer",
                is_error=True,
                server_failed=True,
            )
        except Exception as error:
            return Result(
                f"The call failed ({type(error).__name__}), so it did nothing.",
                "failed",
                is_error=True,
                server_failed=True,
            )
        if answer.is_error or answer.structured_content is None:
            said = "\n".join(block.text for block in answer.content if block.type == "text")
            return Result(said or "The server gave an error.", "error", True, True)
        return cast(dict[str, Any], answer.structured_content)

    async def _get_format(self) -> Result:
        answer = await self._ask("get_format", {"kind": KIND})
        if isinstance(answer, Result):
            return answer
        try:
            layout = DraftFormat.model_validate(answer).format
        except ValidationError:
            return _unreadable()
        return Result(layout, f"{len(layout):,} characters", server_failed=False)

    async def _list_courses(self) -> Result:
        answer = await self._ask("list_courses", {})
        if isinstance(answer, Result):
            return answer
        try:
            courses = CourseList.model_validate(answer).courses
        except ValidationError:
            return _unreadable()
        self._draft.courses.update({course.id: course.title for course in courses})
        listed = json.dumps([course.model_dump() for course in courses], ensure_ascii=False)
        return Result(listed, f"{len(courses)} courses", server_failed=False)

    async def _check(self, course_id: object) -> Result:
        draft = self._draft
        if draft.text is None:
            return _mistake("There's no draft to check. Write one with write_draft.")
        if course_id is not None and not (
            isinstance(course_id, str) and course_id in draft.courses
        ):
            return _mistake("That isn't a course id that list_courses gave in this run.")
        if draft.course is not None and course_id not in (None, draft.course):
            return _mistake(
                f"This draft is being checked for the course {draft.course}. Keep to that one."
            )
        # A check that left the course out would pass a draft the course's own check refused.
        course = draft.course or (course_id if isinstance(course_id, str) else None)
        arguments = {"kind": KIND, "draft": draft.text}
        answer = await self._ask(
            "check_draft", arguments if course is None else arguments | {"course_id": course}
        )
        if isinstance(answer, Result):
            return answer
        try:
            said = DraftCheck.model_validate(answer)
        except ValidationError:
            return _unreadable()
        again = draft.checked is not None and draft.checked.text == draft.text
        draft.course = course
        draft.checked = Checked(draft.text, said.ready, tuple(said.problems), tuple(said.notes))
        errors = sum(problem.severity == "error" for problem in said.problems)
        note = "ready" if said.ready else f"{errors} to fix"
        return Result(
            _check_in_words(said, course),
            note + (", unchanged draft" if again else ""),
            False,
            False,
        )

    # The harness's own.

    def _write(self, text: object) -> Result:
        if not isinstance(text, str) or not text.strip():
            return _mistake("`text` has to be the unit, and it was empty.")
        if len(text) > MAX_DRAFT_CHARS:
            return _mistake(f"That's longer than the {MAX_DRAFT_CHARS:,} characters RPGLMS takes.")
        self._draft.text = text
        lines = len(text.splitlines())
        return Result(
            f"Saved. The draft is {lines} lines, and it hasn't been checked.", f"{lines} lines"
        )

    def _edit(self, old: object, new: object) -> Result:
        text = self._draft.text
        if text is None:
            return _mistake("There's no draft to edit. Write one with write_draft.")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return _mistake("`old` and `new` both have to be text, and `old` can't be empty.")
        times = text.count(old)
        if times == 0:
            return _mistake("`old` isn't in the draft. Copy it from the draft exactly.")
        if times > 1:
            return _mistake(
                f"`old` is in the draft {times} times. Add more of its line so it's there once."
            )
        changed = text.replace(old, new)
        if not changed.strip() or len(changed) > MAX_DRAFT_CHARS:
            return _mistake("That would leave the draft empty or too long.")
        if changed == text:
            return _mistake("`old` and `new` are the same, so nothing changed.")
        self._draft.text = changed
        return Result("Changed. The draft hasn't been checked since.", "changed")

    def _check_answer(self, line: object, relation: object, given: object) -> Result:
        draft = self._draft
        if draft.text is None:
            return _mistake("There's no draft yet. Write one with write_draft.")
        if isinstance(line, bool) or not isinstance(line, int):
            return _mistake("`line` has to be a whole number.")
        if relation not in RELATIONS or not isinstance(relation, str):
            return _mistake(f"`relation` has to be one of {', '.join(RELATIONS)}.")
        if not isinstance(given, str) or not given.strip():
            return _mistake("`given` has to be the expression or equation from the question.")
        questions = {question.line: question for question in questions_in(draft.text)}
        question = questions.get(line)
        if question is None:
            starts = ", ".join(map(str, questions)) or "none"
            return _mistake(
                f"No question starts on line {line}. Questions start on lines: {starts}."
            )
        if question.key is None or len(question.choices) < 2:
            return _mistake(
                f"The question on line {line} needs at least two choices and an answer key that "
                "names one of them."
            )
        # The question is the stem, so `given` can't be an easier problem than the one it asks.
        said = verify_claim(
            Relation(relation), given, question.choices, question.key, stem=question.stem
        )
        marked = (question.stem, question.choices, question.key)
        before = draft.math.get(marked)
        stands = (
            before is not None
            and before.status is ClaimStatus.REJECTED
            and said.status is ClaimStatus.SKIPPED
        )
        if not stands:
            draft.math[marked] = Math(said.status, said.reason, relation, given)
        match said.status:
            case ClaimStatus.VERIFIED:
                return Result(
                    "Right: the marked answer is correct, and no other choice is.", "right"
                )
            case ClaimStatus.REJECTED:
                why = WHY_REJECTED.get(cast(Reason, said.reason), str(said.reason))
                return Result(
                    f"Rejected: {why} The draft can't go to the teacher until this question or "
                    "its answer key is fixed and this check passes.",
                    "rejected",
                )
            case _:
                why = WHY_SKIPPED.get(cast(Reason, said.reason), str(said.reason))
                kept = " The earlier rejection of this question still stands." if stands else ""
                return Result(
                    f"Not checked: {why} The teacher is told this answer wasn't checked.{kept}",
                    "not checked",
                )


def _unreadable() -> Result:
    return Result("The server sent an answer this agent can't read.", "unreadable", True, True)


def _check_in_words(said: DraftCheck, course: str | None) -> str:
    """The server's answer, without its last line. That line tells a chat assistant to paste the
    draft to the teacher, and here the harness hands it over."""
    lines = [f"ready: {str(said.ready).lower()}"]
    if course:
        lines.append(f"checked for the course: {course}")
    if said.problems:
        lines.append(f"problems ({len(said.problems)} shown of {said.problem_count}):")
        lines += [
            f"- line {p.line}, {p.severity}: {p.message}" + (f" {p.fix}" if p.fix else "")
            for p in said.problems
        ]
    lines += [f"note: {note}" for note in said.notes]
    lines.append(
        "read: " + ", ".join(f"{n} {what}" for what, n in said.counts.model_dump().items())
    )
    if not said.ready:
        lines.append("next: Fix every error with edit_draft, then run check_draft again.")
    else:
        lines.append(
            "next: This text will import as it is. If a warning or note is worth fixing, fix it "
            "and check again. Check each worked-out answer with check_answer. When you're done, "
            "stop, and tell the teacher in a sentence or two what you made. Don't repeat the "
            "draft, because they are shown this exact text."
        )
    return "\n".join(lines)
