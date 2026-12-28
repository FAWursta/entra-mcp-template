"""Builds an MCP server that Entra protects. The tools come from ../tools.py."""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import ProtectedResourceMetadata
from mcp_types import ToolAnnotations
from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .auth import EntraTokenVerifier
from .config import EntraSettings
from .credentials import FederationError
from .entra import EntraClient, EntraError

RegisterTools = Callable[[MCPServer, EntraClient, Any], None]


class FederationReport(BaseModel):
    credential_mode: str
    issuer: str | None = None
    subject: str | None = None
    audience: str | None = None
    entra_accepted: bool
    error: str | None = None


def build_app(
    settings: EntraSettings,
    *,
    name: str,
    instructions: str,
    register: RegisterTools,
    verifier: EntraTokenVerifier | None = None,
    entra: EntraClient | None = None,
) -> Starlette:
    entra = entra or EntraClient(settings)
    server = MCPServer(
        name,
        instructions=instructions,
        token_verifier=verifier or EntraTokenVerifier(settings),
        auth=AuthSettings(
            issuer_url=settings.authorization_server,
            resource_server_url=settings.public_url,
            required_scopes=[settings.full_scope],
            # A v2.0 token's audience is the app's client ID, not this URL. The verifier checks it.
            validate_token_resource=False,
        ),
    )
    register(server, entra, settings)
    if settings.enable_diagnostics:
        _add_federation_check(server, entra, settings)
    _add_routes(server, settings)

    url = urlsplit(settings.public_url)
    local = ["localhost:*", "127.0.0.1:*"]
    return server.streamable_http_app(
        streamable_http_path=url.path,
        # No session state in memory, so any replica can answer any request.
        stateless_http=True,
        json_response=True,
        # Reject requests whose Host or Origin header is for another site (DNS rebinding).
        transport_security=TransportSecuritySettings(
            allowed_hosts=[url.netloc, *local],
            allowed_origins=[f"{url.scheme}://{url.netloc}", *(f"http://{h}" for h in local)],
        ),
    )


def _add_federation_check(server: MCPServer, entra: EntraClient, settings: EntraSettings) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def federation_check() -> FederationReport:
        """Test whether Entra accepts this server's own credential, with no user involved.

        Reports the issuer, subject and audience of the federated token. They must match the
        federated identity credential on the app registration exactly.
        """
        report = FederationReport(credential_mode=settings.credential_mode, entra_accepted=False)
        try:
            if entra.assertion:
                # Only for display. Entra is the one that verifies this token.
                seen = jwt.decode(entra.assertion(), options={"verify_signature": False})
                report.issuer = seen.get("iss")
                report.subject = seen.get("sub")
                report.audience = str(seen.get("aud"))
            await entra.token_for_app()
            report.entra_accepted = True
        except jwt.DecodeError:
            report.error = "The federated token is not a JWT."
        except (EntraError, FederationError) as error:
            report.error = str(error)
        return report


def _add_routes(server: MCPServer, settings: EntraSettings) -> None:
    @server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    # The SDK publishes this document under /.well-known/oauth-protected-resource/<path>, as
    # RFC 9728 says. Microsoft's guide puts it at the root, so serve it there too.
    @server.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])
    async def metadata(_: Request) -> Response:
        document = ProtectedResourceMetadata(
            resource=settings.public_url,
            authorization_servers=[settings.authorization_server],
            scopes_supported=[settings.full_scope],
        )
        return JSONResponse(
            document.model_dump(mode="json", exclude_none=True),
            headers={"Access-Control-Allow-Origin": "*"},
        )
