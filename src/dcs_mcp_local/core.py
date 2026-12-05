"""Gemeinsame Bausteine: MCP-Instanz, Session-Store, Positionen, Gruppen-Suche, Lua-Pfade."""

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

VERSION = "0.2.0"

mcp = MCPServer(
    "dcs-mcp-local",
    version=VERSION,
    instructions=(
        "Offline-Editor für DCS-World-Missionen (.miz). Ablauf: new_miz oder open_miz liefert eine "
        "mission_id; alle Änderungen bleiben im Speicher, bis save_miz schreibt. Positionen werden als "
        '{"lat": .., "lon": ..} (Grad) oder {"x": .., "y": ..} (DCS-Meter) übergeben. '
        "Was der Nutzer nicht verlangt, bleibt auf dem Mission-Editor-Standard. "
        "Vor dem Speichern mission_report ausführen. mission_authoring_guide enthält die Checkliste."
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
    original: dict | None = None  # Roh-Dict der geöffneten Datei, für die Erhaltungsschicht
    notes: list[str] = field(default_factory=list)
    extra_files: dict[str, str] = field(default_factory=dict)  # Zip-Eintrag -> lokale Datei (Kneeboards ...)
    removed_files: set[str] = field(default_factory=set)  # Zip-Einträge des Originals, die wegfallen sollen


SESSIONS: dict[str, Session] = {}


def new_session(m: dcs.Mission, path: str | None, original: dict | None = None, dirty: bool = False) -> str:
    mid = uuid.uuid4().hex[:8]
    SESSIONS[mid] = Session(m, path, dirty=dirty, original=original)
    return mid


def session(mission_id: str) -> Session:
    try:
        return SESSIONS[mission_id]
    except KeyError:
        raise ValueError(f"Keine offene Session '{mission_id}'. list_sessions zeigt alle.") from None


def mission(mission_id: str) -> dcs.Mission:
    return session(mission_id).mission


def touch(mission_id: str) -> dcs.Mission:
    s = session(mission_id)
    s.dirty = True
    return s.mission


# --------------------------------------------------------------------------- #
# Terrains und Typen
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
    aliases = {"sinai": "sinaimap", "marianas": "marianaislands", "channel": "thechannel",
               "persian": "persiangulf", "gulf": "persiangulf", "germany": "germanycoldwar",
               "germanycw": "germanycoldwar", "falkland": "falklands", "normandy2": "normandy"}
    if key in aliases and aliases[key] in classes:
        return classes[aliases[key]]
    raise ValueError(f"Unbekanntes Terrain '{name}'. Bekannt: {sorted(c.__name__ for c in classes.values())}")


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


def unit_type(category: str, type_id: str):
    try:
        table = unit_maps()[category]
    except KeyError:
        raise ValueError(f"Kategorie '{category}' unbekannt: plane, helicopter, vehicle, ship, static") from None
    if type_id in table:
        return table[type_id]
    low = type_id.lower()
    for k, v in table.items():
        if k.lower() == low or getattr(v, "name", "").lower() == low:
            return v
    near = [k for k in table if low in k.lower()][:10]
    raise ValueError(f"Unbekannter {category}-Typ '{type_id}'. Ähnlich: {near or 'keine'} (list_unit_types)")


def any_unit_type(type_id: str):
    for cat in ("plane", "helicopter", "vehicle", "ship", "static"):
        table = unit_maps()[cat]
        if type_id in table:
            return cat, table[type_id]
    raise ValueError(f"Typ '{type_id}' ist in keiner Kategorie bekannt.")


def main_task(name: str):
    cls = getattr(dcs.task, name, None)
    if not (inspect.isclass(cls) and issubclass(cls, dcs.task.MainTask)):
        names = [n for n, o in vars(dcs.task).items()
                 if inspect.isclass(o) and issubclass(o, dcs.task.MainTask) and o is not dcs.task.MainTask]
        raise ValueError(f"Unbekannter Haupttask '{name}'. Möglich: {names}")
    return cls


# --------------------------------------------------------------------------- #
# Positionen
# --------------------------------------------------------------------------- #
def to_point(m_or_terrain, pos: dict | list | tuple) -> mapping.Point:
    terrain = m_or_terrain.terrain if isinstance(m_or_terrain, dcs.Mission) else m_or_terrain
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        pos = {"lat": pos[0], "lon": pos[1]}
    if not isinstance(pos, dict):
        raise ValueError('Position als {"lat":..,"lon":..} oder {"x":..,"y":..} angeben.')
    if "lat_lon" in pos:
        pos = pos["lat_lon"]
    lat = pos.get("lat", pos.get("latitude"))
    lon = pos.get("lon", pos.get("lng", pos.get("longitude")))
    if lat is not None and lon is not None:
        return mapping.Point.from_latlng(mapping.LatLng(float(lat), float(lon)), terrain)
    if "x" in pos and "y" in pos:
        return mapping.Point(float(pos["x"]), float(pos["y"]), terrain)
    raise ValueError(f"Position {pos} hat weder lat/lon noch x/y.")


def point_out(p: mapping.Point) -> dict[str, float]:
    ll = p.latlng()
    return {"lat": round(ll.lat, 6), "lon": round(ll.lng, 6), "x": round(p.x, 1), "y": round(p.y, 1)}


def heading_deg(a: mapping.Point, b: mapping.Point) -> float:
    return (math.degrees(math.atan2(b.y - a.y, b.x - a.x)) + 360) % 360


def offset(p: mapping.Point, heading: float, distance_m: float) -> mapping.Point:
    return p.point_from_heading(heading, distance_m)


# --------------------------------------------------------------------------- #
# Gruppen und Einheiten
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
    raise ValueError(f"Gruppe '{name}' nicht gefunden." + (f" Meintest du {hits[:8]}?" if hits else ""))


def find_unit(m: dcs.Mission, name: str):
    for side, country, cat, g in iter_groups(m):
        for u in g.units:
            if str(u.name) == name:
                return side, country, cat, g, u
    raise ValueError(f"Einheit '{name}' nicht gefunden.")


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
        raise ValueError(f"Land '{name}' ist in keiner Koalition dieser Mission (set_country_coalition).")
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
# JSON-sichere Ausgabe und Lua-Pfade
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
        raise ValueError("Leerer Pfad.")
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
                hint = " (DCS-Lua-Tabellen beginnen bei 1)" if p == 0 else ""
                keys = list(cur.keys())[:20]
                raise ValueError(f"Pfad '{here}': Schlüssel {p!r} fehlt{hint}. Vorhanden: {keys}")
        elif isinstance(cur, list):
            if not isinstance(p, int) or not 1 <= p <= len(cur):
                raise ValueError(f"Pfad '{here}': Index {p!r} außerhalb 1..{len(cur)}")
            cur = cur[p - 1]
        else:
            raise ValueError(f"Pfad '{here}': {type(cur).__name__} hat keine Unterelemente.")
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
        raise ValueError("Ziel ist keine Tabelle.")


def lua_keys(v: Any) -> Any:
    """JSON-Werte zurück in Lua-Form: numerische String-Schlüssel werden ints."""
    if isinstance(v, dict):
        return {(int(k) if isinstance(k, str) and k.lstrip("-").isdigit() else k): lua_keys(x) for k, x in v.items()}
    if isinstance(v, list):
        return {i + 1: lua_keys(x) for i, x in enumerate(v)}
    return v


# --------------------------------------------------------------------------- #
# Datei-Roundtrip: Roh-Dicts lesen/schreiben
# --------------------------------------------------------------------------- #
def read_miz_tables(path: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    with zipfile.ZipFile(path) as z:
        for name in ("mission", "options", "warehouses"):
            if name in z.namelist():
                out[name] = lua.loads(z.read(name).decode("utf-8"))[name]
    return out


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
    """Mission in eine Temp-Datei speichern, Roh-Tabellen ändern lassen, neu laden."""
    s = session(mission_id)
    fd, tmp = tempfile.mkstemp(suffix=".miz")
    os.close(fd)
    try:
        s.mission.save(tmp)
        tables = read_miz_tables(tmp)
        result = mutate(tables)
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
# Erhaltungsschicht: Schlüssel, die pydcs nicht kennt, beim Speichern zurücksetzen
# --------------------------------------------------------------------------- #
_ID_KEYS = ("unitId", "groupId", "zoneId", "linkUnit", "airdromeId", "id")


def _identity(d: Any) -> tuple | None:
    if isinstance(d, dict):
        for k in _ID_KEYS:
            if k in d and isinstance(d[k], (int, str)):
                return (k, d[k], d.get("name"))
    return None


def restore_missing(orig: Any, new: Any, path: str = "", report: list | None = None) -> list:
    """Fehlende Schlüssel aus `orig` in `new` einsetzen. Listen/Index-Tabellen werden über IDs zugeordnet."""
    report = [] if report is None else report
    if not (isinstance(orig, dict) and isinstance(new, dict)):
        return report
    seq_orig = all(isinstance(k, int) for k in orig) and orig
    seq_new = all(isinstance(k, int) for k in new) and new
    if seq_orig and seq_new:
        ids_new = {_identity(v): k for k, v in new.items() if _identity(v)}
        if ids_new:
            for v in orig.values():
                ident = _identity(v)
                if ident in ids_new:
                    restore_missing(v, new[ids_new[ident]], f"{path}[{ident[1]}]", report)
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
