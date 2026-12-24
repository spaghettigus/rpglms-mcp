"""What the sign-in page refuses, even when the person says yes."""

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx2
import pytest

from spec.signin.target import CALLBACK, CLAUDE_CODE, Ask, Standin, Target

CLIENTS: list[dict[str, Any]] = json.loads((Path(__file__).parent / "clients.json").read_text())
LISTED = [(c["client_id"], uri) for c in CLIENTS for uri in c["redirect_uris"]]
CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"
VS_CODE = "https://vscode.dev/oauth/client-metadata.json"


@pytest.mark.parametrize(("client_id", "redirect_uri"), LISTED)
async def test_each_listed_assistant_gets_a_code(
    target: Target, client_id: str, redirect_uri: str
) -> None:
    ask = target.ask(client_id=client_id, redirect_uri=redirect_uri)
    answer = await target.answer(ask)
    assert answer is not None
    assert set(answer) == {"code", "state", "iss"}
    assert answer["state"] == ask.query["state"]
    assert answer["iss"] == target.issuer["issuer"]


@pytest.mark.parametrize(
    ("client_id", "redirect_uri"),
    [
        (CLAUDE_CODE, "http://localhost:1/callback"),
        (CLAUDE_CODE, "http://127.0.0.1:65535/callback"),
        (VS_CODE, "http://127.0.0.1:50123/"),
    ],
)
async def test_an_assistant_on_this_computer_may_use_any_port(
    target: Target, client_id: str, redirect_uri: str
) -> None:
    answer = await target.answer(target.ask(client_id=client_id, redirect_uri=redirect_uri))
    assert answer is not None
    assert "code" in answer


@pytest.mark.parametrize(
    ("client_id", "redirect_uri"),
    [
        ("https://evil.example/client.json", CALLBACK),
        (CLAUDE_CODE + "/", CALLBACK),
        (None, CALLBACK),
        (CLAUDE_CODE, None),
        (CLAUDE_CODE, "https://evil.example/callback"),
        (CLAUDE_CODE, "https://localhost:50123/callback"),
        (CLAUDE_CODE, "http://localhost:50123/callback/"),
        (CLAUDE_CODE, "http://localhost:50123/other"),
        (CLAUDE_CODE, "http://localhost:50123/callback?next=x"),
        (CLAUDE_CODE, "http://localhost:50123/callback#x"),
        (CLAUDE_CODE, "http://localhost:50123"),
        (CLAUDE_CODE, "http://localhost.evil.example/callback"),
        (CLAUDE_CODE, "http://127.0.0.1.evil.example/callback"),
        (CLAUDE_CODE, "http://127.0.0.1@evil.example/callback"),
        (CLAUDE_CODE, "http://localhost:50123@evil.example/callback"),
        (CLAUDE_CODE, "http://localhost:50123\\@evil.example/callback"),
        (CLAUDE_CODE, "http://localhost:50123/callback\n"),
        (CLAUDE_CODE, "http://127.1:50123/callback"),
        # Also this computer, but by a name this assistant didn't list.
        (CLAUDE_CODE, "http://[::1]:50123/callback"),
        (VS_CODE, "http://localhost:50123/"),
        (CLAUDE_CODE, "http://0.0.0.0:50123/callback"),
        (CLAUDE_CODE, "javascript:alert(1)//localhost/callback"),
        # Another assistant's address, and a port on one that isn't this computer.
        (CLAUDE, CALLBACK),
        (CLAUDE_CODE, "https://claude.ai/api/mcp/auth_callback"),
        (CLAUDE, "https://claude.ai:8443/api/mcp/auth_callback"),
        (CLAUDE, "https://claude.ai/api/mcp/auth_callback/"),
        # VS Code lists this one itself. That page sends the code on to whatever address the request
        # names, so it isn't on this list.
        (VS_CODE, "https://vscode.dev/redirect"),
    ],
)
async def test_nobody_is_sent_to_an_address_off_the_list(
    target: Target, client_id: str | None, redirect_uri: str | None
) -> None:
    ask = target.ask(client_id=client_id, redirect_uri=redirect_uri)
    assert await target.answer(ask) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"code_challenge": None},
        {"code_challenge": ""},
        {"code_challenge": "short"},
        {"code_challenge_method": "plain"},
        {"code_challenge_method": None},
        {"response_type": "token"},
        {"response_type": None},
        {"resource": None},
        {"resource": "https://evil.example/mcp"},
        {"scope": "admin"},
    ],
    ids=str,
)
async def test_a_request_that_isnt_right_gets_no_code(
    target: Target, changes: dict[str, str | None]
) -> None:
    """It goes back as an error, which says who it's from just as a yes does."""
    ask = target.ask(**changes)
    answer = await target.answer(ask)
    assert answer is not None
    assert "code" not in answer
    assert answer["error"]
    assert answer["state"] == ask.query["state"]
    assert answer["iss"] == target.issuer["issuer"]


