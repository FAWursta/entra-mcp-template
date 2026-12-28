"""An ADK agent that calls the Entra MCP server as the person using the web page."""

import asyncio
import os
import subprocess

import msal
from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.genai import types

from .sign_in import current_user

NOT_SIGNED_IN = (
    "You're not signed in. Reload this page to sign in. If that doesn't help, check that the "
    "agent was started with `web.py` and not with `adk web`."
)

# A private Cloud Run service also wants a Google login. It goes in its own header, so the
# Entra token can stay in Authorization.
PRIVATE_CLOUD_RUN = os.environ.get("CLOUD_RUN_PRIVATE", "").lower() == "true"
GCLOUD_ID_TOKEN = ["gcloud", "auth", "print-identity-token"]


def _gcloud_id_token() -> str:
    """Your own Google login. Cloud Run lets in project members who may invoke services."""
    result = subprocess.run(GCLOUD_ID_TOKEN, capture_output=True, text=True, timeout=30)  # noqa: S603
    if result.returncode != 0:
        raise RuntimeError(f"gcloud gave no identity token: {result.stderr.strip()}")
    return result.stdout.strip()


# gcloud takes a second or two and its tokens last an hour, so reuse each one for 50 minutes.
google_login = msal.AutoRefresher(_gcloud_id_token, expires_in=3000)


async def require_sign_in(callback_context: CallbackContext) -> types.Content | None:
    """Stops the agent unless the chat belongs to the person signed in to this browser."""
    user = current_user.get()
    if user and user.id == callback_context.user_id and await asyncio.to_thread(user.token):
        return None
    return types.Content(role="model", parts=[types.Part(text=NOT_SIGNED_IN)])


async def entra_headers(_: ReadonlyContext) -> dict[str, str]:
    """ADK calls this before every request to the MCP server. The model never sees the token."""
    user = current_user.get()
    token = await asyncio.to_thread(user.token) if user else None
    if not token:
        raise RuntimeError("Not signed in to Entra.")
    headers = {"Authorization": f"Bearer {token}"}
    if PRIVATE_CLOUD_RUN:
        headers["X-Serverless-Authorization"] = f"Bearer {await asyncio.to_thread(google_login)}"
    return headers


root_agent = Agent(
    name="entra_agent",
    model="gemini-3.8-flash",
    description="Answers questions about the signed-in Microsoft Entra ID user.",
    instruction=(
        "You help test an MCP server that is protected by Microsoft Entra ID. Always use a tool "
        "to answer. Use whoami for who is signed in and what their token allows, my_profile for "
        "their Microsoft profile, federation_check for whether Entra trusts the server, and "
        "sap_sales_orders, if you have it, for their SAP sales orders. "
        "Report what the tool returned. If a tool fails, quote its error."
    ),
    before_agent_callback=require_sign_in,
    tools=[
        McpToolset(
            connection_params=StreamableHTTPConnectionParams(url=os.environ["MCP_SERVER_URL"]),
            header_provider=entra_headers,
        )
    ],
)
