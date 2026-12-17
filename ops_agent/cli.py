"""Console script entrypoints for pip / uvx installations."""

import argparse
import os
import sys

from ops_agent.mcp_server import run_server


def mcp_main() -> None:
    """Start the OpsPilot MCP server (stdio by default, or --http for Streamable HTTP)."""
    parser = argparse.ArgumentParser(
        prog="opspilot-mcp",
        description="Run the OpsPilot MCP server over stdio or Streamable HTTP.",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="Start in Streamable HTTP mode instead of stdio.",
    )
    args = parser.parse_args()
    run_server(http_mode=args.http)


def web_main() -> None:
    """Start the OpsPilot FastAPI + React Web Console."""
    try:
        import uvicorn
    except ImportError as exc:
        print(
            "Web console dependencies are not installed. "
            "Install them with: pip install 'opspilot-mcp[web]'",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    parser = argparse.ArgumentParser(
        prog="opspilot-web",
        description="Run the OpsPilot Web Console (FastAPI + React).",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("OPSPILOT_HOST", "127.0.0.1"),
        help="Bind address (default: 127.0.0.1, or OPSPILOT_HOST).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("OPSPILOT_PORT", "8000")),
        help="Listen port (default: 8000, or OPSPILOT_PORT).",
    )
    args = parser.parse_args()
    uvicorn.run("ops_agent.api_server:app", host=args.host, port=args.port, log_level="info")
