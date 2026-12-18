"""Shared building blocks: MCP instance, session store, positions, group lookup, Lua paths."""

from __future__ import annotations

import copy
import inspect
import math
import os
import re
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any, Iterator

import dcs
from dcs import lua, mapping
from dcs.terrain.terrain import Terrain
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

VERSION = "0.4.0"


class _LocalMCPServer(MCPServer):
    """Expose anticipated validation ValueError/FileNotFoundError messages directly to MCP clients."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            if isinstance(exc.__cause__, (ValueError, FileNotFoundError)):
                raise ToolError(f"Error executing tool {name}: {exc.__cause__}") from exc.__cause__
            raise


mcp = _LocalMCPServer(
    "dcs-mcp-local",
    version=VERSION,
    instructions=(
        "Offline editor for DCS World missions (.miz). Workflow: new_miz or open_miz returns a "
        "mission_id; all changes stay in memory until save_miz writes them. Positions are passed as "
        '{"lat": .., "lon": ..} (degrees) or {"x": .., "y": ..} (DCS meters). '
        "Anything the user does not ask for stays at the Mission Editor default. "
        "Run mission_report before saving. mission_authoring_guide contains the checklist."
    ),
)


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #
@dataclass
class Session:
    mission: dcs.Mission
    source_path: str | None
    dirty: bool = False
    original: dict | None = None  # raw dict of the opened file, for the preservation layer
    notes: list[str] = field(default_factory=list)
    extra_files: dict[str, str] = field(default_factory=dict)  # zip entry -> local file (kneeboards ...)
    removed_files: set[str] = field(default_factory=set)  # zip entries of the original that should be dropped
    farp_supports: dict[int, list[int]] = field(default_factory=dict)  # FARP group_id -> support group_ids
    tree_clears: dict[int, int] = field(default_factory=dict)  # group_id -> tree-clear zone_id


SESSIONS: dict[str, Session] = {}


def new_session(m: dcs.Mission, path: str | None, original: dict | None = None, dirty: bool = False) -> str:
    mid = uuid.uuid4().hex[:8]
    SESSIONS[mid] = Session(m, path, dirty=dirty, original=original)
    return mid


def session(mission_id: str) -> Session:
    try:
        return SESSIONS[mission_id]
    except KeyError:
        raise ValueError(f"No open session '{mission_id}'. list_sessions shows all of them.") from None


def mission(mission_id: str) -> dcs.Mission:
    return session(mission_id).mission


def touch(mission_id: str) -> dcs.Mission:
    s = session(mission_id)
    s.dirty = True
    return s.mission


# --------------------------------------------------------------------------- #
# Terrains and types
# --------------------------------------------------------------------------- #
def terrain_classes() -> dict[str, type[Terrain]]:
    out: dict[str, type[Terrain]] = {}
    for name in dir(dcs.terrain):
        obj = getattr(dcs.terrain, name)
        if isinstance(obj, type) and issubclass(obj, Terrain) and obj is not Terrain:
            out[name.lower()] = obj
    return out


def terrain_class(name: str) -> type[Terrain]:
    classes = terrain_classes()
    key = name.lower().replace(" ", "").replace("_", "")
    if key in classes:
        return classes[key]
    aliases = {"sinai": "sinaimap", "marianas": "marianaislands", "marianaswwii": "marianaislandswwii",
               "channel": "thechannel", "persian": "persiangulf", "gulf": "persiangulf",
               "germany": "germanycoldwar", "germanycw": "germanycoldwar", "falkland": "falklands",
               "normandy2": "normandy"}
    if key in aliases and aliases[key] in classes:
        return classes[aliases[key]]
    raise ValueError(f"Unknown terrain '{name}'. Known: {sorted(c.__name__ for c in classes.values())}")


class _Train(dcs.unittype.VehicleType):
    id = "Train"
    name = "Train"
    detection_range = 0
    threat_range = 0
    air_weapon_dist = 0


dcs.vehicles.vehicle_map.setdefault("Train", _Train)

RAILWAY_CARS = {**{c.id: "locomotive" for c in vars(dcs.vehicles.Locomotive).values() if isinstance(c, type)},
                **{c.id: "wagon" for c in vars(dcs.vehicles.Carriage).values() if isinstance(c, type)}}


def unit_maps() -> dict[str, dict[str, Any]]:
    return {
        "plane": dcs.planes.plane_map,
        "helicopter": dcs.helicopters.helicopter_map,
        "vehicle": dcs.vehicles.vehicle_map,
        "ship": dcs.ships.ship_map,
        "static": static_map(),
    }


_STATIC_MAP: dict[str, Any] | None = None


def static_map() -> dict[str, Any]:
    global _STATIC_MAP
    if _STATIC_MAP is None:
        _STATIC_MAP = {}
        for name, obj in vars(dcs.statics).items():
            if name.endswith("_map") and isinstance(obj, dict):
                _STATIC_MAP.update(obj)
    return _STATIC_MAP


_MOD_HINT = (
    "If this is a mod or newer DCS unit, run install_mod_export, start DCS once, "
    "then call register_mod_types."
)


def unit_type(category: str, type_id: str):
    try:
        table = unit_maps()[category]
    except KeyError:
        raise ValueError(f"Unknown category '{category}': plane, helicopter, vehicle, ship, static") from None
    if type_id in table:
        return table[type_id]
    low = type_id.lower()
    for k, v in table.items():
        if k.lower() == low or getattr(v, "name", "").lower() == low:
            return v
    near = [k for k in table if low in k.lower()][:10]
    raise ValueError(f"Unknown {category} type '{type_id}'. Similar: {near or 'none'} (list_unit_types). {_MOD_HINT}")


def flying_unit_type(type_id: str):
    """Resolve an aircraft type across planes and helicopters."""
    maps = unit_maps()
    plane_tbl, heli_tbl = maps["plane"], maps["helicopter"]
    for table in (plane_tbl, heli_tbl):
        if type_id in table:
            return table[type_id]
    low = type_id.lower()
    for table in (plane_tbl, heli_tbl):
        for k, v in table.items():
            if k.lower() == low or getattr(v, "name", "").lower() == low:
                return v
    near = sorted({k for k in (*plane_tbl, *heli_tbl) if low in k.lower()})[:10]
    raise ValueError(f"Unknown aircraft type '{type_id}'. Similar: {near or 'none'} (list_unit_types). {_MOD_HINT}")


def any_unit_type(type_id: str):
    for cat in ("plane", "helicopter", "vehicle", "ship", "static"):
        table = unit_maps()[cat]
        if type_id in table:
            return cat, table[type_id]
    raise ValueError(f"Type '{type_id}' is not known in any category. {_MOD_HINT}")


def main_task(name: str):
    cls = getattr(dcs.task, name, None)
    if not (inspect.isclass(cls) and issubclass(cls, dcs.task.MainTask)):
        names = [n for n, o in vars(dcs.task).items()
                 if inspect.isclass(o) and issubclass(o, dcs.task.MainTask) and o is not dcs.task.MainTask]
        raise ValueError(f"Unknown main task '{name}'. Possible: {names}")
    return cls


# --------------------------------------------------------------------------- #
# Positions
# --------------------------------------------------------------------------- #
def to_point(m_or_terrain, pos: dict | list | tuple) -> mapping.Point:
    terrain = m_or_terrain.terrain if isinstance(m_or_terrain, dcs.Mission) else m_or_terrain
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        pos = {"lat": pos[0], "lon": pos[1]}
    if not isinstance(pos, dict):
        raise ValueError('Give the position as {"lat":..,"lon":..} or {"x":..,"y":..}.')
    if "lat_lon" in pos:
        pos = pos["lat_lon"]
    lat = pos.get("lat", pos.get("latitude"))
    lon = pos.get("lon", pos.get("lng", pos.get("longitude")))
    if lat is not None and lon is not None:
        return mapping.Point.from_latlng(mapping.LatLng(float(lat), float(lon)), terrain)
    if "x" in pos and "y" in pos:
        return mapping.Point(float(pos["x"]), float(pos["y"]), terrain)
    raise ValueError(f"Position {pos} has neither lat/lon nor x/y.")


def point_out(p: mapping.Point) -> dict[str, float]:
    ll = p.latlng()
    return {"lat": round(ll.lat, 6), "lon": round(ll.lng, 6), "x": round(p.x, 1), "y": round(p.y, 1)}


def heading_deg(a: mapping.Point, b: mapping.Point) -> float:
    return (math.degrees(math.atan2(b.y - a.y, b.x - a.x)) + 360) % 360


def offset(p: mapping.Point, heading: float, distance_m: float) -> mapping.Point:
    return p.point_from_heading(heading, distance_m)


# --------------------------------------------------------------------------- #
# Groups and units
# --------------------------------------------------------------------------- #
CATEGORIES = ("plane", "helicopter", "vehicle", "ship", "static")


def iter_groups(m: dcs.Mission) -> Iterator[tuple[str, Any, str, Any]]:
    for side, coal in m.coalition.items():
        for country in coal.countries.values():
            for cat in CATEGORIES:
                for g in getattr(country, f"{cat}_group"):
                    yield side, country, cat, g


def find_group(m: dcs.Mission, name: str) -> tuple[str, Any, str, Any]:
    for side, country, cat, g in iter_groups(m):
        if str(g.name) == name:
            return side, country, cat, g
    low = name.lower()
    hits = [str(g.name) for *_r, g in iter_groups(m) if low in str(g.name).lower()]
    raise ValueError(f"Group '{name}' not found." + (f" Did you mean {hits[:8]}?" if hits else ""))


def find_unit(m: dcs.Mission, name: str):
    for side, country, cat, g in iter_groups(m):
        for u in g.units:
            if str(u.name) == name:
                return side, country, cat, g, u
    raise ValueError(f"Unit '{name}' not found.")


def side_of_country(m: dcs.Mission, country_name: str) -> str | None:
    for side, coal in m.coalition.items():
        for c in coal.countries.values():
            if c.name.lower() == country_name.lower():
                return side
    return None


def country(m: dcs.Mission, name: str):
    c = m.country(name)
    if c is None:
        for coal in m.coalition.values():
            for cc in coal.countries.values():
                if cc.name.lower() == name.lower() or getattr(cc, "shortname", "").lower() == name.lower():
                    return cc
        raise ValueError(f"Country '{name}' is not in any coalition of this mission (set_country_coalition).")
    return c


def unique_group_name(m: dcs.Mission, base: str) -> str:
    names = {str(g.name) for *_r, g in iter_groups(m)}
    if base not in names:
        return base
    i = 2
    while f"{base} #{i:03d}" in names:
        i += 1
    return f"{base} #{i:03d}"


def unit_dict(u, cat: str) -> dict[str, Any]:
    d: dict[str, Any] = {"name": str(u.name), "id": u.id, "type": u.type, **point_out(u.position),
                         "heading_deg": round(float(u.heading or 0) % 360, 1)}
    skill = getattr(u, "skill", None)
    if skill is not None:
        d["skill"] = skill.value if hasattr(skill, "value") else skill
    if cat in ("plane", "helicopter"):
        d["alt_m"] = round(u.alt, 1)
        d["livery"] = getattr(u, "livery_id", None)
        d["onboard_num"] = getattr(u, "onboard_num", None)
        d["parking"] = getattr(u, "parking", None)
        d["callsign"] = u.callsign_as_str() if hasattr(u, "callsign_as_str") else None
        d["pylons"] = {k: v.get("CLSID") for k, v in getattr(u, "pylons", {}).items()}
    return d


def group_dict(side: str, ctry, cat: str, g, full: bool = True) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": str(g.name), "id": g.id, "coalition": side, "country": ctry.name, "category": cat,
        "unit_count": len(g.units),
    }
    if g.units:
        d["position"] = point_out(g.units[0].position)
        d["type"] = g.units[0].type
    if hasattr(g, "task"):
        d["task"] = g.task
    if hasattr(g, "frequency"):
        d["frequency_mhz"] = g.frequency
    d["late_activation"] = getattr(g, "late_activation", None)
    d["uncontrolled"] = getattr(g, "uncontrolled", None)
    d["hidden"] = getattr(g, "hidden", None)
    if full:
        d["units"] = [unit_dict(u, cat) for u in g.units]
        if hasattr(g, "points"):
            d["waypoints"] = len(g.points)
    return d


# --------------------------------------------------------------------------- #
# JSON-safe output and Lua paths
# --------------------------------------------------------------------------- #
def jsonable(v: Any, depth: int = 0) -> Any:
    if depth > 60:
        return "…"
    if isinstance(v, dict):
        return {str(k): jsonable(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x, depth + 1) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(-?\d+|\"[^\"]*\"|'[^']*')\]")


def parse_path(path: str) -> list[Any]:
    parts: list[Any] = []
    for name, idx in _PATH_TOKEN.findall(path.strip()):
        if name:
            parts.append(int(name) if name.isdigit() else name)
        elif idx[:1] in "\"'":
            parts.append(idx[1:-1])
        else:
            parts.append(int(idx))
    if not parts:
        raise ValueError("Empty path.")
    return parts


def path_get(root: Any, parts: list[Any]) -> Any:
    cur = root
    for i, p in enumerate(parts):
        here = ".".join(map(str, parts[: i + 1]))
        if isinstance(cur, dict):
            if p in cur:
                cur = cur[p]
            elif str(p) in cur:
                cur = cur[str(p)]
            else:
                hint = " (DCS Lua tables start at 1)" if p == 0 else ""
                keys = list(cur.keys())[:20]
                raise ValueError(f"Path '{here}': key {p!r} missing{hint}. Present: {keys}")
        elif isinstance(cur, list):
            if not isinstance(p, int) or not 1 <= p <= len(cur):
                raise ValueError(f"Path '{here}': index {p!r} outside 1..{len(cur)}")
            cur = cur[p - 1]
        else:
            raise ValueError(f"Path '{here}': {type(cur).__name__} has no children.")
    return cur


def path_set(root: Any, parts: list[Any], value: Any) -> None:
    parent = path_get(root, parts[:-1]) if len(parts) > 1 else root
    key = parts[-1]
    if isinstance(parent, list):
        parent[key - 1] = value
    elif isinstance(parent, dict):
        if value is None:
            parent.pop(key, None)
        else:
            parent[key] = value
    else:
        raise ValueError("Target is not a table.")


def lua_keys(v: Any) -> Any:
    """Convert JSON values back to Lua form: numeric string keys become ints."""
    if isinstance(v, dict):
        return {(int(k) if isinstance(k, str) and k.lstrip("-").isdigit() else k): lua_keys(x) for k, x in v.items()}
    if isinstance(v, list):
        return {i + 1: lua_keys(x) for i, x in enumerate(v)}
    return v


# --------------------------------------------------------------------------- #
# File round trip: read/write raw dicts
# --------------------------------------------------------------------------- #
def _lua_value(v: Any, depth: int = 0) -> Any:
    """lupa value -> pydcs-style Python value (tables become dicts, integral keys become ints)."""
    if depth > 60:
        return None
    if hasattr(v, "items") and type(v).__name__.startswith("_Lua"):
        out = {}
        for k, x in v.items():
            if isinstance(k, float) and k.is_integer():
                k = int(k)
            out[k] = _lua_value(x, depth + 1)
        return out
    if callable(v):
        return None
    return v


def _lupa_table(text: str, name: str) -> Any:
    """Parse a Lua data file with real Lua, in an empty sandbox (no io/os, no globals)."""
    from lupa import LuaRuntime  # type: ignore
    rt = LuaRuntime(unpack_returned_tuples=True)
    run = rt.eval("function(code) local env = {} local f, e = load(code, 'miz', 't', env) "
                  "if not f then error(e) end f() return env end")
    env = run(text)
    if env[name] is None:
        raise ValueError(f"Lua file defines no table '{name}'.")
    return _lua_value(env[name])


def parse_lua_table(text: str, name: str, repaired: list[str] | None = None) -> Any:
    """pydcs' Lua parser first; if it fails (it only understands the ME's own formatting, not e.g.
    `{ airports = {} }`), fall back to real Lua."""
    try:
        return lua.loads(text)[name]
    except Exception:  # noqa: BLE001
        value = _lupa_table(text, name)
        if repaired is not None:
            repaired.append(name)
        return value


def read_miz_tables(path: str, repaired: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    with zipfile.ZipFile(path) as z:
        for name in ("mission", "options", "warehouses"):
            if name in z.namelist():
                out[name] = parse_lua_table(z.read(name).decode("utf-8"), name, repaired)
    return out


# Keys the Mission Editor always writes but hand-made or generated missions sometimes omit.
# DCS fills them in itself; pydcs refuses to load without them.
_POINT_DEFAULTS = {"formation_template": "", "ETA": 0, "ETA_locked": False, "speed_locked": True,
                   "alt_type": "BARO", "action": "Turning Point", "type": "Turning Point"}
_UNIT_DEFAULTS = {"heading": 0, "psi": 0, "skill": "Average"}

_ACTION_DEFAULTS: dict[str, dict[str, Any]] = {
    **{p: {"clearview": False}
       for p in ("a_out_text_delay", "a_out_text_delay_s", "a_out_text_delay_c", "a_out_text_delay_g")},
    "a_out_text_delay_u": {"clearview": False, "start_delay": 0},
    **{p: {"clearview": False, "start_delay": 0, "horzAlignment": "0", "vertAlignment": "0",
           "size": 100, "size_units": "0"}
       for p in ("a_out_picture", "a_out_picture_s", "a_out_picture_c", "a_out_picture_g", "a_out_picture_u")},
    **{p: {"value": 1}
       for p in ("a_add_radio_item", "a_add_radio_item_for_coalition", "a_add_radio_item_for_group",
                 "a_set_flag_value", "a_inc_flag", "a_dec_flag")},
    "a_cockpit_perform_clickable_action": {"value": 0},
    "a_set_command_with_value": {"value": 0},
    "a_prevent_controls_synchronization": {"value": False},
    **{p: {"value": 1, "readonly": True, "comment": ""}
       for p in ("a_mark_to_all", "a_mark_to_coalition", "a_mark_to_group")},
    **{p: {"altitude": 1}
       for p in ("a_explosion", "a_explosion_marker", "a_illumination_bomb", "a_signal_flare")},
}

_CONDITION_DEFAULTS: dict[str, dict[str, Any]] = {
    **{p: {"value": 10} for p in ("c_flag_equals", "c_flag_less", "c_flag_more")},
    **{p: {"altitude": 1}
       for p in ("c_dead_zone", "c_unit_altitude_higher", "c_unit_altitude_lower",
                 "c_unit_altitude_higher_AGL", "c_unit_altitude_lower_AGL")},
}


def _apply_defaults(item: Any, table: dict[str, dict[str, Any]]) -> bool:
    if not isinstance(item, dict):
        return False
    defaults = table.get(item.get("predicate"))
    if not defaults:
        return False
    changed = False
    for k, v in defaults.items():
        if k not in item:
            item[k] = v
            changed = True
    return changed


def _fill_task_defaults(task_dict: Any, group_names: dict[int, str],
                        pt_alt: Any = None, pt_speed: Any = None) -> bool:
    if not isinstance(task_dict, dict):
        return False
    changed = False
    tid = task_dict.get("id")
    params = task_dict.get("params")
    if isinstance(params, dict):
        if tid == "FAC_AttackGroup":
            if "groupId" not in params:
                params["groupId"] = 0
                changed = True
            if "groupName" not in params:
                params["groupName"] = group_names.get(params.get("groupId"), "")
                changed = True
        elif tid == "RecoveryTanker":
            if "groupId" not in params:
                params["groupId"] = 0
                changed = True
            if "altitude" not in params:
                params["altitude"] = pt_alt if pt_alt is not None else 2000
                changed = True
            if "speed" not in params:
                params["speed"] = pt_speed if pt_speed is not None else 138.88888888889
                changed = True
        if _fill_task_defaults(params.get("task"), group_names, pt_alt, pt_speed):
            changed = True
        tasks = params.get("tasks")
        if isinstance(tasks, dict):
            for sub in tasks.values():
                if _fill_task_defaults(sub, group_names, pt_alt, pt_speed):
                    changed = True
    return changed


def _fill_mission_defaults(mission: dict) -> bool:
    changed = False
    group_names: dict[int, str] = {}
    for side in (mission.get("coalition") or {}).values():
        if not isinstance(side, dict):
            continue
        for ctry in (side.get("country") or {}).values():
            if not isinstance(ctry, dict):
                continue
            for cat in ("plane", "helicopter", "vehicle", "ship", "static"):
                for g in ((ctry.get(cat) or {}).get("group") or {}).values():
                    if isinstance(g, dict) and isinstance(g.get("groupId"), int):
                        group_names[g["groupId"]] = str(g.get("name") or "")
    for side in (mission.get("coalition") or {}).values():
        if not isinstance(side, dict):
            continue
        for ctry in (side.get("country") or {}).values():
            if not isinstance(ctry, dict):
                continue
            for cat in ("plane", "helicopter", "vehicle", "ship"):
                for g in ((ctry.get(cat) or {}).get("group") or {}).values():
                    if not isinstance(g, dict):
                        continue
                    pts_dict = (g.get("route") or {}).get("points") or {}
                    if isinstance(pts_dict, dict) and pts_dict:
                        first_idx = min(pts_dict, key=lambda k: int(k) if str(k).isdigit() else 999999)
                        for idx, pt in pts_dict.items():
                            if not isinstance(pt, dict):
                                continue
                            for k, v in _POINT_DEFAULTS.items():
                                if k not in pt:
                                    pt[k] = (idx == first_idx) if k == "ETA_locked" else v
                                    changed = True
                            if _fill_task_defaults(pt.get("task"), group_names, pt.get("alt"), pt.get("speed")):
                                changed = True
                    for t in (g.get("tasks") or {}).values():
                        if _fill_task_defaults(t, group_names):
                            changed = True
                    for u in (g.get("units") or {}).values():
                        if not isinstance(u, dict):
                            continue
                        for k, v in _UNIT_DEFAULTS.items():
                            if k not in u:
                                u[k] = v
                                changed = True
    for rule in (mission.get("trigrules") or {}).values():
        if not isinstance(rule, dict):
            continue
        for a in (rule.get("actions") or {}).values():
            if _apply_defaults(a, _ACTION_DEFAULTS):
                changed = True
        for c in (rule.get("rules") or {}).values():
            if _apply_defaults(c, _CONDITION_DEFAULTS):
                changed = True
    for goal in (mission.get("goals") or {}).values() if isinstance(mission.get("goals"), dict) else []:
        if not isinstance(goal, dict):
            continue
        for c in (goal.get("rules") or {}).values():
            if _apply_defaults(c, _CONDITION_DEFAULTS):
                changed = True
    return changed


_TEXT_FIELDS = ("descriptionText", "descriptionBlueTask", "descriptionRedTask", "descriptionNeutralsTask", "sortie")
_ACTION_TEXT_KEYS = ("text", "radiotext", "comment")


def _externalize_strings(mission: dict, dictionary: dict) -> bool:
    """The ME keeps briefing and message texts in l10n/DEFAULT/dictionary and only stores DictKey_... ids in
    the mission. Generated missions often write the text inline; pydcs then cannot resolve it. Move such
    texts into the dictionary (DCS reads both forms, so the mission stays the same in DCS)."""
    from . import compat

    changed = False
    next_id = int(mission.get("maxDictId") or 0)

    def ext(holder: dict, key: str, label: str) -> None:
        nonlocal changed, next_id
        v = holder.get(key)
        if v is None:
            v = ""
        if isinstance(v, str) and v not in dictionary:
            next_id += 1
            new_id = f"DictKey_{label}_{next_id}"
            dictionary[new_id] = v
            holder[key] = new_id
            changed = True

    for f in _TEXT_FIELDS:
        ext(mission, f, f)
    for rule in (mission.get("trigrules") or {}).values():
        for act in (rule.get("actions") or {}).values() if isinstance(rule, dict) else []:
            if (not isinstance(act, dict)
                    or act.get("predicate") not in compat.KNOWN_ACTIONS
                    or act.get("predicate") == "a_do_script"):
                continue
            for k in _ACTION_TEXT_KEYS:
                if k in act:
                    ext(act, k, "ActionText")
    if changed or "maxDictId" not in mission:
        mission["maxDictId"] = next_id
        changed = True
    return changed


def normalized_copy(path: str) -> tuple[str | None, list[str]]:
    """Make a .miz loadable for pydcs without changing what it means in DCS. Writes a temp copy if needed:
    Lua files pydcs' parser cannot read are re-serialized, missing defaults the ME always writes are added,
    inline texts are moved into the dictionary. Returns (temp path or None, list of repairs)."""
    repaired: list[str] = []
    values: dict[str, Any] = {}
    changed: set[str] = set()
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for entry in names:
            base = entry.rsplit("/", 1)[-1]
            if entry in ("mission", "options", "warehouses") or (
                    entry.startswith("l10n/") and base in ("dictionary", "mapResource")):
                text = z.read(entry).decode("utf-8", errors="replace")
                try:
                    values[entry] = lua.loads(text)[base]
                except Exception:  # noqa: BLE001
                    values[entry] = _lupa_table(text, base)
                    changed.add(entry)
                    repaired.append(f"{entry} (re-serialized)")
        mission, options = values.get("mission"), values.get("options")
        dict_entry = "l10n/DEFAULT/dictionary"
        if isinstance(mission, dict):
            if _fill_mission_defaults(mission):
                changed.add("mission")
                repaired.append("mission (missing ME defaults)")
            from . import compat
            unknown_preds = compat.annotate_unknown_predicates(mission)
            if unknown_preds:
                changed.add("mission")
                repaired.append(f"mission (trigger predicates kept verbatim: {', '.join(unknown_preds)})")
            dictionary = values.setdefault(dict_entry, {})
            if not isinstance(dictionary, dict):
                dictionary = values[dict_entry] = {}
            if _externalize_strings(mission, dictionary):
                changed |= {"mission", dict_entry}
                repaired.append("mission (inline texts moved to the dictionary)")
        if isinstance(options, dict):
            # DCS falls back to defaults for a missing difficulty block; pydcs needs it
            defaults = dcs.mission.OptionsDifficulty().dict()
            diff = options.get("difficulty") if isinstance(options.get("difficulty"), dict) else {}
            if any(k not in diff for k in defaults):
                options["difficulty"] = {**defaults, **diff}
                changed.add("options")
                repaired.append("options (difficulty defaults)")
        if not changed:
            return None, []
        fixed = {e: lua.dumps(values[e], e.rsplit("/", 1)[-1], 1).encode("utf-8") for e in changed}
        fd, tmp = tempfile.mkstemp(suffix=".miz")
        os.close(fd)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in z.infolist():
                dst.writestr(item.filename, fixed.pop(item.filename, None) or z.read(item.filename))
            for e, data in fixed.items():  # entries that did not exist (e.g. an empty dictionary)
                dst.writestr(e, data)
    return tmp, repaired


def rewrite_miz_table(path: str, table: str, value: dict) -> None:
    tmp = path + ".rw"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            if item.filename == table:
                dst.writestr(table, lua.dumps(value, table, 1))
            else:
                dst.writestr(item, src.read(item.filename))
    os.replace(tmp, path)


def reload_through_file(mission_id: str, mutate) -> Any:
    """Save the mission to a temp file, let the raw tables be changed, reload it."""
    s = session(mission_id)
    fd, tmp = tempfile.mkstemp(suffix=".miz")
    os.close(fd)
    try:
        s.mission.save(tmp)
        tables = read_miz_tables(tmp)
        result = mutate(tables)
        if isinstance(tables.get("mission"), dict):
            from . import compat
            compat.install()
            compat.register_unknown_countries(tables["mission"])
            compat.annotate_unknown_predicates(tables["mission"])
        for name, value in tables.items():
            rewrite_miz_table(tmp, name, value)
        m = dcs.Mission(s.mission.terrain.__class__())
        m.load_file(tmp)
        m.filename = s.source_path
        s.mission = m
        s.dirty = True
        return result
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# --------------------------------------------------------------------------- #
# Preservation layer: restore keys that pydcs does not know when saving
# --------------------------------------------------------------------------- #
_ID_KEYS = ("unitId", "groupId", "zoneId", "linkUnit", "airdromeId", "id")


def _identity(d: Any) -> tuple | None:
    if isinstance(d, dict):
        for k in _ID_KEYS:
            if k in d and isinstance(d[k], (int, str)):
                return (k, d[k], d.get("name"))
    return None


def restore_missing(orig: Any, new: Any, path: str = "", report: list | None = None) -> list:
    """Put missing keys from `orig` into `new`. Lists/index tables are matched by IDs."""
    report = [] if report is None else report
    if not (isinstance(orig, dict) and isinstance(new, dict)):
        return report
    seq_orig = all(isinstance(k, int) for k in orig) and orig
    seq_new = all(isinstance(k, int) for k in new) and new
    if seq_orig and seq_new:
        ids_new = {_identity(v): k for k, v in new.items() if _identity(v)}
        int_counts: dict[tuple[str, int], int] = {}
        int_ids_new: dict[tuple[str, int], int] = {}
        for k, v in new.items():
            ident = _identity(v)
            if ident and isinstance(ident[1], int) and not isinstance(ident[1], bool):
                ikey = (ident[0], ident[1])
                int_counts[ikey] = int_counts.get(ikey, 0) + 1
                int_ids_new[ikey] = k
        int_ids_new = {ik: k for ik, k in int_ids_new.items() if int_counts[ik] == 1}
        if ids_new:
            for v in orig.values():
                ident = _identity(v)
                if ident in ids_new:
                    restore_missing(v, new[ids_new[ident]], f"{path}[{ident[1]}]", report)
                elif ident and isinstance(ident[1], int) and not isinstance(ident[1], bool):
                    nk = int_ids_new.get((ident[0], ident[1]))
                    if nk is not None:
                        restore_missing(v, new[nk], f"{path}[{ident[1]}]", report)
            return report
        if len(orig) == len(new):
            for k in orig:
                restore_missing(orig[k], new.get(k), f"{path}[{k}]", report)
        return report
    for k, v in orig.items():
        if k not in new:
            new[k] = copy.deepcopy(v)
            report.append(f"{path}.{k}".lstrip("."))
        else:
            restore_missing(v, new[k], f"{path}.{k}".lstrip("."), report)
    return report
