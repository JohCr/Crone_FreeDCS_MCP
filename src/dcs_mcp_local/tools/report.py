"""Checks before saving: validate (fast) and mission_report (detailed)."""

from __future__ import annotations

import functools
import os
from collections import Counter, defaultdict
from typing import Any

from dcs import unit as dunit

from ..core import iter_groups, mcp, mission, point_out
from .terrain import sample

_PADS = {"FARP": 4, "SINGLE_HELIPAD": 1, "Invisible FARP": 1, "FARP_SINGLE_01": 1}
_DROGUE_TANKERS = {"KC135MPRS", "KC130", "KC130J", "S-3B Tanker", "IL-78M", "KC10Extender"}
_BOOM_TANKERS = {"KC-135", "KC10Extender"}
_PROBE = {"FA-18C_hornet", "F-14A-135-GR", "F-14B", "AV8BNA", "Su-33", "M-2000C", "Mirage-F1EE", "JF-17",
          "Su-24M", "Su-24MR", "MiG-31", "Tu-142", "Tu-95MS", "Tu-160", "Su-30", "A-4E-C", "Rafale_M",
          "F-35B", "F-35C", "C-101CC", "E-2C"}
_RECEPTACLE = {"F-16C_50", "F-16A", "F-16C bl.52d", "F-15C", "F-15E", "F-15ESE", "A-10A", "A-10C", "A-10C_2",
               "B-1B", "B-52H", "F-117A", "E-3A", "KC-135", "C-17A", "F-4E-45MC", "F-22A"}


def _refs(obj) -> list[tuple[str, Any]]:
    """All (key, value) pairs of a condition/action as a dict."""
    d = obj.dict() if hasattr(obj, "dict") else {}
    return list(d.items())


OFF_MAP_KM = 100


@functools.lru_cache(maxsize=None)
def _map_extent(theater: str) -> tuple[float, float, float, float]:
    """(x0, x1, y0, y1) of a map. pydcs' bounds are wrong for several maps (swapped on Normandy, hundreds
    of km short on Falklands/Germany/PersianGulf), so they are joined with the box around all airfields."""
    from ..core import terrain_class
    t = terrain_class(theater)()
    b = t.bounds
    xs, ys = [b.bottom, b.top], [b.left, b.right]
    for a in t.airport_list():
        xs.append(a.position.x)
        ys.append(a.position.y)
    return min(xs), max(xs), min(ys), max(ys)


def _off_map_km(m, p) -> float:
    """How far a point lies outside the map (0 inside)."""
    x0, x1, y0, y1 = _map_extent(m.terrain.__class__.__name__)
    dx = max(x0 - p.x, 0, p.x - x1)
    dy = max(y0 - p.y, 0, p.y - y1)
    return (dx * dx + dy * dy) ** 0.5 / 1000


@functools.lru_cache(maxsize=1)
def _livery_index() -> dict[str, set[str]]:
    """lower-case unit folder -> lower-case livery ids (folder names and .zip stems) from every place DCS
    reads liveries: Bazar, CoreMods, Mods (aircraft, tech, campaigns) and Saved Games (Liveries, Mods).
    Scanned directly: pydcs skips <DCS>/Mods/aircraft and drops liveries whose description it cannot parse."""
    from .. import paths
    idx: dict[str, set[str]] = defaultdict(set)

    def scan(liveries: str) -> None:
        if not os.path.isdir(liveries):
            return
        for unit in os.listdir(liveries):
            ud = os.path.join(liveries, unit)
            if os.path.isdir(ud):
                for lv in os.listdir(ud):
                    idx[unit.lower()].add((lv[:-4] if lv.lower().endswith(".zip") else lv).lower())

    def scan_mods(root: str) -> None:
        if os.path.isdir(root):
            for mod in os.listdir(root):
                scan(os.path.join(root, mod, "Liveries"))
    inst = paths.install_dir()
    if inst:
        scan(os.path.join(inst, "Bazar", "Liveries"))
        scan(os.path.join(inst, "Mods", "tech", "WWII Units", "Liveries"))
        for sub in (("CoreMods", "aircraft"), ("CoreMods", "WWII Units"), ("CoreMods", "tech"),
                    ("Mods", "aircraft"), ("Mods", "tech"), ("Mods", "campaigns")):
            scan_mods(os.path.join(inst, *sub))
    try:
        sg = paths.saved_games_dir()
        scan(os.path.join(sg, "Liveries"))
        scan_mods(os.path.join(sg, "Mods", "aircraft"))
        scan_mods(os.path.join(sg, "Mods", "tech"))
    except Exception:
        pass
    return dict(idx)


