"""Air defense sites from Mission Editor templates, early warning radar, FARP."""

from __future__ import annotations

import math
import re
from typing import Any

import dcs
from dcs import unitgroup
from dcs.point import PointAction

from .. import ed_data
from ..core import country, find_group, group_dict, mcp, session, to_point, touch, unique_group_name, unit_type
from .groups import skill

SITE_TEMPLATES = {
    "sa2": "SA-2 SAM Battery", "sa3": "SA-3 SAM Battery", "sa5": "SA-5 SAM Battery",
    "sa6": "SA-6 SAM Battery", "sa10": "SA-10 SAM Battery", "sa11": "SA-11 SAM Battery",
    "hawk": "Hawk SAM Battery", "patriot": "Patriot site", "nasams": "NASAMS Bty USA",
    "rapier": "Rapier SAM Battery UK",
}


_LAUNCHER = re.compile(r"\bln\b|_ln|launcher|volhov", re.I)
_SUPPLY = {"blue": "M 818", "red": "Ural-375"}
_GUARD = {"blue": "Vulcan", "red": "ZSU-23-4 Shilka"}


def check_terrain(m, points: list[tuple[str, Any]], threshold_deg: float) -> dict[str, Any]:
    """Slope and water under each position. Real data needs terrain tiles (section 3 of the README);
    without them only water is checked, coarsely (global-land-mask)."""
    from .terrain import _land_mask_water, _tile_at
    th = m.terrain.__class__.__name__
    out: dict[str, Any] = {"slope_threshold_deg": threshold_deg, "max_slope_deg": None, "too_steep": [],
                           "on_water": [], "elevation_m": None}
    covered, hs = 0, []
    for name, p in points:
        t = _tile_at(th, p.x, p.y)
        if t is None:
            if _land_mask_water(p):
                out["on_water"].append(name)
            continue
        covered += 1
        d = max(t.step, 10.0)
        gx = (t.height(p.x + d, p.y) - t.height(p.x - d, p.y)) / (2 * d)
        gy = (t.height(p.x, p.y + d) - t.height(p.x, p.y - d)) / (2 * d)
        slope = math.degrees(math.atan(math.hypot(gx, gy)))
        out["max_slope_deg"] = round(max(out["max_slope_deg"] or 0, slope), 1)
        hs.append(t.height(p.x, p.y))
        if slope > threshold_deg:
            out["too_steep"].append({"unit": name, "slope_deg": round(slope, 1)})
        if t.surface(p.x, p.y) in (2, 3):
            out["on_water"].append(name)
    out["available"] = covered == len(points)
    out["source"] = "terrain tiles" if covered else "global-land-mask (water only; no slope data, see build_terrain_export_miz)"
    if hs:
        out["elevation_m"] = {"min": round(min(hs), 1), "max": round(max(hs), 1)}
    return out


def _raise_terrain(res: dict[str, Any], what: str) -> None:
    problems = []
    if res["too_steep"]:
        problems.append(f"too steep (> {res['slope_threshold_deg']} deg): {res['too_steep'][:8]}")
    if res["on_water"]:
        problems.append(f"on water: {res['on_water'][:8]}")
    if problems:
        raise ValueError(f"{what}: {'; '.join(problems)}. Move it (find_clear_spot) or pass terrain_check=False.")


def clear_trees_at(m, center, radius_m: float, label: str, *, session_obj=None,
                   group_id: int | None = None) -> dict[str, Any]:
    """Zone over the site plus a trees-only RemoveSceneObjects action in one shared 'Tree clearing' trigger."""
    from dcs import action, triggers
    existing = {zz.name for zz in m.triggers.zones()}
    zname = f"{label} tree clear"
    i = 2
    while zname in existing:
        zname = f"{label} tree clear #{i}"
        i += 1
    z = m.triggers.add_triggerzone(center, radius_m, hidden=False, name=zname)
    trig = next((t for t in m.triggerrules.triggers if t.comment == "Tree clearing"), None)
    if trig is None:
        trig = triggers.TriggerStart(comment="Tree clearing")
        m.triggerrules.triggers.append(trig)
    trig.add_action(action.RemoveSceneObjects(action.RemoveSceneObjectsMask.TREES_ONLY, z.id))
    if session_obj is not None and group_id is not None:
        session_obj.tree_clears[int(group_id)] = z.id
    return {"zone_name": z.name, "zone_id": z.id, "radius": round(radius_m),
            "trigger_index": m.triggerrules.triggers.index(trig)}


