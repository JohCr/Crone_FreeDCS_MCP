"""Roher Zugriff auf die Lua-Tabellen der Mission (Notausgang für alles, was kein eigenes Tool hat)."""

from __future__ import annotations

import os
import tempfile
from typing import Any

from ..core import (jsonable, lua_keys, mcp, parse_path, path_get, path_set, read_miz_tables, reload_through_file,
                    session)

_TABLES = ("mission", "options", "warehouses")


def _current_tables(mission_id: str) -> dict[str, Any]:
    s = session(mission_id)
    fd, tmp = tempfile.mkstemp(suffix=".miz")
    os.close(fd)
    try:
        s.mission.save(tmp)
        return read_miz_tables(tmp)
    finally:
        os.remove(tmp)


@mcp.tool()
def get_raw_lua(mission_id: str, path: str, table: str = "mission", max_chars: int = 60000) -> Any:
    """Wert an einem Pfad der Lua-Tabelle lesen, z. B. 'coalition.blue.country[1].plane.group[1]',
    'weather.clouds', 'forcedOptions'. Lua-Tabellen beginnen bei 1. table: mission, options, warehouses."""
    if table not in _TABLES:
        raise ValueError(f"table: {_TABLES}")
    root = _current_tables(mission_id)[table]
    val = jsonable(path_get(root, parse_path(path)) if path.strip() not in ("", ".") else
                   {k: "…" for k in root})
    text = str(val)
    if len(text) > max_chars:
        return {"truncated": True, "chars": len(text), "keys": list(val)[:200] if isinstance(val, dict) else None,
                "hint": "Tieferen Pfad angeben."}
    return val


@mcp.tool()
def set_raw_lua(mission_id: str, path: str, value: Any, table: str = "mission") -> dict[str, Any]:
    """Wert an einem Pfad setzen (null löscht den Schlüssel). Die Mission wird danach neu eingelesen,
    damit alle anderen Tools den neuen Stand sehen. Vorsicht: ungültige Werte können die Mission brechen."""
    if table not in _TABLES:
        raise ValueError(f"table: {_TABLES}")
    parts = parse_path(path)
    s = session(mission_id)

    def mutate(tables):
        path_set(tables[table], parts, lua_keys(value))

    reload_through_file(mission_id, mutate)
    if value is None and s.original and table in s.original:
        try:
            path_set(s.original[table], parts, None)  # nicht beim Speichern "zurückretten"
        except ValueError:
            pass
    return {"path": path, "table": table, "value": get_raw_lua(mission_id, path, table) if value is not None
            else None}
