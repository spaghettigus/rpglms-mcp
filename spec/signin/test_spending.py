"""Codes and refresh tokens, in the wrong hands or used twice."""

import asyncio
from urllib.parse import urlencode

import pytest

from spec.signin.target import CLAUDE_CODE, Ask, Target

DAY = 24 * 3600
VS_CODE = "https://vscode.dev/oauth/client-metadata.json"


async def test_a_code_becomes_a_token_that_nobody_stores_on_the_way(target: Target) -> None:
    reply = await target.token((await target.code())[1])
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "no-store"
    tokens = reply.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] <= 600
    assert (await target.call(tokens["access_token"])).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"code_verifier": None},
        {"code_verifier": "a" * 43},
        {"client_id": VS_CODE},
        {"client_id": None},
        {"redirect_uri": "http://localhost:50124/callback"},
        {"redirect_uri": None},
        {"resource": "https://evil.example/mcp"},
        {"code": "a-guess"},
        {"grant_type": "password"},
        {"grant_type": "client_credentials"},
        {"grant_type": None},
    ],
    ids=str,
)
async def test_a_code_alone_is_worth_nothing(target: Target, change: dict[str, str | None]) -> None:
    _, form = await target.code()
    reply = await target.token(form | change)
    assert reply.status_code == 400
    assert "access_token" not in reply.json()
    assert reply.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("secret", ["", "short", "a" * 42, "a" * 129, "\u00e9" * 43])
async def test_a_secret_that_could_be_guessed_is_refused(target: Target, secret: str) -> None:
    right = target.ask().query
    del right["code_challenge"]
    _, form = await target.code(Ask(right, verifier=secret))
    assert (await target.token(form)).status_code == 400


@pytest.mark.parametrize("name", ["code", "client_id", "resource", "scope"])
async def test_saying_something_twice_is_refused(target: Target, name: str) -> None:
    _, form = await target.code()
    twice = f"{urlencode(form)}&{name}=x&{name}=x"
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    for page in ("token_endpoint", "revocation_endpoint"):
        reply = await target.http.post(target.issuer[page], content=twice, headers=headers)
        assert (reply.status_code, reply.json()["error"]) == (400, "invalid_request")
        junk = await target.http.post(target.issuer[page], content=b"\xff=\xff", headers=headers)
        assert junk.status_code == 400


async def test_a_wrong_guess_uses_the_code_up(target: Target) -> None:
    _, form = await target.code()
    await target.token(form | {"code_verifier": "a" * 43})
    assert (await target.token(form)).json()["error"] == "invalid_grant"