async def test_almost_the_right_server_gets_no_code(target: Target) -> None:
    root = target.address.rpartition("/")[0]
    for almost in (root, f"{root}/", f"{target.address}/", f"{target.address}?x=1"):
        answer = await target.answer(target.ask(resource=almost))
        assert answer is not None
        assert "code" not in answer


@pytest.mark.parametrize("name", ["client_id", "redirect_uri", "resource", "code_challenge"])
async def test_saying_something_twice_is_refused(target: Target, name: str) -> None:
    """Two programs reading the same request could each believe a different one."""
    right = urlencode(target.ask().query)
    wrong = urlencode({name: "https://evil.example/callback"})
    for twice in (f"{right}&{wrong}", f"{wrong}&{right}"):
        assert await target.answer_to(twice) is None


async def test_a_no_is_carried_back_as_a_no(target: Target, standin: Standin) -> None:
    said = await answer_on_page(target, target.ask(), allow=False)
    back = dict(parse_qsl(urlsplit(said.json()["redirect"]).query))
    assert back["error"] == "access_denied"
    assert back["iss"] == target.issuer["issuer"]
    assert "code" not in back


@pytest.mark.parametrize(
    "changes",
    [
        {"client_id": "https://evil.example/client.json"},
        {"redirect_uri": "https://evil.example/callback"},
        {"code_challenge_method": "plain"},
        {"resource": "https://evil.example/mcp"},
    ],
    ids=str,
)
async def test_the_yes_checks_the_request_again(
    target: Target, standin: Standin, changes: dict[str, str]
) -> None:
    """A page can be changed between the moment it was checked and the click."""
    said = await answer_on_page(target, target.ask(**changes), allow=True)
    assert said.status_code == 400
    assert "redirect" not in said.json()


async def answer_on_page(target: Target, ask: Ask, *, allow: bool) -> httpx2.Response:
    """The click itself, without the page in front of it."""
    page = target.issuer["authorization_endpoint"]
    session = (await target.http.post(f"{page}/session", json={"person": "sam"})).json()["session"]
    return await target.http.post(
        f"{page}/answer",
        json={"request": urlencode(ask.query), "allow": allow},
        headers={"Authorization": f"Bearer {session}"},
    )


@pytest.mark.parametrize(
    ("client_id", "redirect_uri", "name", "host", "warns"),
    [
        (CLAUDE_CODE, CALLBACK, "Claude Code", "localhost", True),
        (CLAUDE, "https://claude.ai/api/mcp/auth_callback", "Claude", "claude.ai", False),
    ],
)
async def test_the_page_says_who_is_asking_and_where_the_answer_goes(
    target: Target,
    standin: Standin,
    client_id: str,
    redirect_uri: str,
    name: str,
    host: str,
    warns: bool,
) -> None:
    query = urlencode(target.ask(client_id=client_id, redirect_uri=redirect_uri).query)
    page = await target.http.get(f"{target.issuer['authorization_endpoint']}?{query}")
    assert f"Connect {name} to RPGLMS?" in page.text
    assert f"Your answer goes to <strong>{host}</strong>." in page.text
    assert ("a program on this computer" in page.text) is warns
    assert "Check drafts" in page.text
    assert "which of a draft&#x27;s terms they already have" in page.text
    less = urlencode(target.ask(scope="drafts:check").query)
    page = await target.http.get(f"{target.issuer['authorization_endpoint']}?{less}")
    assert "the courses you can edit" not in page.text


async def test_an_unknown_scope_is_dropped(target: Target) -> None:
    ask = target.ask(scope="drafts:check admin offline_access")
    answer = await target.answer(ask)
    assert answer is not None
    tokens = await target.token(
        {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "client_id": CLAUDE_CODE,
            "redirect_uri": CALLBACK,
            "code_verifier": ask.verifier,
        }
    )
    assert tokens.json()["scope"] == "drafts:check"
