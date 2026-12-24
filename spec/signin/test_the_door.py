"""Tokens that were changed, made up, or meant for somebody else."""

import json
from base64 import urlsafe_b64decode, urlsafe_b64encode
from hashlib import sha256
from hmac import digest
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from jwt.algorithms import ECAlgorithm

from demo.standin import KEY
from spec.signin.target import Standin, Target


def unpack(part: str) -> dict[str, Any]:
    unpacked: dict[str, Any] = json.loads(urlsafe_b64decode(part + "=="))
    return unpacked


def pack(part: dict[str, Any]) -> str:
    return urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=").decode()


def rpglms(target: Target, path: str) -> str:
    at = urlsplit(target.issuer["token_endpoint"])
    return f"{at.scheme}://{at.netloc}{path}"


async def assert_shut(target: Target, token: str) -> None:
    refused = await target.call(token)
    assert refused.status_code == 401
    assert 'error="invalid_token"' in refused.headers["www-authenticate"]


async def test_a_changed_token_is_refused(target: Target) -> None:
    head, claims, signature = (await target.connect())["access_token"].split(".")
    later = pack(unpack(claims) | {"exp": unpack(claims)["exp"] + 9999})
    somebody = pack(unpack(claims) | {"sub": "somebody-else"})
    unsigned = pack(unpack(head) | {"alg": "none"})
    for token in (
        f"{head}.{later}.{signature}",
        f"{head}.{somebody}.{signature}",
        f"{head}.{claims}.{signature[:-4]}AAAA",
        f"{head}.{claims}.",
        f"{unsigned}.{claims}.",
        f"{unsigned}.{claims}.{signature}",
        claims,
        "a-guess",
    ):
        await assert_shut(target, token)
    if target.standin:  # Over a real connection, no client sends a header that ends in a space.
        await assert_shut(target, "")


async def test_the_public_key_cannot_sign(target: Target) -> None:
    """The oldest trick: sign with the key everyone can read, and hope it's taken for a password."""
    head, claims, _ = (await target.connect())["access_token"].split(".")
    keys = (await target.http.get(target.issuer["jwks_uri"])).json()["keys"]
    assert not any("d" in key for key in keys), "that would be the private half"
    [public] = [key for key in keys if key["kid"] == unpack(head)["kid"]]
    signed = f"{pack(unpack(head) | {'alg': 'HS256'})}.{claims}"
    pem = jwt.PyJWK(public).key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    for password in (pem, pem.strip(), json.dumps(public).encode(), public["x"].encode()):
        mac = urlsafe_b64encode(digest(password, signed.encode(), sha256)).rstrip(b"=").decode()
        await assert_shut(target, f"{signed}.{mac}")


async def test_somebody_elses_key_cannot_sign(target: Target) -> None:
    head, claims, _ = (await target.connect())["access_token"].split(".")
    mine = ec.generate_private_key(ec.SECP256R1())
    here_it_is = ECAlgorithm.to_jwk(mine.public_key(), as_dict=True)
    for header in (
        unpack(head),
        unpack(head) | {"kid": "mine"},
        unpack(head) | {"jwk": here_it_is},
        unpack(head) | {"jku": "https://evil.example/keys"},
    ):
        await assert_shut(target, jwt.encode(unpack(claims), mine, "ES256", header))


async def test_only_an_access_token_in_the_header_opens_it(target: Target) -> None:
    tokens = await target.connect()
    await assert_shut(target, tokens["refresh_token"])
    in_the_address = await target.http.post(
        f"{target.address}?access_token={tokens['access_token']}", json={}
    )
    assert in_the_address.status_code == 401


