"""A toy RPGLMS, so the demo and the tests need no account and no key.

It answers the same routes in the same shape as the real one. It knows a handful of rules, and the
real ones stay in RPGLMS. `spec/contract` is what keeps the two in step.
"""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from demo.signin import SignIn

KEY = "demo-key"
MAX_BODY_BYTES = 1024 * 1024

MOST_UNITS = 12


@dataclass(frozen=True)
class Course:
    id: str
    title: str
    units: int
    terms: tuple[str, ...]


PEOPLE = {"sam": "Sam Rivera", "ana": "Ana Flores"}
COURSES = {
    "sam": (
        Course("c-rivers", "Rivers and Deltas", 3, ("Erosion", "Watershed")),
        Course("c-water", "A Year of Water", MOST_UNITS, ()),
    ),
    "ana": (Course("c-algebra", "Algebra 1", 1, ("Slope",)),),
}

VERBS = ("Explain", "Compare", "Solve", "Predict", "Identify", "Justify")
SWAPS = {"Simplify": "Solve", "Discuss": "Explain", "List": "Identify"}

FORMATS = {
    "course_map": """\
Big Idea: <what the unit is about, in one sentence>
GQ: <a guiding question for a chapter>
Obj: <an objective>
Term: <word> — <definition>
""",
    "unit_guide": """\
## Path 1: <chapter title>
> <guiding question>
### Node 1.1: <an objective>
#### Key Terms
- **<word>** — <definition>
#### Questions
**Q1.** (Multiple Choice) <question>
- **A.** <choice>
- **B.** <choice>
**Answer Key:** A. <choice>
""",
}

_UNIT = re.compile(r"Big Idea:")
_PATH = re.compile(r"GQ:|## Path \d+:")
_OBJECTIVE = re.compile(r"(?:Obj:|### Node [\d.]+:)\s*(?P<text>(?P<verb>\w+).*)")
_TERM = re.compile(r"(?:Term:\s*(?P<map>.+?)|- \*\*(?P<unit>[^*.]+)\*\*) — ")
_QUESTION = re.compile(r"\*\*Q\d+\.\*\*")
_CHOICE = re.compile(r"- \*\*[A-H]\.\*\* (?P<text>.+)")
_ANSWER = re.compile(r"\*\*Answer Key:\*\* [A-H]\. (?P<text>.+)")


def check(kind: str, text: str, course: Course | None = None) -> dict[str, Any]:
    known = {term.strip().lower() for term in course.terms} if course else set()
    last_unit = 1
    counts = {"units": 0, "paths": 0, "lessons": 0, "terms": 0, "questions": 0}
    problems: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []

    def problem(line: int, severity: str, message: str, fix: str | None) -> None:
        problems.append({"line": line, "severity": severity, "message": message, "fix": fix})

    if not text.strip():
        problem(1, "error", "The draft is empty.", "Start with the first line of the format.")
    for number, line in enumerate(text.splitlines(), 1):
        if _UNIT.match(line):
            counts["units"] += 1
            last_unit = number
        elif _PATH.match(line):
            counts["paths"] += 1
        elif found := _OBJECTIVE.match(line):
            counts["lessons"] += 1
            if found["verb"] not in VERBS:
                swap = SWAPS.get(found["verb"])
                problem(
                    number,
                    "error",
                    f"The objective on line {number} needs a listed verb first.",
                    f'Use a listed verb that fits, such as "{swap}".'
                    if swap
                    else f"Start with one of {', '.join(VERBS)}.",
                )
        elif found := _TERM.match(line):
            counts["terms"] += 1
            word = found["map"] or found["unit"]
            if word.lower() in known:
                blocks = kind == "unit_guide"
                problem(
                    number,
                    "error" if blocks else "warning",
                    f'The course already has the term "{word}".',
                    "Remove it, or give it another name." if blocks else None,
                )
        elif _QUESTION.match(line):
            counts["questions"] += 1
            questions.append({"line": number, "choices": [], "answer": ""})
        elif questions and (found := _CHOICE.match(line)):
            questions[-1]["choices"].append(found["text"])
        elif questions and (found := _ANSWER.match(line)):
            questions[-1]["answer"] = found["text"]
    room = MOST_UNITS - (course.units if course else 0)
    if kind == "unit_guide":
        counts["units"] = 1
    elif counts["units"] > room:
        problem(last_unit, "error", f"The course has room for {room} more units.", "Take some out.")
    return {
        "ready": all(p["severity"] != "error" for p in problems),
        "problem_count": len(problems),
        "problems": sorted(problems, key=lambda p: p["severity"] != "error"),
        "counts": counts,
        "questions": questions,
    }


def build_standin(
    url: str,
    resource: str,
    courses: dict[str, Sequence[Course]] | None = None,
    clock: Callable[[], float] = time.time,
) -> tuple[Starlette, SignIn]:
    """RPGLMS at `url`, signing people in to the MCP server at `resource`."""
    theirs = COURSES if courses is None else courses
    signin = SignIn(url, resource, KEY, PEOPLE, clock)

    def is_server(request: Request) -> bool:
        return request.headers.get("authorization") == f"Bearer {KEY}"

    async def layout(request: Request) -> Response:
        if not is_server(request):
            return JSONResponse({"error": "unauthorized"}, 401)
        body = await request.json()
        if body.get("kind") not in FORMATS:
            return JSONResponse({"error": "bad_request"}, 400)
        return JSONResponse({"format": FORMATS[body["kind"]]})

    async def check_draft(request: Request) -> Response:
        person = signin.person_behind(request.headers)
        if person is None and not is_server(request):
            return JSONResponse({"error": "unauthorized"}, 401)
        if len(await request.body()) > MAX_BODY_BYTES:
            return JSONResponse({"error": "too_large"}, 413)
        body = await request.json()
        if body.get("kind") not in FORMATS:
            return JSONResponse({"error": "bad_request"}, 400)
        if (course_id := body.get("course_id")) is None:
            return JSONResponse(check(body["kind"], body["text"]))
        if person is None:  # This server's own key opens nobody's courses.
            return JSONResponse({"error": "unauthorized"}, 401)
        course = next((c for c in theirs.get(person, ()) if c.id == course_id), None)
        if course is None:
            return JSONResponse({"error": "no_such_course"}, 404)
        return JSONResponse(check(body["kind"], body["text"], course))

    async def list_courses(request: Request) -> Response:
        person = signin.person_behind(request.headers)
        if person is None:
            return JSONResponse({"error": "unauthorized"}, 401)
        listed = [
            {"id": c.id, "title": c.title, "units": c.units, "terms": len(c.terms)}
            for c in theirs.get(person, ())
        ]
        return JSONResponse({"courses": listed})

    app = Starlette(
        routes=[
            Route("/v1/import/format", layout, methods=["POST"]),
            Route("/v1/import/check", check_draft, methods=["POST"]),
            Route("/v1/import/courses", list_courses, methods=["GET"]),
            *signin.routes,
        ]
    )
    return app, signin