def _layout(t: dict, spacing_factor: float, launcher_count: int | None) -> list[dict[str, Any]]:
    units = [{"type": u["name"], "dx": float(u.get("dx", 0)) * spacing_factor,
              "dy": float(u.get("dy", 0)) * spacing_factor, "heading": float(u.get("heading", 0)),
              "skill": u.get("skill")} for u in t.get("units") or []]
    if launcher_count is None:
        return units
    lns = [u for u in units if _LAUNCHER.search(u["type"])]
    if not lns:
        raise ValueError("launcher_count: this template has no launchers this server recognizes.")
    if launcher_count < 1:
        raise ValueError("launcher_count must be at least 1.")
    if launcher_count == len(lns):
        return units
    r = sum(math.hypot(u["dx"], u["dy"]) for u in lns) / len(lns) or 50 * spacing_factor
    a0 = math.atan2(lns[0]["dy"], lns[0]["dx"])
    types = [u["type"] for u in lns]
    new = [{"type": types[i % len(types)], "dx": r * math.cos(a0 + 2 * math.pi * i / launcher_count),
            "dy": r * math.sin(a0 + 2 * math.pi * i / launcher_count), "heading": lns[0]["heading"],
            "skill": lns[0]["skill"]} for i in range(launcher_count)]
    first = units.index(lns[0])
    rest = [u for u in units if u not in lns]
    return rest[:first] + new + rest[first:]


def place_template(m, template_name: str, ctry, origin, heading_deg: float, group_name: str, sk=None,
                   spacing_factor: float = 1.0, launcher_count: int | None = None, extra_units=None,
                   check: float | None = None):
    templates = ed_data.me_templates_detailed()
    key = next((k for k in templates if k.lower() == template_name.lower()), None)
    if key is None:
        hits = [k for k in templates if template_name.lower() in k.lower()]
        raise ValueError(f"Template '{template_name}' not found. Similar: {hits or list(templates)[:20]}")
    t = templates[key]
    kind = t.get("type")
    if kind not in ("vehicle", "ship"):
        raise ValueError(f"Template '{key}' is of type {kind!r}; only 'vehicle' and 'ship' templates are supported.")
    if spacing_factor <= 0:
        raise ValueError("spacing_factor must be > 0.")
    layout = _layout(t, spacing_factor, launcher_count) + list(extra_units or [])
    name = unique_group_name(m, group_name)
    rot = math.radians(heading_deg)
    missing, placed = [], []
    for i, u in enumerate(layout, 1):
        try:
            vt = unit_type(kind, u["type"])
        except ValueError:
            missing.append(u["type"])
            continue
        dx, dy = u["dx"], u["dy"]
        rx, ry = dx * math.cos(rot) - dy * math.sin(rot), dx * math.sin(rot) + dy * math.cos(rot)
        placed.append((f"{name}-{i}", vt, dcs.mapping.Point(origin.x + rx, origin.y + ry, m.terrain), u))
    if not placed:
        raise ValueError(f"None of the template's types is known to pydcs: {missing}")
    terrain = None
    if check is not None:
        if kind == "vehicle":
            terrain = check_terrain(m, [(n, pos) for n, _vt, pos, _u in placed], check)
            _raise_terrain(terrain, f"Site '{name}'")
        else:
            from .terrain import sample
            th = m.terrain.__class__.__name__
            on_land: list[str] = []
            sources: set[str] = set()
            for uname, _st, pos, _u in placed:
                s = sample(th, pos)
                if s.get("source"):
                    sources.add(str(s["source"]))
                if not s["is_water"]:
                    on_land.append(uname)
            terrain = {"water_check": True, "on_land": on_land,
                       "source": ", ".join(sorted(sources)) or "unknown"}
            if on_land:
                raise ValueError(
                    f"Ship template '{name}': hulls on dry land: {on_land[:8]}. "
                    f"Move it over water or pass terrain_check=False."
                )
    if kind == "ship":
        sg = unitgroup.ShipGroup(m.next_group_id(), name)
        for uname, st, pos, u in placed:
            sh = m.ship(uname, st)
            sh.position = pos
            sh.heading = (math.degrees(u["heading"]) + heading_deg) % 360
            sh.skill = sk or (dcs.unit.Skill(u["skill"]) if u.get("skill") else dcs.unit.Skill.Average)
            sg.add_unit(sh)
        wp0 = sg.add_waypoint(sg.units[0].position, speed=0)
        wp0.ETA_locked = True
        ctry.add_ship_group(sg)
        sg._missing_types = missing  # type: ignore[attr-defined]
        sg._terrain = terrain  # type: ignore[attr-defined]
        return sg
    vg = unitgroup.VehicleGroup(m.next_group_id(), name)
    for uname, vt, pos, u in placed:
        v = m.vehicle(uname, vt)
        v.position = pos
        v.heading = (math.degrees(u["heading"]) + heading_deg) % 360
        v.skill = sk or (dcs.unit.Skill(u["skill"]) if u.get("skill") else dcs.unit.Skill.Average)
        vg.add_unit(v)
    wp0 = vg.add_waypoint(vg.units[0].position, PointAction.OffRoad, 0)
    wp0.ETA_locked = True
    ctry.add_vehicle_group(vg)
    vg._missing_types = missing  # type: ignore[attr-defined]
    vg._terrain = terrain  # type: ignore[attr-defined]
    return vg


