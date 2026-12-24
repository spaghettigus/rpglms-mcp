"""The MCP server: three tools that read, two prompts, and a health check."""

import logging
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from rpglms_mcp.notes import longest_answer_note
from rpglms_mcp.rpglms import (
    MAX_DRAFT_CHARS,
    MAX_ID_CHARS,
    Counts,
    Course,
    Kind,
    Problem,
    Rpglms,
    RpglmsError,
)
from rpglms_mcp.signin import COURSES, DRAFTS

VERSION = "0.1.0"

INSTRUCTIONS = (
    "RPGLMS is a learning platform where teachers build their own courses. These tools are for a "
    "teacher who wants a course map or a unit to import into RPGLMS. They give the format, list "
    "the teacher's courses, and check a draft. They can't change anything in RPGLMS."
)

WHERE_TO_IMPORT: dict[Kind, str] = {
    "course_map": "in Map, tap + beside Campaigns and choose Import Map",
    "unit_guide": "in Map, open the Campaign's ⋮ menu and choose Import Unit Guide",
}

_READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

_KindArg = Annotated[
    Kind,
    Field(
        description="course_map is a whole course: units, guiding questions, objectives and terms. "
        "unit_guide is one unit: its lessons, terms and questions."
    ),
]

_log = logging.getLogger("rpglms_mcp")


def _needs(*scopes: str) -> dict[str, Any]:
    """ChatGPT reads what a tool needs from here. Others read it from the server's metadata."""
    return {"securitySchemes": [{"type": "oauth2", "scopes": list(scopes)}]}


class DraftFormat(BaseModel):
    format: str = Field(description="The layout, the limits and the writing rules")


class CourseList(BaseModel):
    courses: list[Course] = Field(description="The ones this teacher can edit")


class DraftCheck(BaseModel):
    ready: bool = Field(description="True when nothing in the draft stops the import")
    problem_count: int = Field(description="All of them. A long list is cut, errors first")
    problems: list[Problem] = Field(description="Errors stop the import. Warnings don't")
    notes: list[str] = Field(description="Advice that doesn't stop the import")
    counts: Counts = Field(description="What RPGLMS read in the draft")
    next_step: str = Field(description="What to do with the draft now")


