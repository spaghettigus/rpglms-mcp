"""A toy version of how RPGLMS signs people in, so all of it runs on a laptop with no account.

RPGLMS's own half isn't live yet. It has to keep the same rules, and `spec/signin` can attack both.
One thing is missing here: who may connect. RPGLMS will want an invite, and it will turn away guests
and children. Here you pick one of two made-up teachers. Everything is kept in memory and gone when
it stops.
"""

import html
import json
import re
import secrets
import time
from base64 import b64encode, urlsafe_b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

SCOPES = {
    "drafts:check": "Check drafts with RPGLMS's own import check",
    "courses:read": "See the names and sizes of the courses you can edit, and which of a draft's "
    "terms they already have",
}
COURSES = "courses:read"

CODE_LASTS = 60
ACCESS_LASTS = 10 * 60
TRADED_LASTS = 60
IDLE = 30 * 24 * 3600
AT_MOST = 90 * 24 * 3600
# An assistant that never got the reply may ask again with the same refresh token for this long.
ASK_AGAIN = 30

ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"
EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"


@dataclass(frozen=True)
class Client:
    client_id: str
    name: str
    redirect_uris: tuple[str, ...]


DEMO_CLIENT = Client(
    "https://demo.example/assistant.json", "The demo's assistant", ("http://127.0.0.1/callback",)
)


def _listed_clients() -> dict[str, Client]:
    """The real list, which RPGLMS tests itself against too, and the demo's own assistant."""
    file = Path(__file__).parent.parent / "spec" / "signin" / "clients.json"
    listed = [
        Client(c["client_id"], c["name"], tuple(c["redirect_uris"]))
        for c in json.loads(file.read_text())
    ]
    return {client.client_id: client for client in [*listed, DEMO_CLIENT]}


_LOOPBACK = re.compile(
    r"(?P<host>http://(?:localhost|127\.0\.0\.1|\[::1\]))(?::\d{1,5})?(?P<path>/[^?#]*)"
)


def _without_port(uri: str) -> tuple[str, str] | None:
    here = _LOOPBACK.fullmatch(uri)
    return (here["host"], here["path"]) if here else None


def redirect_is_listed(asked: str, client: Client) -> bool:
    """Exactly one on the list. An address on the person's own computer may use any port, because
    the assistant takes whichever is free."""
    if asked in client.redirect_uris:
        return True
    here = _without_port(asked)
    return here is not None and here in map(_without_port, client.redirect_uris)


@dataclass
class Grant:
    """One person's yes to one assistant. Its id is random, and it's all a token says about them."""

    person: str
    client_id: str
    scopes: tuple[str, ...]
    ends: float
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    ended: bool = False


@dataclass
class Code:
    grant: Grant
    redirect_uri: str
    challenge: str
    expires: float
    used: bool = False


@dataclass
class Refresh:
    grant: Grant
    expires: float
    used_at: float | None = None


class Refused(Exception):
    """No, in the words of the OAuth spec."""

    def __init__(self, error: str, why: str, status: int = 400) -> None:
        super().__init__(why)
        self.error = error
        self.why = why
        self.status = status


@dataclass(frozen=True)
class Asked:
    """A sign-in request that names a listed assistant and an address on its list."""

    client: Client
    redirect_uri: str
    state: str | None
    scopes: tuple[str, ...]
    challenge: str
    refused: Refused | None

    def back(self, issuer: str, **answer: str) -> str:
        """Where the browser goes next. `iss` says who answered, on a no as well as a yes."""
        state = {} if self.state is None else {"state": self.state}
        return f"{self.redirect_uri}?{urlencode(answer | state | {'iss': issuer})}"


