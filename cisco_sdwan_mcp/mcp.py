"""
Shared FastMCP server instance.
"""

import os
from contextlib import asynccontextmanager
from functools import lru_cache
from html import escape
from importlib.metadata import version
from pathlib import Path

from fastmcp import FastMCP
from markdown import markdown
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from cisco_sdwan_mcp import background
from cisco_sdwan_mcp.auth import build_auth_provider
from cisco_sdwan_mcp.sdwan.client import logout_client

# An installed wheel carries the README inside the package (pyproject's
# force-include); a checkout and the Docker image keep it one level up.
README_PATH = Path(__file__).with_name("README.md")
if not README_PATH.exists():
    README_PATH = Path(__file__).resolve().parents[1] / "README.md"
README_TEMPLATE_PATH = Path(__file__).with_name("readme_template.html")
LOCALHOST_ORIGIN = "http://localhost:8000"


@asynccontextmanager
async def _lifespan(_server: FastMCP):
    """Log out of vManage when the server stops.

    Every start logs in, and vManage keeps a session that was never logged out
    for about a day: restarts would pile sessions up on the account. FastMCP
    runs this once per server process and shields the exit from cancellation.
    """
    try:
        yield {}
    finally:
        await logout_client()


mcp = FastMCP(
    name=os.getenv("MCP_SERVER_NAME", "cisco-sdwan-mcp"),
    version=version("cisco-sdwan-mcp"),  # unset, clients are told FastMCP's version
    auth=build_auth_provider(),
    lifespan=_lifespan,
)

# Optional background tasks (SEP-2663) — see background.py. Registered before
# any tool so task-capable tools find the extension in place.
background.register(mcp)


# Custom routes are served outside the authenticated MCP endpoint, so probes
# and load balancers can reach /healthz without a bearer token.
@mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
async def health(_request: Request) -> Response:
    return JSONResponse({"status": "ok", "server": mcp.name})


@lru_cache(maxsize=1)  # "/" needs no login: convert the README once, not per request
def _render_readme_html(readme_markdown: str) -> str:
    body = markdown(
        readme_markdown,
        extensions=["extra", "sane_lists"],
        output_format="html5",
    )
    template = README_TEMPLATE_PATH.read_text(encoding="utf-8")

    return template.replace("{{ title }}", escape(f"{mcp.name} README")).replace(
        "{{ body }}", body
    ).replace(
        "{{ local_origin }}", LOCALHOST_ORIGIN
    )


@mcp.custom_route("/", methods=["GET"], include_in_schema=False)
async def readme_home(_request: Request) -> Response:
    if not README_PATH.exists():
        return HTMLResponse("<h1>README.md not found</h1>", status_code=404)

    readme_markdown = README_PATH.read_text(encoding="utf-8")
    return HTMLResponse(_render_readme_html(readme_markdown))
