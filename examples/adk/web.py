"""ADK web behind Entra single sign-on.

This is the same page as `adk web`, but opening it signs you in. If the browser is already signed
in to Microsoft, that happens without a prompt.
"""

import asyncio
import re
import secrets
from pathlib import Path
from urllib.parse import urlencode

import uvicorn
from dotenv import load_dotenv
from google.adk.cli.fast_api import get_fast_api_app
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

from entra_agent.sign_in import SignIn, User, current_user  # noqa: E402  (reads the .env values)

AGENT = "entra_agent"
PORT = 8001
HOST = f"localhost:{PORT}"
SESSION_COOKIE = "entra_adk_session"


class RequireEntraSignIn:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.users: dict[str, User] = {}
        self.started: dict[str, SignIn] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        request = HTTPConnection(scope)
        user = self.users.get(request.cookies.get(SESSION_COOKIE, ""))
        response = await self.intercept(request, user)
        if response is None:
            current_user.set(user)
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await response(scope, receive, send)

    async def intercept(self, request: HTTPConnection, user: User | None) -> Response | None:
        """Returns the answer to a request that must not reach ADK, or None to let it through."""
        path, query = request.scope["path"], request.query_params
        opens_page = request.headers.get("sec-fetch-mode", "navigate") == "navigate"

        if request.headers.get("host") != HOST:
            # Entra sends people back to localhost, and the cookies have to be there too.
            return RedirectResponse(f"http://{HOST}/")
        if path == "/" and "state" in query:
            return await self.finish_sign_in(request, user)
        if user is None:
            if opens_page and path in ("/", "/dev-ui", "/dev-ui/"):
                return await self.start_sign_in()
            return JSONResponse({"detail": "Not signed in. Reload the page."}, status_code=401)
        if any(user_id != user.id for user_id in re.findall(r"/users/([^/]+)", path)):
            return JSONResponse({"detail": "This chat belongs to someone else."}, status_code=403)
        if path in ("/", "/dev-ui", "/dev-ui/") and query.get("userId") != user.id:
            return RedirectResponse(f"/dev-ui/?{urlencode({'app': AGENT, 'userId': user.id})}")
        return None

    async def start_sign_in(self) -> Response:
        sign_in = await asyncio.to_thread(SignIn, f"http://{HOST}")
        self.started[sign_in.state] = sign_in
        response = RedirectResponse(sign_in.url)
        # Ties this sign-in to this browser, so nobody can finish theirs in someone else's.
        response.set_cookie(
            f"entra_adk_{sign_in.state}", "started", max_age=600, httponly=True, samesite="lax"
        )
        return response

    async def finish_sign_in(self, request: HTTPConnection, user: User | None) -> Response:
        state = request.query_params["state"]
        started_here = f"entra_adk_{state}" in request.cookies
        sign_in = self.started.pop(state, None) if started_here else None
        if sign_in is None:
            if user:
                return RedirectResponse("/")
            return self.failed("This browser didn't start that sign-in, or it blocks cookies.")
        try:
            user = await asyncio.to_thread(sign_in.finish, dict(request.query_params))
        except ValueError as error:
            return self.failed(str(error))
        session = secrets.token_urlsafe(32)
        self.users[session] = user
        response = RedirectResponse("/")
        response.set_cookie(SESSION_COOKIE, session, httponly=True, samesite="lax")
        response.delete_cookie(f"entra_adk_{state}")
        return response

    @staticmethod
    def failed(reason: str) -> Response:
        # A page and not a redirect, because Entra would send the browser straight back here.
        text = f"Sign-in failed.\n\n{reason}\n\nTo try again, open http://{HOST}"
        return PlainTextResponse(text, status_code=403)


def build_app() -> ASGIApp:
    return RequireEntraSignIn(get_fast_api_app(agents_dir=str(HERE), web=True, port=PORT))


if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=PORT)
