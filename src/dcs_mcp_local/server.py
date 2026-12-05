"""Minimaler, eigener DCS-MCP-Server: Offline-Bearbeitung von .miz-Dateien.

Architektur (gleiches Grundprinzip wie das kommerzielle dcs-mcp):
  Claude  --stdio/JSON-RPC-->  MCPServer (früher FastMCP)  -->  Session-Store (in-memory)
                                                 -->  pydcs (liest/schreibt .miz)
Nichts wird auf die Platte geschrieben, bevor save_miz aufgerufen wird.
"""

from __future__ import annotations

import math
import os
import tempfile
import uuid
from dataclasses import dataclass
from typing import Any

import dcs
from dcs import mapping, task
from dcs.terrain.terrain import Terrain
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("dcs-mcp-local")


# --------------------------------------------------------------------------- #
# Session-Store
# --------------------------------------------------------------------------- #
@dataclass
class Session:
    mission: dcs.Mission
    source_path: str | None
    dirty: bool = False


SESSIONS: dict[str, Session] = {}


def _session(mission_id: str) -> Session:
    try:
        return SESSIONS[mission_id]
    except KeyError:
        raise ValueError(f"Keine offene Session '{mission_id}'. list_sessions zeigt alle.") from None


# --------------------------------------------------------------------------- #
# Hilfsfunktionen: Terrains, Typen, Koordinaten
# --------------------------------------------------------------------------- #
def _terrain_classes() -> dict[str, type[Terrain]]:
    out: dict[str, type[Terrain]] = {}
    for name in dir(dcs.terrain):
        obj = getattr(dcs.terrain, name)
        if isinstance(obj, type) and issubclass(obj, Terrain) and obj is not Terrain:
            out[name.lower()] = obj
    return out


def _unit_maps() -> dict[str, dict[str, Any]]:
    return {
        "plane": dcs.planes.plane_map,
        "helicopter": dcs.helicopters.helicopter_map,
        "vehicle": dcs.vehicles.vehicle_map,
        "ship": dcs.ships.ship_map,
    }


def _unit_type(category: str, type_id: str):
    table = _unit_maps()[category]
    if type_id in table:
        return table[type_id]
    lowered = {k.lower(): v for k, v in table.items()}
    if type_id.lower() in lowered:
        return lowered[type_id.lower()]
    raise ValueError(f"Unbekannter {category}-Typ '{type_id}'. list_unit_types hilft.")


def _point(m: dcs.Mission, lat: float, lon: float) -> mapping.Point:
    return mapping.Point.from_latlng(mapping.LatLng(lat, lon), m.terrain)


def _latlon(p: mapping.Point) -> dict[str, float]:
    ll = p.latlng()
    return {"lat": round(ll.lat, 6), "lon": round(ll.lng, 6)}


def _country(m: dcs.Mission, name: str):
    c = m.country(name)
    if c is None:
        raise ValueError(f"Land '{name}' ist in keiner Koalition dieser Mission.")
    return c


def _iter_groups(m: dcs.Mission):
    for side, coal in m.coalition.items():
        for country in coal.countries.values():
            for cat, groups in (
                ("plane", country.plane_group),
                ("helicopter", country.helicopter_group),
                ("vehicle", country.vehicle_group),
                ("ship", country.ship_group),
                ("static", country.static_group),
            ):
                for g in groups:
                    yield side, country, cat, g


def _group_info(side: str, country, cat: str, g) -> dict[str, Any]:
    return {
        "name": str(g.name),
        "id": g.id,
        "coalition": side,
        "country": country.name,
        "category": cat,
        "units": [{"name": str(u.name), "type": u.type, **_latlon(u.position)} for u in g.units],
    }


# --------------------------------------------------------------------------- #
# Session-Tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_theaters() -> list[str]:
    """Alle Terrains, die die installierte pydcs-Version kennt."""
    return sorted(cls.__name__ for cls in _terrain_classes().values())


@mcp.tool()
def new_miz(terrain: str) -> dict[str, Any]:
    """Neue leere Mission auf einem Terrain anlegen (z. B. 'Caucasus', 'Syria')."""
    classes = _terrain_classes()
    cls = classes.get(terrain.lower())
    if cls is None:
        raise ValueError(f"Unbekanntes Terrain '{terrain}'. Bekannt: {sorted(classes)}")
    mid = uuid.uuid4().hex[:8]
    SESSIONS[mid] = Session(dcs.Mission(cls()), None, dirty=True)
    return {"mission_id": mid, "theater": cls.__name__}


