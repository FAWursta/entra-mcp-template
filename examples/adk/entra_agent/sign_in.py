"""Entra sign-in for the ADK web page. Tokens stay in memory."""

import os
from contextvars import ContextVar

import msal

AUTHORITY = f"https://login.microsoftonline.com/{os.environ['ENTRA_TENANT_ID']}"
SCOPES = [f"api://{os.environ['MCP_SERVER_APP_ID']}/mcp.access"]


class User:
    """A person who signed in, with their own MSAL app and so their own token cache."""

    def __init__(self, app: msal.PublicClientApplication, user_id: str) -> None:
        self.id = user_id
        self._app = app

    def token(self) -> str | None:
        """Returns a current access token, or None if the person has to sign in again."""
        for account in self._app.get_accounts():
            result = self._app.acquire_token_silent(SCOPES, account=account) or {}
            return result.get("access_token")
        return None


class SignIn:
    """One trip to Microsoft's sign-in page and back."""

    def __init__(self, redirect_uri: str) -> None:
        self._app = msal.PublicClientApplication(
            os.environ["MCP_CLIENT_APP_ID"], authority=AUTHORITY
        )
        self._flow = self._app.initiate_auth_code_flow(SCOPES, redirect_uri=redirect_uri)
        self.url: str = self._flow["auth_uri"]
        self.state: str = self._flow["state"]

    def finish(self, answer: dict[str, str]) -> User:
        """Exchanges Microsoft's answer for tokens. Raises ValueError if the sign-in failed."""
        result = self._app.acquire_token_by_auth_code_flow(self._flow, answer)
        if "access_token" not in result:
            raise ValueError(result.get("error_description") or result.get("error"))
        return User(self._app, result["id_token_claims"]["oid"])


# Whoever is signed in to the browser that sent the current request. web.py sets it.
current_user: ContextVar[User | None] = ContextVar("current_user", default=None)