async def test_rpglms_takes_no_token_meant_for_the_mcp_server(target: Target) -> None:
    token = (await target.connect())["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    refused = await target.http.get(rpglms(target, "/v1/import/courses"), headers=headers)
    assert refused.status_code == 401


def trade(target: Target, token: str) -> dict[str, str]:
    return {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": token,
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "resource": rpglms(target, "/v1/import"),
        "scope": "courses:read",
    }


async def test_only_the_mcp_server_can_trade_a_token(target: Target) -> None:
    form = trade(target, (await target.connect())["access_token"])
    page = target.issuer["token_endpoint"]
    for sent in (b"", b"Basic cnBnbG1zLW1jcDphLWd1ZXNz", b"Basic \xe9"):
        refused = await target.http.post(page, data=form, headers={b"Authorization": sent})
        assert (refused.status_code, refused.json()["error"]) == (401, "invalid_client")


async def test_the_servers_own_key_opens_nobodys_courses(target: Target, standin: Standin) -> None:
    own_key = {"Authorization": f"Bearer {KEY}"}
    for course in ("c-rivers", "c-nothing"):
        draft = {"kind": "unit_guide", "text": "x", "course_id": course}
        page = rpglms(target, "/v1/import/check")
        assert (await target.http.post(page, json=draft, headers=own_key)).status_code == 401
    page = rpglms(target, "/v1/import/courses")
    assert (await target.http.get(page, headers=own_key)).status_code == 401
    own = httpx2.BasicAuth("rpglms-mcp", KEY)
    page = target.issuer["token_endpoint"]
    for change in (
        {"subject_token": "a-guess"},
        {"subject_token_type": "urn:ietf:params:oauth:token-type:refresh_token"},
        {"resource": target.address},
        {"resource": rpglms(target, "/")},
        {"scope": "drafts:check"},
    ):
        form = trade(target, (await target.connect())["access_token"])
        assert (await target.http.post(page, data=form, auth=own)).status_code == 200
        refused = await target.http.post(page, data=form | change, auth=own)
        assert refused.status_code == 400
        assert "access_token" not in refused.json()
    drafts_only = (await target.code(target.ask(scope="drafts:check")))[1]
    drafts_only = trade(target, (await target.token(drafts_only)).json()["access_token"])
    assert (await target.http.post(page, data=drafts_only, auth=own)).status_code == 400
    standin.late = 600
    assert (await target.http.post(page, data=form, auth=own)).status_code == 400, "too old"


async def test_a_well_signed_token_for_somewhere_else_is_refused(
    target: Target, standin: Standin
) -> None:
    await target.connect()
    [grant] = standin.signin._grants.values()
    sign, scopes = standin.signin.sign, grant.scopes
    assert (await target.call(sign(grant, target.address, scopes, 60))).status_code == 200
    for audience in ("https://mcp.example", "https://evil.example/mcp", target.address + "/x"):
        await assert_shut(target, sign(grant, audience, scopes, 60))
    # The one it trades for opens the import routes, and not this server.
    await assert_shut(target, sign(grant, standin.signin.import_routes, scopes, 60))
    standin.late = -3600
    await assert_shut(target, sign(grant, target.address, scopes, 60))
    standin.late = 3600
    await assert_shut(target, sign(grant, target.address, scopes, 60))


async def test_a_token_that_is_some_other_kind_is_refused(target: Target, standin: Standin) -> None:
    head, claims, _ = (await target.connect())["access_token"].split(".")
    signer = standin.signin._signer
    for header, changes in (
        ({"typ": "JWT"}, {}),
        ({}, {"iss": "https://evil.example"}),
        ({}, {"iss": target.issuer["issuer"] + "/"}),
        ({}, {"aud": [target.address, "https://evil.example"]}),
    ):
        made = jwt.encode(unpack(claims) | changes, signer, "ES256", unpack(head) | header)
        await assert_shut(target, made)
    nameless = {"typ": "at+jwt"}
    await assert_shut(target, jwt.encode(unpack(claims), signer, "ES256", nameless))
    for missing in ("exp", "iat", "aud", "iss", "sub", "client_id", "scope"):
        fewer = {name: value for name, value in unpack(claims).items() if name != missing}
        await assert_shut(target, jwt.encode(fewer, signer, "ES256", unpack(head)))


async def test_a_traded_token_dies_with_the_connection(target: Target, standin: Standin) -> None:
    tokens = await target.connect()
    [grant] = standin.signin._grants.values()
    page, routes = rpglms(target, "/v1/import/courses"), standin.signin.import_routes

    async def opens(token: str) -> bool:
        headers = {"Authorization": f"Bearer {token}"}
        status = (await target.http.get(page, headers=headers)).status_code
        assert status in (200, 401)
        return status == 200

    traded = standin.signin.sign(grant, routes, ("courses:read",), 60)
    assert await opens(traded)
    assert not await opens(standin.signin.sign(grant, routes, ("drafts:check",), 60))
    head, claims, _ = traded.split(".")
    session = jwt.encode(unpack(claims), standin.signin._signer, "ES256", {"typ": "JWT"})
    assert not await opens(session), "signed with the right key, but some other kind"
    fewer = {name: value for name, value in unpack(claims).items() if name != "scope"}
    assert not await opens(jwt.encode(fewer, standin.signin._signer, "ES256", unpack(head)))
    standin.late = 60
    assert not await opens(traded)
    standin.late = 90 * 24 * 3600
    assert not await opens(standin.signin.sign(grant, routes, ("courses:read",), 60))
    standin.late = 0
    await target.revoke(tokens["refresh_token"])
    assert not await opens(traded)


async def test_a_token_does_only_what_the_person_allowed(target: Target, standin: Standin) -> None:
    await target.connect()
    [grant] = standin.signin._grants.values()
    drafts_only = standin.signin.sign(grant, target.address, ("drafts:check",), 60)
    assert (await target.call(drafts_only)).json()["result"]["isError"] is False
    for tool, arguments in (
        ("list_courses", {}),
        ("check_draft", {"kind": "unit_guide", "draft": "x", "course_id": "c-rivers"}),
    ):
        refused = (await target.call(drafts_only, tool, **arguments)).json()["result"]
        assert refused["isError"] is True
        assert "isn't allowed to see courses" in refused["content"][0]["text"]
    courses_only = standin.signin.sign(grant, target.address, ("courses:read",), 60)
    refused_outright = await target.call(courses_only)
    assert refused_outright.status_code == 403
    assert 'error="insufficient_scope"' in refused_outright.headers["www-authenticate"]


async def test_a_person_sees_only_their_own_courses(target: Target) -> None:
    somebody_else = target.approve_other
    if somebody_else is None:
        pytest.skip("needs a second person")
    mine = (await target.connect())["access_token"]
    target.approve = somebody_else
    theirs = (await target.connect())["access_token"]

    async def courses(token: str) -> dict[str, str]:
        listed = (await target.call(token, "list_courses")).json()["result"]["structuredContent"]
        return {course["id"]: course["title"] for course in listed["courses"]}

    seen = {token: await courses(token) for token in (mine, theirs)}
    assert seen[mine] and seen[theirs], "both need a course for this to show anything"
    for token, other in ((mine, theirs), (theirs, mine)):
        answers = set()
        for course in [*(seen[other].keys() - seen[token].keys()), "c-nothing"]:
            arguments = {"kind": "unit_guide", "draft": "x", "course_id": course}
            refused = (await target.call(token, "check_draft", **arguments)).json()["result"]
            assert refused["isError"] is True
            answers.add(refused["content"][0]["text"])
        assert len(seen[other].keys() - seen[token].keys()) > 0
        assert len(answers) == 1, "somebody's course and no course look the same"


async def test_only_a_signed_in_person_can_say_yes(target: Target, standin: Standin) -> None:
    """Another site can send a person's browser here, but it can't add the header."""
    page = rpglms(target, "/connect/answer")
    asked = {"request": urlencode(target.ask().query), "allow": True}
    for headers in ({}, {"Authorization": "Bearer a-guess"}, {"Cookie": "session=a-guess"}):
        assert (await target.http.post(page, json=asked, headers=headers)).status_code == 401
    session = await target.http.post(rpglms(target, "/connect/session"), json={"person": "sam"})
    signed_in = {"Authorization": f"Bearer {session.json()['session']}"}
    said_yes = await target.http.post(page, json=asked, headers=signed_in)
    assert "code=" in said_yes.json()["redirect"]
