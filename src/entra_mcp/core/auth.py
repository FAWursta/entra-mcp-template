"""Inbound: validate the Entra access token on every MCP request."""

import logging
from typing import Any

import anyio.to_thread
import jwt
from jwt.exceptions import PyJWKClientConnectionError
from mcp.server.auth.provider import AccessToken

from .config import EntraSettings

logger = logging.getLogger(__name__)

REQUIRED_CLAIMS = ["exp", "iat", "nbf", "iss", "aud", "sub", "tid", "azp"]


def is_app_only(claims: dict[str, Any]) -> bool:
    """True if a service obtained the token for itself, with no user involved.

    A user's `roles` also appear in ID tokens, and this app's ID tokens have the same audience
    as its access tokens. So `roles` alone never proves that a token is an app-only access token.
    """
    if "scp" in claims:
        return False
    if "idtyp" in claims:  # optional claim, present only if configured on the app registration
        return claims["idtyp"] == "app"
    return claims.get("oid") is not None and claims.get("oid") == claims["sub"]


class EntraTokenVerifier:
    """Implements the MCP SDK's TokenVerifier protocol for Entra v2.0 access tokens."""

    def __init__(self, settings: EntraSettings, jwks_uri: str | None = None) -> None:
        self._settings = settings
        self._jwks = jwt.PyJWKClient(jwks_uri or settings.jwks_uri, lifespan=3600)

    async def verify_token(self, token: str) -> AccessToken | None:
        """Return the caller's details, or None to make the SDK answer 401."""
        try:
            claims = await anyio.to_thread.run_sync(self._decode, token)
        except PyJWKClientConnectionError:
            # Entra's key endpoint is unreachable. A 401 would tell clients to sign in again,
            # which cannot help, so let this become a 500.
            logger.exception("Could not fetch Entra signing keys")
            raise
        except (jwt.InvalidIssuerError, jwt.InvalidAudienceError) as error:
            logger.warning(
                "Rejected token: %s. If the tenant and client IDs are right, check that the app "
                "registration has requestedAccessTokenVersion set to 2.",
                error,
            )
            return None
        except jwt.PyJWTError as error:
            logger.warning("Rejected token: %s", error)
            return None

        settings = self._settings
        if claims["tid"] != settings.entra_tenant_id:
            logger.warning("Rejected token from tenant %s", claims["tid"])
            return None
        if settings.allowed_client_ids and claims["azp"] not in settings.allowed_client_ids:
            logger.warning("Rejected token from client app %s", claims["azp"])
            return None

        # Tokens carry short scope names. The SDK compares against the full names it advertises.
        scopes = [f"{settings.app_id_uri}/{name}" for name in claims.get("scp", "").split()]
        if (
            settings.required_app_role
            and is_app_only(claims)
            and settings.required_app_role in claims.get("roles", [])
        ):
            # An app role is the app-only equivalent of the scope, so it opens the same door.
            scopes.append(settings.full_scope)

        return AccessToken(
            token=token,
            client_id=claims["azp"],
            scopes=scopes,
            expires_at=claims["exp"],
            subject=claims["sub"],
            claims=claims,
        )

    def _decode(self, token: str) -> dict[str, Any]:
        key = self._jwks.get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=self._settings.entra_client_id,
            issuer=self._settings.issuer,
            leeway=60,
            options={"require": REQUIRED_CLAIMS},
        )
