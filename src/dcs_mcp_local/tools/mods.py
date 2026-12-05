"""Mod aircraft and other unit types pydcs does not know: export hook and registration."""

from __future__ import annotations

from typing import Any

from .. import mods
from ..core import mcp, unit_maps

# Register types from an earlier export as soon as the server starts.
mods.autoload()


@mcp.tool()
def install_mod_export(one_time: bool = False) -> dict[str, Any]:
    """Install the hook script Saved Games\\DCS\\Scripts\\Hooks\\dcs-mcp-local-mod-export.lua.

    On every DCS start (main menu) it writes all unit types pydcs does not know (mod aircraft,
    helicopters, vehicles, ships and DCS units newer than pydcs) with pylons, launchers, tasks, radios
    and weapon names to Saved Games\\DCS\\dcs-mcp-local\\mod-export.json. It only reads the unit
    database. one_time=True deletes the hook after the first successful export.
    Afterwards run register_mod_types (or restart the server, which registers the export automatically).
    """
    hp = mods.hook_path()
    hp.parent.mkdir(parents=True, exist_ok=True)
    hp.write_text(mods.hook_text(one_time), encoding="utf-8")
    return {"installed": str(hp), "one_time": one_time, "export": str(mods.export_path()),
            "next": "Start DCS once until the main menu, then run register_mod_types.",
            "mods": mods.mod_state()}


@mcp.tool()
def remove_mod_export(delete_export: bool = False) -> dict[str, Any]:
    """Remove the hook script. delete_export=True also deletes the exported data (types already registered
    in this server stay until it restarts)."""
    removed = []
    targets = [mods.hook_path()] + ([mods.export_path(), mods.status_path()] if delete_export else [])
    for p in targets:
        if p.exists():
            p.unlink()
            removed.append(str(p))
    return {"removed": removed}


@mcp.tool()
def mod_export_status() -> dict[str, Any]:
    """State of the mod export: hook installed, last hook run (ok/error), export age, mods added or removed
    since the export, and how many types are registered in this server."""
    return mods.mod_state()


@mcp.tool()
def register_mod_types() -> dict[str, Any]:
    """Register the unit types from the mod export as full pydcs types: placeable, with pylons and weapons,
    tasks, radio presets, countermeasures and properties. Loadouts come from the mod's UnitPayloads folder."""
    data = mods.load_export()
    if data is None:
        raise ValueError("No export available: run install_mod_export and start DCS once first.")
    res = mods.register_export(data)
    res["mods"] = data.get("mods")
    return res


@mcp.tool()
def list_mod_types(category: str | None = None) -> list[dict[str, Any]]:
    """Unit types registered by this server (from the mod export or as placeholders for unknown types in
    opened missions). Placeholders can be kept and saved but have no weapon or task data."""
    out = []
    maps = unit_maps()
    for tid, info in sorted(mods.REGISTERED.items()):
        if category and info["category"] != category:
            continue
        t = maps[info["category"]].get(tid)
        entry = {"id": tid, **info}
        if t is not None and hasattr(t, "pylons"):
            entry["payloads"] = sorted((t.load_payloads() or {}).keys())
        out.append(entry)
    return out