class SignIn:
    """`url` is where this answers, `resource` the MCP server it signs people in to, and `key` the
    secret that server proves itself with. `people` maps a made-up teacher's id to their name."""

    def __init__(
        self,
        url: str,
        resource: str,
        key: str,
        people: Mapping[str, str],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.url = url
        self.resource = resource
        self.import_routes = f"{url}/v1/import"
        self._key = key
        self._people = people
        self._clock = clock
        self._clients = _listed_clients()
        self._signer = ec.generate_private_key(ec.SECP256R1())
        self._signer_name = secrets.token_urlsafe(8)
        self._sessions: dict[str, str] = {}
        self._codes: dict[str, Code] = {}
        self._refreshes: dict[str, Refresh] = {}
        self._grants: dict[str, Grant] = {}
        self.routes = [
            Route("/.well-known/oauth-authorization-server", self._metadata),
            Route("/oauth/jwks", self._jwks),
            Route("/connect", self._page),
            Route("/connect/session", self._sign_in, methods=["POST"]),
            Route("/connect/answer", self._answer, methods=["POST"]),
            Route("/oauth/token", self._token, methods=["POST"]),
            Route("/oauth/revoke", self._revoke, methods=["POST"]),
        ]

    # What an assistant and the MCP server read first.

    async def _metadata(self, _: Request) -> Response:
        return JSONResponse(
            {
                "issuer": self.url,
                "authorization_endpoint": f"{self.url}/connect",
                "token_endpoint": f"{self.url}/oauth/token",
                "revocation_endpoint": f"{self.url}/oauth/revoke",
                "jwks_uri": f"{self.url}/oauth/jwks",
                "scopes_supported": list(SCOPES),
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_methods_supported": ["none"],
                "revocation_endpoint_auth_methods_supported": ["none"],
                "code_challenge_methods_supported": ["S256"],
                "client_id_metadata_document_supported": True,
                "authorization_response_iss_parameter_supported": True,
            }
        )

    async def _jwks(self, _: Request) -> Response:
        public = ECAlgorithm.to_jwk(self._signer.public_key(), as_dict=True)
        about = {"kid": self._signer_name, "alg": "ES256", "use": "sig"}
        return JSONResponse({"keys": [public | about]})

    # The page where a person says yes or no.

    def _read(self, query: str) -> Asked:
        """Refuses outright when the assistant or the address isn't listed, because then there's
        nowhere safe to send the browser. Anything else wrong goes back to the assistant."""
        given = _only_once(query)
        client = self._clients.get(given.get("client_id", ""))
        if client is None:
            raise Refused("invalid_client", "RPGLMS doesn't know this assistant.")
        redirect_uri = given.get("redirect_uri", "")
        if not redirect_is_listed(redirect_uri, client):
            raise Refused("invalid_request", f"{client.name} doesn't use this return address.")
        scopes = tuple(s for s in SCOPES if s in given.get("scope", " ".join(SCOPES)).split())
        challenge = given.get("code_challenge", "")
        refused = None
        if given.get("response_type") != "code":
            refused = Refused("unsupported_response_type", "Only a code can be asked for.")
        elif given.get("code_challenge_method") != "S256" or not _is_sha256(challenge):
            refused = Refused("invalid_request", "PKCE with S256 is required.")
        elif given.get("resource") != self.resource:
            refused = Refused("invalid_target", "The request has to name the MCP server.")
        elif not scopes:
            refused = Refused("invalid_scope", "Nothing it asked for exists.")
        return Asked(client, redirect_uri, given.get("state"), scopes, challenge, refused)

    async def _page(self, request: Request) -> Response:
        nonce = secrets.token_urlsafe(16)
        headers = {
            "Cache-Control": "no-store",
            "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; "
            f"style-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
        }
        try:
            asked = self._read(request.url.query)
        except Refused as no:
            return HTMLResponse(_refusal_page(no.why, nonce), no.status, headers)
        if asked.refused:
            answer = {"error": asked.refused.error, "error_description": asked.refused.why}
            return Response(None, 303, headers | {"Location": asked.back(self.url, **answer)})
        return HTMLResponse(_consent_page(asked, self._people, nonce), headers=headers)

    async def _sign_in(self, request: Request) -> Response:
        """Stands for RPGLMS's own sign-in, by email, Google or Apple."""
        person = str((await request.json()).get("person"))
        if person not in self._people:
            return JSONResponse({"error": "nobody by that name"}, 404)
        session = secrets.token_urlsafe(32)
        self._sessions[_hash(session)] = person
        return JSONResponse({"session": session})

    async def _answer(self, request: Request) -> Response:
        """The page sends the session in a header and never as a cookie, so another site can't make
        a signed-in person's browser say yes. The whole request is checked again here."""
        person = self._sessions.get(_hash(_bearer(request.headers)))
        if person is None:
            return JSONResponse({"error": "sign in first"}, 401)
        said = await request.json()
        try:
            asked = self._read(str(said.get("request")))
            if asked.refused:
                raise asked.refused
        except Refused as no:
            return JSONResponse({"error": no.error}, no.status)
        if said.get("allow") is not True:
            return JSONResponse({"redirect": asked.back(self.url, error="access_denied")})
        now = self._clock()
        grant = Grant(person, asked.client.client_id, asked.scopes, now + AT_MOST)
        self._grants[grant.id] = grant
        code = secrets.token_urlsafe(32)
        self._codes[_hash(code)] = Code(
            grant, asked.redirect_uri, asked.challenge, now + CODE_LASTS
        )
        return JSONResponse({"redirect": asked.back(self.url, code=code)})

    # Codes and refresh tokens for tokens.

    async def _token(self, request: Request) -> Response:
        try:
            given = _only_once(await request.body())
            match given.get("grant_type"):
                case "authorization_code":
                    answer = self._spend_code(given)
                case "refresh_token":
                    answer = self._refresh(given)
                case grant_type if grant_type == EXCHANGE:
                    answer = self._trade(given, request.headers)
                case _:
                    raise Refused("unsupported_grant_type", "Not a kind of grant used here.")
        except Refused as no:
            return _no(no)
        return JSONResponse(answer, headers={"Cache-Control": "no-store"})

    def _spend_code(self, given: Mapping[str, str]) -> dict[str, Any]:
        code = self._codes.get(_hash(given.get("code", "")))
        if code is None:
            raise Refused("invalid_grant", "No such code.")
        if code.used:  # Somebody else has it too, so nobody keeps what it gave.
            code.grant.ended = True
            raise Refused("invalid_grant", "This code was already used.")
        code.used = True  # Whatever happens next. A wrong guess doesn't get a second one.
        verifier = given.get("code_verifier", "")
        if (
            _VERIFIER.fullmatch(verifier) is None  # Too short a secret could be guessed.
            or self._clock() >= code.expires
            or given.get("client_id") != code.grant.client_id
            or given.get("redirect_uri") != code.redirect_uri
            or not compare_digest(_challenge_for(verifier), code.challenge)
        ):
            raise Refused("invalid_grant", "The code doesn't fit this request.")
        self._check_resource(given)
        return self._tokens(code.grant, code.grant.scopes)

    def _refresh(self, given: Mapping[str, str]) -> dict[str, Any]:
        now = self._clock()
        refresh = self._refreshes.get(_hash(given.get("refresh_token", "")))
        if refresh is None or given.get("client_id") != refresh.grant.client_id:
            raise Refused("invalid_grant", "No such refresh token.")
        if refresh.used_at is not None and now >= refresh.used_at + ASK_AGAIN:
            refresh.grant.ended = True
            raise Refused("invalid_grant", "This refresh token was already used.")
        if now >= refresh.expires or refresh.grant.ended:
            raise Refused("invalid_grant", "This connection has ended.")
        self._check_resource(given)
        # It may ask for less than the person allowed, and never gets more.
        asked = given.get("scope", " ".join(refresh.grant.scopes)).split()
        scopes = tuple(scope for scope in refresh.grant.scopes if scope in asked)
        if not scopes:
            raise Refused("invalid_scope", "The person didn't allow that.")
        if refresh.used_at is None:  # Counted from the first use, or asking often would stretch it.
            refresh.used_at = now
        return self._tokens(refresh.grant, scopes)

    def _check_resource(self, given: Mapping[str, str]) -> None:
        if given.get("resource", self.resource) != self.resource:
            raise Refused("invalid_target", "This token is only for the MCP server.")

    def _tokens(self, grant: Grant, scopes: tuple[str, ...]) -> dict[str, Any]:
        refresh = secrets.token_urlsafe(32)
        expires = min(self._clock() + IDLE, grant.ends)
        self._refreshes[_hash(refresh)] = Refresh(grant, expires)
        return {
            "access_token": self.sign(grant, self.resource, scopes, ACCESS_LASTS),
            "token_type": "Bearer",
            "expires_in": ACCESS_LASTS,
            "refresh_token": refresh,
            "scope": " ".join(scopes),
        }

    def sign(self, grant: Grant, audience: str, scopes: tuple[str, ...], lasts: int) -> str:
        now = int(self._clock())
        claims = {
            "iss": self.url,
            "aud": audience,
            "sub": grant.id,
            "client_id": grant.client_id,
            "scope": " ".join(scopes),
            "iat": now,
            "exp": now + lasts,
            "jti": secrets.token_urlsafe(8),
        }
        about = {"typ": "at+jwt", "kid": self._signer_name}
        return jwt.encode(claims, self._signer, "ES256", about)

    def _grant_behind(self, token: str, audience: str, scope: str) -> Grant | None:
        """The connection a token stands for, if both are alive and it allows `scope`."""
        read = self._ours(token, audience)
        if read is None:
            return None
        grant, claims = read
        now = self._clock()
        if grant.ended or now >= grant.ends or now >= claims["exp"]:
            return None
        return grant if scope in claims["scope"].split() else None

    def _ours(self, token: str, audience: str) -> tuple[Grant, dict[str, Any]] | None:
        """A token this signed for `audience`, however old, and the connection it belongs to."""
        try:
            read = jwt.decode_complete(
                token,
                self._signer.public_key(),
                algorithms=["ES256"],
                audience=audience,
                issuer=self.url,
                options={
                    "require": ["iss", "aud", "sub", "scope", "exp"],
                    "strict_aud": True,
                    "verify_exp": False,  # Up to the caller, by the clock in use here.
                    "verify_iat": False,
                },
            )
        except jwt.PyJWTError:
            return None
        grant = self._grants.get(read["payload"]["sub"])
        if grant is None or read["header"].get("typ") != "at+jwt":
            return None
        return grant, read["payload"]

    # The MCP server's side of it.

    def _trade(self, given: Mapping[str, str], headers: Headers) -> dict[str, Any]:
        """RFC 8693: a person's token, plus the MCP server's own key, for one that lasts a minute
        and opens the import routes."""
        if not _is_basic(headers, "rpglms-mcp", self._key):
            raise Refused("invalid_client", "Only the MCP server can trade a token.", 401)
        if given.get("resource") != self.import_routes:
            raise Refused("invalid_target", "Only for the import routes.")
        if given.get("scope") != COURSES:
            raise Refused("invalid_scope", "Only for reading courses.")
        grant = self._grant_behind(given.get("subject_token", ""), self.resource, COURSES)
        if grant is None or given.get("subject_token_type") != ACCESS_TOKEN:
            raise Refused("invalid_request", "That token opens nothing.")
        return {
            "access_token": self.sign(grant, self.import_routes, (COURSES,), TRADED_LASTS),
            "issued_token_type": ACCESS_TOKEN,
            "token_type": "Bearer",
            "expires_in": TRADED_LASTS,
            "scope": COURSES,
        }

    def person_behind(self, headers: Headers) -> str | None:
        """Whose courses a traded token opens."""
        grant = self._grant_behind(_bearer(headers), self.import_routes, COURSES)
        return grant.person if grant else None

    async def _revoke(self, request: Request) -> Response:
        """RFC 7009. Either token ends the connection, even one that has run out, and a wrong one
        gets the same answer."""
        try:
            given = _only_once(await request.body())
            if not given.get("client_id"):  # A yes here would leave the connection open.
                raise Refused("invalid_request", "It has to say which assistant is asking.")
        except Refused as no:
            return _no(no)
        token = given.get("token", "")
        refresh = self._refreshes.get(_hash(token))
        read = self._ours(token, self.resource)
        grant = refresh.grant if refresh else read and read[0]
        if grant and grant.client_id == given["client_id"]:
            grant.ended = True
        return Response(status_code=200)


def _no(refused: Refused) -> Response:
    said = {"error": refused.error, "error_description": refused.why}
    return JSONResponse(said, refused.status, {"Cache-Control": "no-store"})


def _only_once(form: bytes | str) -> dict[str, str]:
    """OAuth forbids naming a parameter twice, and two readers might each pick a different one."""
    text = form if isinstance(form, str) else form.decode(errors="replace")
    pairs = parse_qsl(text, keep_blank_values=True)
    given = dict(pairs)
    if len(given) != len(pairs):
        raise Refused("invalid_request", "A parameter is there twice.")
    return given


def _hash(secret: str) -> str:
    """These are long and random, so there's nothing to guess and a slow hash would add nothing."""
    return sha256(secret.encode()).hexdigest()


def _challenge_for(verifier: str) -> str:
    return urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()


_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def _is_sha256(challenge: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge) is not None


def _bearer(headers: Headers) -> str:
    kind, _, token = headers.get("authorization", "").partition(" ")
    return token if kind.lower() == "bearer" else ""


def _is_basic(headers: Headers, name: str, key: str) -> bool:
    expected = b64encode(f"{name}:{quote(key, safe='')}".encode()).decode()
    return compare_digest(headers.get("authorization", "").encode(), f"Basic {expected}".encode())


_STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; max-width: 30rem; margin: 3rem auto; padding: 0 1rem }
button { font: inherit; padding: .5rem 1rem; margin: 0 .5rem .5rem 0 }
.warn { border-left: 4px solid #b45309; padding-left: .75rem }
"""


def _html(title: str, body: str, nonce: str) -> str:
    return (
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title>'
        '<meta name="viewport" content="width=device-width">'
        f'<style nonce="{nonce}">{_STYLE}</style><h1>{title}</h1>{body}</html>'
    )


def _refusal_page(why: str, nonce: str) -> str:
    return _html("This can't be connected", f"<p>{html.escape(why)}</p>", nonce)


def _consent_page(asked: Asked, people: Mapping[str, str], nonce: str) -> str:
    host = urlsplit(asked.redirect_uri).hostname or ""
    here = _LOOPBACK.fullmatch(asked.redirect_uri) is not None
    warning = (
        '<p class="warn">It returns to a program on this computer. Only say yes if you just asked '
        "that program to connect.</p>"
        if here
        else ""
    )
    can = "".join(f"<li>{html.escape(SCOPES[scope])}</li>" for scope in asked.scopes)
    buttons = "".join(
        f'<button data-person="{html.escape(who)}">Connect as {html.escape(name)}</button>'
        for who, name in people.items()
    )
    return _html(
        f"Connect {html.escape(asked.client.name)} to RPGLMS?",
        f"<p>This is a demo. The teachers are made up.</p><p>It can:</p><ul>{can}</ul>"
        "<p>It can't change anything in RPGLMS.</p>"
        f"<p>Your answer goes to <strong>{html.escape(host)}</strong>.</p>{warning}"
        f'{buttons}<button data-person="">Don\'t connect</button>'
        f'<script nonce="{nonce}">{_SCRIPT}</script>',
        nonce,
    )


_SCRIPT = """
const post = (path, body, session) => fetch(path, {
  method: "POST",
  headers: session ? { Authorization: `Bearer ${session}` } : {},
  body: JSON.stringify(body),
}).then((reply) => reply.json());
document.body.addEventListener("click", async ({ target }) => {
  if (!("person" in target.dataset)) return;
  const allow = target.dataset.person !== "";
  const person = target.dataset.person || document.querySelector("button").dataset.person;
  const { session } = await post("/connect/session", { person });
  const request = location.search.slice(1);
  location.href = (await post("/connect/answer", { request, allow }, session)).redirect;
});
"""
