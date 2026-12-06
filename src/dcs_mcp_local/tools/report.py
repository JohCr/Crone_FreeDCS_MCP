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
_RESOURCE_FILE_PREDICATES = {
    "a_do_script_file",
    "a_out_sound", "a_out_sound_s", "a_out_sound_c", "a_out_sound_g", "a_out_sound_u",
    "a_out_picture", "a_out_picture_s", "a_out_picture_c", "a_out_picture_g", "a_out_picture_u",
    "a_radio_transmission",
}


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


_SERVICE_SETS: dict[str, set[str]] = {
    "fuel": {"M978 HEMTT Tanker", "ATZ-10", "ATZ-5", "ATZ-60_Maz", "FARP Fuel Depot", "TACPON", "ATMZ-5"},
    "rearm": {"M 818", "Ural-375", "Ural-4320-31", "Ural-4320T", "KAMAZ Truck", "GAZ-66", "GAZ-3308",
              "ZIL-131 KUNG", "ZIL-135", "Bedford_MWD", "Blitz_36-6700A", "FARP Ammo Dump Coating", "SetkaKP"},
    "repair": {"M 818", "Ural-375", "Ural-4320-31", "Ural-4320T", "KAMAZ Truck", "GAZ-66", "GAZ-3308",
               "FARP Tent", "FARP CP Blindage"},
    "atc": {"Hummer", "M1025 HMMWV", "SKP-11", "FARP CP Blindage", "M1043 HMMWV Armament", "UAZ-469", "Tigr_233036"},
    "power": {"M 818", "APA-5D", "APA-80", "FARP CP Blindage", "GPU_APA-5D", "GPU_APA-80"},
}


def _unit_services(utype: str) -> list[str]:
    tlow = str(utype).lower()
    svcs: list[str] = []
    for svc, names in _SERVICE_SETS.items():
        if utype in names:
            svcs.append(svc)
            continue
        if svc == "fuel" and any(k in tlow for k in ("fuel", "tanker", "atz")):
            svcs.append(svc)
        elif svc == "rearm" and "ammo" in tlow:
            svcs.append(svc)
        elif svc == "power" and ("apa-" in tlow or "gpu" in tlow):
            svcs.append(svc)
        elif svc == "atc" and ("skp-11" in tlow or "cp blindage" in tlow):
            svcs.append(svc)
    return svcs


def _valid_wstype(ws: Any) -> bool:
    if isinstance(ws, (list, tuple)) and len(ws) == 4:
        vals = list(ws)
    elif isinstance(ws, dict) and len(ws) == 4 and all((k in ws or str(k) in ws) for k in (1, 2, 3, 4)):
        vals = [ws.get(k, ws.get(str(k))) for k in (1, 2, 3, 4)]
    else:
        return False
    return all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in vals) and vals[0] > 0


