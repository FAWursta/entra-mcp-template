"""This server's own tools. Change these tests together with tools.py."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import CLIENT_APP, SERVER_APP, SWAPPED_TOKEN, TENANT, USER, call

from entra_mcp import tools
from entra_mcp.services import graph
from entra_mcp.settings import Settings


@pytest.fixture
def settings(settings) -> Settings:
    """This server's settings. If you add one to settings.py, give it a value here."""
    return Settings(_env_file=None, **settings.model_dump())


@pytest.fixture
def live_server(start, fake_api, monkeypatch) -> str:
    monkeypatch.setattr(graph, "BASE_URL", fake_api.url)
    fake_api.responses["/v1.0/me"] = (200, {"id": USER, "displayName": "Ada Example"})
    return start(tools.register, tools.NAME, tools.INSTRUCTIONS)


def test_whoami(live_server, fake_entra):
    caller = call(live_server, fake_entra.user_token(), "whoami").structured_content
    assert caller["kind"] == "user"
    assert caller["username"] == "ada@example.com"
    assert caller["client_app_id"] == CLIENT_APP


def test_my_profile(live_server, fake_entra, fake_api):
    result = call(live_server, fake_entra.user_token(), "my_profile")
    assert result.structured_content["id"] == USER
    # Graph must get the swapped token, never the caller's own.
    assert fake_api.sent_authorization() == {f"Bearer {SWAPPED_TOKEN}"}


def test_graph_errors_do_not_reveal_the_response(live_server, fake_entra, fake_api):
    fake_api.responses["/v1.0/me"] = (403, {"error": "internal detail"})
    result = call(live_server, fake_entra.user_token(), "my_profile")
    assert result.is_error
    assert "HTTP 403" in result.content[0].text
    assert "internal detail" not in result.content[0].text


def test_sample_client_calls_every_tool(live_server, fake_entra):
    script = Path(__file__).parent.parent / "scripts" / "client.py"
    env = os.environ | {
        "MCP_ACCESS_TOKEN": fake_entra.user_token(),
        "ENTRA_TENANT_ID": TENANT,
        "ENTRA_CLIENT_ID": SERVER_APP,
        "CREDENTIAL_MODE": "gcp",
    }
    command = [sys.executable, str(script), "--url", live_server]
    run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    for tool in ("whoami", "my_profile", "federation_check"):
        assert f"{tool}: ok" in run.stdout

    run = subprocess.run([*command, "--print-token"], env=env, capture_output=True, text=True)
    assert run.stdout.strip() == env["MCP_ACCESS_TOKEN"]
