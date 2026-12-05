"""Einstiegspunkt: eigener DCS-MCP-Server zum Offline-Bearbeiten von .miz-Dateien.

Architektur:
  Claude  --stdio/JSON-RPC-->  MCPServer (mcp-SDK 2.x)  -->  Session-Store (RAM)
                                                         -->  pydcs (liest/schreibt .miz)
                                                         -->  ED-Daten aus der eigenen DCS-Installation (lupa)
                                                         -->  Geländekacheln aus DCS-Export (numpy)
Nichts wird auf die Platte geschrieben, bevor save_miz aufgerufen wird.
"""

from __future__ import annotations

from . import tools  # noqa: F401  (registriert alle Tools)
from .core import mcp


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
