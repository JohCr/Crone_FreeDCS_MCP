"""Create, change, clone, move and delete groups and units."""

from __future__ import annotations

import copy
import math
from typing import Any

import dcs
from dcs import task, unit as dunit
from dcs.point import PointAction
from dcs.translation import String
from dcs.unitgroup import VehicleGroup

from .. import ed_data
from ..core import (country, find_group, find_unit, group_dict, iter_groups, mcp, mission, session,
                    side_of_country, to_point, touch, unique_group_name, unit_type)

_FORMATIONS = {f.name.lower(): f for f in VehicleGroup.Formation}
_SKILLS = {s.value.lower(): s for s in dunit.Skill}

_AMPHIBIOUS = {
    "btr-80", "btr-82a", "btr_d", "bmp-1", "bmp-2", "bmp-3", "bmd-1", "brdm-2",
    "pt-76", "mtlb", "lav-25", "aav7", "m1126 stryker icv", "larc-v",
    "sa-8 osa", "strela-1 9p31", "strela-10m3", "2s1", "2s9 nona", "zbd04a", "zbd-04a",
    "tpz", "tpz fuchs",
}
_HELIPORT_TYPES = {"FARP", "SINGLE_HELIPAD", "Invisible FARP", "FARP_SINGLE_01", "Oil rig", "Gas platform"}
_OFFSHORE_STATICS = {"Oil rig", "Gas platform"}
_FARP_CLASS = {"FARP": dunit.FARP, "SINGLE_HELIPAD": dunit.SingleHeliPad, "Invisible FARP": dunit.InvisibleFARP}
_FARP_PADS = {"FARP": 4, "SINGLE_HELIPAD": 1, "Invisible FARP": 1, "FARP_SINGLE_01": 1, "Oil rig": 1, "Gas platform": 1}


def _is_amphibious(type_id: str) -> bool:
    return type_id.lower() in _AMPHIBIOUS


def _is_ad_or_radar(vt: Any) -> bool:
    from dcs import vehicles
    ad_set = {v for v in vars(vehicles.AirDefence).values() if isinstance(v, type)}
    if vt in ad_set:
        return True
    uid = str(getattr(vt, "id", "")).lower()
    if any(k in uid for k in ("radar", "ewr", "gci_station", "silkworm_sr")):
        return True
    return False


def _coalition_wh_name(m, ctry) -> str:
    if m.is_red(ctry):
        return "RED"
    if m.is_blue(ctry):
        return "BLUE"
    return "NEUTRAL"


def _ensure_unit_warehouse(m, uid: int, ctry) -> None:
    from dcs.terrain.terrain import Warehouse
    wh = Warehouse().dict()
    wh["coalition"] = _coalition_wh_name(m, ctry)
    m.warehouses.warehouses[int(uid)] = wh


def _used_farp_pads(m, pad_uid: int) -> int:
    total = 0
    for *_r, cat, g in iter_groups(m):
        if cat in ("plane", "helicopter") and g.points and getattr(g.points[0], "helipad_id", None) == pad_uid:
            total += len(g.units)
    return total


def _pad_capacity(pad_unit) -> int:
    if isinstance(pad_unit, dunit.BaseFARP) or pad_unit.type in _FARP_PADS:
        return _FARP_PADS.get(pad_unit.type, 4 if pad_unit.type == "FARP" else 1)
    return 99


def _find_unit_by_id(m, uid: int):
    for side, c, cat, g in iter_groups(m):
        for u in g.units:
            if u.id == uid:
                return side, c, cat, g, u
    return None


def skill(name: str | None):
    if name is None:
        return None
    try:
        return _SKILLS[name.lower()]
    except KeyError:
        raise ValueError(f"Unknown skill '{name}': {[s.value for s in dunit.Skill]}") from None


def _info(m, g) -> dict[str, Any]:
    s, c, cat, gg = find_group(m, str(g.name))
    return group_dict(s, c, cat, gg)


@mcp.tool()
def add_vehicle_group(mission_id: str, country_name: str, unit_type_id: str, position: dict,
                      group_name: str | None = None, group_size: int = 1, heading_deg: float = 0,
                      formation: str = "line", skill_level: str | None = None,
                      late_activation: bool = False, hidden: bool = False,
                      move_formation: str = "offroad", terrain_check: bool = True,
                      slope_threshold_deg: float = 15.0, clear_trees: bool | None = None,
                      hidden_on_planner: bool = False, hidden_on_mfd: bool = False,
                      wagons: list[str] | None = None) -> dict[str, Any]:
    """Place a ground group. formation: line, star, rectangle, scattered, vee.
    move_formation: 'offroad' (default) or 'onroad'. Air-defence/radar units auto-create a tree-clearing trigger.
    If unit_type_id='Train' with wagons=[...], delegates to add_train.
    """
    if wagons is not None and unit_type_id.lower() in ("train", "locomotive"):
        return add_train(mission_id, country_name, position, wagons, group_name=group_name,
                         heading_deg=heading_deg, skill_level=skill_level, late_activation=late_activation)
    mf = move_formation.lower()
    if mf not in ("offroad", "onroad"):
        raise ValueError(f"move_formation must be 'offroad' or 'onroad', got {move_formation!r}.")

    from . import sites, terrain
    m = mission(mission_id)
    ctry = country(m, country_name)
    vt = unit_type("vehicle", unit_type_id)
    is_ad = _is_ad_or_radar(vt)
    if clear_trees is False and is_ad:
        raise ValueError(f"{vt.id} is an air-defence/radar unit and requires clear_trees=True.")
    p0 = to_point(m, position)
    th = m.terrain.__class__.__name__
    terr_report = None
    if terrain_check:
        terr_report = sites.check_terrain(m, [(vt.id, p0)], slope_threshold_deg)
        if terr_report["on_water"] and not _is_amphibious(vt.id):
            raise ValueError(f"Vehicle '{vt.id}' is on water at {position}. Use find_land_near or terrain_check=False.")
        if terr_report["too_steep"]:
            raise ValueError(f"Vehicle '{vt.id}' slope exceeds {slope_threshold_deg} deg: {terr_report['too_steep']}.")

    touch(mission_id)
    name = unique_group_name(m, group_name or unit_type_id)
    mv_action = PointAction.OnRoad if mf == "onroad" else PointAction.OffRoad
    g = m.vehicle_group(ctry, name, vt, p0, heading=heading_deg, group_size=group_size,
                        formation=_FORMATIONS.get(formation.lower(), VehicleGroup.Formation.Line),
                        move_formation=mv_action)
    if skill_level:
        g.set_skill(skill(skill_level))
    g.late_activation = late_activation
    g.hidden = hidden
    g.hidden_on_planner = hidden_on_planner
    g.hidden_on_mfd = hidden_on_mfd

    moved_to_land: list[str] = []
    if terrain_check and not _is_amphibious(vt.id) and len(g.units) > 1:
        for u in g.units[1:]:
            if terrain.sample(th, u.position)["is_water"]:
                for cand in terrain._spiral(u.position, 5000, 100):
                    if not terrain.sample(th, cand)["is_water"]:
                        u.position = cand
                        moved_to_land.append(str(u.name))
                        break

    res = _info(m, g)
    if terr_report is not None:
        res["terrain"] = terr_report
    if moved_to_land:
        res["units_moved_to_land"] = moved_to_land
    if clear_trees is True or (clear_trees is None and is_ad):
        fp = max((p0.distance_to_point(u.position) for u in g.units), default=0)
        res["tree_clear"] = sites.clear_trees_at(m, p0, max(fp * 0.75, 100), str(g.name),
                                                 session_obj=session(mission_id), group_id=g.id)
    return res


_NO_RAILWAY = {"Afghanistan", "MarianaIslands", "MarianaIslandsWWII"}


