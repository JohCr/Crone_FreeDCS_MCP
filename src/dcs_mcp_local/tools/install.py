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
                         path: str | None = None, output_path: str | None = None,
                         overlay: bool = True) -> dict[str, Any]:
    """Copy of the mission for troubleshooting: optionally bisect groups (keep_groups/drop_groups,
    strip_triggers) and/or draw an F10 Author-layer diagnostic overlay (groups, routes, zones,
    validate errors/warnings, trigger summary). Opens the copy as a new session and saves it."""
    import copy

    import dcs as _dcs
    from dcs.drawing.drawing import LineStyle, Rgba
    from dcs.mapping import Point
    from .report import mission_report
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

    drawing_count = 0
    notes: list[str] = []
    rep: dict[str, Any] | None = None
    if overlay:
        rep = mission_report(mid)
        layer = m.drawings.get_layer_by_name("Author")
        if layer is None:
            from dcs.drawing.layer import Layer
            layer = Layer(True, "Author", m.terrain)
            m.drawings.layers.append(layer)

        _COAL_COLORS = {
            "blue": (Rgba(40, 120, 255, 255), Rgba(40, 120, 255, 50)),
            "red": (Rgba(235, 50, 50, 255), Rgba(235, 50, 50, 50)),
            "neutrals": (Rgba(180, 180, 180, 255), Rgba(180, 180, 180, 50)),
        }
        anchor_pts: list[Point] = []
        for side, _c, cat, g in iter_groups(m):
            if not g.units:
                continue
            col, fill = _COAL_COLORS.get(side, _COAL_COLORS["neutrals"])
            pos0 = g.units[0].position
            anchor_pts.append(pos0)
            grp_c = layer.add_circle(pos0, 400, col, fill, 4, LineStyle.Solid)
            grp_c.name = f"GRP:{g.name}"
            grp_t = layer.add_text_box(pos0, f"{g.name} ({cat}, {len(g.units)})", col, Rgba(0, 0, 0, 160), 14)
            grp_t.name = f"GRP_LBL:{g.name}"
            drawing_count += 2

            pts = getattr(g, "points", None) or []
            if len(pts) > 1:
                p0 = pts[0].position
                rel = [Point(pt.position.x - p0.x, pt.position.y - p0.y, m.terrain) for pt in pts]
                ln = layer.add_line_segments(p0, rel, col, 4, LineStyle.Solid, False)
                ln.name = f"ROUTE:{g.name}"
                drawing_count += 1
                for wi, pt in enumerate(pts):
                    wc = layer.add_circle(pt.position, 150, col, fill, 2, LineStyle.Solid)
                    wc.name = f"WP:{g.name}:{wi}"
                    wt = layer.add_text_box(pt.position, f"{g.name} WP{wi}", col, Rgba(0, 0, 0, 140), 12)
                    wt.name = f"WP_LBL:{g.name}:{wi}"
                    drawing_count += 2

        z_col, z_fill = Rgba(0, 210, 210, 255), Rgba(0, 210, 210, 35)
        for z in m.triggers.zones():
            verts = getattr(z, "verticies", None)
            if verts and len(verts) >= 3:
                p0 = verts[0]
                rel = [Point(v.x - p0.x, v.y - p0.y, m.terrain) for v in verts]
                zp = layer.add_freeform_polygon(p0, rel, z_col, z_fill, 4, LineStyle.Dash)
                zp.name = f"ZONE:{z.name}"
            else:
                zc = layer.add_circle(z.position, z.radius, z_col, z_fill, 4, LineStyle.Dash)
                zc.name = f"ZONE:{z.name}"
            zt = layer.add_text_box(z.position, f"ZONE: {z.name}", z_col, Rgba(0, 0, 0, 140), 14)
            zt.name = f"ZONE_LBL:{z.name}"
            drawing_count += 2

        findings = [("error", e) for e in rep["errors"]] + [("warning", w) for w in rep["warnings"]]
        for idx, (sev, f) in enumerate(findings):
            chk = f.get("check", "finding")
            msg = f.get("message", "")
            if "x" in f and "y" in f:
                p = Point(float(f["x"]), float(f["y"]), m.terrain)
                if sev == "error":
                    pcol, pfill = Rgba(255, 0, 0, 255), Rgba(255, 0, 0, 80)
                else:
                    pcol, pfill = Rgba(255, 170, 0, 255), Rgba(255, 170, 0, 80)
                pc = layer.add_circle(p, 600, pcol, pfill, 6, LineStyle.Solid)
                pc.name = f"PROB:{idx}:{chk}"
                pt = layer.add_text_box(p, f"[{sev.upper()}] {chk}: {msg[:80]}", pcol, Rgba(0, 0, 0, 180), 14)
                pt.name = f"PROB_LBL:{idx}:{chk}"
                drawing_count += 2
            else:
                notes.append(f"[{sev.upper()}] {chk}: {msg}")

        if m.triggerrules.triggers:
            if anchor_pts:
                cx = sum(p.x for p in anchor_pts) / len(anchor_pts)
                cy = sum(p.y for p in anchor_pts) / len(anchor_pts)
                tpos = Point(cx, cy, m.terrain)
            else:
                aps = m.terrain.airport_list()
                tpos = aps[0].position if aps else Point(0, 0, m.terrain)
            comments = [str(t.comment) for t in m.triggerrules.triggers[:6]]
            txt = f"Triggers ({len(m.triggerrules.triggers)}): " + "; ".join(comments)
            ts = layer.add_text_box(tpos, txt, Rgba(255, 255, 255, 255), Rgba(0, 0, 0, 180), 14)
            ts.name = "TRIG_SUMMARY"
            drawing_count += 1

    explicit = output_path or path
    if explicit:
        target = explicit
    elif s.source_path:
        sp = Path(s.source_path)
        target = str(sp.with_name(f"{sp.stem}_diag.miz"))
    else:
        target = f"diagnostic {mission_id}.miz"
    res = save_miz(mid, target)
    return {
        "mission_id": mid,
        **res,
        "output_path": res["saved"],
        "source_path": s.source_path,
        "groups": [str(g.name) for *_r, g in iter_groups(m)],
        "drawing_layer": "Author" if overlay else None,
        "drawing_count": drawing_count,
        "findings_summary": {
            "ok": rep["ok"] if rep is not None else None,
            "error_count": len(rep["errors"]) if rep is not None else 0,
            "warning_count": len(rep["warnings"]) if rep is not None else 0,
        },
        "notes": notes,
    }