def build_server(
    rpglms: Rpglms, *, auth: AuthSettings | None = None, tokens: TokenVerifier | None = None
) -> MCPServer:
    """Without `auth` it's for a client in the same process, and the course tools say to sign in."""
    server = MCPServer(
        "rpglms",
        title="RPGLMS course drafts",
        description="Checks course maps and units before a teacher imports them into RPGLMS.",
        instructions=INSTRUCTIONS,
        website_url="https://rpglms.com",
        version=VERSION,
        auth=auth,
        token_verifier=tokens,
    )

    @server.tool(title="Get the RPGLMS draft format", annotations=_READ_ONLY, meta=_needs(DRAFTS))
    async def get_format(kind: _KindArg) -> DraftFormat:
        """Get the text format that RPGLMS imports, with its limits and writing rules."""
        try:
            return DraftFormat(format=await rpglms.draft_format(kind))
        except RpglmsError as error:
            _log.warning("format failed kind=%s: %s", kind, error)
            raise ToolError(
                f"{error} Don't guess the format. If this keeps failing, tell the teacher."
            ) from None

    @server.tool(
        title="List the teacher's courses", annotations=_READ_ONLY, meta=_needs(DRAFTS, COURSES)
    )
    async def list_courses() -> CourseList:
        """List the RPGLMS courses this teacher can edit, with the id and size of each."""
        try:
            courses = await rpglms.courses(_teacher())
        except RpglmsError as error:
            _log.warning("courses failed: %s", error)
            raise ToolError(str(error)) from None
        _log.info("courses count=%d", len(courses))
        return CourseList(courses=courses)

    @server.tool(
        title="Check a draft for RPGLMS", annotations=_READ_ONLY, meta=_needs(DRAFTS, COURSES)
    )
    async def check_draft(
        kind: _KindArg,
        draft: Annotated[
            str,
            Field(
                max_length=MAX_DRAFT_CHARS,
                description="The whole draft, exactly as the teacher gets it",
            ),
        ],
        course_id: Annotated[
            str | None,
            Field(
                max_length=MAX_ID_CHARS,
                description="The course it's for, by its id from list_courses. With it, the check "
                "also finds terms the course already has, and whether the course has room.",
            ),
        ] = None,
    ) -> DraftCheck:
        """Run RPGLMS's own import check on a draft.

        Says whether the draft will import, and lists each problem with its line and a fix. It
        checks the format, not whether the content is right. Nothing is saved.
        """
        try:
            checked = (
                await rpglms.check(kind, draft)
                if course_id is None
                else await rpglms.check_for_course(kind, draft, course_id, _teacher())
            )
        except RpglmsError as error:
            _log.warning("check failed kind=%s: %s", kind, error)
            raise ToolError(
                f"{error} This draft was not checked. If the teacher gets it anyway, tell them so."
            ) from None
        _log.info(
            "check kind=%s course=%s chars=%d ready=%s problems=%d",
            kind,
            course_id is not None,
            len(draft),
            checked.ready,
            checked.problem_count,
        )
        note = longest_answer_note(checked.questions)
        return DraftCheck(
            ready=checked.ready,
            problem_count=checked.problem_count,
            problems=checked.problems,
            notes=[note] if note else [],
            counts=checked.counts,
            next_step=_next_step(kind, checked.ready, bool(checked.problems or note)),
        )

    @server.prompt(title="Draft a course map")
    def draft_course_map(
        topics: Annotated[str, Field(description="A syllabus, a list of topics, or one line")],
        grade: Annotated[str, Field(description="Grade or level")] = "",
    ) -> str:
        """Draft a whole course to import into RPGLMS: units, guiding questions and objectives."""
        return _request("a course map", topics, grade)

    @server.prompt(title="Draft a unit")
    def draft_unit(
        topics: Annotated[str, Field(description="What the unit covers, or notes to build from")],
        grade: Annotated[str, Field(description="Grade or level")] = "",
        course: Annotated[str, Field(description="The name of the RPGLMS course it's for")] = "",
    ) -> str:
        """Draft one unit to import into RPGLMS: lessons, terms and questions."""
        request = _request("a unit guide", topics, grade)
        return f"{request}\n\nIt's for my RPGLMS course: {course}" if course else request

    server.custom_route("/health", methods=["GET"])(_health)
    return server


def _teacher() -> str:
    """The token of whoever is asking, if they allowed this connection to see their courses."""
    token = get_access_token()
    if token is None or COURSES not in token.scopes:
        raise RpglmsError(
            "This connection isn't allowed to see courses. The teacher can connect RPGLMS again "
            "and allow it."
        )
    return token.token


async def _health(_: Request) -> Response:
    return PlainTextResponse("ok")


def _next_step(kind: Kind, ready: bool, advice: bool) -> str:
    if not ready:
        return "Fix every error, then check the whole draft again."
    # Told only to hand the draft over, one assistant kept fixing warnings without checking again.
    start = (
        "It will import as it is, but read the warnings and notes first. If one is worth fixing, "
        "fix it and check the whole draft again. If not, give"
        if advice
        else "Give"
    )
    return (
        f"{start} the teacher this exact text in one code block or a file, because copying it out "
        "of a chat message can drop its # and - marks. If it's in a file, make sure the file "
        f"matches. Tell them where it goes: {WHERE_TO_IMPORT[kind]}. Ask them to read it first, "
        "because this check can't tell whether the content is right. If you change the draft, "
        "check it again."
    )


def _request(what: str, topics: str, grade: str) -> str:
    level = f" for {grade}" if grade else ""
    return (
        f"Draft {what}{level} that I can import into RPGLMS. Get the format from RPGLMS first, and "
        f"check the draft with RPGLMS before you give it to me.\n\nWhat it covers:\n{topics}"
    )