@mcp.tool()
def add_train(mission_id: str, country_name: str, position: dict, wagons: list[str],
              group_name: str | None = None, heading_deg: float = 0, speed_kmh: float = 20,
              route: list[dict] | None = None, skill_level: str | None = None,
              late_activation: bool = False) -> dict[str, Any]:
    """Place a train: one unit of type 'Train' carrying its cars in order from the front, as ED's missions do.

    wagons: locomotives and wagons from list_unit_types('train'), e.g. ['ES44AH', 'Wellcarnsc', 'Coach cargo'].
    Every train in ED's missions leads with a locomotive. All waypoints are 'On Railroads'; route is a list of
    {position, speed_kmh?}; add_waypoint adds more (they keep the previous speed). Starts at 20 km/h, as in the editor.

    DCS puts the train onto the railway nearest each waypoint when the mission runs, however far away that is.
    This server has no railway data: give positions on a railway you know. Maps without railways refuse trains.
    """
    from ..core import RAILWAY_CARS
    m = touch(mission_id)
    th = m.terrain.__class__.__name__
    if th in _NO_RAILWAY:
        raise ValueError(f"{th} has no railway; DCS cannot run a train there.")
    if not wagons:
        raise ValueError("wagons: give at least the locomotive, e.g. ['Locomotive'] (list_unit_types('train')).")
    bad = [w for w in wagons if w not in RAILWAY_CARS]
    if bad:
        raise ValueError(f"Not railway cars: {bad}. Known: {sorted(RAILWAY_CARS)}")
    ctry = country(m, country_name)
    p = to_point(m, position)
    g = m.vehicle_group(ctry, unique_group_name(m, group_name or "Train"), unit_type("vehicle", "Train"), p,
                        heading=heading_deg, move_formation=PointAction.OnRailroads)
    u = g.units[0]
    u.wagons = {i: w for i, w in enumerate(wagons, 1)}
    if skill_level:
        u.skill = skill(skill_level)
    wp0 = g.points[0]
    wp0.type, wp0.action, wp0.speed = "On Railroads", PointAction.OnRailroads, speed_kmh / 3.6
    g.late_activation = late_activation
    from .route import _make_point
    for w in route or []:
        g.points.append(_make_point(m, "vehicle", g, w["position"], None, w.get("speed_kmh"), "on_railroads",
                                    w.get("name"), None, None))
    s_, c_, cat, gg = find_group(m, str(g.name))
    d = group_dict(s_, c_, cat, gg)
    warnings = []
    if RAILWAY_CARS[wagons[0]] != "locomotive":
        warnings.append(f"The first car '{wagons[0]}' is not a locomotive; ED's trains always lead with one.")
    d["train"] = {"wagons": wagons, "speed_kmh": speed_kmh,
                  "caution": "DCS snaps the train to the nearest railway at each waypoint; this server cannot "
                             "check where the rails are."}
    if warnings:
        d["warnings"] = warnings
    return d


@mcp.tool()
def add_ship_group(mission_id: str, country_name: str, unit_type_id: str, position: dict,
                   group_name: str | None = None, group_size: int = 1, heading_deg: float = 0,
                   skill_level: str | None = None, late_activation: bool = False,
                   speed_knots: float = 0.0, terrain_check: bool = True, hidden: bool = False,
                   hidden_on_planner: bool = False, hidden_on_mfd: bool = False) -> dict[str, Any]:
    """Place a ship group, e.g. 'CVN_71', 'PERRY', 'MOSCOW'. Validates all hulls on water when terrain_check=True."""
    from . import terrain
    m = mission(mission_id)
    ctry = country(m, country_name)
    st = unit_type("ship", unit_type_id)
    p0 = to_point(m, position)
    th = m.terrain.__class__.__name__
    if terrain_check:
        dry = []
        for i in range(max(1, group_size)):
            hp = dcs.mapping.Point(p0.x, p0.y + i * 20, m.terrain)
            if not terrain.sample(th, hp)["is_water"]:
                dry.append(f"hull #{i + 1}")
        if dry:
            raise ValueError(f"Ship '{unit_type_id}' cannot be placed on dry land ({', '.join(dry)}). Pass terrain_check=False to override.")

    touch(mission_id)
    name = unique_group_name(m, group_name or unit_type_id)
    g = m.ship_group(ctry, name, st, p0, heading=heading_deg, group_size=group_size)
    if skill_level:
        g.set_skill(skill(skill_level))
    if g.points:
        g.points[0].speed = max(0.0, float(speed_knots)) * 0.514444
    g.late_activation = late_activation
    g.hidden = hidden
    g.hidden_on_planner = hidden_on_planner
    g.hidden_on_mfd = hidden_on_mfd
    return _info(m, g)


@mcp.tool()
def add_static(mission_id: str, country_name: str, unit_type_id: str, position: dict,
               name: str | None = None, heading_deg: float = 0, dead: bool = False,
               hidden: bool = False, effect_preset: int | None = None,
               effect_transparency: float | None = None, terrain_check: bool = True,
               slope_threshold_deg: float = 10.0) -> dict[str, Any]:
    """Place a static object (building, FARP, warehouse, vehicle/aircraft/ship wreck, fire/smoke effect ...).

    Heliports get a unique AM radio frequency/callsign and warehouse; warehouse statics get a warehouse too.
    """
    from . import sites, terrain
    m = mission(mission_id)
    ctry = country(m, country_name)
    t = None
    resolved_cat = None
    farp_aliases = {
        **{k.lower(): k for k in _FARP_CLASS},
        "singlehelipad": "SINGLE_HELIPAD",
        "invisiblefarp": "Invisible FARP",
    }
    farp_key = farp_aliases.get(unit_type_id.lower().strip())
    if farp_key is not None:
        from types import SimpleNamespace
        t = SimpleNamespace(id=farp_key)
        resolved_cat = "static"
    else:
        for cat in ("static", "vehicle", "plane", "helicopter", "ship"):
            try:
                t = unit_type(cat, unit_type_id)
                resolved_cat = cat
                break
            except ValueError:
                continue
    if t is None:
        raise ValueError(f"Unknown type '{unit_type_id}' (list_unit_types static).")
    pos = to_point(m, position)
    th = m.terrain.__class__.__name__
    terr_report = None
    if terrain_check:
        if resolved_cat == "ship" or t.id in _OFFSHORE_STATICS:
            s = terrain.sample(th, pos)
            if not s["is_water"]:
                raise ValueError(f"Static '{t.id}' must be placed on water (pass terrain_check=False to override).")
            terr_report = {"on_water": [t.id], "available": s.get("available", False), "source": s["source"]}
        else:
            terr_report = sites.check_terrain(m, [(t.id, pos)], slope_threshold_deg)
            sites._raise_terrain(terr_report, f"Static '{t.id}'")

    touch(mission_id)
    gname = unique_group_name(m, name or unit_type_id)
    warns: list[str] = []
    radio_info: dict[str, Any] | None = None

    if t.id in _HELIPORT_TYPES:
        used_freqs = {
            round(float(getattr(u, "heliport_frequency", 0) or 0), 3)
            for *_r, sc, sg in iter_groups(m)
            if sc == "static"
            for u in sg.units
            if getattr(u, "heliport_frequency", None)
        }
        freq = 127.5
        while round(freq, 3) in used_freqs:
            freq += 0.25
        used_cs = {
            int(getattr(u, "heliport_callsign_id", 0) or 0)
            for *_r, sc, sg in iter_groups(m)
            if sc == "static"
            for u in sg.units
            if getattr(u, "heliport_callsign_id", None)
        }
        csid = next((c for c in range(1, 11) if c not in used_cs), None)
        if csid is None:
            csid = 1
            warns.append("All 10 heliport callsigns are in use; sharing callsign 1.")
        if t.id in _FARP_CLASS:
            g = m.farp(ctry, gname, pos, frequency=freq, modulation=0, callsign_id=csid,
                       heading=heading_deg, hidden=hidden, dead=dead, farp_type=_FARP_CLASS[t.id])
        else:
            g = m.static_group(ctry, gname, t, pos, heading=heading_deg, hidden=hidden, dead=dead)
            u0 = g.units[0]
            u0.category = "Heliports"
            u0.heliport_frequency = freq
            u0.heliport_modulation = 0
            u0.heliport_callsign_id = csid
        radio_info = {"frequency_mhz": freq, "modulation": "AM", "callsign_id": csid}
    else:
        g = m.static_group(ctry, gname, t, pos, heading=heading_deg, hidden=hidden, dead=dead)

    u0 = g.units[0]
    if effect_preset is not None:
        u0.effect_preset = int(effect_preset)
    if effect_transparency is not None:
        u0.effect_transparency = float(effect_transparency)

    if isinstance(u0, dunit.BaseFARP) or t.id in _HELIPORT_TYPES or t.id in dcs.statics.warehouse_map:
        m.update_warehouses()
        if int(u0.id) not in m.warehouses.warehouses:
            _ensure_unit_warehouse(m, u0.id, ctry)

    res = _info(m, g)
    if terr_report is not None:
        res["terrain"] = terr_report
    if radio_info is not None:
        res["radio"] = radio_info
    if warns:
        res["warnings"] = warns
    return res


