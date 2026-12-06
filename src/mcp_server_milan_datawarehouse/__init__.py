"""Read-only SQL Server MCP server with token-efficient TSV output."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.4.0"


def _load_env() -> None:
    """Load ``.env`` from the working directory.

    This runs on package import, before any module reads configuration, so both
    the server and the scripts see the same values. Real environment variables
    always win, so a CI runner or a client config can override the file.
    """
    candidate = Path.cwd() / ".env"
    if not candidate.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dependency is declared
        return
    load_dotenv(dotenv_path=candidate, override=False)


_load_env()

__all__ = ["__version__"]