def _site_extras(g, origin) -> dict[str, Any]:
    radars = [str(u.type) for u in g.units if not _LAUNCHER.search(u.type)
              and getattr(unit_type("vehicle", u.type), "detection_range", 0)]
    return {"unit_count": len(g.units),
            "components": {"radars": radars,
                           "launchers": [str(u.type) for u in g.units if _LAUNCHER.search(u.type)],
                           "support": [str(u.type) for u in g.units if not _LAUNCHER.search(u.type)
                                       and str(u.type) not in radars]},
            "footprint_m": round(max(origin.distance_to_point(u.position) for u in g.units))}


def _site(mission_id: str, kind: str, country_name: str, position: dict, heading_deg: float,
          group_name: str | None, skill_level: str | None, variant: str | None, spacing_factor: float = 1.0,
          launcher_count: int | None = None, with_supply: bool = False, terrain_check: bool = True,
          slope_threshold_deg: float = 10, clear_trees: bool = False) -> dict[str, Any]:
    m = touch(mission_id)
    tname = variant or SITE_TEMPLATES[kind]
    if variant and not variant.lower().startswith(SITE_TEMPLATES[kind].split()[0].lower()):
        tname = f"{SITE_TEMPLATES[kind]} {variant}"
    ctry = country(m, country_name)
    side = "red" if m.is_red(ctry) else "blue"
    extra = [{"type": _SUPPLY[side], "dx": -90.0 * spacing_factor, "dy": 40.0 * spacing_factor, "heading": 0.0,
              "skill": None}] if with_supply else []
    origin = to_point(m, position)
    g = place_template(m, tname, ctry, origin, heading_deg, group_name or tname,
                       skill(skill_level) if skill_level else None, spacing_factor, launcher_count, extra,
                       slope_threshold_deg if terrain_check else None)
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["template"] = tname
    d.update(_site_extras(g, origin))
    if g._terrain is not None:
        d["terrain"] = g._terrain
    if clear_trees:
        d["tree_clear"] = clear_trees_at(m, origin, max(d["footprint_m"] * 0.75, 100), str(g.name),
                                         session_obj=session(mission_id), group_id=g.id)
    if getattr(g, "_missing_types", None):
        d["skipped_unknown_types"] = g._missing_types
    return d


_DOC = """Place a battery from a Mission Editor template, oriented to heading_deg (direction of the threat).

    variant picks a country template (e.g. 'Iran'); list_templates shows all of them.
    spacing_factor scales the distances between units. launcher_count re-lays the launchers evenly on a circle
    (template count if omitted). with_supply adds a supply truck (Ural-375 / M 818) to the group.
    terrain_check (default on) refuses a site whose units stand on water or on slopes steeper than
    slope_threshold_deg; slopes need terrain tiles (build_terrain_export_miz), otherwise only water is checked.
    clear_trees=True adds a zone over the site and a trees-only 'Remove scene objects' action at mission start
    (default off, as in the editor). The result lists components, footprint_m and the terrain findings."""


def _make(kind: str):
    def tool(mission_id: str, country_name: str, position: dict, heading_deg: float = 0,
             group_name: str | None = None, skill_level: str | None = None,
             variant: str | None = None, spacing_factor: float = 1.0, launcher_count: int | None = None,
             with_supply: bool = False, terrain_check: bool = True, slope_threshold_deg: float = 10,
             clear_trees: bool = False) -> dict[str, Any]:
        return _site(mission_id, kind, country_name, position, heading_deg, group_name, skill_level, variant,
                     spacing_factor, launcher_count, with_supply, terrain_check, slope_threshold_deg, clear_trees)
    tool.__name__ = f"create_{kind}_site"
    tool.__doc__ = f"{SITE_TEMPLATES[kind]}: {_DOC}"
    return mcp.tool()(tool)


for _k in SITE_TEMPLATES:
    globals()[f"create_{_k}_site"] = _make(_k)