@mcp.tool()
def add_unit_to_group(mission_id: str, group_name: str, unit_type_id: str | None = None,
                      position: dict | None = None, heading_deg: float | None = None,
                      unit_name: str | None = None, count: int = 1,
                      parking_ids: list[int] | None = None, skill_level: str | None = None,
                      payload: dict[str, Any] | None = None, livery: str | None = None,
                      callsign: str | int | None = None, terrain_check: bool = True) -> dict[str, Any]:
    """Append one or more units to an existing ground, ship or flight group.

    Without unit_type_id/overrides, clones the last unit verbatim (type, skill, livery, payload, radio presets)
    with Player converted to Client. Supports count, parking_ids, skill_level, payload, livery, callsign, terrain_check.
    """
    from . import loadouts, terrain
    if count < 1:
        raise ValueError("count must be >= 1.")
    m = mission(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    if cat == "static":
        raise ValueError("Statics have exactly one unit; use add_static for another object.")
    last = g.units[-1]
    tid = unit_type_id or last.type
    ut = unit_type(cat, tid)
    if cat in ("plane", "helicopter") and ut.id != last.type:
        raise ValueError(
            f"Cannot mix aircraft types in flight '{g.name}' (has '{last.type}', got '{ut.id}'). "
            f"DCS only allows mixed unit types in vehicle and ship groups."
        )
    if unit_name and count > 1:
        raise ValueError("unit_name can only be used with count=1.")
    if parking_ids is not None:
        if cat not in ("plane", "helicopter"):
            raise ValueError("parking_ids only apply to aircraft groups.")
        if len(parking_ids) < count:
            raise ValueError(f"parking_ids: need {count} spots, got {len(parking_ids)}.")

    # Pre-validate parking / FARP / terrain / payload / skill BEFORE mutating
    slots = []
    if cat in ("plane", "helicopter") and g.points:
        ap_id = getattr(g.points[0], "airdrome_id", None)
        pad_id = getattr(g.points[0], "helipad_id", None)
        if ap_id and (getattr(last, "parking", None) is not None or parking_ids is not None):
            ap = m.terrain.airport_by_id(ap_id)
            if ap is None:
                raise ValueError(f"Airfield {ap_id} not found.")
            if parking_ids is not None:
                from .flights import _slots
                slots = _slots(ap, ut, parking_ids, count, "cold")
            else:
                free = ap.free_parking_slots(ut)
                if len(free) < count:
                    raise ValueError(f"Not enough free parking spots at {ap.name} (need {count}, free {len(free)}).")
                slots = free[:count]
        elif pad_id:
            found_pad = _find_unit_by_id(m, pad_id)
            if found_pad is not None:
                _, _, pcat, _, pu = found_pad
                if pcat == "static":
                    cap = _pad_capacity(pu)
                    used = _used_farp_pads(m, pad_id)
                    if used + count > cap:
                        raise ValueError(f"FARP '{pu.name}' only has {cap - used} free pad(s) left.")

    planned_positions: list[dcs.mapping.Point] = []
    anchor = to_point(m, position) if position else None
    hdg = last.heading if heading_deg is None else heading_deg
    th = m.terrain.__class__.__name__
    for idx in range(count):
        if slots:
            pos = slots[idx].position
        elif anchor is not None:
            pos = anchor if idx == 0 else anchor.point_from_heading((hdg + 90) % 360, 30 * idx)
        else:
            pos = last.position.point_from_heading((hdg + 90) % 360, 30 * (idx + 1))
        if terrain_check:
            if cat == "ship" and not terrain.sample(th, pos)["is_water"]:
                raise ValueError(f"Ship unit #{len(g.units) + idx + 1} would be placed on dry land.")
            if cat == "vehicle" and not _is_amphibious(ut.id) and terrain.sample(th, pos)["is_water"]:
                raise ValueError(f"Vehicle unit #{len(g.units) + idx + 1} would be placed on water.")
        planned_positions.append(pos)

    sk_override = skill(skill_level) if skill_level else None
    warnings: list[str] = []
    if cat in ("plane", "helicopter"):
        eff_skill = sk_override if sk_override is not None else (
            dunit.Skill.Client if last.skill == dunit.Skill.Player else last.skill
        )
        if eff_skill in (dunit.Skill.Client, dunit.Skill.Player) and not getattr(ut, "flyable", False):
            warnings.append(
                f"'{ut.id}' is not marked flyable in pydcs; setting skill to {eff_skill.value} "
                f"may not be selectable in DCS."
            )
    payload_plan = None
    if payload is not None:
        if cat not in ("plane", "helicopter"):
            raise ValueError("payload only applies to aircraft groups.")
        from types import SimpleNamespace
        temp_unit = SimpleNamespace(id=0, unit_type=ut)
        payload_plan = loadouts._prepare_pylons_and_restricted([temp_unit], payload, None, force=False)[0]

    touch(mission_id)
    base_idx = len(g.units)
    for idx in range(count):
        uname = unit_name or f"{g.name}-{base_idx + idx + 1}"
        if cat == "vehicle":
            u = m.vehicle(uname, ut)
        elif cat == "ship":
            u = m.ship(uname, ut)
        elif cat == "plane":
            u = m.plane(uname, ut, c)
        else:
            u = m.helicopter(uname, ut, c)
        u.position = planned_positions[idx]
        u.heading = hdg

        if sk_override is not None:
            if cat in ("plane", "helicopter") and sk_override in (dunit.Skill.Client, dunit.Skill.Player):
                if getattr(ut, "flyable", False):
                    u.set_client() if sk_override == dunit.Skill.Client else u.set_player()
                else:
                    u.skill = sk_override
                    u.set_radio_preset()
            else:
                u.skill = sk_override
        else:
            u.skill = dunit.Skill.Client if last.skill == dunit.Skill.Player else last.skill

        if cat in ("plane", "helicopter"):
            u.alt, u.alt_type, u.speed = last.alt, last.alt_type, last.speed
            if unit_type_id is None or unit_type_id == last.type:
                u.pylons = copy.deepcopy(getattr(last, "pylons", {}) or {})
                u.fuel = getattr(last, "fuel", u.fuel)
                u.chaff = getattr(last, "chaff", u.chaff)
                u.flare = getattr(last, "flare", u.flare)
                u.gun = getattr(last, "gun", u.gun)
                u.ammo_type = getattr(last, "ammo_type", u.ammo_type)
                if getattr(last, "radio", None) is not None:
                    u.radio = copy.deepcopy(last.radio)
            if livery is not None:
                u.livery_id = livery
            elif getattr(last, "livery_id", None):
                u.livery_id = last.livery_id
            # Increment tail number & callsign
            try:
                onum = int(str(getattr(last, "onboard_num", "001") or "001")) + idx + 1
                u.onboard_num = f"{onum:03d}"
            except ValueError:
                pass
            if getattr(last, "callsign_dict", None):
                cd = copy.deepcopy(last.callsign_dict)
                member_num = base_idx + idx + 1
                cd[3] = member_num
                if isinstance(cd.get("name"), str) and len(cd["name"]) >= 2:
                    cd["name"] = f"{cd['name'][:-1]}{member_num}"
                u.callsign_dict = cd
                u.callsign = None
            elif getattr(last, "callsign", None):
                u.callsign = int(last.callsign) + idx + 1
                u.callsign_dict = None
            if slots:
                u.set_parking(slots[idx])
            if payload_plan is not None:
                u.reset_loadout()
                for pn, entry in payload_plan["pylons"]:
                    if entry is not None:
                        u.pylons[pn] = entry
        elif cat == "vehicle" and livery is not None:
            u.livery_id = livery
        g.add_unit(u)

    if callsign is not None and cat in ("plane", "helicopter"):
        set_group_callsign(mission_id, str(g.name), callsign)
    res = _info(m, g)
    if warnings:
        res["warnings"] = warnings
    return res


def _shift_group(m, g, dx: float, dy: float) -> None:
    for u in g.units:
        u.position = dcs.mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
    for p in getattr(g, "points", []):
        p.position = dcs.mapping.Point(p.position.x + dx, p.position.y + dy, m.terrain)


@mcp.tool()
def move_group(mission_id: str, group_name: str, position: dict | None = None,
               dx_m: float = 0, dy_m: float = 0, move_route: bool = True,
               rotate_to_heading: float | None = None, terrain_check: bool = True) -> dict[str, Any]:
    """Move a group: either to position (first unit ends up there) or by dx/dy meters (x = north).

    Refuses airbase/carrier/FARP-started flights (use modify_waypoint on waypoint 0 to rebase).
    Moving a ship or FARP also moves linked flights' deck/pad waypoints; moving a FARP also moves same-side
    support vehicles/statics completely inside 150 m. rotate_to_heading rotates all units.
    """
    from . import terrain
    m = mission(mission_id)
    side, _c, cat, g = find_group(m, group_name)
    if cat in ("plane", "helicopter") and g.points:
        p0 = g.points[0]
        if getattr(p0, "airdrome_id", None) or getattr(p0, "helipad_id", None) or getattr(p0, "link_unit", None):
            raise ValueError(f"Flight '{group_name}' is anchored to an airfield, FARP, or ship. Use modify_waypoint(index=0, airfield=...) to rebase it.")
    if position:
        tgt = to_point(m, position)
        dx, dy = tgt.x - g.units[0].position.x, tgt.y - g.units[0].position.y
    else:
        dx, dy = dx_m, dy_m

    th = m.terrain.__class__.__name__
    if terrain_check:
        for u in g.units:
            np = dcs.mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
            if cat == "ship" and not terrain.sample(th, np)["is_water"]:
                raise ValueError(f"Ship '{u.name}' would move onto dry land (pass terrain_check=False to override).")
            if cat == "vehicle" and not _is_amphibious(u.type) and terrain.sample(th, np)["is_water"]:
                raise ValueError(f"Vehicle '{u.name}' would move into water (pass terrain_check=False to override).")

    touch(mission_id)
    old_center = dcs.mapping.Point(g.units[0].position.x, g.units[0].position.y, m.terrain)
    moved_uids = {u.id for u in g.units}
    is_farp_grp = (cat == "static" and any(isinstance(u, dunit.BaseFARP) or u.type in _HELIPORT_TYPES for u in g.units))

    if not move_route:
        for u in g.units:
            u.position = dcs.mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
        if g.points:
            p = g.points[0]
            p.position = dcs.mapping.Point(p.position.x + dx, p.position.y + dy, m.terrain)
    else:
        _shift_group(m, g, dx, dy)
    if rotate_to_heading is not None:
        for u in g.units:
            u.heading = float(rotate_to_heading) % 360
    if cat in ("plane", "helicopter"):
        for u in g.units:
            u.parking = u.parking_id = None

    linked_flights_moved: list[str] = []
    moved_with_farp: list[str] = []

    if cat == "ship" or is_farp_grp:
        for _os, _oc, ocat, og in iter_groups(m):
            if og is g:
                continue
            if ocat in ("plane", "helicopter"):
                linked_pts = [
                    i for i, pt in enumerate(og.points)
                    if getattr(pt, "helipad_id", None) in moved_uids or getattr(pt, "link_unit", None) in moved_uids
                ]
                if linked_pts:
                    for i in linked_pts:
                        pt = og.points[i]
                        pt.position = dcs.mapping.Point(pt.position.x + dx, pt.position.y + dy, m.terrain)
                    if 0 in linked_pts:
                        for fu in og.units:
                            fu.position = dcs.mapping.Point(fu.position.x + dx, fu.position.y + dy, m.terrain)
                    linked_flights_moved.append(str(og.name))
            elif cat == "ship" and ocat == "static":
                linked = getattr(og, "link_unit", None) in moved_uids or any(
                    getattr(pt, "link_unit", None) in moved_uids for pt in getattr(og, "points", [])
                )
                if linked:
                    _shift_group(m, og, dx, dy)

    if is_farp_grp:
        for os_, _oc, ocat, og in iter_groups(m):
            if og is g or os_ != side or ocat not in ("vehicle", "static"):
                continue
            if ocat == "static" and any(isinstance(u, dunit.BaseFARP) or u.type in _HELIPORT_TYPES for u in og.units):
                continue
            if og.units and all(old_center.distance_to_point(ou.position) <= 150.0 for ou in og.units):
                _shift_group(m, og, dx, dy)
                moved_with_farp.append(str(og.name))

    res = _info(m, g)
    res["route_kept"] = max(0, len(getattr(g, "points", [])) - 1) if not move_route else 0
    if linked_flights_moved:
        res["linked_flights_moved"] = linked_flights_moved
    if moved_with_farp:
        res["moved_with_farp"] = moved_with_farp
    return res


def _remap_task_dict_ids(d: Any, uid_map: dict[int, int], gid_map: dict[int, int], m) -> None:
    if isinstance(d, String):
        return
    if isinstance(d, dict):
        for k, v in list(d.items()):
            if k in ("unitId", "concrete_unitId") and isinstance(v, int) and v in uid_map:
                d[k] = uid_map[v]
            elif k in ("groupId",) and isinstance(v, int) and v in gid_map:
                d[k] = gid_map[v]
            elif isinstance(v, String):
                d[k] = m.string(str(v))
            else:
                _remap_task_dict_ids(v, uid_map, gid_map, m)
    elif isinstance(d, list):
        for i, item in enumerate(d):
            if isinstance(item, String):
                d[i] = m.string(str(item))
            else:
                _remap_task_dict_ids(item, uid_map, gid_map, m)


@mcp.tool()
def clone_group(mission_id: str, group_name: str, new_name: str | None = None, position: dict | None = None,
                dx_m: float = 500, dy_m: float = 0, country_name: str | None = None,
                terrain_check: bool = True) -> dict[str, Any]:
    """Copy a group (with route, tasks, loadout). Default: 500 m north of the original.

    Airfield flights take free parking spots; FARP/carrier flights share the same pad/deck (refused if FARP full).
    Player slots become Client, unit/task IDs, tail numbers, callsigns & warehouses are regenerated.
    """
    from . import sites, terrain
    m = mission(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    target_country = country(m, country_name) if country_name else c
    ng = copy.deepcopy(g)
    ng.id = m.next_group_id()
    ng.name = unique_group_name(m, new_name or str(g.name))

    uid_map: dict[int, int] = {}
    gid_map = {g.id: ng.id}
    existing_onum = {
        str(getattr(ou, "onboard_num", ""))
        for *_r, ocat, og in iter_groups(m)
        if ocat in ("plane", "helicopter")
        for ou in og.units
    }
    used_flight_nums = {
        int(ou.callsign_dict[2])
        for *_r, ocat, og in iter_groups(m)
        if ocat in ("plane", "helicopter")
        for ou in og.units
        if isinstance(getattr(ou, "callsign_dict", None), dict) and isinstance(ou.callsign_dict.get(2), int)
    }
    next_flight_num = max(used_flight_nums, default=1) + 1

    for i, u in enumerate(ng.units):
        old_uid = u.id
        u.id = m.next_unit_id()
        uid_map[old_uid] = u.id
        u.name = f"{ng.name}-{i + 1}" if len(ng.units) > 1 else str(ng.name)
        if cat in ("plane", "helicopter"):
            if getattr(u, "skill", None) == dunit.Skill.Player:
                u.skill = dunit.Skill.Client
            if getattr(u, "onboard_num", None) is not None:
                try:
                    cand = int(str(u.onboard_num) or "1") + len(ng.units)
                except ValueError:
                    cand = 100 + i
                while f"{cand:03d}" in existing_onum:
                    cand += 1
                u.onboard_num = f"{cand:03d}"
                existing_onum.add(u.onboard_num)
            if isinstance(getattr(u, "callsign_dict", None), dict):
                cd = dict(u.callsign_dict)
                cd[2] = next_flight_num
                cd[3] = i + 1
                cname_prefix = str(cd.get("name", "Enfield11"))
                base_word = "".join(ch for ch in cname_prefix if ch.isalpha()) or "Enfield"
                cd["name"] = f"{base_word}{next_flight_num}{i + 1}"
                u.callsign_dict = cd
            elif isinstance(getattr(u, "callsign", None), int):
                u.callsign = int(u.callsign) + 100
            if getattr(u, "datalinks", None) is not None:
                u.datalinks = None

    # Remap tasks & EPLRS IDs on cloned waypoints and triggered actions
    for pt in getattr(ng, "points", []):
        for t in getattr(pt, "tasks", []):
            if hasattr(t, "params"):
                _remap_task_dict_ids(t.params, uid_map, gid_map, m)
    for t in getattr(ng, "tasks", []):
        if hasattr(t, "params"):
            _remap_task_dict_ids(t.params, uid_map, gid_map, m)

    wp0 = ng.points[0] if ng.points else None
    ap_id = getattr(wp0, "airdrome_id", None) if wp0 else None
    pad_id = (getattr(wp0, "helipad_id", None) or getattr(wp0, "link_unit", None)) if wp0 else None
    ground_start = cat in ("plane", "helicopter") and ap_id is not None and any(getattr(u, "parking", None) is not None for u in ng.units)
    runway_start = cat in ("plane", "helicopter") and ap_id is not None and wp0 and wp0.type == "TakeOff"
    pad_start = cat in ("plane", "helicopter") and pad_id is not None

    warns: list[str] = []
    if ground_start:
        ap = m.terrain.airport_by_id(ap_id)
        for u in ng.units:
            slot = ap.free_parking_slot(u.unit_type) if ap else None
            if slot is None:
                raise ValueError("Not enough free parking spots for the clone; give a position for an air start.")
            u.set_parking(slot)
        if wp0:
            wp0.speed = (150 if cat == "helicopter" else 500) / 3.6
    elif runway_start:
        if wp0:
            wp0.speed = (150 if cat == "helicopter" else 500) / 3.6
    elif pad_start:
        found_pad = _find_unit_by_id(m, int(pad_id))
        if found_pad is not None:
            _, _, pcat, _, pu = found_pad
            if pcat == "static":
                cap = _pad_capacity(pu)
                used = _used_farp_pads(m, int(pad_id))
                if used + len(ng.units) > cap:
                    raise ValueError(f"FARP '{pu.name}' only has {max(0, cap - used)} free pad(s) for {len(ng.units)} aircraft.")
        if wp0:
            wp0.speed = (150 if cat == "helicopter" else 500) / 3.6
    else:
        if position:
            tgt = to_point(m, position)
            dx, dy = tgt.x - g.units[0].position.x, tgt.y - g.units[0].position.y
        else:
            dx, dy = dx_m, dy_m
        _shift_group(m, ng, dx, dy)
        th = m.terrain.__class__.__name__
        if terrain_check:
            for nu in ng.units:
                if cat == "ship" and not terrain.sample(th, nu.position)["is_water"]:
                    raise ValueError(f"Cloned ship '{nu.name}' would land on dry land.")
                if cat == "vehicle" and not _is_amphibious(nu.type) and terrain.sample(th, nu.position)["is_water"]:
                    raise ValueError(f"Cloned vehicle '{nu.name}' would land on water.")

    touch(mission_id)
    getattr(target_country, f"add_{cat}_group" if cat != "static" else "add_static_group")(ng)

    # Fresh default warehouse for cloned FARP/heliport/warehouse/carrier static
    for nu in ng.units:
        is_wh = (
            isinstance(nu, dunit.BaseFARP)
            or nu.type in _HELIPORT_TYPES
            or nu.type in dcs.statics.warehouse_map
            or (cat == "ship" and getattr(unit_type("ship", nu.type), "parking", 0) > 0)
        )
        if is_wh:
            _ensure_unit_warehouse(m, nu.id, target_country)
        if isinstance(nu, dunit.BaseFARP) or nu.type in _HELIPORT_TYPES:
            warns.append(f"Heliport '{nu.name}' kept source frequency and callsign as in Mission Editor copy/paste.")

    res = _info(m, ng)
    sess = session(mission_id)
    if g.id in sess.tree_clears and ng.units:
        fp = max((ng.units[0].position.distance_to_point(u.position) for u in ng.units), default=0)
        res["tree_clear"] = sites.clear_trees_at(m, ng.units[0].position, max(fp * 0.75, 100), str(ng.name),
                                                 session_obj=sess, group_id=ng.id)
    if warns:
        res["warnings"] = warns
    return res


def _strip_group_refs_from_items(items: list, gids: set[int], uids: set[int]) -> tuple[list, int]:
    kept, removed = [], 0
    for it in items:
        d = it.dict() if hasattr(it, "dict") else {}
        drop = False
        for k, v in d.items():
            if k in ("group", "group_id") and isinstance(v, int) and v in gids:
                drop = True
                break
            if k in ("unit", "unit_id") and isinstance(v, int) and v in uids:
                drop = True
                break
        if drop:
            removed += 1
        else:
            kept.append(it)
    return kept, removed


@mcp.tool()
def delete_group(mission_id: str, group_name: str) -> dict[str, Any]:
    """Delete a group with full Mission-Editor cascade: frees parking, deletes its auto tree-clear zone and
    FARP support groups, unlinks waypoints/statics/zones, cleans tasks/triggers/goals/warehouses referencing it.
    """
    m = touch(mission_id)
    sess = session(mission_id)
    _s, c, cat, g = find_group(m, group_name)
    gid = g.id
    uids = {u.id for u in g.units}
    warnings: list[str] = []
    removed_with_farp: list[str] = []
    tree_clear_removed = False
    cleaned_refs = 0

    # 1) Remove auto-created tree-clearing zone and action
    zc_id = sess.tree_clears.pop(gid, None)
    if zc_id is not None:
        m.triggers._zones = [z for z in m.triggers._zones if z.id != zc_id]
        for trig in list(m.triggerrules.triggers):
            if trig.comment == "Tree clearing":
                new_acts = [a for a in trig.actions if a.dict().get("zone") != zc_id]
                if len(new_acts) != len(trig.actions):
                    tree_clear_removed = True
                trig.actions = new_acts
                if not trig.actions:
                    m.triggerrules.triggers.remove(trig)

    # 2) Delete auto-created FARP support groups recorded by create_farp
    support_ids = sess.farp_supports.pop(gid, [])
    for sgid in support_ids:
        hit = next(((sc, scat, sg) for _ss, sc, scat, sg in iter_groups(m) if sg.id == sgid), None)
        if hit is not None:
            sc, scat, sg = hit
            removed_with_farp.append(str(sg.name))
            delete_group(mission_id, str(sg.name))

    # 3) Remove the group itself and clear parking
    if cat == "plane" and g in c.plane_group:
        m.remove_plane_group(g)
    grp_list = getattr(c, f"{cat}_group")
    if g in grp_list:
        grp_list.remove(g)
    for u in g.units:
        if getattr(u, "parking", None) is not None and g.points and getattr(g.points[0], "airdrome_id", None):
            ap = m.terrain.airport_by_id(g.points[0].airdrome_id)
            if ap:
                ap.clear_parking_slot(u.parking)

    # 4) Unlink other groups' waypoints, tasks, statics
    gids = {gid}
    for _os, _oc, ocat, og in iter_groups(m):
        for pt in getattr(og, "points", []):
            if getattr(pt, "helipad_id", None) in uids or getattr(pt, "link_unit", None) in uids:
                pt.type = "Turning Point"
                pt.action = PointAction.TurningPoint
                if hasattr(pt, "helipad_id"):
                    pt.helipad_id = None
                if hasattr(pt, "link_unit"):
                    pt.link_unit = None
                if hasattr(pt, "airdrome_id"):
                    pt.airdrome_id = None
                cleaned_refs += 1
            kept_tasks = []
            for t in getattr(pt, "tasks", []):
                td = t.dict() if hasattr(t, "dict") else {}
                prm = td.get("params") if isinstance(td, dict) else {}
                act_p = (prm.get("action") or {}).get("params", {}) if isinstance(prm, dict) else {}
                if (isinstance(prm, dict) and (prm.get("groupId") in gids or prm.get("unitId") in uids)) or (
                    isinstance(act_p, dict) and (act_p.get("unitId") in uids or act_p.get("groupId") in gids)
                ):
                    cleaned_refs += 1
                    continue
                # Strip from Embarking/Disembarking groupsForEmbarking
                if isinstance(getattr(t, "params", None), dict) and isinstance(t.params.get("groupsForEmbarking"), dict):
                    gfe = t.params["groupsForEmbarking"]
                    rem_g = [gv for gv in gfe.values() if gv not in gids]
                    if len(rem_g) != len(gfe):
                        t.params["groupsForEmbarking"] = {idx + 1: gv for idx, gv in enumerate(rem_g)}
                        cleaned_refs += 1
                kept_tasks.append(t)
            if hasattr(pt, "tasks"):
                pt.tasks = kept_tasks
        if hasattr(og, "tasks"):
            kept_trig_tasks = []
            for t in og.tasks:
                td = t.dict() if hasattr(t, "dict") else {}
                prm = td.get("params") if isinstance(td, dict) else {}
                if isinstance(prm, dict) and (prm.get("groupId") in gids or prm.get("unitId") in uids):
                    cleaned_refs += 1
                    continue
                kept_trig_tasks.append(t)
            og.tasks = kept_trig_tasks
        if ocat == "static" and getattr(og, "link_unit", None) in uids:
            og.link_unit = None
            og.link_offset = False
            cleaned_refs += 1

    # 5) Clean triggers and goals
    kept_triggers = []
    for trig in m.triggerrules.triggers:
        new_rules, cr = _strip_group_refs_from_items(trig.rules, gids, uids)
        new_acts, ar = _strip_group_refs_from_items(trig.actions, gids, uids)
        cleaned_refs += cr + ar
        trig.rules, trig.actions = new_rules, new_acts
        only_or = bool(trig.rules) and all(r.dict().get("predicate") == "or" for r in trig.rules)
        if not trig.actions or only_or:
            cleaned_refs += 1
            continue
        if (cr + ar) > 0 and not trig.rules and trig.predicate != "triggerStart":
            warnings.append(f"Trigger '{trig.comment}' has no conditions left and will fire unconditionally.")
        kept_triggers.append(trig)
    m.triggerrules.triggers = kept_triggers

    for side, lst in m.goals.goals.items():
        for gl in lst:
            new_rules, gr = _strip_group_refs_from_items(gl.rules, gids, uids)
            cleaned_refs += gr
            gl.rules = new_rules
            if gr > 0 and not gl.rules:
                warnings.append(f"Goal {side} '{gl.comment}' has no conditions left.")

    # 6) Detach trigger zones linked to deleted units
    for z in m.triggers.zones():
        if z.link_unit_id in uids:
            z.link_unit_id = None
            cleaned_refs += 1

    # 7) Remove unit warehouses and supplier references
    for uid in uids:
        m.warehouses.warehouses.pop(uid, None)
    for ap in m.terrain.airport_list():
        d = ap.dict()
        sups = d.get("suppliers") or {}
        rem = [v for v in sups.values() if not (v.get("type") == "warehouses" and v.get("Id") in uids)]
        if len(rem) != len(sups):
            d["suppliers"] = {i + 1: v for i, v in enumerate(rem)}
            ap.load_from_dict(d)
    for wid, wd in m.warehouses.warehouses.items():
        sups = wd.get("suppliers") or {}
        rem = [v for v in sups.values() if not (v.get("type") == "warehouses" and v.get("Id") in uids)]
        if len(rem) != len(sups):
            wd["suppliers"] = {i + 1: v for i, v in enumerate(rem)}

    res: dict[str, Any] = {
        "deleted": group_name, "category": cat, "units": len(g.units),
        "cleaned_references": cleaned_refs, "tree_clear_removed": tree_clear_removed,
    }
    if removed_with_farp:
        res["removed_with_farp"] = removed_with_farp
    if warnings:
        res["warnings"] = warnings
    return res


@mcp.tool()
def modify_group(mission_id: str, group_name: str, new_name: str | None = None,
                 late_activation: bool | None = None, uncontrolled: bool | None = None,
                 hidden: bool | None = None, hidden_on_planner: bool | None = None,
                 hidden_on_mfd: bool | None = None, skill_level: str | None = None,
                 frequency_mhz: float | None = None, modulation: str | None = None,
                 visible_before_start: bool | None = None, spawn_probability: float | None = None,
                 start_time_s: int | None = None) -> dict[str, Any]:
    """Change group properties. Only the fields passed are changed.

    frequency_mhz/modulation: routed to group + Client radios (aircraft), ship units in Hz (ships),
    or heliport radio (FARPs); refused on ground vehicles and non-heliport statics.
    """
    from . import loadouts
    m = mission(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    is_heliport = cat == "static" and any(isinstance(u, dunit.BaseFARP) or getattr(u, "heliport_frequency", None) is not None for u in g.units)
    if (frequency_mhz is not None or modulation is not None) and (cat == "vehicle" or (cat == "static" and not is_heliport)):
        raise ValueError("Vehicles and non-heliport statics have no radio frequency in DCS.")
    if modulation is not None and modulation.upper() not in ("AM", "FM"):
        raise ValueError(f"modulation must be 'AM' or 'FM', got {modulation!r}.")
    if uncontrolled is not None and cat not in ("plane", "helicopter"):
        raise ValueError("uncontrolled only exists for planes/helicopters.")

    touch(mission_id)
    if new_name:
        g.name = unique_group_name(m, new_name)
    for attr, val in (("late_activation", late_activation), ("hidden", hidden),
                      ("hidden_on_planner", hidden_on_planner), ("hidden_on_mfd", hidden_on_mfd),
                      ("visible", visible_before_start), ("spawn_probability", spawn_probability),
                      ("start_time", start_time_s)):
        if val is not None:
            setattr(g, attr, val)
    if uncontrolled is not None:
        g.uncontrolled = uncontrolled
    if skill_level:
        g.set_skill(skill(skill_level))

    radio_res: dict[str, Any] | None = None
    if frequency_mhz is not None or modulation is not None:
        if cat in ("plane", "helicopter"):
            radio_res = loadouts.apply_group_frequency(g, frequency_mhz=frequency_mhz, modulation=modulation)
            radio_res["written_to"] = "group_and_client_radios"
        elif cat == "ship":
            if frequency_mhz is not None:
                g.set_frequency(int(round(frequency_mhz * 1e6)))
            if modulation is not None:
                mod_i = 0 if modulation.upper() == "AM" else 1
                for u in g.units:
                    u.modulation = mod_i
            radio_res = {
                "frequency_mhz": round(g.units[0].frequency / 1e6, 3) if g.units else None,
                "modulation": "FM" if getattr(g.units[0], "modulation", 0) == 1 else "AM",
                "written_to": "ship_units",
            }
        elif is_heliport:
            u0 = g.units[0]
            if frequency_mhz is not None:
                u0.heliport_frequency = float(frequency_mhz)
            if modulation is not None:
                u0.heliport_modulation = 0 if modulation.upper() == "AM" else 1
            radio_res = {
                "frequency_mhz": u0.heliport_frequency,
                "modulation": "FM" if getattr(u0, "heliport_modulation", 0) == 1 else "AM",
                "written_to": "heliport_radio",
            }

    res = _info(m, g)
    if radio_res is not None:
        res["radio"] = radio_res
        if radio_res.get("warnings"):
            res["warnings"] = radio_res["warnings"]
    return res


@mcp.tool()
def modify_unit(mission_id: str, unit_name: str, new_name: str | None = None, position: dict | None = None,
                heading_deg: float | None = None, skill_level: str | None = None, unit_type_id: str | None = None,
                altitude_m: float | None = None, onboard_num: str | None = None, fuel_kg: float | None = None,
                chaff: int | None = None, flare: int | None = None, gun_percent: int | None = None,
                player_can_drive: bool | None = None, ammo_type: int | None = None) -> dict[str, Any]:
    """Change a single unit. Validates fuel/chaff/flare against airframe caps; supports ammo_type."""
    m = mission(mission_id)
    _s, _c, cat, g, u = find_unit(m, unit_name)
    if cat in ("plane", "helicopter"):
        ut = u.unit_type
        fmax = getattr(ut, "fuel_max", None)
        if fuel_kg is not None:
            if fuel_kg < 0 or (fmax is not None and fuel_kg > fmax):
                raise ValueError(f"fuel_kg={fuel_kg} out of range 0..{fmax} kg for {u.type}.")
        ctot = getattr(ut, "charge_total", None)
        c_sz = getattr(ut, "chaff_charge_size", None)
        f_sz = getattr(ut, "flare_charge_size", None)
        if chaff is not None:
            max_chaff = int(ctot // c_sz) if ctot and c_sz else None
            if chaff < 0 or (max_chaff is not None and chaff > max_chaff):
                raise ValueError(f"chaff={chaff} out of range 0..{max_chaff} for {u.type}.")
        if flare is not None:
            max_flare = int(ctot // f_sz) if ctot and f_sz else None
            if flare < 0 or (max_flare is not None and flare > max_flare):
                raise ValueError(f"flare={flare} out of range 0..{max_flare} for {u.type}.")

    touch(mission_id)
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
    if ammo_type is not None and cat in ("plane", "helicopter"):
        u.ammo_type = int(ammo_type)
    for attr, val in (("onboard_num", onboard_num), ("fuel", fuel_kg), ("chaff", chaff), ("flare", flare),
                      ("gun", gun_percent), ("player_can_drive", player_can_drive)):
        if val is not None:
            setattr(u, attr, val)
    from ..core import unit_dict
    return unit_dict(u, cat)


@mcp.tool()
def set_group_callsign(mission_id: str, group_name: str, callsign: str | int, flight_number: int = 1) -> dict:
    """Set the callsign of a flight: western as a name ('Enfield', 'Texaco' ...) or eastern as a number."""
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if cat not in ("plane", "helicopter"):
        raise ValueError("Callsigns only exist for planes/helicopters.")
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
                    raise ValueError(f"Unknown callsign '{callsign}'. Examples: {pool[:40]}")
                idx = 1
            u.callsign_dict = {1: idx, 2: flight_number, 3: i, "name": f"{str(callsign).capitalize()}{flight_number}{i}"}
    return {"group": group_name, "callsigns": [u.callsign_as_str() for u in g.units]}


@mcp.tool()
def list_liveries(unit_type_id: str, country_name: str | None = None) -> list[dict[str, str]]:
    """Liveries of an aircraft/vehicle type from your DCS installation and Saved Games."""
    from dcs.liveries.liverycache import LiveryCache
    for cat in ("plane", "helicopter", "vehicle", "ship"):
        try:
            t = unit_type(cat, unit_type_id)
            break
        except ValueError:
            t = None
    if t is None:
        raise ValueError(f"Unknown type '{unit_type_id}'.")
    lid = getattr(t, "livery_name", None) or t.id
    out = []
    for lv in sorted(LiveryCache.for_unit(lid)):
        if country_name and not lv.valid_for_country(country_name):
            continue
        out.append({"id": lv.id, "name": lv.name, "countries": ",".join(lv.countries or []) or "all"})
    return out


@mcp.tool()
def set_livery(mission_id: str, group_name: str, livery_id: str, unit_name: str | None = None) -> dict[str, Any]:
    """Set a livery (ID from list_liveries) for all units of a group or for one unit."""
    m = touch(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    targets = [u for u in g.units if unit_name is None or str(u.name) == unit_name]
    for u in targets:
        u.livery_id = livery_id
    return {"group": group_name, "units": [str(u.name) for u in targets], "livery": livery_id}


@mcp.tool()
def set_transportable(mission_id: str, group_name: str, transportable: bool = True) -> dict[str, Any]:
    """Set the Mission Editor checkbox 'Transportable' on the units of a ground group (for player
    helicopters that load troops via the F10 menu). AI lifts do not need it: use make_troop_transport."""
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if cat != "vehicle":
        raise ValueError("Only ground groups can be transported.")
    for u in g.units:
        u.transportable = {"randomTransportable": False} if transportable else None
    return {"group": group_name, "transportable": transportable}


@mcp.tool()
def list_templates(contains: str | None = None, kind: str | None = None,
                   country: str | None = None) -> list[dict[str, Any]]:
    """Mission Editor group templates (SAM batteries, armor, ships ...) from your installation and Saved Games."""
    out = []
    for name, t in sorted(ed_data.me_templates_detailed().items()):
        if contains and contains.lower() not in name.lower():
            continue
        if kind and str(t.get("type") or "").lower() != kind.lower():
            continue
        ctry_name = ed_data.template_country(t)
        if country and (not ctry_name or ctry_name.lower() != country.lower()):
            continue
        units = t.get("units") or []
        out.append({
            "name": name,
            "type": t.get("type"),
            "source": t.get("_source", "shipped"),
            "country": ctry_name,
            "placeable": t.get("type") in ("vehicle", "ship"),
            "units": len(units),
            "unit_types": sorted({u.get("name") for u in units}),
        })
    return out


@mcp.tool()
def add_template_group(mission_id: str, template_name: str, country_name: str | None = None,
                       position: dict | None = None, heading_deg: float = 0,
                       group_name: str | None = None, skill_level: str | None = None,
                       terrain_check: bool = True, slope_threshold_deg: float = 10.0,
                       clear_trees: bool | None = None) -> dict[str, Any]:
    """Place a vehicle or ship group from a Mission Editor template (list_templates), rotated by heading_deg.

    If country_name is omitted, uses the template's own country. terrain_check refuses land placements on water
    or slopes steeper than slope_threshold_deg, and ship templates on dry land. clear_trees defaults to on for
    vehicle templates containing AD/radar units (refuses clear_trees=False there) and off otherwise.
    """
    from .sites import clear_trees_at, place_template
    if position is None:
        raise ValueError("position is required.")
    m = mission(mission_id)
    templates = ed_data.me_templates_detailed()
    key = next((k for k in templates if k.lower() == template_name.lower()), None)
    if key is None:
        hits = [k for k in templates if template_name.lower() in k.lower()]
        raise ValueError(f"Template '{template_name}' not found. Similar: {hits or list(templates)[:20]}")
    tmpl = templates[key]
    kind = tmpl.get("type")
    if kind == "ship" and clear_trees is True:
        raise ValueError("clear_trees only applies to vehicle templates.")

    if country_name is not None:
        ctry = country(m, country_name)
    else:
        default_c = ed_data.template_country(tmpl)
        if not default_c:
            raise ValueError(f"Template '{key}' has no default country; specify country_name.")
        ctry = country(m, default_c)

    has_ad = False
    if kind == "vehicle":
        for u in tmpl.get("units") or []:
            try:
                vt = unit_type("vehicle", u.get("name", ""))
                if _is_ad_or_radar(vt):
                    has_ad = True
                    break
            except ValueError:
                pass
    if has_ad and clear_trees is False:
        raise ValueError(
            f"Template '{key}' contains air-defense/radar units; clear_trees=False is refused "
            f"(trees blind radar and missiles)."
        )

    origin = to_point(m, position)
    sk = skill(skill_level) if skill_level else None
    g = place_template(m, key, ctry, origin, heading_deg, group_name or key, sk,
                       check=(slope_threshold_deg if terrain_check else None))
    touch(mission_id)
    res = _info(m, g)
    res["template"] = key
    if getattr(g, "_terrain", None) is not None:
        res["terrain"] = g._terrain
    if getattr(g, "_missing_types", None):
        res["skipped_unknown_types"] = g._missing_types
    if kind == "vehicle" and (clear_trees is True or (clear_trees is None and has_ad)):
        fp = max((origin.distance_to_point(u.position) for u in g.units), default=0)
        res["tree_clear"] = clear_trees_at(m, origin, max(fp * 0.75, 100), str(g.name),
                                           session_obj=session(mission_id), group_id=g.id)
    return res


@mcp.tool()
def set_country_coalition(mission_id: str, country_name: str, coalition: str) -> dict[str, Any]:
    """Assign a country to a side (blue, red, neutrals). The country's groups move with it."""
    m = touch(mission_id)
    side = {"neutral": "neutrals"}.get(coalition.lower(), coalition.lower())
    if side not in m.coalition:
        raise ValueError(f"Unknown side '{coalition}': {list(m.coalition)}")
    current = side_of_country(m, country_name)
    if current is None:
        from dcs import countries
        cls = next((c for c in vars(countries).values() if isinstance(c, type) and getattr(c, "name", "").lower()
                    == country_name.lower()), None)
        if cls is None:
            raise ValueError(f"Unknown country '{country_name}'.")
        m.coalition[side].add_country(cls())
    elif current != side:
        c = country(m, country_name)
        del m.coalition[current].countries[c.name]
        m.coalition[side].add_country(c)
    return {"country": country_name, "coalition": side}


@mcp.tool()
def apply_default_coalitions(mission_id: str) -> dict[str, Any]:
    """Apply DCS Mission Editor default_coalitions.lua sides to this mission's countries."""
    from dcs import coalition as _dcoal, countries

    m = mission(mission_id)
    defaults = ed_data.default_coalitions()
    if not defaults:
        return {
            "applied": False,
            "source": "none",
            "reason": "default_coalitions.lua not found in Saved Games or DCS install",
            "counts": {s: (len(m.coalition[s].countries) if s in m.coalition else 0) for s in ("blue", "red", "neutrals")},
        }
    touch(mission_id)
    moved, added = 0, 0
    seen: set[str] = set()
    for raw_side, entries in defaults.items():
        side = {"neutral": "neutrals"}.get(str(raw_side).lower(), str(raw_side).lower())
        if side not in ("blue", "red", "neutrals") or not isinstance(entries, (list, dict)):
            continue
        if side not in m.coalition:
            m.coalition[side] = _dcoal.Coalition(side, {"x": 0, "y": 0})
        seq = entries.values() if isinstance(entries, dict) else entries
        for entry in seq:
            if entry is None:
                continue
            cls = None
            if isinstance(entry, (int, float)) and not isinstance(entry, bool):
                cls = countries.country_dict.get(int(entry))
            elif isinstance(entry, str):
                if entry.isdigit():
                    cls = countries.country_dict.get(int(entry))
                else:
                    cls = next(
                        (
                            c
                            for c in vars(countries).values()
                            if isinstance(c, type) and getattr(c, "name", "").lower() == entry.lower()
                        ),
                        None,
                    )
            if cls is None:
                continue
            cname = cls.name
            if cname in seen:
                continue
            seen.add(cname)
            cur = side_of_country(m, cname)
            if cur is None:
                m.coalition[side].add_country(cls())
                added += 1
            elif cur != side:
                cobj = country(m, cname)
                del m.coalition[cur].countries[cobj.name]
                m.coalition[side].add_country(cobj)
                moved += 1
    return {
        "applied": True,
        "moved": moved,
        "added": added,
        "counts": {s: (len(m.coalition[s].countries) if s in m.coalition else 0) for s in ("blue", "red", "neutrals")},
    }


@mcp.tool()
def configure_carrier(
    mission_id: str,
    group_name: str,
    tacan_channel: int | None = None,
    tacan_band: str = "X",
    tacan_callsign: str = "CVN",
    icls_channel: int | None = None,
    link4_mhz: float | None = None,
    acls: bool = False,
    atc_freq_mhz: float | None = None,
    into_wind: bool = False,
    target_wod_knots: float = 25.0,
    leg_nm: float = 20.0,
    recovery_tanker: bool = False,
    tanker_type: str = "S-3B Tanker",
    tanker_altitude_m: float = 2438.0,
    tanker_speed_knots: float = 270.0,
    tanker_tacan_channel: int | None = None,
    tanker_tacan_band: str = "X",
    tanker_tacan_callsign: str = "ARC",
    tanker_freq_mhz: float | None = None,
    terrain_check: bool = True,
) -> dict[str, Any]:
    """Configure carrier/LHA recovery ops: TACAN, ICLS, Link4, ACLS, ATC freq, into-the-wind BRC leg, and recovery tanker.

    into_wind=True turns the carrier into the surface wind (BRC = wind_to + 180 deg) with a steam leg calculated
    to achieve target_wod_knots (wind-over-deck), verifying all samples along the leg remain on water when terrain_check=True.
    """
    from dcs.point import MovingPoint
    from . import flights, loadouts, terrain

    m = mission(mission_id)
    _side, ctry, cat, g = find_group(m, group_name)
    if cat != "ship":
        raise ValueError(f"Group '{group_name}' is a {cat} group, expected a ship group.")
    if not g.units or not g.points:
        raise ValueError(f"Ship group '{group_name}' has no units or route waypoints.")

    if tacan_channel is not None:
        if not 1 <= int(tacan_channel) <= 126:
            raise ValueError(f"tacan_channel {tacan_channel} out of range 1..126.")
        if tacan_band.upper() not in ("X", "Y"):
            raise ValueError(f"tacan_band must be 'X' or 'Y', got '{tacan_band}'.")
    if icls_channel is not None and not 1 <= int(icls_channel) <= 20:
        raise ValueError(f"icls_channel {icls_channel} out of range 1..20.")
    if link4_mhz is not None and not 225.0 <= float(link4_mhz) <= 400.0:
        raise ValueError(f"link4_mhz {link4_mhz} out of UHF Link-4 range 225..400 MHz.")
    if atc_freq_mhz is not None and float(atc_freq_mhz) <= 0:
        raise ValueError(f"atc_freq_mhz must be positive, got {atc_freq_mhz}.")
    if leg_nm <= 0:
        raise ValueError("leg_nm must be > 0.")
    if target_wod_knots < 0:
        raise ValueError("target_wod_knots must be >= 0.")

    if recovery_tanker:
        unit_type("plane", tanker_type)
        if tanker_freq_mhz is not None and not loadouts.is_freq_valid_for_airframe(tanker_type, float(tanker_freq_mhz)):
            raise ValueError(f"tanker_freq_mhz {tanker_freq_mhz} is out of radio range for '{tanker_type}'.")
        if tanker_tacan_channel is not None:
            if not 1 <= int(tanker_tacan_channel) <= 126:
                raise ValueError(f"tanker_tacan_channel {tanker_tacan_channel} out of range 1..126.")
            if tanker_tacan_band.upper() not in ("X", "Y"):
                raise ValueError(f"tanker_tacan_band must be 'X' or 'Y', got '{tanker_tacan_band}'.")

    wind_info: dict[str, Any] | None = None
    p0 = g.units[0].position
    p1 = None
    th = m.terrain.__class__.__name__
    if into_wind:
        wind = m.weather.wind_at_ground
        wind_kts = float(wind.speed) / 0.514444
        brc_deg = (
            (float(wind.direction) + 180.0) % 360.0
            if wind.speed > 0
            else float(getattr(g.units[0], "heading", 0.0) or 0.0) % 360.0
        )
        if target_wod_knots == 0:
            ship_speed_kts = 0.0
        else:
            ship_speed_kts = min(30.0, max(5.0, float(target_wod_knots) - wind_kts))
        actual_wod_kts = round(wind_kts + ship_speed_kts, 1)
        p1 = p0.point_from_heading(brc_deg, float(leg_nm) * 1852.0)
        if terrain_check:
            for i in range(1, 11):
                frac = i / 10.0
                sample_pt = p0.point_from_heading(brc_deg, float(leg_nm) * 1852.0 * frac)
                if not terrain.sample(th, sample_pt)["is_water"]:
                    raise ValueError(
                        f"Carrier '{group_name}' recovery leg ({leg_nm} nm on BRC {round(brc_deg)} deg) "
                        f"crosses land at {round(float(leg_nm) * frac, 1)} nm. Pass terrain_check=False to override."
                    )
        wind_info = {
            "brc_deg": round(brc_deg, 1),
            "wind_kts": round(wind_kts, 1),
            "ship_speed_kts": round(ship_speed_kts, 1),
            "wod_kts": actual_wod_kts,
            "leg_nm": float(leg_nm),
            "leg_end": {"x": round(p1.x, 1), "y": round(p1.y, 1)},
        }

    touch(mission_id)
    u0 = g.units[0]
    wp0 = g.points[0]

    def _replace_wrapped(tasks_list: list[Any], action_id: str, new_cmd: Any) -> None:
        tasks_list[:] = [
            t for t in tasks_list
            if not (
                getattr(t, "id", None) == "WrappedAction"
                and hasattr(t, "dict")
                and t.dict().get("params", {}).get("action", {}).get("id") == action_id
            )
        ]
        tasks_list.append(new_cmd)

    if tacan_channel is not None:
        _replace_wrapped(
            wp0.tasks,
            "ActivateBeacon",
            task.ActivateBeaconCommand(
                channel=int(tacan_channel),
                modechannel=tacan_band.upper(),
                callsign=tacan_callsign,
                bearing=True,
                unit_id=u0.id,
                aa=False,
            ),
        )
    if icls_channel is not None:
        _replace_wrapped(
            wp0.tasks,
            "ActivateICLS",
            task.ActivateICLSCommand(channel=int(icls_channel), unit_id=u0.id),
        )
    if link4_mhz is not None:
        l4 = task.ActivateLink4Command(frequency=int(round(float(link4_mhz))), unit_id=u0.id)
        l4.params["action"]["params"]["frequency"] = int(round(float(link4_mhz) * 1e6))
        _replace_wrapped(wp0.tasks, "ActivateLink4", l4)
    if acls:
        _replace_wrapped(wp0.tasks, "ActivateACLS", task.ActivateACLSCommand(unit_id=u0.id))
    if atc_freq_mhz is not None:
        hz = int(round(float(atc_freq_mhz) * 1e6))
        for u in g.units:
            if hasattr(u, "set_frequency"):
                u.set_frequency(hz)
        g.frequency = float(atc_freq_mhz)
        _replace_wrapped(
            wp0.tasks,
            "SetFrequency",
            task.SetFrequencyCommand(frequency=float(atc_freq_mhz), modulation=task.Modulation.AM, power=10),
        )

    if wind_info is not None and p1 is not None:
        brc_deg = wind_info["brc_deg"]
        speed_ms = wind_info["ship_speed_kts"] * 0.514444
        for u in g.units:
            u.heading = brc_deg
        wp0.speed = speed_ms
        wp1 = MovingPoint(p1)
        wp1.type = "Turning Point"
        wp1.action = PointAction.TurningPoint
        wp1.alt = 0
        wp1.speed = speed_ms
        wp1.ETA_locked = False
        wp1.speed_locked = True
        wp1.name = "Recovery Leg"
        g.points = [wp0, wp1]

    tanker_info: dict[str, Any] | None = None
    if recovery_tanker:
        _, tg, t_alt, t_spd = flights.build_flight(
            mission_id,
            "Refueling",
            ctry.name,
            tanker_type,
            **flights._kw(
                f"{g.name} Recovery Tanker",
                1,
                "air",
                None,
                {"x": p0.x, "y": p0.y},
                float(tanker_altitude_m),
                float(tanker_speed_knots) * 1.852,
                None,
                False,
                None,
                False,
                None,
                None,
                tanker_freq_mhz,
                None,
                False,
                terrain_check=False,
            ),
        )
        tg.points[0].tasks.append(
            task.RecoveryTanker(g.id, speed=float(tanker_speed_knots) * 0.514444, altitude=float(tanker_altitude_m),
                                lastWaypoint=None)
        )
        if tanker_tacan_channel is not None:
            tg.points[0].tasks.append(
                task.ActivateBeaconCommand(
                    channel=int(tanker_tacan_channel),
                    modechannel=tanker_tacan_band.upper(),
                    callsign=tanker_tacan_callsign,
                    bearing=True,
                    unit_id=tg.units[0].id,
                    aa=True,
                )
            )
        hold_pt = p1 if p1 is not None else p0.point_from_heading(float(getattr(u0, "heading", 0.0) or 0.0), 9260.0)
        flights._wp(m, tg, hold_pt, t_alt, t_spd, "Recovery Station")
        tanker_info = {
            "group": str(tg.name),
            "type": tanker_type,
            "altitude_m": float(tanker_altitude_m),
            "speed_knots": float(tanker_speed_knots),
            "tacan": f"{int(tanker_tacan_channel)}{tanker_tacan_band.upper()} {tanker_tacan_callsign}"
            if tanker_tacan_channel is not None
            else None,
            "frequency_mhz": tanker_freq_mhz,
        }

    return {
        "group": str(g.name),
        "tacan": f"{int(tacan_channel)}{tacan_band.upper()} {tacan_callsign}" if tacan_channel is not None else None,
        "icls_channel": int(icls_channel) if icls_channel is not None else None,
        "link4_mhz": float(link4_mhz) if link4_mhz is not None else None,
        "acls": bool(acls),
        "atc_freq_mhz": float(atc_freq_mhz) if atc_freq_mhz is not None else None,
        "into_wind": wind_info,
        "recovery_tanker": tanker_info,
    }