def _installed_liveries(type_id: str) -> set[str] | None:
    """Livery ids installed for a type; None when nothing is known (no installation, unknown folder)."""
    from ..core import any_unit_type
    try:
        _cat, t = any_unit_type(type_id)
    except ValueError:
        return None
    idx = _livery_index()
    names = {str(getattr(t, "livery_name", None) or t.id).lower(), str(t.id).lower()}
    found = set().union(*(idx.get(n, set()) for n in names))
    return found or None


@functools.lru_cache(maxsize=None)
def _known_settings(type_id: str) -> dict[str, set[str]]:
    """CLSID -> setting keys as they appear in the type's loadouts (DCS + Saved Games + mods)."""
    from ..core import any_unit_type
    out: dict[str, set[str]] = {}
    try:
        _cat, t = any_unit_type(type_id)
        t.load_payloads()
    except Exception:
        return out
    for pl in (getattr(t, "payloads", None) or {}).values():
        for pyl in (pl.get("pylons") or {}).values():
            if isinstance(pyl.get("settings"), dict):
                out.setdefault(pyl.get("CLSID"), set()).update(map(str, pyl["settings"]))
    return out


def _num(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _valid_laser_code(v) -> bool:
    """DCS laser codes: 1111-1788, first digit 1, second 1-7, third and fourth 1-8."""
    s = str(int(v)) if isinstance(v, (int, float)) and float(v).is_integer() else str(v)
    return (len(s) == 4 and s.isdigit() and s[0] == "1" and "1" <= s[1] <= "7"
            and all("1" <= c <= "8" for c in s[2:]))


_LUA51 = None


def lua_syntax_error(code: str, name: str) -> str | None:
    """Compile (not run) a script with Lua 5.1, the version DCS uses. Returns the error or None."""
    global _LUA51
    if _LUA51 is None:
        from lupa import lua51
        _LUA51 = lua51.LuaRuntime()
    fn, err = _LUA51.eval("function(c, n) local f, e = loadstring(c, n) return f ~= nil, e end")(code, name)
    return None if fn else str(err)


def _scripts(m) -> list[tuple[str, str]]:
    """(where, code) of every DO SCRIPT text, DO SCRIPT FILE and the init script."""
    out = []
    files = (getattr(m.map_resource, "files", {}) or {}).get("DEFAULT", {})

    def from_file(where, key):
        path = files.get(key)
        if path and os.path.exists(path) and path.lower().endswith(".lua"):
            with open(path, "rb") as f:
                out.append((f"{where} ({os.path.basename(path)})", f.read().decode("utf-8", "replace")))
    for i, t in enumerate(m.triggerrules.triggers):
        for a in t.actions:
            d = a.dict()
            if d.get("predicate") == "a_do_script":
                txt = getattr(getattr(a, "text", None), "str", None)
                txt = txt() if callable(txt) else (txt if txt is not None else str(getattr(a, "text", "")))
                out.append((f"Trigger {i} '{t.comment}' DO SCRIPT", txt))
            elif d.get("predicate") == "a_do_script_file":
                from_file(f"Trigger {i} '{t.comment}' DO SCRIPT FILE", d.get("file"))
    if getattr(m, "init_script", None):
        out.append(("Init script", str(m.init_script)))
    if getattr(m, "init_script_file", None):
        from_file("Init script file", getattr(m.init_script_file, "key", m.init_script_file))
    return out


def _checks(m) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    th = m.terrain.__class__.__name__

    def err(check, msg, **kw):
        errors.append({"check": check, "message": msg, **kw})

    def warn(check, msg, **kw):
        warnings.append({"check": check, "message": msg, **kw})

    groups = list(iter_groups(m))
    gnames = Counter(str(g.name) for *_r, g in groups)
    for n, c in gnames.items():
        if c > 1:
            err("duplicate_group_name", f"Group name '{n}' occurs {c}x.")
    unames = Counter(str(u.name) for *_r, g in groups for u in g.units)
    for n, c in unames.items():
        if c > 1:
            err("duplicate_unit_name", f"Unit name '{n}' occurs {c}x.")
    zone_names = Counter(z.name for z in m.triggers.zones())
    for n, c in zone_names.items():
        if c > 1:
            warn("duplicate_zone_name", f"Zone '{n}' occurs {c}x; the editor renames the others.")

    group_ids = {g.id for *_r, g in groups}
    unit_ids = {u.id for *_r, g in groups for u in g.units}
    zone_ids = {z.id for z in m.triggers.zones()}

    # Placement: ground units/statics not in water, ships not on land
    for side, c, cat, g in groups:
        for u in g.units[:8]:
            if cat in ("vehicle", "static", "ship"):
                s = sample(th, u.position)
                if cat == "ship" and not s["is_water"]:
                    err("ship_on_land", f"Ship {u.name} is on land.", group=str(g.name), **point_out(u.position))
                elif cat in ("vehicle", "static") and s["is_water"] and "FARP" not in u.type:
                    warn("unit_in_water", f"{u.name} ({u.type}) is in water according to {s['source']}.",
                         group=str(g.name), **point_out(u.position))
            if cat in ("plane", "helicopter") and g.points and g.points[0].type == "Turning Point":
                s = sample(th, u.position)
                if s.get("available") and u.alt < s["elevation_m"] + 50:
                    err("air_start_below_terrain", f"{u.name} starts at {u.alt} m, terrain is {s['elevation_m']} m.",
                        group=str(g.name))

    # Groups far outside the map
    for side, c, cat, g in groups:
        km = max((_off_map_km(m, u.position) for u in g.units), default=0)
        if km > OFF_MAP_KM:
            warn("group_off_map", f"Group {g.name} is about {km:.0f} km outside the {th} map area (pydcs bounds "
                                  f"joined with the airfields; limit {OFF_MAP_KM} km).", group=str(g.name))

    # Liveries that are not installed
    for side, c, cat, g in groups:
        if cat == "static":
            continue
        for u in g.units:
            lid = getattr(u, "livery_id", None)
            if not lid:
                continue
            have = _installed_liveries(u.type)
            if have is not None and str(lid).lower() not in have:
                warn("livery_not_installed", f"{u.name} ({u.type}) uses livery '{lid}', which is not installed "
                                             f"here; DCS shows the default livery instead.", group=str(g.name))
                break

    # Starting fuel and weapon settings
    for side, c, cat, g in groups:
        if cat not in ("plane", "helicopter"):
            continue
        for u in g.units:
            fmax = _num(getattr(u.unit_type, "fuel_max", None))
            fuel = _num(getattr(u, "fuel", None))  # older missions store it as a string
            if fmax and fuel is not None:
                if fuel <= 0 and not getattr(g, "uncontrolled", False):
                    warn("fuel_empty", f"{u.name} starts with no internal fuel.", group=str(g.name))
            known = None
            for n, pyl in (u.pylons or {}).items():
                st = pyl.get("settings") if isinstance(pyl, dict) else None
                if not isinstance(st, dict) or not st:
                    continue
                for k, v in st.items():
                    k = str(k)
                    if k == "laser_code" and not _valid_laser_code(v):
                        err("weapon_laser_code", f"{u.name} pylon {n}: laser code {v} is invalid (1111-1788, "
                                                 f"digits 2-4 from 1 to 8; second digit at most 7).",
                            group=str(g.name))
                    elif ("delay" in k or "altitude" in k) and (_num(v) or 0) < 0:
                        err("weapon_fuze_value", f"{u.name} pylon {n}: {k} = {v} is negative.", group=str(g.name))
                    elif k.startswith("NFP_fuze_type") and not isinstance(v, str):
                        warn("weapon_fuze_value", f"{u.name} pylon {n}: {k} should be a fuze name, got {v!r}.",
                             group=str(g.name))
                known = _known_settings(u.type) if known is None else known
                ks = known.get(pyl.get("CLSID"))
                if ks is None:
                    continue
                extra = sorted(str(k) for k in st if str(k) not in ks)
                if extra:
                    warn("weapon_settings_unknown", f"{u.name} pylon {n}: settings {extra} do not appear in any "
                                                    f"loadout of this weapon ({sorted(ks)}).", group=str(g.name))

    # Lua scripts: syntax (compiled with Lua 5.1 like DCS, not run)
    for where, code in _scripts(m):
        e = lua_syntax_error(code, where)
        if e:
            err("lua_syntax", f"{where}: {e}")

    # Flights
    tacans: dict[tuple, list[str]] = defaultdict(list)
    freqs: dict[float, list[str]] = defaultdict(list)
    for side, c, cat, g in groups:
        if cat not in ("plane", "helicopter"):
            continue
        u0 = g.units[0]
        human = u0.skill in (dunit.Skill.Client, dunit.Skill.Player)
        if not g.points:
            err("no_waypoints", f"Flight {g.name} has no waypoint 0.")
            continue
        if len(g.points) == 1 and not human and g.task not in ("Nothing",):
            warn("single_waypoint", f"AI flight {g.name} ({g.task}) only has waypoint 0 – it flies nowhere.")
        if g.task in ("CAS", "SEAD", "Ground Attack", "Pinpoint strike", "Antiship Strike", "Runway Attack",
                      "CAP", "Intercept", "Fighter Sweep", "Escort") and not any(u.pylons for u in g.units) \
                and not human:
            warn("unarmed_combat_flight", f"AI flight {g.name} ({g.task}) is unarmed.")
        for p in g.points:
            for t in p.tasks:
                td = t.dict()
                prm = td.get("params", {})
                act = prm.get("action", {}) if isinstance(prm, dict) else {}
                if act.get("id") == "ActivateBeacon":
                    ap = act.get("params", {})
                    tacans[(ap.get("channel"), ap.get("modeChannel"))].append(str(g.name))
                for key in ("groupId",):
                    gid = (prm.get(key) if isinstance(prm, dict) else None)
                    if gid is not None and gid not in group_ids:
                        warn("task_missing_group", f"Task {td.get('id')} in {g.name} points to group {gid}, "
                                                   f"which does not exist.")
                for key in ("unitId",):
                    uid = (prm.get(key) if isinstance(prm, dict) else None)
                    if uid is not None and uid not in unit_ids:
                        warn("task_missing_unit", f"Task {td.get('id')} in {g.name} points to unit {uid}.")
            if getattr(p, "link_unit", None) and p.link_unit not in unit_ids:
                warn("waypoint_missing_unit", f"Waypoint of {g.name} is linked to unit {p.link_unit}, "
                                              f"which is missing.")
        if g.task in ("Refueling", "AWACS"):
            freqs[g.frequency].append(str(g.name))
        if human and getattr(g, "frequency", None):
            rf = getattr(u0.unit_type, "radio_frequency", None)
            if not g.frequency or g.frequency <= 0:
                err("invalid_frequency", f"Client flight {g.name} has no valid frequency.")
            elif rf and g.frequency > 400:
                err("invalid_frequency", f"Client flight {g.name}: {g.frequency} MHz is too high.")
    for key, names in tacans.items():
        if len(names) > 1:
            warn("tacan_clash", f"TACAN {key[0]}{key[1]} used by several flights: {names}")
    for f, names in freqs.items():
        if len(names) > 1:
            warn("support_frequency_clash", f"{f} MHz used by several support flights: {names}")

    # Air refueling: does the refueling system match? (hand-maintained, incomplete type lists)
    tankers = {u.type for side, c, cat, g in groups if cat == "plane" and g.task == "Refueling" for u in g.units}
    has_drogue = bool(tankers & _DROGUE_TANKERS)
    has_boom = bool(tankers & _BOOM_TANKERS)
    probe = sorted({str(g.name) for side, c, cat, g in groups if cat == "plane" and g.units[0].type in _PROBE})
    boom = sorted({str(g.name) for side, c, cat, g in groups if cat == "plane" and g.units[0].type in _RECEPTACLE})
    if probe and not has_drogue:
        warn("no_drogue_tanker", f"Probe aircraft {probe} have no drogue tanker (KC135MPRS, KC130, "
                                 f"S-3B Tanker, IL-78M) – in case they are meant to refuel.")
    if boom and tankers and not has_boom:
        warn("no_boom_tanker", f"Boom aircraft {boom} have no boom tanker (KC-135, KC10Extender).")

    # Parking spots used twice
    used: dict[tuple, list[str]] = defaultdict(list)
    for side, c, cat, g in groups:
        if cat in ("plane", "helicopter") and g.points and getattr(g.points[0], "airdrome_id", None):
            for u in g.units:
                if u.parking is not None:
                    used[(g.points[0].airdrome_id, u.parking)].append(str(u.name))
    for (ap, slot), names in used.items():
        if len(names) > 1:
            err("parking_clash", f"Parking spot {slot} at airfield {ap} is used more than once: {names}")

    # FARP capacity
    farps = {}
    for side, c, cat, g in groups:
        if cat == "static":
            for u in g.units:
                if isinstance(u, dunit.BaseFARP):
                    farps[u.id] = (str(u.name), _PADS.get(u.type, 4 if "FARP" == u.type else 1))
    at_farp: Counter = Counter()
    for side, c, cat, g in groups:
        if cat == "helicopter" and g.points and getattr(g.points[0], "helipad_id", None) in farps:
            at_farp[g.points[0].helipad_id] += len(g.units)
    for fid, n in at_farp.items():
        name, pads = farps[fid]
        if n > pads:
            err("farp_over_capacity", f"FARP {name} has {pads} pads but {n} aircraft.")

    # Triggers and goals: references
    def check_refs(where, items):
        for it in items:
            for k, v in _refs(it):
                if k in ("unit",) and isinstance(v, int) and v not in unit_ids:
                    warn("trigger_missing_unit", f"{where}: {it.dict().get('predicate')} -> unit {v} missing.")
                if k in ("group",) and isinstance(v, int) and v not in group_ids:
                    warn("trigger_missing_group", f"{where}: {it.dict().get('predicate')} -> group {v} missing.")
                if k in ("zone",) and isinstance(v, int) and v not in zone_ids:
                    warn("trigger_missing_zone", f"{where}: {it.dict().get('predicate')} -> zone {v} missing.")
    for i, t in enumerate(m.triggerrules.triggers):
        check_refs(f"Trigger {i} '{t.comment}'", list(t.rules) + list(t.actions))
        if t.rules and t.rules[-1].dict().get("predicate") == "or":
            warn("trigger_ends_with_or", f"Trigger {i} '{t.comment}' ends with OR.")
    for side, lst in m.goals.goals.items():
        for i, gl in enumerate(lst):
            check_refs(f"Goal {side}[{i}] '{gl.comment}'", gl.rules)
            if any(r.dict().get("predicate") == "or" for r in gl.rules):
                warn("goal_with_or", f"Goal {side}[{i}] contains OR, which the editor cannot build.")
    return errors, warnings


@mcp.tool()
def validate(mission_id: str) -> dict[str, Any]:
    """Quick check: duplicate names, ships on land, units in water, air starts below terrain,
    groups more than 100 km off the map, liveries that are not installed, aircraft starting with an empty tank,
    laser codes and fuze values in weapon settings, setting keys no loadout of the weapon uses,
    Lua syntax of DO SCRIPT / DO SCRIPT FILE / init script (Lua 5.1, not run),
    parking spots used twice, FARP capacity, client frequencies, TACAN/frequency clashes,
    references in tasks/triggers/goals to missing groups, units, zones."""
    m = mission(mission_id)
    errors, warnings = _checks(m)
    groups = list(iter_groups(m))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "group_count": len(groups),
            "unit_count": sum(len(g.units) for *_r, g in groups)}