@mcp.tool()
def create_ewr(mission_id: str, country_name: str, position: dict, radar_type: str = "1L13 EWR",
               group_name: str | None = None, heading_deg: float = 0, with_guard: bool = False,
               spacing_factor: float = 1.0, terrain_check: bool = True, slope_threshold_deg: float = 10,
               clear_trees: bool = False) -> dict[str, Any]:
    """Set up an early warning radar (EWR). radar_type e.g. '1L13 EWR', '55G6 EWR', 'FPS-117', 'FPS-117 Dome'.

    Gets the EWR task so it reports targets to its own side. with_guard adds a short-range gun in the same
    group (ZSU-23-4 Shilka for red, M163 Vulcan for blue), 60 m * spacing_factor away. terrain_check,
    slope_threshold_deg and clear_trees work as for the SAM sites.
    """
    m = touch(mission_id)
    ctry = country(m, country_name)
    side = "red" if m.is_red(ctry) else "blue"
    p = to_point(m, position)
    rt = unit_type("vehicle", radar_type)
    guard_pos = p.point_from_heading((heading_deg + 180) % 360, 60 * spacing_factor)
    pts = [("radar", p)] + ([("guard", guard_pos)] if with_guard else [])
    terrain = None
    if terrain_check:
        terrain = check_terrain(m, pts, slope_threshold_deg)
        _raise_terrain(terrain, f"EWR '{group_name or radar_type}'")
    g = m.vehicle_group(ctry, unique_group_name(m, group_name or radar_type), rt, p, heading=heading_deg)
    if with_guard:
        v = m.vehicle(f"{g.name}-guard", unit_type("vehicle", _GUARD[side]))
        v.position, v.heading = guard_pos, heading_deg
        g.add_unit(v)
    g.points[0].tasks.append(dcs.task.EWR())
    g.task = "Ground Nothing"
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["components"] = {"radar": radar_type, **({"guard": _GUARD[side]} if with_guard else {})}
    if terrain is not None:
        d["terrain"] = terrain
    if clear_trees:
        d["tree_clear"] = clear_trees_at(m, p, 100 if not with_guard else max(60 * spacing_factor, 100),
                                         str(g.name), session_obj=session(mission_id), group_id=g.id)
    return d


_FARP_TYPES = {"farp": dcs.unit.FARP, "single": dcs.unit.SingleHeliPad, "invisible": dcs.unit.InvisibleFARP}
_SUPPORT = {
    "blue": {"fuel": "M978 HEMTT Tanker", "ammo": "M 818", "command": "Hummer"},
    "red": {"fuel": "ATZ-10", "ammo": "Ural-375", "command": "UAZ-469"},
}
_SUPPORT_STATICS = {"fuel": "FARP Fuel Depot", "ammo": "FARP Ammo Dump Coating", "command": "FARP CP Blindage",
                    "tent": "FARP Tent"}


@mcp.tool()
def create_farp(mission_id: str, country_name: str, position: dict, name: str | None = None,
                farp_type: str = "farp", frequency_mhz: float = 127.5, modulation: str = "AM",
                callsign_id: int = 1, heading_deg: float = 0,
                services: list[str] | None = None, support_style: str = "statics") -> dict[str, Any]:
    """Create a FARP. farp_type: 'farp' (4 pads), 'single' (1 pad), 'invisible'.

    services: subset of ['fuel', 'ammo', 'command'] – default: none (as in the editor).
    support_style: 'statics' (FARP depots) or 'vehicles' (fuel trucks/trucks). Everything is < 150 m from the pad
    so DCS offers the services.
    """
    m = touch(mission_id)
    ctry = country(m, country_name)
    side = "red" if m.is_red(ctry) else "blue"
    p = to_point(m, position)
    fname = unique_group_name(m, name or "FARP")
    ftype = _FARP_TYPES.get(farp_type.lower())
    if ftype is None:
        raise ValueError(f"farp_type: {list(_FARP_TYPES)}")
    g = m.farp(ctry, fname, p, frequency=frequency_mhz, modulation=0 if modulation.upper() == "AM" else 1,
               callsign_id=callsign_id, heading=heading_deg, farp_type=ftype)
    placed = []
    placed_ids: list[int] = []
    for i, svc in enumerate(services or []):
        svc = svc.lower()
        if svc not in _SUPPORT_STATICS:
            raise ValueError(f"Unknown service '{svc}': {list(_SUPPORT_STATICS)}")
        spot = p.point_from_heading((heading_deg + 120 + i * 40) % 360, 80)
        if support_style == "vehicles":
            vg = m.vehicle_group(ctry, unique_group_name(m, f"{fname} {svc}"),
                                 unit_type("vehicle", _SUPPORT[side][svc]), spot, heading=heading_deg)
            placed.append(str(vg.name))
            placed_ids.append(vg.id)
        else:
            sg = m.static_group(ctry, unique_group_name(m, f"{fname} {svc}"),
                                unit_type("static", _SUPPORT_STATICS[svc]), spot, heading=heading_deg)
            placed.append(str(sg.name))
            placed_ids.append(sg.id)
    if placed_ids:
        session(mission_id).farp_supports[g.id] = placed_ids
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["support_groups"] = placed
    return d