def _checks(m, slope_threshold_deg: float = 10.0) -> tuple[list[dict], list[dict], dict[str, Any]]:
    from dcs.mapping import Point
    from . import loadouts
    from .groups import _is_amphibious

    errors: list[dict] = []
    warnings: list[dict] = []
    farp_services: list[dict[str, Any]] = []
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
    group_by_id = {g.id: g for *_r, g in groups}
    unit_ids = {u.id for *_r, g in groups for u in g.units}
    zone_ids = {z.id for z in m.triggers.zones()}
    res_keys: set[str] = set()
    for lang_files in (getattr(m.map_resource, "files", None) or {}).values():
        if isinstance(lang_files, dict):
            res_keys.update(str(k) for k in lang_files.keys())

    # Placement: ground units/statics not in water, ships not on land, vehicle slopes, ground route water
    for side, c, cat, g in groups:
        for u in g.units[:8]:
            if cat in ("vehicle", "static", "ship"):
                s = sample(th, u.position)
                if cat == "ship" and not s["is_water"]:
                    err("ship_on_land", f"Ship {u.name} is on land.", group=str(g.name), **point_out(u.position))
                elif cat in ("vehicle", "static") and s["is_water"] and "FARP" not in u.type:
                    warn("unit_in_water", f"{u.name} ({u.type}) is in water according to {s['source']}.",
                         group=str(g.name), **point_out(u.position))
                elif cat == "vehicle" and s.get("available") and (s.get("slope_deg") or 0) > slope_threshold_deg:
                    warn("vehicle_steep_slope",
                         f"{u.name} ({u.type}) is on a {s['slope_deg']:.1f}° slope (limit {slope_threshold_deg:g}°).",
                         group=str(g.name), slope_deg=round(s["slope_deg"], 1), **point_out(u.position))
            if cat in ("plane", "helicopter") and g.points and g.points[0].type == "Turning Point":
                s = sample(th, u.position)
                if s.get("available") and u.alt < s["elevation_m"] + 50:
                    err("air_start_below_terrain", f"{u.name} starts at {u.alt} m, terrain is {s['elevation_m']} m.",
                        group=str(g.name), **point_out(u.position))
        if cat == "vehicle" and len(g.points) > 1 and not all(_is_amphibious(u.type) or u.type == "Train" for u in g.units):
            for wi in range(1, len(g.points)):
                p0, p1 = g.points[wi - 1].position, g.points[wi].position
                dist = p0.distance_to_point(p1)
                steps = min(20, max(1, int(dist / 500)))
                for st in range(1, steps + 1):
                    frac = st / steps
                    pt = Point(p0.x + (p1.x - p0.x) * frac, p0.y + (p1.y - p0.y) * frac, m.terrain)
                    if sample(th, pt)["is_water"]:
                        warn("ground_route_water",
                             f"Ground group {g.name} route leg {wi - 1}->{wi} crosses water.",
                             group=str(g.name), waypoint=wi, **point_out(pt))
                        break
        if cat in ("vehicle", "ship") and len(g.points) > 1:
            eta_locked = [bool(getattr(p, "ETA_locked", False)) for p in g.points]
            spd_locked = [bool(getattr(p, "speed_locked", True)) for p in g.points]
            anchors = [i for i, el in enumerate(eta_locked) if el]
            label = "Ship" if cat == "ship" else "Ground group"
            if not anchors:
                err("waypoint_lock_invalid", f"{label} {g.name}: no waypoint has ETA_locked=True.",
                    group=str(g.name), **point_out(g.points[0].position))
            else:
                for i in range(len(g.points)):
                    if not eta_locked[i] and not spd_locked[i] and not (anchors[0] < i < anchors[-1]):
                        err("waypoint_lock_invalid",
                            f"{label} {g.name} WP{i}: both ETA and speed unlocked without bounding ETA locks.",
                            group=str(g.name), waypoint=i, **point_out(g.points[i].position))
                for a, b in zip(anchors, anchors[1:]):
                    if all(spd_locked[k] for k in range(a + 1, b + 1)):
                        err("waypoint_lock_invalid",
                            f"{label} {g.name} WP{a}->WP{b}: both endpoints ETA-locked while all intervening speeds are locked.",
                            group=str(g.name), waypoint=b, **point_out(g.points[b].position))

    # Groups far outside the map
    for side, c, cat, g in groups:
        km = max((_off_map_km(m, u.position) for u in g.units), default=0)
        if km > OFF_MAP_KM:
            pos_kw = point_out(g.units[0].position) if g.units else {}
            warn("group_off_map", f"Group {g.name} is about {km:.0f} km outside the {th} map area (pydcs bounds "
                                  f"joined with the airfields; limit {OFF_MAP_KM} km).", group=str(g.name), **pos_kw)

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
    _LAND_TYPES = ("Land", "LandReFuAr", "LandingReFuAr")
    _REQ_SITE_TYPES = ("TakeOff", "TakeOffParking", "TakeOffParkingHot", "Land", "LandReFuAr", "LandingReFuAr")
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
        if not human and len(g.points) > 1 and str(getattr(g.points[0], "type", "")).startswith("TakeOff") \
                and not any(getattr(p, "type", "") in _LAND_TYPES for p in g.points):
            warn("no_landing_waypoint", f"AI flight {g.name} takes off from ground without a landing waypoint.",
                 group=str(g.name), **point_out(g.points[-1].position))

        # Waypoint tasks, links, airdrome_id, and human AGL clearance (Check 25)
        for wi, p in enumerate(g.points):
            ptype = str(getattr(p, "type", ""))
            if ptype in _REQ_SITE_TYPES and not getattr(p, "airdrome_id", None) \
                    and not getattr(p, "helipad_id", None) and not getattr(p, "link_unit", None):
                err("missing_airdrome_id", f"Flight {g.name} WP{wi} ({ptype}) is missing airdrome/helipad reference.",
                    group=str(g.name), waypoint=wi, **point_out(p.position))
            if human and wi > 0 and ptype not in _LAND_TYPES \
                    and not getattr(p, "airdrome_id", None) and not getattr(p, "helipad_id", None):
                s = sample(th, p.position)
                if s.get("available"):
                    at_str = str(getattr(p, "alt_type", "BARO")).upper()
                    clearance = float(p.alt) if at_str == "RADIO" else float(p.alt) - s["elevation_m"]
                    if clearance > 50.0:
                        warn("human_waypoint_above_terrain",
                             f"{g.name} WP{wi} is {clearance:.0f} m above terrain ({s['elevation_m']:.0f} m); "
                             f"human steerpoints/target points sit on the ground unless an airborne reference is intended.",
                             group=str(g.name), waypoint=wi, **point_out(p.position))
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

        # Checks 16 / 16b / 16c: ED waypoint ETA & speed lock constraints
        eta_locked = [bool(getattr(p, "ETA_locked", False)) for p in g.points]
        spd_locked = [bool(getattr(p, "speed_locked", True)) for p in g.points]
        anchors = [i for i, el in enumerate(eta_locked) if el]
        if not anchors:
            err("waypoint_lock_invalid", f"Flight {g.name}: no waypoint has ETA_locked=True.",
                group=str(g.name), **point_out(g.points[0].position))
        else:
            for i in range(len(g.points)):
                if not eta_locked[i] and not spd_locked[i]:
                    if not (anchors[0] < i < anchors[-1]):
                        err("waypoint_lock_invalid",
                            f"Flight {g.name} WP{i}: both ETA and speed unlocked without bounding ETA locks.",
                            group=str(g.name), waypoint=i, **point_out(g.points[i].position))
            max_kmh = _num(getattr(u0.unit_type, "max_speed", None))
            max_mps = (max_kmh / 3.6) if (max_kmh and max_kmh > 0) else None
            for i in range(1, len(g.points)):
                spd = _num(getattr(g.points[i], "speed", None))
                if spd_locked[i] and max_mps and spd is not None and spd > max_mps * 1.01:
                    warn("waypoint_speed_above_max",
                         f"Flight {g.name} WP{i}: {spd * 3.6:.0f} km/h exceeds {u0.type} max_speed ({max_kmh:.0f} km/h).",
                         group=str(g.name), waypoint=i, **point_out(g.points[i].position))
            for a, b in zip(anchors, anchors[1:]):
                if all(spd_locked[k] for k in range(a + 1, b + 1)):
                    err("waypoint_lock_invalid",
                        f"Flight {g.name} WP{a}->WP{b}: both endpoints ETA-locked while all intervening speeds are locked.",
                        group=str(g.name), waypoint=b, **point_out(g.points[b].position))
                eta_a = _num(getattr(g.points[a], "ETA", None)) or 0.0
                eta_b = _num(getattr(g.points[b], "ETA", None)) or 0.0
                dt = eta_b - eta_a
                legs = [(k, g.points[k - 1].position.distance_to_point(g.points[k].position))
                        for k in range(a + 1, b + 1)]
                sum_dist = sum(d for _, d in legs)
                if dt < 0 or (dt <= 0 and sum_dist > 1.0):
                    err("waypoint_eta_unreachable",
                        f"Flight {g.name} WP{a}->WP{b}: ETA decreases/zero ({eta_a:.1f}s -> {eta_b:.1f}s) over {sum_dist / 1000:.1f} km.",
                        group=str(g.name), waypoint=b, **point_out(g.points[b].position))
                elif dt > 0:
                    locked_t = 0.0
                    unlocked_dist = 0.0
                    for k, d in legs:
                        if spd_locked[k]:
                            sp = _num(getattr(g.points[k], "speed", None)) or 0.0
                            locked_t += d / max(sp, 0.1)
                        else:
                            unlocked_dist += d
                    if locked_t > dt + 1.0:
                        err("waypoint_eta_unreachable",
                            f"Flight {g.name} WP{a}->WP{b}: locked legs need {locked_t:.0f}s > {dt:.0f}s window.",
                            group=str(g.name), waypoint=b, **point_out(g.points[b].position))
                    elif max_mps and unlocked_dist > 0 and (dt - locked_t) > 0:
                        req_mps = unlocked_dist / (dt - locked_t)
                        if req_mps > max_mps * 1.01:
                            warn("waypoint_speed_above_max",
                                 f"Flight {g.name} WP{a}->WP{b}: ETA requires {req_mps * 3.6:.0f} km/h > {u0.type} max_speed ({max_kmh:.0f} km/h).",
                                 group=str(g.name), waypoint=b, **point_out(g.points[b].position))

        if g.task in ("Refueling", "AWACS"):
            freqs[g.frequency].append(str(g.name))
        if human and getattr(g, "frequency", None) is not None:
            if not loadouts.is_freq_valid_for_airframe(u0.unit_type, g.frequency):
                err("invalid_frequency",
                    f"Client flight {g.name} ({u0.type}): {g.frequency} MHz is not valid for this airframe's radios.",
                    group=str(g.name), **point_out(g.points[0].position))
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
    used: dict[tuple, list[tuple[str, Any]]] = defaultdict(list)
    for side, c, cat, g in groups:
        if cat in ("plane", "helicopter") and g.points and getattr(g.points[0], "airdrome_id", None):
            for u in g.units:
                if u.parking is not None:
                    used[(g.points[0].airdrome_id, u.parking)].append((str(u.name), u.position))
    for (ap, slot), un_pos in used.items():
        if len(un_pos) > 1:
            names = [n for n, _ in un_pos]
            err("parking_clash", f"Parking spot {slot} at airfield {ap} is used more than once: {names}",
                **point_out(un_pos[0][1]))

    # FARP capacity and 150 m service radius audit
    farps = {}
    farp_list = []
    for side, c, cat, g in groups:
        if cat == "static":
            for u in g.units:
                if isinstance(u, dunit.BaseFARP) or u.type in _PADS:
                    farps[u.id] = (str(u.name), _PADS.get(u.type, 4 if u.type == "FARP" else 1), u.position)
                    farp_list.append((side, str(g.name), u.id, str(u.name), u.position))
    at_farp: Counter = Counter()
    for side, c, cat, g in groups:
        if cat == "helicopter" and g.points and getattr(g.points[0], "helipad_id", None) in farps:
            at_farp[g.points[0].helipad_id] += len(g.units)
    for fid, n in at_farp.items():
        name, pads, fpos = farps[fid]
        if n > pads:
            err("farp_over_capacity", f"FARP {name} has {pads} pads but {n} aircraft.",
                group=name, **point_out(fpos))

    if farp_list:
        providers_by_side: dict[str, list[tuple[Any, list[str]]]] = defaultdict(list)
        for side, _c, cat, g in groups:
            if cat not in ("vehicle", "static"):
                continue
            for u in g.units:
                if isinstance(u, dunit.BaseFARP) or u.type in _PADS:
                    continue
                svcs = _unit_services(u.type)
                if svcs:
                    providers_by_side[side].append((u, svcs))
        farps_by_side: dict[str, list[tuple[str, str, int, str, Any]]] = defaultdict(list)
        for item in farp_list:
            farps_by_side[item[0]].append(item)

        for f_side, f_gname, fid, f_uname, f_pos in farp_list:
            side_provs = providers_by_side.get(f_side, [])
            side_farps = farps_by_side[f_side]
            for svc in ("fuel", "rearm", "repair", "atc", "power"):
                in_150 = False
                best_far = None
                for pu, p_svcs in side_provs:
                    if svc not in p_svcs:
                        continue
                    dist = f_pos.distance_to_point(pu.position)
                    if dist <= 150.0:
                        in_150 = True
                        break
                    if 150.0 < dist <= 500.0:
                        nearest_fid = min(side_farps, key=lambda fp: fp[4].distance_to_point(pu.position))[2]
                        if nearest_fid == fid:
                            if best_far is None or dist < best_far[0]:
                                best_far = (dist, pu)
                if not in_150 and best_far is not None:
                    bdist, bu = best_far
                    rec = {
                        "farp": f_gname, "unit": f_uname, "coalition": f_side,
                        "service": svc, "provider": str(bu.name), "provider_type": str(bu.type),
                        "distance_m": round(bdist, 1), "limit_m": 150.0, **point_out(f_pos),
                    }
                    farp_services.append(rec)
                    warn("farp_service_out_of_range",
                         f"FARP '{f_gname}': {svc} provider '{bu.name}' is {bdist:.0f} m away (DCS limit 150 m).",
                         group=f_gname, service=svc, distance_m=round(bdist, 1), **point_out(f_pos))

    # Warehouse wsType integrity on limited airports and unit warehouses
    def _check_wh(label: str, wh: dict):
        if not isinstance(wh, dict):
            return
        weapons = wh.get("weapons")
        if isinstance(weapons, dict):
            w_items = weapons.items()
        elif isinstance(weapons, list):
            w_items = enumerate(weapons)
        else:
            w_items = ()
        for wk, item in w_items:
            if isinstance(item, dict) and (not _valid_wstype(item.get("wsType"))):
                err("warehouse_broken_wstype", f"Warehouse {label} weapon {wk} has invalid wsType {item.get('wsType')!r}.")
        ac = wh.get("aircrafts") or {}
        if isinstance(ac, dict):
            for cat_k in ("planes", "helicopters"):
                sub = ac.get(cat_k)
                if isinstance(sub, dict):
                    for ak, item in sub.items():
                        if isinstance(item, dict) and "wsType" in item and not _valid_wstype(item.get("wsType")):
                            err("warehouse_broken_wstype",
                                f"Warehouse {label} {cat_k}.{ak} has invalid wsType {item.get('wsType')!r}.")

    for ap in m.terrain.airport_list():
        d = ap.dict()
        if not (d.get("unlimitedMunitions") and d.get("unlimitedAircrafts") and d.get("unlimitedFuel")):
            _check_wh(f"airport '{ap.name}'", d)
    for uid, wh in ((getattr(m, "warehouses", None) and m.warehouses.warehouses) or {}).items():
        _check_wh(f"unit {uid}", wh)

    # Triggers and goals: references
    init_sf = getattr(m, "init_script_file", None)
    if init_sf:
        fk = getattr(init_sf, "key", init_sf)
        if fk and str(fk) not in res_keys:
            warn("trigger_missing_resource", f"Init script file references missing resource '{fk}'.")

    def check_refs(where, items):
        for it in items:
            for k, v in _refs(it):
                if k in ("unit",) and isinstance(v, int) and not isinstance(v, bool) and v not in unit_ids:
                    warn("trigger_missing_unit", f"{where}: {it.dict().get('predicate')} -> unit {v} missing.")
                if k in ("group", "group_id") and isinstance(v, int) and not isinstance(v, bool) and v not in group_ids:
                    warn("trigger_missing_group", f"{where}: {it.dict().get('predicate')} -> group {v} missing.")
                if k in ("zone", "zone_id") and isinstance(v, int) and not isinstance(v, bool) and v not in zone_ids:
                    warn("trigger_missing_zone", f"{where}: {it.dict().get('predicate')} -> zone {v} missing.")
            d = it.dict() if hasattr(it, "dict") else {}
            pred = d.get("predicate")
            if pred in _RESOURCE_FILE_PREDICATES:
                fval = d.get("file")
                if pred == "a_do_script_file" and not fval:
                    warn("trigger_missing_resource", f"{where}: {pred} has no script file resource.")
                elif fval and str(fval) not in res_keys:
                    warn("trigger_missing_resource",
                         f"{where}: {pred} -> resource '{fval}' missing from mapResource.")
            elif isinstance(d.get("file"), str) and d["file"].startswith("ResKey_") and d["file"] not in res_keys:
                warn("trigger_missing_resource",
                     f"{where}: {pred} -> resource '{d['file']}' missing from mapResource.")
            for ai_key in ("ai_task", "set_ai_task"):
                pair = d.get(ai_key)
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    gid, tidx = pair[0], pair[1]
                elif isinstance(pair, dict) and 1 in pair and 2 in pair:
                    gid, tidx = pair[1], pair[2]
                else:
                    continue
                if isinstance(gid, int) and not isinstance(gid, bool):
                    if gid not in group_by_id:
                        warn("trigger_missing_group", f"{where}: {pred} -> group {gid} missing.")
                    elif isinstance(tidx, int) and not isinstance(tidx, bool):
                        tasks_list = getattr(group_by_id[gid], "tasks", None) or []
                        if tidx < 1 or tidx > len(tasks_list):
                            warn("trigger_missing_triggered_action",
                                 f"{where}: {pred} -> group '{group_by_id[gid].name}' (id {gid}) "
                                 f"has no triggered action #{tidx} (has {len(tasks_list)}).",
                                 group=str(group_by_id[gid].name))

    for i, t in enumerate(m.triggerrules.triggers):
        check_refs(f"Trigger {i} '{t.comment}'", list(t.rules) + list(t.actions))
        if t.predicate != "triggerStart" and len(t.rules) == 0:
            warn("trigger_no_conditions", f"Trigger {i} '{t.comment}' ({t.predicate}) has no conditions.")
        if t.rules and t.rules[-1].dict().get("predicate") == "or":
            warn("trigger_ends_with_or", f"Trigger {i} '{t.comment}' ends with OR.")
    for side, lst in m.goals.goals.items():
        for i, gl in enumerate(lst):
            check_refs(f"Goal {side}[{i}] '{gl.comment}'", gl.rules)
            if any(r.dict().get("predicate") == "or" for r in gl.rules):
                warn("goal_with_or", f"Goal {side}[{i}] contains OR, which the editor cannot build.")
    return errors, warnings, {"farp_services": farp_services}


