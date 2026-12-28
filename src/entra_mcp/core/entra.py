"""Outbound: swap tokens with Entra."""

import logging
import threading
from typing import Any

import anyio.to_thread
import msal
from mcp.server.mcpserver.exceptions import ToolError

from .cache import TokenCache
from .config import EntraSettings
from .credentials import federated_assertion

logger = logging.getLogger(__name__)

# Every tenant has Graph, so asking for a token for it tests this server's own credential.
PROBE_SCOPE = "https://graph.microsoft.com/.default"
SAML2 = "urn:ietf:params:oauth:token-type:saml2"


# These are ToolErrors, so a tool can let them through and the caller sees the message. The SDK
# hides the text of any other exception.
class EntraError(ToolError):
    """Entra refused a token request. The message is safe to show to the caller."""


class ServiceError(ToolError):
    """A system that a tool called refused or failed. Keep the message safe to show."""


class EntraClient:
    """Gets tokens for downstream APIs as this server's app registration."""

    def __init__(self, settings: EntraSettings, *, msal_http_client: Any = None) -> None:
        self.assertion = federated_assertion(settings)
        self._settings = settings
        self._msal_http_client = msal_http_client
        self._app: msal.ConfidentialClientApplication | None = None
        self._lock = threading.Lock()
        self._cache = TokenCache()

    async def token_for_user(self, user_token: str, scopes: list[str]) -> str:
        """On-behalf-of flow: swap the caller's token for one that a downstream API accepts."""
        return await anyio.to_thread.run_sync(self._token_for_user, user_token, scopes)

    async def saml_for_user(self, user_token: str, entity_id: str) -> str:
        """The same swap, but Entra returns a signed SAML 2.0 assertion, base64url encoded.

        For systems that trust Entra but issue their own tokens, such as SAP. `entity_id` is the
        Identifier of the system's SAML app in Entra. Swap the assertion for the system's own
        token straight away and cache that. The assertion itself is meant to be used once.
        """
        scope = entity_id if "://" in entity_id else f"spn:{entity_id}"

        def acquire() -> str:
            assertion = _token(
                self._msal_app().acquire_token_on_behalf_of(
                    user_assertion=user_token,
                    scopes=[f"{scope}/.default"],
                    data={"requested_token_type": SAML2},
                )
            )
            logger.info("Entra swapped the user's token for a SAML assertion for %s.", entity_id)
            return assertion

        return await anyio.to_thread.run_sync(acquire)

    async def token_for_app(self) -> str:
        """Client credentials flow: a token for this server itself, with no user."""

        def acquire() -> str:
            app = self._msal_app()
            token = _token(app.acquire_token_for_client(scopes=[PROBE_SCOPE]))
            logger.info("Entra gave this server a token for itself, with no user.")
            return token

        return await anyio.to_thread.run_sync(acquire)

    def _token_for_user(self, user_token: str, scopes: list[str]) -> str:
        # MSAL does not look in its own cache for this flow, so cache here to avoid a round trip
        # to Entra on every tool call.
        key = (user_token, *sorted(scopes))
        if token := self._cache.get(*key):
            logger.info("Entra: reused this user's token for %s, so no swap.", " ".join(scopes))
            return token
        app = self._msal_app()
        result = app.acquire_token_on_behalf_of(user_assertion=user_token, scopes=scopes)
        token = _token(result)
        logger.info("Entra swapped the user's token for one for %s.", " ".join(scopes))
        self._cache.put(token, int(result.get("expires_in", 0)), *key)
        return token

    def _msal_app(self) -> msal.ConfidentialClientApplication:
        # Built on first use because MSAL may contact Entra when it is constructed.
        with self._lock:
            if self._app is None:
                secret = self._settings.entra_client_secret
                credential = (
                    {"client_assertion": self.assertion}
                    if self.assertion
                    else secret and secret.get_secret_value()
                )
                self._app = msal.ConfidentialClientApplication(
                    self._settings.entra_client_id,
                    authority=self._settings.authority,
                    client_credential=credential,
                    http_client=self._msal_http_client,
                )
            return self._app


def _token(result: dict[str, Any]) -> str:
    if "access_token" in result:
        return result["access_token"]

    description = result.get("error_description", "")
    logger.warning("Entra refused a token request: %s %s", result.get("error"), description)
    # The first sentence has the AADSTS code and the reason. The rest is trace and tenant detail.
    reason = description.splitlines()[0].split(" Trace ID:")[0] if description else "no details"
    if result.get("error") == "interaction_required" or "AADSTS65001" in description:
        reason += " (the user or an admin must consent, or the user must sign in again)"
    raise EntraError(f"Entra refused the token request: {reason}")