@mcp.tool()
def open_miz(path: str) -> dict[str, Any]:
    """Eine bestehende .miz-Datei in eine neue Session laden."""
    m = dcs.Mission()
    m.load_file(path)
    mid = uuid.uuid4().hex[:8]
    SESSIONS[mid] = Session(m, os.path.abspath(path))
    return {"mission_id": mid, "theater": m.terrain.name, **summarize_mission(mid)}


@mcp.tool()
def save_miz(mission_id: str, path: str | None = None) -> dict[str, Any]:
    """Session als .miz speichern (atomar: erst Temp-Datei, dann umbenennen)."""
    s = _session(mission_id)
    target = os.path.abspath(path or s.source_path or "")
    if not target or not target.lower().endswith(".miz"):
        raise ValueError("Bitte einen Zielpfad mit Endung .miz angeben.")
    fd, tmp = tempfile.mkstemp(suffix=".miz", dir=os.path.dirname(target))
    os.close(fd)
    try:
        s.mission.save(tmp)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    s.source_path, s.dirty = target, False
    return {"saved": target}


@mcp.tool()
def close_miz(mission_id: str) -> dict[str, str]:
    """Session verwerfen. Ungespeicherte Änderungen gehen verloren."""
    _session(mission_id)
    del SESSIONS[mission_id]
    return {"closed": mission_id}


@mcp.tool()
def list_sessions() -> list[dict[str, Any]]:
    """Alle offenen Sessions."""
    return [
        {"mission_id": k, "theater": s.mission.terrain.name, "path": s.source_path, "dirty": s.dirty}
        for k, s in SESSIONS.items()
    ]


# --------------------------------------------------------------------------- #
# Lese-Tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def summarize_mission(mission_id: str) -> dict[str, Any]:
    """Überblick: Terrain, Startzeit, Gruppen pro Koalition/Kategorie."""
    m = _session(mission_id).mission
    counts: dict[str, dict[str, int]] = {}
    for side, _c, cat, _g in _iter_groups(m):
        counts.setdefault(side, {}).setdefault(cat, 0)
        counts[side][cat] += 1
    return {
        "theater": m.terrain.name,
        "start_time": m.start_time.isoformat(),
        "groups": counts,
        "triggers": len(m.triggerrules.triggers),
    }


@mcp.tool()
def list_groups(mission_id: str, coalition: str | None = None) -> list[dict[str, Any]]:
    """Alle Gruppen mit Einheiten und Positionen (lat/lon). Optional nach Koalition filtern."""
    m = _session(mission_id).mission
    return [
        _group_info(side, c, cat, g)
        for side, c, cat, g in _iter_groups(m)
        if coalition is None or side == coalition
    ]


@mcp.tool()
def list_unit_types(category: str, contains: str | None = None) -> list[str]:
    """Bekannte Typ-IDs einer Kategorie (plane, helicopter, vehicle, ship)."""
    ids = sorted(_unit_maps()[category])
    return [i for i in ids if not contains or contains.lower() in i.lower()]


@mcp.tool()
def list_airfields(mission_id: str) -> list[dict[str, Any]]:
    """Flugplätze des Terrains der Mission."""
    m = _session(mission_id).mission
    return [
        {"id": a.id, "name": a.name, **_latlon(a.position), "coalition": a.coalition}
        for a in m.terrain.airport_list()
    ]


# --------------------------------------------------------------------------- #
# Schreib-Tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def add_vehicle_group(
    mission_id: str,
    country: str,
    name: str,
    unit_type: str,
    lat: float,
    lon: float,
    heading: float = 0,
    group_size: int = 1,
) -> dict[str, Any]:
    """Bodengruppe platzieren, z. B. unit_type='M-1 Abrams' oder 'SA-11 Buk LN 9A310M1'."""
    s = _session(mission_id)
    m = s.mission
    g = m.vehicle_group(
        _country(m, country), name, _unit_type("vehicle", unit_type),
        _point(m, lat, lon), heading=heading, group_size=group_size,
    )
    s.dirty = True
    return _group_info("?", _country(m, country), "vehicle", g)


