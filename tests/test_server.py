import logging

import httpx2
import pytest

from demo.standin import KEY, build_standin
from rpglms_mcp.rpglms import MAX_DRAFT_CHARS, MAX_ID_CHARS
from tests.conftest import Handler, answers, assistant, text_of

SECRET = "Dana in period 3"
UNIT = {"kind": "unit_guide", "draft": "x"}
ADVICE_FIRST = "It will import as it is, but read the warnings and notes first."
CLEAN = {
    "ready": True,
    "problem_count": 0,
    "problems": [],
    "counts": {"units": 1, "paths": 1, "lessons": 1, "terms": 0, "questions": 0},
    "questions": [],
}


def standin() -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=build_standin("http://rpglms", "http://mcp/mcp")[0])


async def test_the_tools_say_that_they_only_read() -> None:
    async with assistant(standin()) as client:
        tools = (await client.list_tools()).tools
    assert [t.name for t in tools] == ["get_format", "list_courses", "check_draft"]
    for tool in tools:
        assert tool.title
        assert tool.description
        assert tool.output_schema
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


async def test_no_description_orders_the_assistant_to_call_a_tool() -> None:
    """The study counts assistants that check on their own, so nothing here may tell them to."""
    async with assistant(standin()) as client:
        tools = (await client.list_tools()).tools
        said = " ".join([client.instructions or "", *(t.description or "" for t in tools)]).lower()
    for order in ("always", "must", "before you", "make sure", "be sure"):
        assert order not in said


@pytest.mark.parametrize("kind", ["course_map", "unit_guide"])
async def test_a_draft_goes_from_format_to_fixed(kind: str) -> None:
    objective = "Obj: " if kind == "course_map" else "### Node 1.1: "
    async with assistant(standin(), KEY) as client:
        layout = await client.call_tool("get_format", {"kind": kind})
        assert objective in layout.structured_content["format"]

        first = await client.call_tool(
            "check_draft", {"kind": kind, "draft": f"{objective}Simplify a ratio."}
        )
        assert not first.is_error, "a draft with problems is a normal answer"
        told = first.structured_content
        assert told is not None
        assert told["ready"] is False
        assert told["problems"][0]["fix"] == 'Use a listed verb that fits, such as "Solve".'
        assert told["next_step"] == "Fix every error, then check the whole draft again."

        second = await client.call_tool(
            "check_draft", {"kind": kind, "draft": f"{objective}Solve a ratio."}
        )
    told = second.structured_content
    assert told is not None
    assert told["ready"] is True
    menu = {"course_map": "Import Map", "unit_guide": "Import Unit Guide"}[kind]
    assert menu in told["next_step"]
    assert "can't tell whether the content is right" in told["next_step"]
    assert "in one code block or a file" in told["next_step"], "a hand copy loses the marks"


async def test_a_note_does_not_stop_the_import() -> None:
    long_answers = [
        {"line": n, "choices": ["yes", "no", "it depends on the slope"], "answer": answer}
        for n, answer in enumerate(["it depends on the slope"] * 5, 10)
    ]
    async with assistant(answers(200, CLEAN | {"questions": long_answers})) as client:
        result = await client.call_tool("check_draft", {"kind": "unit_guide", "draft": "x"})
    told = result.structured_content
    assert told is not None
    assert told["ready"] is True
    assert "5 of 5" in told["notes"][0]
    assert told["next_step"].startswith(ADVICE_FIRST)


async def test_a_warning_is_settled_before_the_draft_is_handed_over() -> None:
    """Told only to hand it over, one assistant kept fixing warnings without checking again."""
    warning = {"line": 7, "severity": "warning", "message": "A note was ignored.", "fix": None}
    warned = CLEAN | {"problem_count": 1, "problems": [warning]}
    async with assistant(answers(200, warned)) as client:
        told = (await client.call_tool("check_draft", UNIT)).structured_content
    assert told is not None
    assert told["next_step"].startswith(ADVICE_FIRST)
    assert "If not, give the teacher this exact text" in told["next_step"]
    assert "Import Unit Guide" in told["next_step"]
    async with assistant(answers(200, CLEAN)) as client:
        told = (await client.call_tool("check_draft", UNIT)).structured_content
    assert told is not None
    assert told["next_step"].startswith("Give the teacher this exact text")


