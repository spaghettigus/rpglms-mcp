"""An assistant that knows only the server's address can find out where to sign in."""

from urllib.parse import urlencode, urlsplit

from spec.signin.target import BOTH, Standin, Target


def metadata_pages(address: str) -> tuple[str, str]:
    at = urlsplit(address)
    root = f"{at.scheme}://{at.netloc}/.well-known/oauth-protected-resource"
    return root + at.path, root


async def test_a_stranger_is_told_where_to_sign_in(target: Target) -> None:
    refused = await target.call(None)
    assert refused.status_code == 401
    page, _ = metadata_pages(target.address)
    assert refused.headers["www-authenticate"] == (
        f'Bearer resource_metadata="{page}", scope="{BOTH}"'
    )


async def test_both_addresses_name_the_server_and_who_signs_people_in(target: Target) -> None:
    pages = [await target.http.get(page) for page in metadata_pages(target.address)]
    first, second = (page.json() for page in pages)
    assert first == second
    assert first["resource"] == target.address
    assert first["authorization_servers"] == [target.issuer["issuer"]]
    assert first["scopes_supported"] == BOTH.split()
    assert first["bearer_methods_supported"] == ["header"]


async def test_the_sign_in_metadata_has_what_each_assistant_looks_for(target: Target) -> None:
    said = target.issuer
    assert said["code_challenge_methods_supported"] == ["S256"]
    assert said["response_types_supported"] == ["code"]
    assert "none" in said["token_endpoint_auth_methods_supported"]
    assert said["client_id_metadata_document_supported"] is True
    assert said["authorization_response_iss_parameter_supported"] is True
    assert "registration_endpoint" not in said, "the list of assistants is fixed"
    for name in ("authorization", "token", "revocation"):
        assert urlsplit(said[f"{name}_endpoint"]).scheme == "https"


async def test_every_tool_says_what_it_needs(target: Target) -> None:
    token = (await target.connect())["access_token"]
    listed = await target.http.post(
        target.address,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    needs = {
        tool["name"]: tool["_meta"]["securitySchemes"] for tool in listed.json()["result"]["tools"]
    }
    both = [{"type": "oauth2", "scopes": BOTH.split()}]
    assert needs == {
        "get_format": [{"type": "oauth2", "scopes": ["drafts:check"]}],
        "list_courses": both,
        "check_draft": both,
    }


async def test_the_page_wont_sit_inside_another_page(target: Target) -> None:
    """A hidden frame could trick somebody into a yes they never saw."""
    for query in (urlencode(target.ask().query), "", "client_id=nobody"):
        page = await target.http.get(f"{target.issuer['authorization_endpoint']}?{query}")
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["x-frame-options"] == "DENY"
        assert page.headers["referrer-policy"] == "no-referrer"


async def test_another_site_cannot_send_the_yes(target: Target, standin: Standin) -> None:
    """The yes needs a header, so a browser asks first, and gets no permission."""
    page = f"{target.issuer['authorization_endpoint']}/answer"
    asks_first = await target.http.options(
        page,
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert "access-control-allow-origin" not in asks_first.headers