@mcp.tool()
def add_flight(
    mission_id: str,
    country: str,
    name: str,
    aircraft_type: str,
    main_task: str = "CAP",
    group_size: int = 2,
    airfield: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    altitude_m: int = 6000,
    speed_kmh: int = 800,
    client: bool = False,
) -> dict[str, Any]:
    """Flugzeuggruppe anlegen: mit airfield = Kaltstart auf dem Platz, sonst Luftstart bei lat/lon.

    main_task ist ein pydcs-Task-Klassenname: CAP, CAS, SEAD, GroundAttack, AWACS, Refueling,
    Escort, FighterSweep, Intercept, PinpointStrike, AntishipStrike, Reconnaissance, Transport ...
    """
    s = _session(mission_id)
    m = s.mission
    task_cls = getattr(task, main_task, None)
    if task_cls is None:
        raise ValueError(f"Unbekannter Haupttask '{main_task}'.")
    ctry = _country(m, country)
    actype = _unit_type("plane", aircraft_type)
    if airfield:
        ap = next((a for a in m.terrain.airport_list() if a.name.lower() == airfield.lower()), None)
        if ap is None:
            raise ValueError(f"Flugplatz '{airfield}' nicht gefunden (list_airfields).")
        g = m.flight_group_from_airport(
            ctry, name, actype, ap, maintask=task_cls,
            start_type=dcs.mission.StartType.Cold, group_size=group_size,
        )
    else:
        if lat is None or lon is None:
            raise ValueError("Entweder airfield oder lat/lon angeben.")
        g = m.flight_group_inflight(
            ctry, name, actype, _point(m, lat, lon), altitude_m,
            speed=speed_kmh, maintask=task_cls, group_size=group_size,
        )
    if client:
        for u in g.units:
            u.set_client()
    s.dirty = True
    return _group_info("?", ctry, "plane", g)


@mcp.tool()
def add_waypoint(
    mission_id: str, group_name: str, lat: float, lon: float,
    altitude_m: int = 6000, speed_kmh: int = 800,
) -> dict[str, Any]:
    """Wegpunkt an eine Flug- oder Bodengruppe anhängen."""
    s = _session(mission_id)
    m = s.mission
    for _side, _c, cat, g in _iter_groups(m):
        if str(g.name) == group_name:
            p = _point(m, lat, lon)
            if cat in ("plane", "helicopter"):
                g.add_waypoint(p, altitude_m, speed_kmh)
            elif cat == "vehicle":
                g.add_waypoint(p, speed=speed_kmh)
            else:
                raise ValueError(f"Kategorie {cat} unterstützt keine Wegpunkte.")
            s.dirty = True
            return {"group": group_name, "waypoints": len(g.points)}
    raise ValueError(f"Gruppe '{group_name}' nicht gefunden.")


@mcp.tool()
def delete_group(mission_id: str, group_name: str) -> dict[str, str]:
    """Gruppe entfernen."""
    s = _session(mission_id)
    for _side, country, cat, g in _iter_groups(s.mission):
        if str(g.name) == group_name:
            getattr(country, f"{cat}_group").remove(g)
            s.dirty = True
            return {"deleted": group_name}
    raise ValueError(f"Gruppe '{group_name}' nicht gefunden.")


@mcp.tool()
def set_briefing(mission_id: str, description: str, blue_task: str = "", red_task: str = "") -> str:
    """Briefing-Texte setzen."""
    s = _session(mission_id)
    s.mission.set_description_text(description)
    s.mission.set_description_bluetask_text(blue_task)
    s.mission.set_description_redtask_text(red_task)
    s.dirty = True
    return "ok"


# --------------------------------------------------------------------------- #
# Geometrie (rein rechnerisch, braucht keine Session)
# --------------------------------------------------------------------------- #
@mcp.tool()
def bearing_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> dict[str, float]:
    """Großkreis-Kurs (°true) und Distanz (km / NM) zwischen zwei Punkten."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    km = 2 * r * math.asin(math.sqrt(a))
    brg = math.degrees(math.atan2(math.sin(dl) * math.cos(p2),
                                  math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)))
    return {"bearing_deg": round((brg + 360) % 360, 1), "km": round(km, 2), "nm": round(km / 1.852, 2)}


def main() -> None:
    mcp.run()  # Standard-Transport: stdio


if __name__ == "__main__":
    main()
