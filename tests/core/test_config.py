import pytest
from pydantic import ValidationError

from entra_mcp.core import credentials
from entra_mcp.core.config import EntraSettings

BASE = {"entra_tenant_id": "tenant", "entra_client_id": "app", "credential_mode": "gcp"}


def make(**changes) -> EntraSettings:
    return EntraSettings(_env_file=None, **(BASE | changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"entra_tenant_id": "common"},
        {"public_url": "https://mcp.example.com"},
        {"public_url": "https://mcp.example.com/mcp/"},
        {"public_url": "http://mcp.example.com/mcp"},
        {"credential_mode": "gcloud"},
        {"credential_mode": "token_file"},
        {"credential_mode": "managed_identity"},
        {"credential_mode": "client_secret"},
    ],
)
def test_bad_settings_stop_the_server(changes):
    with pytest.raises(ValidationError):
        make(**changes)


def test_settings_from_the_environment(monkeypatch):
    monkeypatch.setenv("ALLOWED_CLIENT_IDS", "one, two,")
    monkeypatch.setenv("APP_ID_URI", "")
    settings = make()
    assert settings.allowed_client_ids == {"one", "two"}
    assert settings.full_scope == "api://app/mcp.access"


def test_oauth21_changes_only_the_advertised_server():
    settings = make(advertise_oauth21=True)
    assert settings.authorization_server.endswith("/tenant/oauth21/2026-08")
    assert settings.issuer.endswith("/tenant/v2.0")


def test_gcp_assertion_asks_for_the_entra_audience(monkeypatch):
    def fake_get(url, params, headers, timeout):
        assert params == {"audience": "api://AzureADTokenExchange"}
        assert headers == {"Metadata-Flavor": "Google"}
        return credentials.httpx2.Response(
            200, text="google-token\n", request=credentials.httpx2.Request("GET", url)
        )

    monkeypatch.setattr(credentials.httpx2, "get", fake_get)
    assert credentials.gcp_assertion() == "google-token"


@pytest.fixture
def fake_gcloud(tmp_path, monkeypatch):
    """Puts a gcloud on PATH that logs its arguments and runs the given shell lines."""

    def install(script: str):
        program = tmp_path / "gcloud"
        program.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/calls\n{script}\n')
        program.chmod(0o755)
        return tmp_path / "calls"

    monkeypatch.setenv("PATH", f"{tmp_path}:/bin")
    return install


def test_gcloud_assertion_impersonates_the_service_account(fake_gcloud):
    calls = fake_gcloud("echo 'WARNING: impersonating' >&2; echo google-token")
    assertion = credentials.gcloud_assertion("sa@example.com")
    assert [assertion(), assertion()] == ["google-token"] * 2
    assert calls.read_text().splitlines() == [  # one line, because the token is reused
        "auth print-identity-token --impersonate-service-account=sa@example.com "
        "--audiences=api://AzureADTokenExchange"
    ]


def test_gcloud_assertion_reports_failures_and_recovers(fake_gcloud):
    assertion = credentials.gcloud_assertion("sa@example.com")
    with pytest.raises(credentials.FederationError, match="not installed"):
        assertion()
    fake_gcloud(
        "echo 'WARNING: impersonating' >&2;"
        "echo 'ERROR: PERMISSION_DENIED: Failed. Authenticated as dev@example.com.' >&2; exit 1"
    )
    with pytest.raises(credentials.FederationError, match="PERMISSION_DENIED: Failed") as caught:
        assertion()
    assert "dev@example.com" not in str(caught.value)
    fake_gcloud("echo google-token")
    assert assertion() == "google-token"
