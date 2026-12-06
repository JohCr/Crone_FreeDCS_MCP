"""Read-only tools: overview, groups, units, routes, airfields, beacons."""

from __future__ import annotations

import math
from typing import Any

from .. import ed_data
from ..core import (find_group, find_unit, group_dict, iter_groups, jsonable, mcp, mission, point_out, to_point,
                    unit_dict, unit_maps)


@mcp.tool()
def summarize_mission(mission_id: str) -> dict[str, Any]:
    """Short overview: map, start time, start of the briefing, groups per side/category, zones, triggers, weather."""
    m = mission(mission_id)
    counts: dict[str, dict[str, int]] = {}
    for side, _c, cat, _g in iter_groups(m):
        counts.setdefault(side, {}).setdefault(cat, 0)
        counts[side][cat] += 1
    w = m.weather
    return {
        "theater": m.terrain.__class__.__name__,
        "start_time": m.start_time.replace(tzinfo=None).isoformat(),
        "briefing": {"description": str(m.description_text())[:200],
                     "blue_task": str(m.description_bluetask_text())[:200],
                     "red_task": str(m.description_redtask_text())[:200]},
        "groups": counts,
        "zones": len(m.triggers.zones()),
        "triggers": len(m.triggerrules.triggers),
        "weather": {"name": w.name, "visibility_m": w.visibility_distance,
                    "wind_ground_ms": w.wind_at_ground.speed, "wind_ground_dir": w.wind_at_ground.direction,
                    "clouds_preset": getattr(w.clouds_preset, "name", None), "clouds_density": w.clouds_density,
                    "fog": w.enable_fog, "dust": w.enable_dust},
    }


@mcp.tool()
def get_mission_info(mission_id: str) -> dict[str, Any]:
    """Detailed mission data: coalitions with countries, full briefing, bullseye, options, resources."""
    m = mission(mission_id)
    coal = {side: sorted(c.name for c in co.countries.values()) for side, co in m.coalition.items()}
    bulls = {}
    for side, co in m.coalition.items():
        b = getattr(co, "bullseye", None)
        if b:
            from dcs import mapping
            bulls[side] = point_out(mapping.Point(b["x"], b["y"], m.terrain))
    return {
        **summarize_mission(mission_id),
        "coalitions": coal,
        "bullseye": bulls,
        "sortie": str(m.sortie_text()),
        "briefing_full": {"description": str(m.description_text()), "blue_task": str(m.description_bluetask_text()),
                          "red_task": str(m.description_redtask_text())},
        "goals": {k: len(v) for k, v in m.goals.goals.items()},
        "resources": [str(k.key) for k in m.map_resource.get_resource_keys()] if "DEFAULT" in m.map_resource.files else [],
        "required_modules": jsonable(m.required_modules or {}),
    }


@mcp.tool()
def list_groups(mission_id: str, coalition: str | None = None, category: str | None = None,
                with_units: bool = False) -> list[dict[str, Any]]:
    """List groups, optionally filtered by side (blue/red/neutrals) and category."""
    m = mission(mission_id)
    return [group_dict(s, c, cat, g, full=with_units) for s, c, cat, g in iter_groups(m)
            if (coalition is None or s == coalition) and (category is None or cat == category)]


@mcp.tool()
def get_group(mission_id: str, group_name: str) -> dict[str, Any]:
    """One group in full: units, task, radio, waypoints."""
    m = mission(mission_id)
    s, c, cat, g = find_group(m, group_name)
    d = group_dict(s, c, cat, g, full=True)
    if hasattr(g, "points"):
        d["route"] = get_route(mission_id, group_name)
    return d


