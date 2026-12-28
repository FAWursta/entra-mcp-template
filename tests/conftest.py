"""A fake Entra tenant and a fake API, so the tests need no network and no real setup."""

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import anyio
import httpx2
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette

from entra_mcp.core.auth import EntraTokenVerifier
from entra_mcp.core.config import EntraSettings
from entra_mcp.core.entra import SAML2, EntraClient
from entra_mcp.core.server import RegisterTools, build_app

TENANT = "11111111-1111-1111-1111-111111111111"
SERVER_APP = "22222222-2222-2222-2222-222222222222"
CLIENT_APP = "33333333-3333-3333-3333-333333333333"
USER = "44444444-4444-4444-4444-444444444444"
FEDERATED_SUBJECT = "112633961854638529490"
SWAPPED_TOKEN = "swapped-token"  # what the fake Entra gives for any downstream API


class FakeEntra:
    """Signs tokens, publishes the signing key, and answers the token endpoint."""

    def __init__(self, jwks_uri: str, key: rsa.RSAPrivateKey) -> None:
        self.jwks_uri = jwks_uri
        self.key = key
        self.token_requests: list[dict[str, str]] = []
        self.token_error: dict[str, str] | None = None
        self.saml: Callable[[dict[str, str]], str] | None = None  # makes SAML assertions

    def user_token(self, *, key: rsa.RSAPrivateKey | None = None, **changes: Any) -> str:
        """An access token for a signed-in user. Pass claim=None to leave a claim out."""
        now = int(time.time())
        claims = {
            "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "aud": SERVER_APP,
            "tid": TENANT,
            "azp": CLIENT_APP,
            "oid": USER,
            "sub": "pairwise-subject",
            "scp": "mcp.access",
            "name": "Ada Example",
            "preferred_username": "ada@example.com",
            "ver": "2.0",
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
        } | changes
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": "test"})

    def app_token(self, roles: list[str]) -> str:
        """An access token that a service got for itself."""
        return self.user_token(
            scp=None, name=None, preferred_username=None, oid="svc", sub="svc", roles=roles
        )

    def read(self, token: str) -> dict[str, Any]:
        """The claims of a token that this tenant signed."""
        return jwt.decode(token, self.key.public_key(), algorithms=["RS256"], audience=SERVER_APP)

    # The next three methods are the HTTP client interface that MSAL expects.
    def get(self, url: str, **_: Any) -> "FakeResponse":
        base = f"https://login.microsoftonline.com/{TENANT}"
        return FakeResponse(
            200,
            {
                "issuer": f"{base}/v2.0",
                "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
                "token_endpoint": f"{base}/oauth2/v2.0/token",
            },
        )

    def post(self, url: str, data: Any = None, **_: Any) -> "FakeResponse":
        raw = data if isinstance(data, str) else urlencode(data)
        request = {k: v[0] for k, v in parse_qs(raw).items()}
        self.token_requests.append(request)
        if self.token_error:
            return FakeResponse(400, self.token_error)
        wants_saml = request.get("requested_token_type") == SAML2
        token = self.saml(request) if wants_saml and self.saml else SWAPPED_TOKEN
        return FakeResponse(
            200, {"token_type": "Bearer", "access_token": token, "expires_in": 3600}
        )

    def close(self) -> None:
        pass


class FakeResponse:
    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        self.status_code = status_code
        self.text = json.dumps(body)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        assert self.status_code < 400


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def jwks_uri(signing_key: rsa.RSAPrivateKey) -> Iterator[str]:
    jwk = RSAAlgorithm.to_jwk(signing_key.public_key(), as_dict=True)
    keys = {"keys": [jwk | {"kid": "test", "use": "sig", "alg": "RS256"}]}
    yield from (f"{api.url}/keys" for api in serve_api(FakeApi(responses={"/keys": (200, keys)})))


@dataclass
class FakeApi:
    """A web API on a real port. Set `responses` per path and look at `requests` afterwards."""

    url: str = ""
    responses: dict[str, tuple[int, Any]] = field(default_factory=dict)
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)

    def sent_authorization(self) -> set[str | None]:
        return {headers.get("authorization") for _, _, headers in self.requests}


def serve_api(api: FakeApi) -> Iterator[FakeApi]:
    class Handler(BaseHTTPRequestHandler):
        def answer(self) -> None:
            self.rfile.read(int(self.headers.get("content-length", 0)))
            headers = {name.lower(): value for name, value in self.headers.items()}
            api.requests.append((self.command, self.path, headers))
            status, body = api.responses.get(self.path.split("?")[0], (404, {}))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = answer

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api.url = f"http://127.0.0.1:{server.server_port}"
    yield api
    server.shutdown()


@pytest.fixture
def fake_api() -> Iterator[FakeApi]:
    """Stands in for the system that a service file calls. Point its BASE_URL here."""
    yield from serve_api(FakeApi())


@pytest.fixture
def fake_entra(jwks_uri: str, signing_key: rsa.RSAPrivateKey) -> FakeEntra:
    return FakeEntra(jwks_uri, signing_key)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def settings(tmp_path: Path) -> EntraSettings:
    token_file = tmp_path / "federated-token"
    token_file.write_text(
        jwt.encode(
            {
                "iss": "https://accounts.google.com",
                "sub": FEDERATED_SUBJECT,
                "aud": "api://AzureADTokenExchange",
            },
            "x" * 32,
        )
    )
    port = free_port()
    return EntraSettings(
        _env_file=None,
        entra_tenant_id=TENANT,
        entra_client_id=SERVER_APP,
        public_url=f"http://localhost:{port}/mcp",
        port=port,
        credential_mode="token_file",
        federated_token_file=token_file,
        enable_diagnostics=True,
    )


@pytest.fixture
def serve() -> Iterator[Callable[[Starlette, int], None]]:
    """Runs web apps on real ports until the test ends."""
    running: list[tuple[uvicorn.Server, threading.Thread]] = []

    def run(app: Starlette, port: int) -> None:
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        running.append((server, thread))
        while not server.started:
            assert thread.is_alive(), "server failed to start"
            time.sleep(0.02)

    yield run
    for server, thread in running:
        server.should_exit = True
        thread.join()


@pytest.fixture
def start(settings: EntraSettings, fake_entra: FakeEntra, serve: Any) -> Callable[..., str]:
    """Runs an MCP server with the given tools and returns its URL. Entra is fake."""

    def run(register: RegisterTools, name: str = "test", instructions: str = "") -> str:
        app = build_app(
            settings,
            name=name,
            instructions=instructions,
            register=register,
            verifier=EntraTokenVerifier(settings, jwks_uri=fake_entra.jwks_uri),
            entra=EntraClient(settings, msal_http_client=fake_entra),
        )
        serve(app, settings.port)
        return settings.public_url

    return run


def call(url: str, token: str, tool: str, times: int = 1, **arguments: Any) -> Any:
    """Calls a tool the way an MCP client does, and returns the last result."""

    async def run() -> Any:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx2.AsyncClient(headers=headers) as http:
            async with Client(streamable_http_client(url, http_client=http)) as client:
                for _ in range(times):
                    result = await client.call_tool(tool, arguments)
                return result

    return anyio.run(run)
