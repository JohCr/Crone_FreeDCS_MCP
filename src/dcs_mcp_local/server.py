"""Entry point: standalone DCS MCP server for offline editing of .miz files.

Architecture:
  Claude  --stdio/JSON-RPC-->  MCPServer (mcp-SDK 2.x)  -->  Session-Store (RAM)
                                                         -->  pydcs (reads/writes .miz)
                                                         -->  ED data from your own DCS installation (lupa)
                                                         -->  terrain tiles from a DCS export (numpy)
Nothing is written to disk until save_miz is called.
"""

from __future__ import annotations

from . import tools  # noqa: F401  (registers all tools)
from .core import mcp


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