@mcp.tool()
def get_unit(mission_id: str, unit_name: str) -> dict[str, Any]:
    """One unit with position, skill, livery, pylons, callsign."""
    m = mission(mission_id)
    s, c, cat, g, u = find_unit(m, unit_name)
    d = unit_dict(u, cat)
    d.update({"group": str(g.name), "coalition": s, "country": c.name, "category": cat})
    if cat in ("plane", "helicopter"):
        d["fuel"] = u.fuel
        d["chaff"], d["flare"], d["gun"] = u.chaff, u.flare, u.gun
        d["properties"] = jsonable(getattr(u, "addpropaircraft", None))
        d["radio"] = jsonable(getattr(u, "radio", None))
        d["payload"] = jsonable(u.pylons)
    return d


@mcp.tool()
def find_groups_by_name(mission_id: str, contains: str) -> list[dict[str, Any]]:
    """Groups whose name contains the text (case-insensitive)."""
    m = mission(mission_id)
    return [group_dict(s, c, cat, g, full=False) for s, c, cat, g in iter_groups(m)
            if contains.lower() in str(g.name).lower()]


@mcp.tool()
def find_groups_near(mission_id: str, position: dict, radius_km: float = 20,
                     coalition: str | None = None) -> list[dict[str, Any]]:
    """Groups whose first unit is within the radius, sorted by distance."""
    m = mission(mission_id)
    p = to_point(m, position)
    out = []
    for s, c, cat, g in iter_groups(m):
        if not g.units or (coalition and s != coalition):
            continue
        dist = p.distance_to_point(g.units[0].position)
        if dist <= radius_km * 1000:
            d = group_dict(s, c, cat, g, full=False)
            d["distance_km"] = round(dist / 1000, 2)
            out.append(d)
    return sorted(out, key=lambda d: d["distance_km"])


def _wp_dict(i: int, p) -> dict[str, Any]:
    d = {"index": i, "name": str(getattr(p, "name", "") or ""), **point_out(p.position),
         "alt_m": round(getattr(p, "alt", 0), 1), "alt_type": getattr(p, "alt_type", None),
         "speed_kmh": round(getattr(p, "speed", 0) * 3.6, 1),
         "type": getattr(p, "type", None), "action": getattr(getattr(p, "action", None), "value", None),
         "eta_s": getattr(p, "ETA", None), "eta_locked": getattr(p, "ETA_locked", None),
         "airdrome_id": getattr(p, "airdrome_id", None), "helipad_id": getattr(p, "helipad_id", None),
         "link_unit": getattr(p, "link_unit", None)}
    tasks = []
    for j, t in enumerate(getattr(p, "tasks", []) or []):
        td = t.dict()
        tasks.append({"index": j, "id": td.get("id"), "enabled": td.get("enabled", True),
                      "params": jsonable(td.get("params", {}))})
    d["tasks"] = tasks
    return d


