"""All tool modules; importing them registers the tools with the MCP server."""

from .. import compat
from . import (  # noqa: F401
    drawing, flights, geometry, groups, install, loadouts, mission, mods, raw, read, report, route, session, sites,
    terrain, triggers, warehouses,
)

compat.install()