async def test_a_code_used_twice_ends_the_connection(target: Target) -> None:
    """Two people have it, and there's no telling which one is the thief."""
    _, form = await target.code()
    tokens = (await target.token(form)).json()
    assert (await target.token(form)).json()["error"] == "invalid_grant"
    assert (await target.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    courses = await target.call(tokens["access_token"], "list_courses")
    assert "has ended" in courses.text


async def test_two_at_once_cannot_both_spend_a_code(target: Target) -> None:
    """Looking whether a code was used and marking it have to be one step."""
    for _ in range(5):
        _, form = await target.code()
        replies = await asyncio.gather(*(target.token(form) for _ in range(4)))
        tokens = [reply.json() for reply in replies if reply.status_code == 200]
        assert len(tokens) <= 1
        for got in tokens:
            assert (await target.refresh(got["refresh_token"])).status_code == 400


async def test_a_code_lasts_a_minute(target: Target) -> None:
    for wait, status in ((55, 200), (61, 400)):
        _, form = await target.code()
        await target.wait(wait)
        assert (await target.token(form)).status_code == status


async def test_each_refresh_brings_a_new_token(target: Target) -> None:
    first = await target.connect()
    second = (await target.refresh(first["refresh_token"])).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert (await target.call(second["access_token"])).status_code == 200
    assert (await target.refresh(second["refresh_token"])).status_code == 200


async def test_a_lost_reply_signs_nobody_out(target: Target) -> None:
    first = await target.connect()
    await target.refresh(first["refresh_token"])  # The assistant never heard back.
    again = await target.refresh(first["refresh_token"])
    assert again.status_code == 200
    assert (await target.refresh(again.json()["refresh_token"])).status_code == 200


async def test_an_old_refresh_token_ends_the_connection(target: Target) -> None:
    first = await target.connect()
    second = (await target.refresh(first["refresh_token"])).json()
    await target.wait(20)
    assert (await target.refresh(first["refresh_token"])).status_code == 200
    await target.wait(11)  # Asking in between didn't buy more time.
    assert (await target.refresh(first["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await target.refresh(second["refresh_token"])).json()["error"] == "invalid_grant"


async def test_a_refresh_token_works_only_for_the_assistant_that_got_it(target: Target) -> None:
    tokens = await target.connect()
    for change in ({"client_id": VS_CODE}, {"resource": "https://evil.example/mcp"}):
        assert (await target.refresh(tokens["refresh_token"], **change)).status_code == 400
    assert (await target.refresh(tokens["refresh_token"])).status_code == 200


async def test_a_refresh_can_ask_for_less_and_never_gets_more(target: Target) -> None:
    drafts_only = (await target.code(target.ask(scope="drafts:check")))[1]
    tokens = (await target.token(drafts_only)).json()
    more = await target.refresh(tokens["refresh_token"], scope="drafts:check courses:read admin")
    assert more.json()["scope"] == "drafts:check"
    assert "isn't allowed" in (await target.call(more.json()["access_token"], "list_courses")).text

    tokens = await target.connect()
    less = (await target.refresh(tokens["refresh_token"], scope="drafts:check")).json()
    assert less["scope"] == "drafts:check"
    assert "isn't allowed" in (await target.call(less["access_token"], "list_courses")).text
    nothing = await target.refresh(less["refresh_token"], scope="admin")
    assert (nothing.status_code, nothing.json()["error"]) == (400, "invalid_scope")
    again = (await target.refresh(less["refresh_token"])).json()
    assert again["scope"] == "drafts:check courses:read", "what the person allowed is still there"


async def test_signing_out_works_with_a_token_that_has_run_out(target: Target) -> None:
    tokens = await target.connect()
    await target.wait(601)
    assert (await target.revoke(tokens["access_token"])).status_code == 200
    assert (await target.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"


async def test_a_connection_ends_after_a_month_unused(target: Target) -> None:
    tokens = await target.connect()
    await target.wait(30 * DAY)
    assert (await target.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"


async def test_a_connection_ends_after_ninety_days(target: Target) -> None:
    refresh_token = (await target.connect())["refresh_token"]
    for _ in range(4):
        await target.wait(20 * DAY)
        reply = await target.refresh(refresh_token)
        assert reply.status_code == 200
        refresh_token = reply.json()["refresh_token"]
    await target.wait(11 * DAY)
    assert (await target.refresh(refresh_token)).json()["error"] == "invalid_grant"


async def test_an_assistant_can_end_its_own_connection_and_no_other(target: Target) -> None:
    tokens = await target.connect()
    assert (await target.revoke(tokens["refresh_token"], VS_CODE)).status_code == 200
    kept = await target.refresh(tokens["refresh_token"])
    assert kept.status_code == 200, "another assistant asked, so nothing ended"
    assert (await target.revoke("a-guess")).status_code == 200, "and a guess learns nothing"
    refresh_token = kept.json()["refresh_token"]
    assert (await target.revoke(refresh_token, CLAUDE_CODE)).status_code == 200
    assert (await target.refresh(refresh_token)).json()["error"] == "invalid_grant"
    assert "has ended" in (await target.call(tokens["access_token"], "list_courses")).text
    tokens = await target.connect()
    assert (await target.revoke(tokens["access_token"])).status_code == 200
    assert (await target.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    for nobody in ({}, {"client_id": ""}):
        form = nobody | {"token": tokens["refresh_token"]}
        reply = await target.http.post(target.issuer["revocation_endpoint"], data=form)
        assert reply.status_code == 400, "a yes would sound as if it had ended"
    # The README says so: the last token still opens what isn't about a course.
    assert (await target.call(tokens["access_token"])).status_code == 200