def refuses(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError(f"no route, body was {request.content.decode()}")


def stalls(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ReadTimeout(f"too slow, body was {request.content.decode()}")


def waits_too_long_for_a_turn(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.PoolTimeout(f"no free connection, body was {request.content.decode()}")


def quotes_it_back(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, json={"ready": request.content.decode()})


def fails_with(status: int) -> Handler:
    return lambda request: httpx2.Response(status, text=request.content.decode())


@pytest.mark.parametrize(
    ("handler", "says"),
    [
        (refuses, "couldn't be reached (ConnectError)"),
        (stalls, "couldn't be reached (ReadTimeout)"),
        (waits_too_long_for_a_turn, "in a few seconds"),
        (quotes_it_back, "an answer this server can't read"),
        (fails_with(401), "status 401"),
        (fails_with(500), "status 500"),
        (fails_with(413), "in smaller parts"),
        (fails_with(429), "in a few seconds"),
        (fails_with(503), "in a few seconds"),
    ],
)
async def test_a_failure_is_plain_and_never_repeats_the_draft(
    handler: Handler, says: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with assistant(httpx2.MockTransport(handler), key="the-key") as client:
        check = await client.call_tool("check_draft", {"kind": "unit_guide", "draft": SECRET})
        layout = await client.call_tool("get_format", {"kind": "unit_guide"})
    for result in (check, layout):
        assert result.is_error
        assert says in text_of(result)
    assert "This draft was not checked" in text_of(check)
    assert "Don't guess the format" in text_of(layout)
    for said in (text_of(check), text_of(layout), caplog.text):
        assert SECRET not in said
        assert "the-key" not in said
    warnings = [r for r in caplog.records if r.name == "rpglms_mcp" and r.levelname == "WARNING"]
    assert len(warnings) == 2, "an outage has to show in the log"


@pytest.mark.parametrize(
    "arguments",
    [
        {"kind": "essay", "draft": SECRET},
        {"kind": "unit_guide", "draft": SECRET.ljust(MAX_DRAFT_CHARS + 1)},
        {"kind": "unit_guide", "draft": SECRET, "course_id": SECRET.ljust(MAX_ID_CHARS + 1)},
        {"kind": "unit_guide", "draft": SECRET, "course_id": [SECRET]},
        {"kind": "unit_guide"},
    ],
)
async def test_a_bad_call_never_reaches_rpglms(
    arguments: dict[str, object], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def handler(_: httpx2.Request) -> httpx2.Response:
        raise AssertionError("RPGLMS was called")

    async with assistant(httpx2.MockTransport(handler)) as client:
        result = await client.call_tool("check_draft", arguments)
    assert result.is_error
    assert "RPGLMS was called" not in text_of(result) + caplog.text
    assert SECRET not in text_of(result) + caplog.text


async def test_the_log_holds_counts_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    async with assistant(standin(), KEY) as client:
        await client.call_tool("check_draft", {"kind": "course_map", "draft": f"Obj: {SECRET}"})
    ours = [r.getMessage() for r in caplog.records if r.name == "rpglms_mcp"]
    assert ours == [
        f"check kind=course_map course=False chars={len(SECRET) + 5} ready=False problems=1"
    ]
    assert SECRET not in caplog.text


async def test_the_prompts_carry_what_the_teacher_typed() -> None:
    async with assistant(standin()) as client:
        names = [p.name for p in (await client.list_prompts()).prompts]
        assert names == ["draft_course_map", "draft_unit"]
        for name in names:
            prompt = await client.get_prompt(name, {"topics": "rivers", "grade": "9th grade"})
            said = prompt.messages[0].content.text  # type: ignore[union-attr]
            assert "for 9th grade" in said
            assert said.endswith("What it covers:\nrivers")
        second = await client.get_prompt(
            "draft_unit", {"topics": "soil", "course": "Earth Science"}
        )
    said = second.messages[0].content.text  # type: ignore[union-attr]
    assert said.endswith("It's for my RPGLMS course: Earth Science")
