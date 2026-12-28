"""Run the server: `uv run entra-mcp`."""

import logging

import uvicorn
from uvicorn.logging import DefaultFormatter

from . import tools
from .core.server import build_app
from .settings import Settings


def main() -> None:
    # One line per step of each tool call, in the same style as uvicorn's own lines.
    # Other libraries show only warnings.
    handler = logging.StreamHandler()
    handler.setFormatter(DefaultFormatter("%(levelprefix)s %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logging.getLogger(__package__).setLevel(logging.INFO)

    settings = Settings()  # reads .env and the environment
    app = build_app(
        settings, name=tools.NAME, instructions=tools.INSTRUCTIONS, register=tools.register
    )
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
