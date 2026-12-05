"""Luftverteidigungs-Stellungen aus Mission-Editor-Vorlagen, Frühwarnradar, FARP."""

from __future__ import annotations

import math
from typing import Any

import dcs
from dcs import unitgroup
from dcs.point import PointAction

from .. import ed_data
from ..core import country, find_group, group_dict, mcp, to_point, touch, unique_group_name, unit_type
from .groups import skill

SITE_TEMPLATES = {
    "sa2": "SA-2 SAM Battery", "sa3": "SA-3 SAM Battery", "sa5": "SA-5 SAM Battery",
    "sa6": "SA-6 SAM Battery", "sa10": "SA-10 SAM Battery", "sa11": "SA-11 SAM Battery",
    "hawk": "Hawk SAM Battery", "patriot": "Patriot site", "nasams": "NASAMS Bty USA",
    "rapier": "Rapier SAM Battery UK",
}


def place_template(m, template_name: str, ctry, origin, heading_deg: float, group_name: str, sk=None):
    templates = ed_data.me_templates()
    key = next((k for k in templates if k.lower() == template_name.lower()), None)
    if key is None:
        hits = [k for k in templates if template_name.lower() in k.lower()]
        raise ValueError(f"Vorlage '{template_name}' nicht gefunden. Ähnlich: {hits or list(templates)[:20]}")
    t = templates[key]
    if t.get("type") != "vehicle":
        raise ValueError(f"Vorlage '{key}' ist vom Typ {t.get('type')}, nur vehicle wird unterstützt.")
    name = unique_group_name(m, group_name)
    vg = unitgroup.VehicleGroup(m.next_group_id(), name)
    rot = math.radians(heading_deg)
    missing = []
    for i, u in enumerate(t.get("units") or [], 1):
        try:
            vt = unit_type("vehicle", u["name"])
        except ValueError:
            missing.append(u["name"])
            continue
        dx, dy = float(u.get("dx", 0)), float(u.get("dy", 0))
        rx, ry = dx * math.cos(rot) - dy * math.sin(rot), dx * math.sin(rot) + dy * math.cos(rot)
        v = m.vehicle(f"{name}-{i}", vt)
        v.position = dcs.mapping.Point(origin.x + rx, origin.y + ry, m.terrain)
        v.heading = (math.degrees(float(u.get("heading", 0))) + heading_deg) % 360
        v.skill = sk or dcs.unit.Skill(u.get("skill", "Average")) if u.get("skill") else (sk or dcs.unit.Skill.Average)
        vg.add_unit(v)
    if not vg.units:
        raise ValueError(f"Keiner der Typen der Vorlage ist pydcs bekannt: {missing}")
    vg.add_waypoint(vg.units[0].position, PointAction.OffRoad, 0)
    ctry.add_vehicle_group(vg)
    vg._missing_types = missing  # type: ignore[attr-defined]
    return vg


def _site(mission_id: str, kind: str, country_name: str, position: dict, heading_deg: float,
          group_name: str | None, skill_level: str | None, variant: str | None) -> dict[str, Any]:
    m = touch(mission_id)
    tname = variant or SITE_TEMPLATES[kind]
    if variant and not variant.lower().startswith(SITE_TEMPLATES[kind].split()[0].lower()):
        tname = f"{SITE_TEMPLATES[kind]} {variant}"
    g = place_template(m, tname, country(m, country_name), to_point(m, position), heading_deg,
                       group_name or tname, skill(skill_level) if skill_level else None)
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["template"] = tname
    if getattr(g, "_missing_types", None):
        d["skipped_unknown_types"] = g._missing_types
    return d


_DOC = ("Batterie nach Mission-Editor-Vorlage platzieren, Ausrichtung heading_deg (Richtung der Bedrohung). "
        "variant wählt eine Länder-Vorlage (z. B. 'Iran'); list_templates zeigt alle.")


def _make(kind: str):
    def tool(mission_id: str, country_name: str, position: dict, heading_deg: float = 0,
             group_name: str | None = None, skill_level: str | None = None,
             variant: str | None = None) -> dict[str, Any]:
        return _site(mission_id, kind, country_name, position, heading_deg, group_name, skill_level, variant)
    tool.__name__ = f"create_{kind}_site"
    tool.__doc__ = f"{SITE_TEMPLATES[kind]}: {_DOC}"
    return mcp.tool()(tool)


for _k in SITE_TEMPLATES:
    globals()[f"create_{_k}_site"] = _make(_k)


@mcp.tool()
def create_ewr(mission_id: str, country_name: str, position: dict, radar_type: str = "1L13 EWR",
               group_name: str | None = None, heading_deg: float = 0) -> dict[str, Any]:
    """Frühwarnradar (EWR) aufstellen. radar_type z. B. '1L13 EWR', '55G6 EWR', 'FPS-117'.

    Bekommt den EWR-Task, damit es Ziele an die eigene Seite meldet.
    """
    m = touch(mission_id)
    g = m.vehicle_group(country(m, country_name), unique_group_name(m, group_name or radar_type),
                        unit_type("vehicle", radar_type), to_point(m, position), heading=heading_deg)
    g.points[0].tasks.append(dcs.task.EWR())
    g.task = "Ground Nothing"
    s, c, cat, gg = find_group(m, str(g.name))
    return group_dict(s, c, cat, gg)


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
    """FARP anlegen. farp_type: 'farp' (4 Pads), 'single' (1 Pad), 'invisible'.

    services: Teilmenge von ['fuel', 'ammo', 'command'] – Standard: keine (wie im Editor).
    support_style: 'statics' (FARP-Depots) oder 'vehicles' (Tankwagen/Lkw). Alles liegt < 150 m vom Pad,
    damit DCS die Dienste anbietet.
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
    for i, svc in enumerate(services or []):
        svc = svc.lower()
        if svc not in _SUPPORT_STATICS:
            raise ValueError(f"Dienst '{svc}' unbekannt: {list(_SUPPORT_STATICS)}")
        spot = p.point_from_heading((heading_deg + 120 + i * 40) % 360, 80)
        if support_style == "vehicles":
            vg = m.vehicle_group(ctry, unique_group_name(m, f"{fname} {svc}"),
                                 unit_type("vehicle", _SUPPORT[side][svc]), spot, heading=heading_deg)
            placed.append(str(vg.name))
        else:
            sg = m.static_group(ctry, unique_group_name(m, f"{fname} {svc}"),
                                unit_type("static", _SUPPORT_STATICS[svc]), spot, heading=heading_deg)
            placed.append(str(sg.name))
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["support_groups"] = placed
    return d