def _fuel(u) -> dict[str, Any] | None:
    fmax = _num(getattr(u.unit_type, "fuel_max", None))
    fuel = _num(getattr(u, "fuel", None))
    if fuel is None:
        return None
    return {"kg": round(fuel), "max_kg": round(fmax) if fmax else None,
            "percent": round(100 * fuel / fmax) if fmax else None}


@mcp.tool()
def mission_report(mission_id: str) -> dict[str, Any]:
    """Detailed report before saving: validate plus an overview per flight (start, role, weapons,
    route, radio) and per side, so you can check whether the mission matches what was asked for."""
    from .read import get_route, summarize_mission
    m = mission(mission_id)
    v = validate(mission_id)
    flights = []
    for side, c, cat, g in iter_groups(m):
        if cat not in ("plane", "helicopter"):
            continue
        u0 = g.units[0]
        route = get_route(mission_id, str(g.name))
        flights.append({
            "group": str(g.name), "coalition": side, "type": u0.type, "count": len(g.units), "task": g.task,
            "start": route[0]["type"] if route else None, "airdrome_id": route[0]["airdrome_id"] if route else None,
            "human": u0.skill.value if u0.skill in (dunit.Skill.Client, dunit.Skill.Player) else "AI",
            "armed": any(u.pylons for u in g.units), "waypoints": len(route),
            "fuel": _fuel(u0),
            "route_km": round(sum(p.get("leg_km", 0) for p in route), 1),
            "frequency_mhz": getattr(g, "frequency", None),
            "tasks": sorted({t["id"] for p in route for t in p["tasks"]}),
            "late_activation": g.late_activation, "uncontrolled": getattr(g, "uncontrolled", None),
        })
    return {"verdict": "ok" if v["ok"] else "errors", **v, "summary": summarize_mission(mission_id),
            "flights": flights}