@mcp.tool()
def validate(mission_id: str, slope_threshold_deg: float = 10.0) -> dict[str, Any]:
    """Quick check: duplicate names, ships on land, units in water, vehicle slopes, ground routes over water,
    air starts and human waypoints vs terrain, groups outside map, liveries, fuel, weapon settings,
    Lua syntax (Lua 5.1), ED waypoint ETA/speed locks, parking clashes, FARP capacity & 150 m service audit,
    per-aircraft radio bands, warehouse wsTypes, trigger resources/triggered actions, references in tasks/triggers/goals."""
    m = mission(mission_id)
    errors, warnings, extras = _checks(m, slope_threshold_deg=slope_threshold_deg)
    groups = list(iter_groups(m))
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "farp_services": extras["farp_services"],
            "group_count": len(groups), "unit_count": sum(len(g.units) for *_r, g in groups)}


def _fuel(u) -> dict[str, Any] | None:
    fmax = _num(getattr(u.unit_type, "fuel_max", None))
    fuel = _num(getattr(u, "fuel", None))
    if fuel is None:
        return None
    return {"kg": round(fuel), "max_kg": round(fmax) if fmax else None,
            "percent": round(100 * fuel / fmax) if fmax else None}


@mcp.tool()
def mission_report(mission_id: str, detail: str = "summary", slope_threshold_deg: float = 10.0) -> dict[str, Any]:
    """Detailed report before saving: validate plus an overview per flight and per side.

    detail='summary' (default) or 'full' (also includes decoded triggers and goals).
    """
    from .read import get_route, summarize_mission
    m = mission(mission_id)
    v = validate(mission_id, slope_threshold_deg=slope_threshold_deg)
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
    out = {"verdict": "ok" if v["ok"] else "errors", **v, "summary": summarize_mission(mission_id),
           "flights": flights}
    if str(detail).lower() == "full":
        from .triggers import list_goals, list_triggers
        out["triggers"] = list_triggers(mission_id)
        out["goals"] = list_goals(mission_id)
    return out
