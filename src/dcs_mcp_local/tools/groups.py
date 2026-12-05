"""Gruppen und Einheiten anlegen, ändern, klonen, verschieben, löschen."""

from __future__ import annotations

import copy
from typing import Any

import dcs
from dcs import unit as dunit
from dcs.unitgroup import VehicleGroup

from .. import ed_data
from ..core import (country, find_group, find_unit, group_dict, mcp, mission, side_of_country, to_point, touch,
                    unique_group_name, unit_type)

_FORMATIONS = {f.name.lower(): f for f in VehicleGroup.Formation}
_SKILLS = {s.value.lower(): s for s in dunit.Skill}


def skill(name: str | None):
    if name is None:
        return None
    try:
        return _SKILLS[name.lower()]
    except KeyError:
        raise ValueError(f"Skill '{name}' unbekannt: {[s.value for s in dunit.Skill]}") from None


def _info(m, g) -> dict[str, Any]:
    s, c, cat, gg = find_group(m, str(g.name))
    return group_dict(s, c, cat, gg)


@mcp.tool()
def add_vehicle_group(mission_id: str, country_name: str, unit_type_id: str, position: dict,
                      group_name: str | None = None, group_size: int = 1, heading_deg: float = 0,
                      formation: str = "line", skill_level: str | None = None,
                      late_activation: bool = False, hidden: bool = False) -> dict[str, Any]:
    """Bodengruppe platzieren. formation: line, star, rectangle, scattered, vee.

    unit_type_id wie list_unit_types('vehicle') sie liefert, z. B. 'M-1 Abrams', 'T-72B', 'Ural-375'.
    """
    m = touch(mission_id)
    name = unique_group_name(m, group_name or unit_type_id)
    g = m.vehicle_group(country(m, country_name), name, unit_type("vehicle", unit_type_id), to_point(m, position),
                        heading=heading_deg, group_size=group_size,
                        formation=_FORMATIONS.get(formation.lower(), VehicleGroup.Formation.Line))
    if skill_level:
        g.set_skill(skill(skill_level))
    g.late_activation, g.hidden = late_activation, hidden
    return _info(m, g)


