"""SAP S/4HANA, called as the signed-in user.

SAP does not accept Entra's tokens, so there are two swaps:

1. Entra swaps the user's token for a signed SAML assertion that names the user.
2. SAP checks Entra's signature, finds its own user with that email address, and swaps the
   assertion for an SAP token.

SAP then decides what that user may see, the same as when they work in SAP themselves.
"""

import logging
from typing import Any

import httpx2

from ..core.cache import TokenCache
from ..core.caller import current_user_token
from ..core.entra import EntraClient, ServiceError
from ..settings import Settings

logger = logging.getLogger(__name__)

TOKEN_PATH = "/sap/bc/sec/oauth2/token"  # noqa: S105
SAML_GRANT = "urn:ietf:params:oauth:grant-type:saml2-bearer"


class Sap:
    def __init__(self, entra: EntraClient, settings: Settings) -> None:
        self._entra = entra
        self._settings = settings
        self._cache = TokenCache()

    async def read(self, path: str, **options: str) -> list[dict[str, Any]]:
        """Read rows from an OData V2 service. Pass options such as top="20" for $top=20."""
        query = {f"${name}": value for name, value in options.items()} | {"$format": "json"}
        user_token = current_user_token()
        try:
            async with httpx2.AsyncClient(
                base_url=self._settings.sap_base_url, timeout=30
            ) as client:
                response = await self._get(client, path, query, user_token)
                if response.status_code == 401:
                    # SAP no longer knows a token we kept, such as after a restart. Get a new one.
                    logger.info("SAP no longer accepts the SAP token it gave. Signing in again.")
                    self._cache.drop(user_token)
                    response = await self._get(client, path, query, user_token)
        except httpx2.HTTPError as error:
            logger.warning("SAP %s failed: %s", path, error)
            raise ServiceError("Could not reach SAP") from error
        if response.is_error:
            # The body can hold details about the SAP system, so it goes to the log only.
            logger.warning("SAP %s returned %s: %s", path, response.status_code, response.text)
            raise ServiceError(f"SAP returned HTTP {response.status_code} for {path}")
        rows = response.json()["d"]["results"]
        logger.info("SAP: read %s rows from %s.", len(rows), path)
        return rows

    async def _get(
        self, client: httpx2.AsyncClient, path: str, query: dict[str, str], user_token: str
    ) -> httpx2.Response:
        if token := self._cache.get(user_token):
            logger.info("SAP: reused this user's SAP token, so no swaps.")
        else:
            token = await self._sign_in(client, user_token)
        return await client.get(path, params=query, headers={"Authorization": f"Bearer {token}"})

    async def _sign_in(self, client: httpx2.AsyncClient, user_token: str) -> str:
        settings = self._settings
        assertion = await self._entra.saml_for_user(user_token, settings.sap_provider_name)
        response = await client.post(
            TOKEN_PATH,
            # The server's own SAP sign-in. The assertion says who the user is.
            auth=(settings.sap_client_id, settings.sap_client_password.get_secret_value()),
            data={
                "grant_type": SAML_GRANT,
                "assertion": assertion,
                "client_id": settings.sap_client_id,
                "scope": settings.sap_scope,
            },
        )
        if response.is_error:
            logger.warning("SAP sign-in returned %s: %s", response.status_code, response.text)
            raise ServiceError(_explain(response))
        result = response.json()
        # SAP writes expires_in as text.
        expires_in = int(result.get("expires_in", 0))
        logger.info(
            "SAP swapped the SAML assertion for an SAP token, good for %s minutes.",
            expires_in // 60,
        )
        self._cache.put(result["access_token"], expires_in, user_token)
        return result["access_token"]


def _explain(response: httpx2.Response) -> str:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        error = None
    if error == "invalid_grant":
        return (
            "SAP did not accept this user. They may have no SAP account with the same email "
            "address. The reason is in the server log."
        )
    if error == "invalid_client":
        return "SAP did not accept this server's own client ID and password."
    return f"SAP refused the sign-in with HTTP {response.status_code}. See the server log."
