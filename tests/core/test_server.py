"""Sign-in, the token swap and federation over real HTTP, with a tool made for these tests.

Nothing here depends on tools.py, so these tests keep working whatever tools a server has.
"""

import httpx2
import pytest
from conftest import FEDERATED_SUBJECT, SERVER_APP, SWAPPED_TOKEN, TENANT, call

from entra_mcp.core.caller import current_user_token

FULL_SCOPE = f"api://{SERVER_APP}/mcp.access"
DOWNSTREAM = "api://downstream/read"


def register(server, entra, settings):
    @server.tool()
    async def swap() -> str:
        """Returns what a service file would send to the system it calls."""
        return await entra.token_for_user(current_user_token(), [DOWNSTREAM])

    @server.tool()
    async def swap_for_saml() -> str:
        """Returns the proof that a service file would swap again, such as at SAP."""
        return await entra.saml_for_user(current_user_token(), "https://sap.example")


@pytest.fixture
def live_server(start) -> str:
    return start(register)


def post(url: str, token: str | None = None, **headers: str) -> httpx2.Response:
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.post(url, json={}, headers=headers)


def test_no_token_gets_401_that_points_to_the_metadata(live_server):
    response = post(live_server)
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    metadata_url = challenge.split('resource_metadata="')[1].split('"')[0]

    root = live_server.removesuffix("/mcp") + "/.well-known/oauth-protected-resource"
    for url in (metadata_url, root):
        assert httpx2.get(url).json() == {
            "resource": live_server,
            "authorization_servers": [f"https://login.microsoftonline.com/{TENANT}/v2.0"],
            "scopes_supported": [FULL_SCOPE],
            "bearer_methods_supported": ["header"],
        }


def test_token_without_the_scope_gets_403(live_server, fake_entra):
    response = post(live_server, fake_entra.user_token(scp="something.else"))
    assert response.status_code == 403
    assert "insufficient_scope" in response.headers["www-authenticate"]


def test_foreign_host_header_is_refused(live_server, fake_entra):
    response = post(live_server, fake_entra.user_token(), Host="evil.example")
    assert response.status_code == 421


def test_swap_sends_both_tokens_and_is_cached(live_server, fake_entra, settings):
    token = fake_entra.user_token()
    result = call(live_server, token, "swap", times=2)
    assert result.structured_content == {"result": SWAPPED_TOKEN}

    [exchange] = fake_entra.token_requests  # the second call came from the cache
    assert exchange["requested_token_use"] == "on_behalf_of"
    assert exchange["assertion"] == token
    assert exchange["client_assertion"] == settings.federated_token_file.read_text()
    assert DOWNSTREAM in exchange["scope"].split()
    assert "client_secret" not in exchange


def test_swapped_tokens_are_not_shared_between_users(live_server, fake_entra):
    call(live_server, fake_entra.user_token(), "swap")
    call(live_server, fake_entra.user_token(oid="someone-else", sub="other"), "swap")
    assert len(fake_entra.token_requests) == 2


def test_saml_swap_asks_for_an_assertion_every_time(live_server, fake_entra):
    fake_entra.saml = lambda request: f"assertion-{len(fake_entra.token_requests)}"
    result = call(live_server, fake_entra.user_token(), "swap_for_saml", times=2)
    assert result.structured_content == {"result": "assertion-2"}  # each one is used once

    request = fake_entra.token_requests[0]
    assert request["requested_token_use"] == "on_behalf_of"
    assert request["requested_token_type"] == "urn:ietf:params:oauth:token-type:saml2"
    assert "https://sap.example/.default" in request["scope"].split()
    assert "client_assertion" in request and "client_secret" not in request


def test_missing_consent_is_explained_to_the_caller(live_server, fake_entra):
    fake_entra.token_error = {
        "error": "invalid_grant",
        "error_description": "AADSTS65001: No consent. Trace ID: abc Correlation ID: def",
    }
    result = call(live_server, fake_entra.user_token(), "swap")
    assert result.is_error
    assert "AADSTS65001" in result.content[0].text
    assert "consent" in result.content[0].text
    assert "Trace ID" not in result.content[0].text


def test_services_cannot_use_a_tool_that_acts_for_a_user(live_server, fake_entra, settings):
    settings.required_app_role = "Mcp.Access"
    result = call(live_server, fake_entra.app_token(["Mcp.Access"]), "swap")
    assert result.is_error
    assert "this caller is a service" in result.content[0].text
    assert fake_entra.token_requests == []


def test_federation_check(live_server, fake_entra, settings):
    report = call(live_server, fake_entra.user_token(), "federation_check").structured_content
    assert report["entra_accepted"] is True
    assert report["issuer"] == "https://accounts.google.com"
    assert report["subject"] == FEDERATED_SUBJECT

    settings.federated_token_file.unlink()
    report = call(live_server, fake_entra.user_token(), "federation_check").structured_content
    assert report["entra_accepted"] is False
    assert "Cannot read" in report["error"]


def test_federation_failure_is_explained_to_the_caller(live_server, fake_entra, settings):
    settings.federated_token_file.unlink()
    result = call(live_server, fake_entra.user_token(), "swap")
    assert result.is_error
    assert "Cannot read" in result.content[0].text


def test_federation_check_is_off_by_default(start, fake_entra, settings):
    settings.enable_diagnostics = False
    result = call(start(register), fake_entra.user_token(), "federation_check")
    assert result.is_error