@mcp.tool()
def add_ship_group(mission_id: str, country_name: str, unit_type_id: str, position: dict,
                   group_name: str | None = None, group_size: int = 1, heading_deg: float = 0,
                   skill_level: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Schiffsgruppe platzieren, z. B. 'CVN_71', 'PERRY', 'MOSCOW'. Position muss auf Wasser liegen."""
    m = touch(mission_id)
    name = unique_group_name(m, group_name or unit_type_id)
    g = m.ship_group(country(m, country_name), name, unit_type("ship", unit_type_id), to_point(m, position),
                     heading=heading_deg, group_size=group_size)
    if skill_level:
        g.set_skill(skill(skill_level))
    g.late_activation = late_activation
    return _info(m, g)


@mcp.tool()
def add_static(mission_id: str, country_name: str, unit_type_id: str, position: dict,
               name: str | None = None, heading_deg: float = 0, dead: bool = False,
               hidden: bool = False) -> dict[str, Any]:
    """Statisches Objekt platzieren (Gebäude, Fahrzeug-Attrappe, Flugzeug am Boden, Fracht ...).

    Auch Flugzeug-, Hubschrauber-, Fahrzeug- und Schiffstypen gehen als Static.
    """
    m = touch(mission_id)
    t = None
    for cat in ("static", "vehicle", "plane", "helicopter", "ship"):
        try:
            t = unit_type(cat, unit_type_id)
            break
        except ValueError:
            continue
    if t is None:
        raise ValueError(f"Typ '{unit_type_id}' unbekannt (list_unit_types static).")
    gname = unique_group_name(m, name or unit_type_id)
    g = m.static_group(country(m, country_name), gname, t, to_point(m, position), heading=heading_deg,
                       hidden=hidden, dead=dead)
    return _info(m, g)


@mcp.tool()
def add_unit_to_group(mission_id: str, group_name: str, unit_type_id: str | None = None,
                      position: dict | None = None, heading_deg: float | None = None,
                      unit_name: str | None = None) -> dict[str, Any]:
    """Einheit an eine bestehende Boden-, Schiffs- oder Fluggruppe anhängen.

    Ohne Typ wird der Typ der ersten Einheit genommen, ohne Position 30 m neben der letzten Einheit.
    """
    m = touch(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    last = g.units[-1]
    tid = unit_type_id or last.type
    pos = to_point(m, position) if position else last.position.point_from_heading((last.heading + 90) % 360, 30)
    uname = unit_name or f"{g.name}-{len(g.units) + 1}"
    if cat == "vehicle":
        u = m.vehicle(uname, unit_type("vehicle", tid))
    elif cat == "ship":
        u = m.ship(uname, unit_type("ship", tid))
    elif cat == "plane":
        u = m.plane(uname, unit_type("plane", tid), c)
    elif cat == "helicopter":
        u = m.helicopter(uname, unit_type("helicopter", tid), c)
    else:
        raise ValueError("Statics haben genau eine Einheit; add_static für ein weiteres Objekt.")
    u.position = pos
    u.heading = last.heading if heading_deg is None else heading_deg
    if cat in ("plane", "helicopter"):
        u.alt, u.alt_type, u.speed = last.alt, last.alt_type, last.speed
        u.skill = last.skill
        if getattr(last, "parking", None) is not None and g.points and getattr(g.points[0], "airdrome_id", None):
            ap = m.terrain.airport_by_id(g.points[0].airdrome_id)
            slot = ap.free_parking_slot(u.unit_type) if ap else None
            if slot is None:
                raise ValueError("Kein freier Parkplatz mehr für eine weitere Einheit.")
            u.set_parking(slot)
    else:
        u.skill = last.skill
    g.add_unit(u)
    return _info(m, g)


def _shift_group(m, g, dx: float, dy: float) -> None:
    for u in g.units:
        u.position = dcs.mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
    for p in getattr(g, "points", []):
        p.position = dcs.mapping.Point(p.position.x + dx, p.position.y + dy, m.terrain)


@mcp.tool()
def move_group(mission_id: str, group_name: str, position: dict | None = None,
               dx_m: float = 0, dy_m: float = 0, move_route: bool = True) -> dict[str, Any]:
    """Gruppe verschieben: entweder an position (erste Einheit landet dort) oder um dx/dy Meter (x = Nord).

    move_route: Wegpunkte mitverschieben (sonst nur Einheiten und Wegpunkt 0).
    """
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if position:
        tgt = to_point(m, position)
        dx, dy = tgt.x - g.units[0].position.x, tgt.y - g.units[0].position.y
    else:
        dx, dy = dx_m, dy_m
    if not move_route:
        for u in g.units:
            u.position = dcs.mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
        if g.points:
            p = g.points[0]
            p.position = dcs.mapping.Point(p.position.x + dx, p.position.y + dy, m.terrain)
    else:
        _shift_group(m, g, dx, dy)
    if cat in ("plane", "helicopter"):
        for u in g.units:
            u.parking = u.parking_id = None
    return _info(m, g)


@mcp.tool()
def clone_group(mission_id: str, group_name: str, new_name: str | None = None, position: dict | None = None,
                dx_m: float = 500, dy_m: float = 0, country_name: str | None = None) -> dict[str, Any]:
    """Gruppe kopieren (mit Route, Tasks, Loadout). Standard: 500 m nördlich der Vorlage.

    Flüge, die auf einem Flugplatz stehen, bekommen freie Parkplätze am selben Platz statt eines Versatzes.
    """
    m = touch(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    target_country = country(m, country_name) if country_name else c
    ng = copy.deepcopy(g)
    ng.id = m.next_group_id()
    ng.name = unique_group_name(m, new_name or str(g.name))
    for i, u in enumerate(ng.units):
        u.id = m.next_unit_id()
        u.name = f"{ng.name}-{i + 1}" if len(ng.units) > 1 else str(ng.name)
    ground_start = cat in ("plane", "helicopter") and any(getattr(u, "parking", None) is not None for u in ng.units)
    if ground_start:
        ap = m.terrain.airport_by_id(ng.points[0].airdrome_id)
        for u in ng.units:
            slot = ap.free_parking_slot(u.unit_type) if ap else None
            if slot is None:
                raise ValueError("Nicht genug freie Parkplätze für den Klon; gib eine position für einen Luftstart an.")
            u.set_parking(slot)
    else:
        if position:
            tgt = to_point(m, position)
            dx, dy = tgt.x - g.units[0].position.x, tgt.y - g.units[0].position.y
        else:
            dx, dy = dx_m, dy_m
        _shift_group(m, ng, dx, dy)
    getattr(target_country, f"add_{cat}_group" if cat != "static" else "add_static_group")(ng)
    return _info(m, ng)


@mcp.tool()
def delete_group(mission_id: str, group_name: str) -> dict[str, Any]:
    """Gruppe löschen. Gibt Parkplätze frei; Trigger-/Task-Verweise darauf meldet validate."""
    m = touch(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    if cat == "plane":
        m.remove_plane_group(g) if g in c.plane_group else None
    getattr(c, f"{cat}_group").remove(g) if g in getattr(c, f"{cat}_group") else None
    for u in g.units:
        if getattr(u, "parking", None) is not None and g.points and getattr(g.points[0], "airdrome_id", None):
            ap = m.terrain.airport_by_id(g.points[0].airdrome_id)
            if ap:
                ap.clear_parking_slot(u.parking)
    return {"deleted": group_name, "category": cat, "units": len(g.units)}


@mcp.tool()
def modify_group(mission_id: str, group_name: str, new_name: str | None = None,
                 late_activation: bool | None = None, uncontrolled: bool | None = None,
                 hidden: bool | None = None, hidden_on_planner: bool | None = None,
                 hidden_on_mfd: bool | None = None, skill_level: str | None = None,
                 frequency_mhz: float | None = None, modulation: str | None = None,
                 visible_before_start: bool | None = None, spawn_probability: float | None = None,
                 start_time_s: int | None = None) -> dict[str, Any]:
    """Gruppen-Eigenschaften ändern. Nur übergebene Felder werden geändert.

    uncontrolled gilt für Flugzeuge (stehen kalt, bis ein Trigger sie startet).
    modulation: 'AM' oder 'FM'.
    """
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if new_name:
        g.name = unique_group_name(m, new_name)
    for attr, val in (("late_activation", late_activation), ("hidden", hidden),
                      ("hidden_on_planner", hidden_on_planner), ("hidden_on_mfd", hidden_on_mfd),
                      ("visible", visible_before_start), ("spawn_probability", spawn_probability),
                      ("start_time", start_time_s)):
        if val is not None:
            setattr(g, attr, val)
    if uncontrolled is not None:
        if cat not in ("plane", "helicopter"):
            raise ValueError("uncontrolled gibt es nur für Flugzeuge/Hubschrauber.")
        g.uncontrolled = uncontrolled
    if skill_level:
        g.set_skill(skill(skill_level))
    if frequency_mhz is not None:
        if cat in ("plane", "helicopter"):
            g.set_frequency(frequency_mhz)
        elif cat == "ship":
            g.set_frequency(int(frequency_mhz * 1e6))
        else:
            g.frequency, g.communication = frequency_mhz, True
    if modulation:
        g.modulation = 0 if modulation.upper() == "AM" else 1
    return _info(m, g)


@mcp.tool()
def modify_unit(mission_id: str, unit_name: str, new_name: str | None = None, position: dict | None = None,
                heading_deg: float | None = None, skill_level: str | None = None, unit_type_id: str | None = None,
                altitude_m: float | None = None, onboard_num: str | None = None, fuel_kg: float | None = None,
                chaff: int | None = None, flare: int | None = None, gun_percent: int | None = None,
                player_can_drive: bool | None = None) -> dict[str, Any]:
    """Einzelne Einheit ändern. skill_level 'Client' oder 'Player' macht ein Flugzeug spielbar."""
    m = touch(mission_id)
    _s, _c, cat, g, u = find_unit(m, unit_name)
    if new_name:
        u.name = new_name
    if position:
        u.position = to_point(m, position)
        if g.units[0] is u and getattr(g, "points", None):
            g.points[0].position = copy.copy(u.position)
    if heading_deg is not None:
        u.heading = heading_deg
    if skill_level:
        sk = skill(skill_level)
        if cat in ("plane", "helicopter") and sk in (dunit.Skill.Client, dunit.Skill.Player):
            u.set_client() if sk == dunit.Skill.Client else u.set_player()
        else:
            u.skill = sk
    if unit_type_id:
        u.type = unit_type(cat, unit_type_id).id if cat != "static" else unit_type_id
    if altitude_m is not None and cat in ("plane", "helicopter"):
        u.alt = altitude_m
    for attr, val in (("onboard_num", onboard_num), ("fuel", fuel_kg), ("chaff", chaff), ("flare", flare),
                      ("gun", gun_percent), ("player_can_drive", player_can_drive)):
        if val is not None:
            setattr(u, attr, val)
    from ..core import unit_dict
    return unit_dict(u, cat)


@mcp.tool()
def set_group_callsign(mission_id: str, group_name: str, callsign: str | int, flight_number: int = 1) -> dict:
    """Callsign einer Fluggruppe setzen: westlich als Name ('Enfield', 'Texaco' ...) oder östlich als Zahl."""
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if cat not in ("plane", "helicopter"):
        raise ValueError("Callsigns gibt es nur für Flugzeuge/Hubschrauber.")
    for i, u in enumerate(g.units, 1):
        if isinstance(callsign, int) or str(callsign).isdigit():
            u.callsign = int(callsign) * 100 + i if int(callsign) < 1000 else int(callsign) + i - 1
            u.callsign_dict = None
        else:
            names = list(getattr(u.unit_type, "callnames", {}).get("USA", []) or [])
            idx = next((k + 1 for k, n in enumerate(names) if n.lower() == str(callsign).lower()), None)
            if idx is None:
                from dcs import countries
                pool = sorted({n for c in vars(countries).values() if hasattr(c, "callsign")
                               for v in c.callsign.values() for n in v})
                low = [n.lower() for n in pool]
                if str(callsign).lower() not in low:
                    raise ValueError(f"Callsign '{callsign}' unbekannt. Beispiele: {pool[:40]}")
                idx = 1
            u.callsign_dict = {1: idx, 2: flight_number, 3: i, "name": f"{str(callsign).capitalize()}{flight_number}{i}"}
    return {"group": group_name, "callsigns": [u.callsign_as_str() for u in g.units]}


@mcp.tool()
def list_liveries(unit_type_id: str, country_name: str | None = None) -> list[dict[str, str]]:
    """Lackierungen eines Flugzeug-/Fahrzeugtyps aus deiner DCS-Installation und Saved Games."""
    from dcs.liveries.liverycache import LiveryCache
    for cat in ("plane", "helicopter", "vehicle", "ship"):
        try:
            t = unit_type(cat, unit_type_id)
            break
        except ValueError:
            t = None
    if t is None:
        raise ValueError(f"Typ '{unit_type_id}' unbekannt.")
    lid = getattr(t, "livery_name", None) or t.id
    out = []
    for lv in sorted(LiveryCache.for_unit(lid)):
        if country_name and not lv.valid_for_country(country_name):
            continue
        out.append({"id": lv.id, "name": lv.name, "countries": ",".join(lv.countries or []) or "alle"})
    return out


@mcp.tool()
def set_livery(mission_id: str, group_name: str, livery_id: str, unit_name: str | None = None) -> dict[str, Any]:
    """Lackierung (ID aus list_liveries) für alle Einheiten einer Gruppe oder eine Einheit setzen."""
    m = touch(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    targets = [u for u in g.units if unit_name is None or str(u.name) == unit_name]
    for u in targets:
        u.livery_id = livery_id
    return {"group": group_name, "units": [str(u.name) for u in targets], "livery": livery_id}


@mcp.tool()
def make_troop_transport(mission_id: str, group_name: str, transportable: bool = True) -> dict[str, Any]:
    """Infanterie-/Bodengruppe als 'transportierbar' markieren, damit Hubschrauber sie per
    Embarking-Task aufnehmen können (Mission-Editor-Häkchen 'Transportable')."""
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if cat != "vehicle":
        raise ValueError("Nur Bodengruppen können transportiert werden.")
    for u in g.units:
        u.transportable = {"randomTransportable": False} if transportable else None
    return {"group": group_name, "transportable": transportable}


@mcp.tool()
def list_templates(contains: str | None = None) -> list[dict[str, Any]]:
    """Gruppenvorlagen des Mission Editors (SAM-Batterien, Flak, Radarstellungen ...) aus deiner Installation."""
    out = []
    for name, t in sorted(ed_data.me_templates().items()):
        if contains and contains.lower() not in name.lower():
            continue
        units = t.get("units") or []
        out.append({"name": name, "type": t.get("type"), "units": len(units),
                    "unit_types": sorted({u.get("name") for u in units})})
    return out


@mcp.tool()
def add_template_group(mission_id: str, template_name: str, country_name: str, position: dict,
                       heading_deg: float = 0, group_name: str | None = None,
                       skill_level: str | None = None) -> dict[str, Any]:
    """Gruppe aus einer Mission-Editor-Vorlage (list_templates) platzieren, gedreht um heading_deg."""
    from .sites import place_template
    m = touch(mission_id)
    g = place_template(m, template_name, country(m, country_name), to_point(m, position), heading_deg,
                       group_name or template_name, skill(skill_level) if skill_level else None)
    return _info(m, g)


@mcp.tool()
def set_country_coalition(mission_id: str, country_name: str, coalition: str) -> dict[str, Any]:
    """Land einer Seite zuordnen (blue, red, neutrals). Gruppen des Landes wandern mit."""
    m = touch(mission_id)
    side = {"neutral": "neutrals"}.get(coalition.lower(), coalition.lower())
    if side not in m.coalition:
        raise ValueError(f"Seite '{coalition}' unbekannt: {list(m.coalition)}")
    current = side_of_country(m, country_name)
    if current is None:
        from dcs import countries
        cls = next((c for c in vars(countries).values() if isinstance(c, type) and getattr(c, "name", "").lower()
                    == country_name.lower()), None)
        if cls is None:
            raise ValueError(f"Land '{country_name}' unbekannt.")
        m.coalition[side].add_country(cls())
    elif current != side:
        c = country(m, country_name)
        del m.coalition[current].countries[c.name]
        m.coalition[side].add_country(c)
    return {"country": country_name, "coalition": side}
