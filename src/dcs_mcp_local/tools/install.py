"""Version, DCS installation, mod export, checklist, diagnostic mission."""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from pathlib import Path
from typing import Any

import dcs

from .. import ed_data, paths
from ..core import VERSION, find_group, iter_groups, mcp, new_session, session


@mcp.tool()
def get_server_version() -> dict[str, Any]:
    """Version of this server, code fingerprint (hash of the sources), DCS and pydcs version."""
    src = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for f in sorted(src.rglob("*.py")):
        h.update(f.read_bytes())
    return {"version": VERSION, "source_sha256": h.hexdigest(), "source_dir": str(src),
            "pydcs": getattr(dcs, "__version__", None) or _dist_version("pydcs"),
            "mcp_sdk": _dist_version("mcp"), "dcs_install": str(paths.install_dir()),
            "dcs_version": paths.dcs_version(), "python": sys.version.split()[0], "platform": platform.platform()}


def _dist_version(name: str) -> str | None:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return None


_CAPS = [
    ("me_templates", ("MissionEditor", "data", "scripts", "templates.lua"), "list_templates, create_*_site"),
    ("weather_presets", ("MissionEditor", "data", "scripts", "weather"), "set_weather(preset)"),
    ("default_coalitions", ("MissionEditor", "data", "scripts", "default_coalitions.lua"), "default coalitions"),
    ("payloads", ("MissionEditor", "data", "scripts", "UnitPayloads"), "list_role_loadouts"),
    ("terrain_radio_data", ("Mods", "terrains"), "list_tacan_beacons, ATC"),
    ("liveries", ("Bazar", "Liveries"), "list_liveries"),
]


@mcp.tool()
def dcs_install_report() -> dict[str, Any]:
    """Which DCS installation is used, which data sources exist, mods, terrain tiles."""
    from .terrain import list_terrain_tiles
    cands = paths.candidates()
    root = paths.install_dir()
    caps = []
    for name, rel, affects in _CAPS:
        p = root.joinpath(*rel) if root else None
        caps.append({"name": name, "path": str(p) if p else None, "present": bool(p and p.exists()),
                     "affects": affects})
    return {"install": {"path": str(root) if root else None, "source": cands[0]["source"] if cands else None,
                        "candidates": cands, "ambiguous": len({c["path"] for c in cands}) > 1},
            "dcs_version": paths.dcs_version(), "saved_games": str(paths.saved_games_dir()),
            "capabilities": caps, "mods": _mod_state(), "terrain_tiles": list_terrain_tiles()}


@mcp.tool()
def set_dcs_install_path(path: str) -> dict[str, Any]:
    """Set the DCS installation path permanently (takes precedence over detection)."""
    paths.store_install(path)
    ed_data.me_templates.cache_clear()
    return dcs_install_report()


@mcp.tool()
def forget_dcs_install_path() -> dict[str, Any]:
    """Delete the stored path; afterwards it is detected automatically again."""
    return {"forgotten": paths.forget_install(), "now": str(paths.install_dir())}


# --------------------------------------------------------------------------- #
# Mod export: a hook script that DCS runs on its next start
# --------------------------------------------------------------------------- #
_HOOK = r"""-- dcs-mcp-local: one-time mod export. Deletes itself after running.
local ok, err = pcall(function()
  local lfs = require('lfs')
  local out_dir = lfs.writedir() .. 'dcs-mcp-local'
  lfs.mkdir(out_dir)
  local function esc(s) return (tostring(s):gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', ' ')) end
  local entries = {}
  local function add(cat, id, name, src) entries[#entries + 1] =
    string.format('{"category":"%s","id":"%s","name":"%s","source":"%s"}', cat, esc(id), esc(name), esc(src)) end
  local okdb, DB = pcall(require, 'me_db_api')
  if okdb and DB and DB.db and DB.db.Units then
    for cat, key in pairs({plane = 'Planes', helicopter = 'Helicopters', vehicle = 'Cars', ship = 'Ships'}) do
      local t = DB.db.Units[key]
      if t and t[key:sub(1, -2)] then
        for _, u in ipairs(t[key:sub(1, -2)]) do
          if u.type and (u._origin or u.Origin or u.originalName == nil) then
            add(cat, u.type, u.DisplayName or u.type, u._origin or '')
          end
        end
      end
    end
  end
  local mods = {}
  for _, sub in ipairs({'aircraft', 'tech'}) do
    local base = lfs.writedir() .. 'Mods\\' .. sub
    if lfs.attributes(base) then
      for d in lfs.dir(base) do
        if d ~= '.' and d ~= '..' then mods[#mods + 1] = string.format('"%s/%s"', sub, esc(d)) end
      end
    end
  end
  local f = io.open(out_dir .. '\\mod-export.json', 'w')
  f:write('{"dcs_version":"' .. esc(__DCS_VERSION__ or '') .. '","mods":[' .. table.concat(mods, ',') ..
          '],"units":[' .. table.concat(entries, ',') .. ']}')
  f:close()
end)
if not ok then
  local f = io.open(lfs.writedir() .. 'dcs-mcp-local\\mod-export-error.txt', 'w')
  if f then f:write(tostring(err)); f:close() end
end
os.remove(lfs.writedir() .. 'Scripts\\Hooks\\dcs-mcp-local-mod-export.lua')
"""


def _hook_path() -> Path:
    return paths.saved_games_dir() / "Scripts" / "Hooks" / "dcs-mcp-local-mod-export.lua"


def _export_path() -> Path:
    return paths.saved_games_dir() / "dcs-mcp-local" / "mod-export.json"


