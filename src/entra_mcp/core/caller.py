"""Who is calling the tool that is running now."""

import logging

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

from .auth import is_app_only

logger = logging.getLogger(__name__)


def current_caller() -> AccessToken:
    """The caller's validated token. Its `claims` say who they are."""
    token = get_access_token()
    if token is None or token.claims is None:
        raise ToolError("This tool needs an authenticated HTTP request.")
    claims = token.claims
    if is_app_only(claims):
        who, access = "a service", "roles " + " ".join(claims.get("roles", []))
    else:
        who = claims.get("preferred_username") or claims["sub"]
        access = "scope " + claims.get("scp", "")
    logger.info(
        "Call from %s through app %s. Entra token checked: signed by Entra, for this "
        "server, %s, not expired.",
        who,
        token.client_id,
        access,
    )
    return token


def current_user_token() -> str:
    """The signed-in user's token, for swapping. Refuses services, which have no user.

    It is valid only for this server, so never send it to another one. Give it to
    EntraClient.token_for_user and send what comes back.
    """
    caller = current_caller()
    if is_app_only(caller.claims or {}):
        raise ToolError("This tool acts for a signed-in user, and this caller is a service.")
    return caller.token
