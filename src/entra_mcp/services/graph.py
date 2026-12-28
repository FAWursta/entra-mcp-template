"""Microsoft Graph, called as the signed-in user.

To call another API that accepts Entra tokens, copy this file and change BASE_URL, the name in
the messages, and the scopes that your tools pass in. If the address differs per environment, put
it in settings.py and pass it to the class instead of using BASE_URL. For a system that has its
own tokens, copy sap.py instead.
"""

import logging
from typing import Any

import httpx2

from ..core.caller import current_user_token
from ..core.entra import EntraClient, ServiceError

logger = logging.getLogger(__name__)

BASE_URL = "https://graph.microsoft.com"


class Graph:
    def __init__(self, entra: EntraClient) -> None:
        self._entra = entra

    async def get(self, path: str, scopes: list[str]) -> dict[str, Any]:
        """GET a path such as /v1.0/me. The server's app needs consent for the scopes."""
        token = await self._entra.token_for_user(current_user_token(), scopes)
        try:
            async with httpx2.AsyncClient(base_url=BASE_URL, timeout=15) as client:
                response = await client.get(path, headers={"Authorization": f"Bearer {token}"})
        except httpx2.HTTPError as error:
            logger.warning("Graph %s failed: %s", path, error)
            raise ServiceError("Could not reach Microsoft Graph") from error
        if response.is_error:
            # The body can hold tenant details, so it goes to the log and not to the caller.
            logger.warning("Graph %s returned %s: %s", path, response.status_code, response.text)
            raise ServiceError(f"Microsoft Graph returned HTTP {response.status_code} for {path}")
        logger.info("Graph: read %s.", path)
        return response.json()