@mcp.tool()
def get_route(mission_id: str, group_name: str) -> list[dict[str, Any]]:
    """Waypoints of a group with altitude, speed, type and tasks (index from 0)."""
    m = mission(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if not hasattr(g, "points"):
        raise ValueError(f"{cat} groups have no route.")
    route = [_wp_dict(i, p) for i, p in enumerate(g.points)]
    for a, b in zip(route, route[1:]):
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        b["leg_km"] = round(math.hypot(dx, dy) / 1000, 2)
        b["leg_heading_deg"] = round((math.degrees(math.atan2(dy, dx)) + 360) % 360, 1)
    return route


@mcp.tool()
def list_unit_types(category: str, contains: str | None = None, flyable_only: bool = False,
                    limit: int = 300) -> list[dict[str, Any]]:
    """Known type IDs: plane, helicopter, vehicle, ship, static, train. With the default task for aircraft;
    'train' lists the locomotives and wagons add_train takes."""
    if category == "train":
        from ..core import RAILWAY_CARS
        vm = unit_maps()["vehicle"]
        return [{"id": k, "name": vm[k].name, "kind": kind} for k, kind in sorted(RAILWAY_CARS.items())
                if not contains or contains.lower() in (k + " " + vm[k].name).lower()][:limit]
    table = unit_maps()[category]
    out = []
    for tid, t in sorted(table.items()):
        if contains and contains.lower() not in (tid + " " + getattr(t, "name", "")).lower():
            continue
        if flyable_only and not getattr(t, "flyable", False):
            continue
        d = {"id": tid, "name": getattr(t, "name", tid)}
        if category in ("plane", "helicopter"):
            d["task_default"] = getattr(getattr(t, "task_default", None), "name", None)
            d["tasks"] = [x.name for x in getattr(t, "tasks", [])]
            d["flyable"] = getattr(t, "flyable", False)
            d["group_size_max"] = getattr(t, "group_size_max", None)
        out.append(d)
        if len(out) >= limit:
            break
    return out


@mcp.tool()
def list_airfields(mission_id: str, contains: str | None = None) -> list[dict[str, Any]]:
    """Airfields of the map with coalition, runways, parking spot count, TACAN and ATC frequencies."""
    m = mission(mission_id)
    out = []
    for a in m.terrain.airport_list():
        if contains and contains.lower() not in a.name.lower():
            continue
        atc = getattr(a, "atc_radio", None)
        out.append({
            "id": a.id, "name": a.name, **point_out(a.position), "coalition": a.coalition,
            "runways": [r.name for r in a.runways], "parking_spots": len(a.parking_slots),
            "tacan": a.tacan,
            "atc_mhz": {k: round(v.mhz, 3) for k, v in vars(atc).items() if hasattr(v, "mhz")} if atc else None,
        })
    return out


def _airport(m, airfield: str | int):
    for a in m.terrain.airport_list():
        if str(a.id) == str(airfield) or a.name.lower() == str(airfield).lower():
            return a
    hits = [a.name for a in m.terrain.airport_list() if str(airfield).lower() in a.name.lower()]
    if len(hits) == 1:
        return next(a for a in m.terrain.airport_list() if a.name == hits[0])
    raise ValueError(f"Airfield '{airfield}' not found. Similar: {hits[:10]}")


def _is_pad(cat: str, u) -> bool:
    if cat == "static":
        return "FARP" in u.type or "Helipad" in u.type or "FARP" in type(u).__name__ or "Invisible" in u.type
    if cat == "ship":
        t = unit_maps()["ship"].get(u.type)
        return t is not None and bool(getattr(t, "helicopter_num", 0) or getattr(t, "plane_num", 0))
    return False


def _pad(m, name: str):
    """FARP/helipad static or ship with a deck, by unit or group name. Returns (cat, group, unit) or None."""
    low = str(name).lower()
    for _s, _c, cat, g in iter_groups(m):
        if cat not in ("static", "ship"):
            continue
        for u in g.units:
            if (str(u.name).lower() == low or str(g.name).lower() == low) and _is_pad(cat, u):
                return cat, g, u
    return None


def _landing_site(m, name: str):
    """Airfield (('airport', ap)) or FARP/ship pad (('pad', (cat, group, unit))) for starts and landings."""
    pad = _pad(m, name)
    if pad:
        return "pad", pad
    try:
        return "airport", _airport(m, name)
    except ValueError as e:
        raise ValueError(f"{e} No FARP/helipad/ship with a deck named '{name}' either (list_helipads).") from None


def _check_pad_type(cat: str, u, aircraft) -> None:
    if aircraft.helicopter:
        return
    plane_ok = cat == "ship" and getattr(unit_maps()["ship"].get(u.type), "plane_num", 0)
    if not plane_ok:
        raise ValueError(f"{aircraft.id} is a plane and cannot use '{u.name}' ({u.type}): only carriers take planes.")


def land_point(m, site: str, speed_kmh: float | None = None):
    """'Land' waypoint at an airfield or on a FARP/ship pad."""
    from dcs.point import MovingPoint, PointAction, PointProperties
    kind, obj = _landing_site(m, site)
    if kind == "airport":
        mp = MovingPoint(obj.position)
        mp.airdrome_id = obj.id
    else:
        _cat, _g, u = obj
        mp = MovingPoint(u.position)
        mp.helipad_id = u.id
        mp.link_unit = u.id
    mp.type, mp.action = "Land", PointAction.Landing
    mp.alt, mp.speed = 0, (speed_kmh or 300) / 3.6
    mp.ETA_locked = False
    mp.properties = PointProperties()
    return mp


@mcp.tool()
def list_parking_spots(mission_id: str, airfield: str, aircraft_type: str | None = None,
                       free_only: bool = False) -> list[dict[str, Any]]:
    """Parking spots of an airfield; with aircraft_type only matching ones, with free_only only free ones."""
    from ..core import unit_type
    m = mission(mission_id)
    a = _airport(m, airfield)
    slots = a.parking_slots
    if aircraft_type:
        try:
            t = unit_type("plane", aircraft_type)
        except ValueError:
            t = unit_type("helicopter", aircraft_type)
        slots = a.free_parking_slots(t) if free_only else [
            s for s in slots if (s.helicopter if t.helicopter else s.airplanes)
            and (s.large or not getattr(t, "large_parking_slot", False))]
    elif free_only:
        slots = [s for s in slots if s.unit_id is None]
    return [{"id": s.crossroad_idx, "name": s.slot_name, **point_out(s.position), "large": s.large,
             "helicopter": s.helicopter, "airplanes": s.airplanes, "shelter": s.shelter,
             "occupied_by_unit": s.unit_id, "length": s.length, "width": s.width} for s in slots]


@mcp.tool()
def list_runways(mission_id: str, airfield: str) -> list[dict[str, Any]]:
    """Runways of an airfield with headings and associated beacons."""
    m = mission(mission_id)
    a = _airport(m, airfield)
    return [{"id": r.id, "name": r.name, "main": r.main.name, "main_heading": r.main.heading,
             "opposite": r.opposite.name, "opposite_heading": r.opposite.heading,
             "beacons": [b.id for b in r.main.beacons + r.opposite.beacons]} for r in a.runways]


@mcp.tool()
def list_helipads(mission_id: str, coalition: str | None = None) -> list[dict[str, Any]]:
    """FARPs, helipads and ships with a landing deck in the mission (destinations for helicopter starts)."""
    m = mission(mission_id)
    out = []
    for s, c, cat, g in iter_groups(m):
        if coalition and s != coalition:
            continue
        for u in g.units:
            if cat == "static" and ("FARP" in u.type or "Helipad" in u.type or "FARP" in type(u).__name__):
                out.append({"kind": "farp", "name": str(u.name), "unit_id": u.id, "type": u.type, "coalition": s,
                            **point_out(u.position)})
            elif cat == "ship":
                t = unit_maps()["ship"].get(u.type)
                if t is not None and (getattr(t, "helicopter_num", 0) or getattr(t, "plane_num", 0)):
                    out.append({"kind": "ship", "name": str(u.name), "unit_id": u.id, "type": u.type,
                                "coalition": s, **point_out(u.position)})
    return out


@mcp.tool()
def list_tacan_beacons(mission_id: str, contains: str | None = None) -> list[dict[str, Any]]:
    """Beacons of the map (TACAN, VOR, NDB, ILS) from the DCS installation."""
    m = mission(mission_id)
    out = []
    for b in ed_data.beacons(m.terrain.__class__.__name__):
        t = str(b.get("type", "")).replace("BEACON_TYPE_", "")
        name = b.get("display_name", "")
        if contains and contains.lower() not in f"{name} {b.get('callsign')} {t}".lower():
            continue
        geo = b.get("positionGeo") or {}
        out.append({"name": name, "type": t, "callsign": b.get("callsign"), "channel": b.get("channel"),
                    "frequency_mhz": round(b["frequency"] / 1e6, 3) if b.get("frequency") else None,
                    "lat": geo.get("latitude"), "lon": geo.get("longitude")})
    return out
