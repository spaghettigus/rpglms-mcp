"""The RPGLMS routes this server calls.

RPGLMS owns the format and the rules, and nothing here knows what a valid draft looks like. This
server's own key gets the format and a check of the draft alone. For anything about a course, it
trades the teacher's token for one that lasts a minute and opens only these routes, so the key by
itself opens nobody's courses.
"""

import time
from typing import Literal
from urllib.parse import quote

import httpx2
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from rpglms_mcp.limits import Clock, PerMinute
from rpglms_mcp.signin import COURSES

type Kind = Literal["course_map", "unit_guide"]

MAX_DRAFT_CHARS = 200_000
MAX_ID_CHARS = 64

# What this server calls itself when it trades a token.
CLIENT_ID = "rpglms-mcp"
_ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"

BUSY = "RPGLMS is busy. Try the same call again in a few seconds."

# A draft takes an assistant two or three calls, so this is about 25 drafts a minute.
CALLS_A_MINUTE = 60
TOO_MANY = "Too many drafts are being checked right now. Try the same call again in a minute."


class RpglmsError(Exception):
    """A call that got no answer. Its message never quotes a draft, so it's safe to log."""


class _Answer(BaseModel):
    # A field RPGLMS adds later is ignored, so its server can be updated before this one.
    model_config = ConfigDict(extra="ignore", frozen=True)


class Problem(_Answer):
    line: int = Field(description="Line of the draft, counting from 1")
    severity: Literal["error", "warning"] = Field(description="An error stops the import")
    message: str
    fix: str | None = Field(description="What to write instead, when RPGLMS knows")


class Counts(_Answer):
    units: int
    paths: int = Field(description="Chapters, each with one guiding question")
    lessons: int = Field(description="Each has one objective")
    terms: int
    questions: int


class Question(_Answer):
    """A multiple-choice question as RPGLMS read it."""

    line: int
    choices: list[str]
    answer: str


class ImportCheck(_Answer):
    ready: bool
    problem_count: int
    problems: list[Problem]
    counts: Counts
    questions: list[Question]


class Course(_Answer):
    id: str
    title: str
    units: int = Field(description="How many it has now")
    terms: int = Field(description="How many it has now")


class _Courses(_Answer):
    courses: list[Course]


class _Format(_Answer):
    format: str


class _Token(_Answer):
    access_token: str


class _Refusal(_Answer):
    error: str


class Rpglms:
    """`http` carries the base URL. The caller opens and closes it.

    The limit here is for everybody together. `FairShare` holds the one for each connection.
    """

    def __init__(self, http: httpx2.AsyncClient, key: str, clock: Clock = time.monotonic) -> None:
        self._http = http
        self._key = key
        self._calls = PerMinute(CALLS_A_MINUTE, clock)

    async def draft_format(self, kind: Kind) -> str:
        self._count()
        return (await self._ask("/v1/import/format", self._key, _Format, {"kind": kind})).format

    async def check(self, kind: Kind, draft: str) -> ImportCheck:
        self._count()
        body = {"kind": kind, "text": draft}
        return await self._ask("/v1/import/check", self._key, ImportCheck, body)

    async def check_for_course(
        self, kind: Kind, draft: str, course_id: str, teacher: str
    ) -> ImportCheck:
        """`teacher` is the token they sent. It goes no further than the trade."""
        self._count()
        body = {"kind": kind, "text": draft, "course_id": course_id}
        return await self._ask("/v1/import/check", await self._trade(teacher), ImportCheck, body)

    async def courses(self, teacher: str) -> list[Course]:
        self._count()
        return (await self._ask("/v1/import/courses", await self._trade(teacher), _Courses)).courses

    def _count(self) -> None:
        if not self._calls.allows_one_more():
            raise RpglmsError(TOO_MANY)

    async def _trade(self, teacher: str) -> str:
        """Token exchange (RFC 8693). RPGLMS looks the connection up each time, so one that has
        ended reads nothing, even while its last token would still pass."""
        request = self._http.build_request(
            "POST",
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": teacher,
                "subject_token_type": _ACCESS_TOKEN,
                "resource": str(self._http.base_url).rstrip("/") + "/v1/import",
                "scope": COURSES,
            },
        )
        response = await self._send(request, httpx2.BasicAuth(CLIENT_ID, quote(self._key, safe="")))
        # RFC 8693's word for a token that's no good. Any other 400 is this server's own mistake.
        if response.status_code == 400 and _refusal(response) == "invalid_request":
            raise RpglmsError(
                "This connection to RPGLMS has ended. The teacher can connect it again."
            )
        return _read(response, _Token).access_token

    async def _ask[T: BaseModel](
        self, path: str, bearer: str, answer: type[T], body: dict[str, str] | None = None
    ) -> T:
        headers = {"Authorization": f"Bearer {bearer}"}
        method = "GET" if body is None else "POST"
        request = self._http.build_request(method, path, json=body, headers=headers)
        response = await self._send(request)
        if response.status_code == 404 and body and "course_id" in body:
            raise RpglmsError("This teacher has no course with that id. list_courses gives them.")
        return _read(response, answer)

    async def _send(
        self, request: httpx2.Request, auth: httpx2.Auth | None = None
    ) -> httpx2.Response:
        try:
            return await self._http.send(request, auth=auth)
        except httpx2.PoolTimeout:  # Both connections stayed busy, so nothing was sent.
            raise RpglmsError(BUSY) from None
        except httpx2.HTTPError as error:
            raise RpglmsError(f"RPGLMS couldn't be reached ({type(error).__name__}).") from None


def _refusal(response: httpx2.Response) -> str | None:
    try:
        return _Refusal.model_validate_json(response.content).error
    except ValidationError:
        return None


def _read[T: BaseModel](response: httpx2.Response, answer: type[T]) -> T:
    match response.status_code:
        case 200:
            pass
        case 413:
            raise RpglmsError("The draft is too long for RPGLMS. Check it in smaller parts.")
        case 429 | 503:
            raise RpglmsError(BUSY)
        case status:
            raise RpglmsError(f"RPGLMS couldn't answer (status {status}).")
    try:
        return answer.model_validate_json(response.content)
    except ValidationError:
        # Its text quotes the answer, and the answer can quote the draft.
        raise RpglmsError("RPGLMS sent an answer this server can't read.") from None