def _mod_state() -> dict[str, Any]:
    p = _export_path()
    if not p.exists():
        return {"state": "none", "hook_installed": _hook_path().exists(), "export": str(p)}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {"state": "unreadable", "error": str(e)}
    known = {u["id"] for u in data.get("units", [])}
    local = set()
    for sub in ("aircraft", "tech"):
        base = paths.saved_games_dir() / "Mods" / sub
        if base.exists():
            local |= {f"{sub}/{d.name}" for d in base.iterdir() if d.is_dir()}
    added, removed = sorted(local - set(data.get("mods", []))), sorted(set(data.get("mods", [])) - local)
    return {"state": "stale" if added or removed else "current", "mods": data.get("mods", []),
            "unit_types": len(known), "added_since": added, "removed_since": removed,
            "export_dcs_version": data.get("dcs_version")}


@mcp.tool()
def install_mod_export() -> dict[str, Any]:
    """Write a one-time hook script to Saved Games\\DCS\\Scripts\\Hooks. On the next DCS start
    (main menu) it writes the mod list and mod types to Saved Games\\DCS\\dcs-mcp-local\\mod-export.json
    and deletes itself. Then call register_mod_types."""
    hp = _hook_path()
    hp.parent.mkdir(parents=True, exist_ok=True)
    hp.write_text(_HOOK, encoding="utf-8")
    return {"installed": str(hp), "export": str(_export_path()),
            "next": "Start DCS once until the main menu, then run register_mod_types.", "mods": _mod_state()}


@mcp.tool()
def remove_mod_export() -> dict[str, Any]:
    """Remove the hook script and the export again."""
    removed = []
    for p in (_hook_path(), _export_path()):
        if p.exists():
            p.unlink()
            removed.append(str(p))
    return {"removed": removed}


@mcp.tool()
def register_mod_types() -> dict[str, Any]:
    """Register mod types from the export as placeable types (without pylon/radio data)."""
    p = _export_path()
    if not p.exists():
        raise ValueError("No export available: run install_mod_export and start DCS first.")
    data = json.loads(p.read_text(encoding="utf-8"))
    from dcs import helicopters, planes, ships, unittype, vehicles
    target = {"plane": (planes.plane_map, unittype.PlaneType), "helicopter": (helicopters.helicopter_map,
                                                                              unittype.HelicopterType),
              "vehicle": (vehicles.vehicle_map, unittype.VehicleType), "ship": (ships.ship_map, unittype.ShipType)}
    added = []
    for u in data.get("units", []):
        table, base = target.get(u["category"], (None, None))
        if table is None or u["id"] in table:
            continue
        attrs = {"id": u["id"], "name": u.get("name") or u["id"]}
        if base in (unittype.PlaneType, unittype.HelicopterType):
            attrs.update({"flyable": True, "group_size_max": 4, "tasks": [], "task_default": dcs.task.Nothing,
                          "pylons": set(), "payloads": {}, "property_defaults": {}})
        table[u["id"]] = type(f"Mod_{u['id']}", (base,), attrs)
        added.append(u["id"])
    return {"registered": added, "count": len(added)}


# --------------------------------------------------------------------------- #
# Checklist and diagnostics
# --------------------------------------------------------------------------- #
_GUIDE = {
    "purpose": "Checklist for a complete DCS mission. None of it is enforced.",
    "how_to_use": "Go through the stages in order. Anything the user has not specified stays at the editor default "
                  "and is offered in the answer instead of being set unasked. Run mission_report before saving.",
    "stages": [
        {"stage": "Basics", "questions": [
            "Map?", "Which aircraft, how many, which side?", "Which countries on which side?",
            "Mission objective in one sentence?"]},
        {"stage": "Per flight", "questions": [
            "Player (client) or AI? Default AI.", "Start: air, ramp cold/hot, runway?",
            "Route as described?", "Role/task set?", "Weapons only if requested (otherwise offer them)?",
            "Air refueling: does probe/drogue vs. boom match the tanker?"]},
        {"stage": "Mission-wide", "questions": [
            "Weather/time of day wanted?", "Threats placed sensibly relative to the routes?",
            "Goals/points wanted?", "Triggers/messages wanted?",
            "Multiple tankers/AWACS on separate TACAN channels and frequencies?",
            "Briefing with callsigns, frequencies, TACAN of the support assets?"]},
        {"stage": "Before saving", "questions": [
            "mission_report run and read?", "Errors fixed, warnings consciously decided?",
            "Do triggers/goals only reference existing groups/zones?"]},
    ],
}


@mcp.tool()
def mission_authoring_guide() -> dict[str, Any]:
    """Checklist for building a mission (advisory)."""
    return _GUIDE


@mcp.tool()
def build_diagnostic_miz(mission_id: str, keep_groups: list[str] | None = None,
                         drop_groups: list[str] | None = None, strip_triggers: bool = False,
                         path: str | None = None) -> dict[str, Any]:
    """Copy of the mission for troubleshooting: keep only keep_groups or remove drop_groups, optionally without
    triggers. This narrows down which group breaks loading in DCS. Opens the copy as a new session."""
    import copy

    import dcs as _dcs
    from .session import save_miz
    s = session(mission_id)
    m = copy.deepcopy(s.mission)
    for side, c, cat, g in list(iter_groups(m)):
        name = str(g.name)
        if (keep_groups is not None and name not in keep_groups) or (drop_groups and name in drop_groups):
            getattr(c, f"{cat}_group").remove(g)
    if strip_triggers:
        m.triggerrules.triggers.clear()
        m.goals = _dcs.goals.Goals()
    mid = new_session(m, None, dirty=True)
    target = path or f"diagnostic {mission_id}.miz"
    res = save_miz(mid, target)
    return {"mission_id": mid, **res, "groups": [str(g.name) for *_r, g in iter_groups(m)]}
