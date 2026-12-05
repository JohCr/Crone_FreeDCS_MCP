"""Version, DCS installation, checklist, diagnostic mission."""

from __future__ import annotations

import hashlib
import platform
import sys
from pathlib import Path
from typing import Any

import dcs

from .. import ed_data, mods, paths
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
            "capabilities": caps, "mods": mods.mod_state(), "terrain_tiles": list_terrain_tiles()}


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
