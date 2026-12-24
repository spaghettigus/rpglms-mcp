"""`spec/contract` holds real answers from RPGLMS, for made-up drafts and made-up courses.

RPGLMS runs the same files against its own routes. If either side changes its shape, its own build
fails before the two meet. The format route has no file, because its text changes with the app. A
test on each side holds its one field instead.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken

from demo.signin import DEMO_CLIENT, Grant
from demo.standin import KEY, Course, build_standin
from rpglms_mcp.rpglms import ImportCheck, Rpglms
from tests.conftest import answers, assistant, contract_cases

CASES = contract_cases()
CHECKS = {
    name: case
    for name, case in CASES.items()
    if case["path"] == "/v1/import/check" and case["status"] == 200
}


@contextmanager
def signed_in(token: str = "the-teachers-token") -> Iterator[None]:
    """As if the request had come over HTTP with a good token."""
    scopes = ["drafts:check", "courses:read"]
    user = AuthenticatedUser(AccessToken(token=token, client_id="an-assistant", scopes=scopes))
    before = auth_context_var.set(user)
    yield
    auth_context_var.reset(before)


class FakeRpglms:
    """Trades any token, answers with the case, and remembers what it was sent."""

    def __init__(self, case: dict[str, Any], trade_refused: str | None = None) -> None:
        self.case = case
        self.trade_refused = trade_refused
        self.traded: list[httpx2.Request] = []
        self.asked: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/oauth/token"):
            self.traded.append(request)
            if self.trade_refused is not None:
                return httpx2.Response(400, text=self.trade_refused)
            return httpx2.Response(200, json={"access_token": "the-traded-token"})
        self.asked.append(request)
        return httpx2.Response(self.case["status"], json=self.case["response"])


def test_there_is_a_case_for_each_kind_and_each_verdict() -> None:
    seen = {(c["request"]["kind"], c["response"]["ready"]) for c in CHECKS.values()}
    assert seen == {(k, r) for k in ("course_map", "unit_guide") for r in (True, False)}


@pytest.mark.parametrize("name", CHECKS)
def test_the_models_read_every_field(name: str) -> None:
    response = CHECKS[name]["response"]
    assert ImportCheck.model_validate(response).model_dump() == response


@pytest.mark.parametrize("name", CHECKS)
async def test_the_assistant_gets_what_rpglms_said(name: str) -> None:
    case = CHECKS[name]
    rpglms = FakeRpglms(case)
    with signed_in():
        async with assistant(httpx2.MockTransport(rpglms), key="the-key") as client:
            result = await client.call_tool("check_draft", tool_arguments(case))
    assert not result.is_error
    told = result.structured_content
    assert told is not None
    for field in ("ready", "problem_count", "problems", "counts"):
        assert told[field] == case["response"][field]
    [asked] = rpglms.asked
    assert httpx2.Response(200, content=asked.content).json() == case["request"]
    assert (asked.method, asked.url.path) == (case["method"], case["path"])
    bearer = "the-traded-token" if "courses" in case else "the-key"
    assert asked.headers["authorization"] == f"Bearer {bearer}"
    assert len(rpglms.traded) == ("courses" in case)


async def test_the_course_list_comes_through() -> None:
    case = CASES["courses"]
    rpglms = FakeRpglms(case)
    with signed_in():
        async with assistant(httpx2.MockTransport(rpglms)) as client:
            result = await client.call_tool("list_courses", {})
    assert result.structured_content == case["response"]
    [asked] = rpglms.asked
    assert (asked.method, asked.url.path) == (case["method"], case["path"])


async def test_the_trade_names_the_routes_it_will_call() -> None:
    """Even when RPGLMS answers below the top of its host."""
    rpglms = FakeRpglms(CASES["courses"])
    transport = httpx2.MockTransport(rpglms)
    async with httpx2.AsyncClient(transport=transport, base_url="https://x.example/api") as http:
        await Rpglms(http, "k").courses("a-token")
    [traded], [asked] = rpglms.traded, rpglms.asked
    sent = dict(httpx2.QueryParams(traded.content.decode()))
    assert str(asked.url) == f"{sent['resource']}/courses"
    assert sent["resource"] == "https://x.example/api/v1/import"


async def test_the_teachers_token_goes_no_further_than_the_trade() -> None:
    rpglms = FakeRpglms(CASES["unit-known-term"])
    with signed_in("the-teachers-token"):
        async with assistant(httpx2.MockTransport(rpglms), key="a key/with+marks") as client:
            await client.call_tool("check_draft", tool_arguments(rpglms.case))
    [traded] = rpglms.traded
    assert dict(httpx2.QueryParams(traded.content.decode())) == {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": "the-teachers-token",
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "resource": "http://rpglms/v1/import",
        "scope": "courses:read",
    }
    basic = httpx2.BasicAuth("rpglms-mcp", "a%20key%2Fwith%2Bmarks")
    expected = next(basic.sync_auth_flow(httpx2.Request("GET", "http://x")))
    assert traded.headers["authorization"] == expected.headers["authorization"]
    [asked] = rpglms.asked
    assert "the-teachers-token" not in str(asked.headers) + asked.content.decode()


@pytest.mark.parametrize(
    ("refusal", "says"),
    [
        ('{"error": "invalid_request"}', "This connection to RPGLMS has ended."),
        ('{"error": "invalid_target"}', "RPGLMS couldn't answer (status 400)."),
        ("Bad Request", "RPGLMS couldn't answer (status 400)."),
    ],
)
async def test_only_a_dead_connection_is_called_one(refusal: str, says: str) -> None:
    """Connecting again won't fix a mistake in this server's own settings."""
    rpglms = FakeRpglms(CASES["courses"], trade_refused=refusal)
    with signed_in():
        async with assistant(httpx2.MockTransport(rpglms)) as client:
            result = await client.call_tool("list_courses", {})
    assert result.is_error
    assert says in str(result.content)
    assert rpglms.asked == []


@pytest.mark.parametrize("name", CASES)
async def test_the_stand_in_agrees_with_rpglms(name: str) -> None:
    """Its wording is its own. Its verdict, lines and counts are not."""
    case = CASES[name]
    courses = [Course(**c | {"terms": tuple(c["terms"])}) for c in case.get("courses", [])]
    app, signin = build_standin("http://standin", "http://mcp/mcp", {"sam": courses})
    bearer = KEY
    if "courses" in case:
        grant = Grant("sam", DEMO_CLIENT.client_id, ("courses:read",), ends=float("inf"))
        signin._grants[grant.id] = grant
        bearer = signin.sign(grant, signin.import_routes, grant.scopes, 60)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://standin"
    ) as http:
        response = await http.request(
            case["method"],
            case["path"],
            json=case.get("request"),
            headers={"Authorization": f"Bearer {bearer}"},
        )
    assert response.status_code == case["status"]
    assert outline(response.json()) == outline(case["response"])


@pytest.mark.parametrize(
    ("name", "says"),
    [("bad-request", "status 400"), ("unit-no-such-course", "no course with that id")],
)
async def test_a_refused_request_is_an_error(name: str, says: str) -> None:
    case = CASES[name]
    arguments = tool_arguments(case) | {"kind": "unit_guide"}
    with signed_in():
        async with assistant(httpx2.MockTransport(FakeRpglms(case))) as client:
            result = await client.call_tool("check_draft", arguments)
    assert result.is_error
    assert says in str(result.content)


async def test_course_tools_need_a_signed_in_teacher(caplog: pytest.LogCaptureFixture) -> None:
    course = {"kind": "unit_guide", "draft": "x", "course_id": "c1"}
    async with assistant(answers(500, {})) as client:
        for tool, arguments in (("list_courses", {}), ("check_draft", course)):
            result = await client.call_tool(tool, arguments)
            assert result.is_error
            assert "isn't allowed to see courses" in str(result.content)
    assert "courses failed" in caplog.text
    assert "check failed" in caplog.text


def tool_arguments(case: dict[str, Any]) -> dict[str, Any]:
    request = dict(case["request"])
    return {"draft": request.pop("text"), **request}


def outline(response: dict[str, Any]) -> object:
    if "problems" not in response:
        return response
    return (
        response["ready"],
        [(p["line"], p["severity"], p["fix"] is None) for p in response["problems"]],
        response["counts"],
        response["questions"],
    )
