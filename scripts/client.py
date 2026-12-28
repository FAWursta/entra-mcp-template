"""Sign in as a user and call the server's tools. Run this against a running server.

uv run scripts/client.py --client-id <client app ID>

Add --print-token to print the access token instead, for use in another MCP client.
Set MCP_ACCESS_TOKEN to use a token you already have and skip the browser sign-in.
"""

import argparse
import asyncio
import json
import os
import sys

import httpx2
import msal
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from entra_mcp.core.config import EntraSettings


def sign_in(settings: EntraSettings, client_id: str) -> str:
    app = msal.PublicClientApplication(client_id, authority=settings.authority)
    result = app.acquire_token_interactive(scopes=[settings.full_scope])
    if "access_token" not in result:
        sys.exit(f"Sign-in failed: {result.get('error_description', result)}")
    return result["access_token"]


async def call_tools(url: str, token: str) -> bool:
    ok = True
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            tools = (await client.list_tools()).tools
            for tool in tools:
                if tool.input_schema.get("required"):
                    print(f"\n{tool.name}: skipped, it needs arguments")
                    continue
                result = await client.call_tool(tool.name, {})
                print(f"\n{tool.name}: {'FAILED' if result.is_error else 'ok'}")
                if result.is_error:
                    ok = False
                    print("  " + " ".join(getattr(c, "text", "") for c in result.content))
                else:
                    print(json.dumps(result.structured_content, indent=2))
    return ok


def main() -> None:
    settings = EntraSettings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--client-id", help="app ID of the client registration")
    parser.add_argument("--url", default=settings.public_url)
    parser.add_argument("--print-token", action="store_true", help="sign in and print the token")
    args = parser.parse_args()

    token = os.environ.get("MCP_ACCESS_TOKEN")
    if not token:
        if not args.client_id:
            parser.error("--client-id is required unless MCP_ACCESS_TOKEN is set")
        token = sign_in(settings, args.client_id)
    if args.print_token:
        print(token)
        return
    sys.exit(0 if asyncio.run(call_tools(args.url, token)) else 1)


if __name__ == "__main__":
    main()
