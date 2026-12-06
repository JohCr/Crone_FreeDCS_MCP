"""Flight builders: one call creates the group, start, route and matching tasks for a role."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import dcs
from dcs import task
from dcs.mission import StartType
from dcs.point import MovingPoint, PointAction, PointProperties

from ..core import (country, find_group, find_unit, group_dict, main_task, mcp, mission, to_point, touch,
                    unique_group_name, unit_type)
from .groups import skill
from .read import _airport, _check_pad_type, _landing_site, get_route, land_point

_STARTS = {"cold": StartType.Cold, "ramp": StartType.Cold, "hot": StartType.Warm, "warm": StartType.Warm,
           "runway": StartType.Runway}


def _aircraft(type_id: str):
    try:
        return unit_type("plane", type_id)
    except ValueError:
        return unit_type("helicopter", type_id)


def _wp(m, g, pos, alt, speed_kmh, name=None, action=PointAction.TurningPoint) -> MovingPoint:
    mp = MovingPoint(to_point(m, pos) if isinstance(pos, dict) else pos)
    mp.type = "Turning Point"
    mp.action = action
    mp.alt = alt
    mp.alt_type = "RADIO" if g.units[0].unit_type.helicopter else "BARO"
    mp.speed = speed_kmh / 3.6
    mp.ETA_locked = False
    mp.properties = PointProperties()
    if name:
        mp.name = name
    g.points.append(mp)
    return mp


def build_flight(mission_id: str, role: str, country_name: str, aircraft_type: str, *,
                 group_name: str | None, group_size: int, start: str, airfield: str | None,
                 position: dict | None, altitude_m: float | None, speed_kmh: float | None,
                 skill_level: str | None, client: bool, loadout_name: str | None,
                 default_loadout: bool, route: list[dict] | None, land_at: str | None,
                 frequency_mhz: float | None, callsign: str | None, late_activation: bool,
                 parking_ids: list[int] | None = None, uncontrolled: bool = False,
                 terrain_check: bool = True):
    from . import loadouts
    from .terrain import sample

    m = mission(mission_id)
    ctry = country(m, country_name)
    at = _aircraft(aircraft_type)
    mt = main_task(role) if role != "Nothing" else task.Nothing
    if mt not in at.tasks and mt is not task.Nothing:
        raise ValueError(f"{at.id} cannot fly the role {role} according to DCS: {[t.name for t in at.tasks]}")
    if client and not getattr(at, "flyable", False):
        raise ValueError(f"'{at.id}' is not flyable in DCS; set client=False for AI flights.")
    if frequency_mhz is not None and not loadouts.is_freq_valid_for_airframe(at, float(frequency_mhz)):
        raise ValueError(f"Frequency {frequency_mhz} MHz is not valid for {at.id}'s radios.")
    sk = skill(skill_level) if skill_level else None

    heli = at.helicopter
    alt = altitude_m if altitude_m is not None else (300 if heli else 6000)
    spd = speed_kmh if speed_kmh is not None else (200 if heli else 750)
    start_pt = None
    pad = None
    slots = None
    kind = None
    site = None
    if start == "air":
        if position is None:
            raise ValueError("An air start needs position.")
        start_pt = to_point(m, position)
        if terrain_check:
            s = sample(m.terrain.__class__.__name__, start_pt)
            if s.get("available") and float(alt) < s["elevation_m"] + 50.0:
                raise ValueError(
                    f"Air start altitude {alt} m is below terrain ({s['elevation_m']} m + 50 m margin). "
                    f"Raise altitude_m or pass terrain_check=False."
                )
    else:
        if not airfield:
            raise ValueError("A ground start needs airfield: an airfield (list_airfields) or a FARP/ship (list_helipads).")
        if start not in _STARTS:
            raise ValueError(f"start: air, {', '.join(_STARTS)}")
        kind, site = _landing_site(m, airfield)
        if kind == "pad":
            cat, _pg, pu = site
            _check_pad_type(cat, pu, at)
            if parking_ids:
                raise ValueError("parking_ids only apply to airfields; FARPs and ships assign their own spots.")
            pad = SimpleNamespace(position=pu.position, units=[pu])
        else:
            slots = _slots(site, at, parking_ids, group_size, start)
    if land_at:
        _landing_site(m, land_at)
    route_pts = [(wp, to_point(m, wp["position"])) for wp in (route or [])]

    touch(mission_id)
    name = unique_group_name(m, group_name or f"{role} {at.id}")
    if start == "air":
        g = m.flight_group_inflight(ctry, name, at, start_pt, int(alt), speed=spd, maintask=mt,
                                    group_size=group_size)
    elif kind == "pad":
        g = m.flight_group_from_unit(ctry, name, at, pad, maintask=mt, start_type=_STARTS[start],
                                     group_size=group_size)
    else:
        g = m.flight_group_from_airport(ctry, name, at, site, maintask=mt, start_type=_STARTS[start],
                                        group_size=group_size, parking_slots=slots)
    if not default_loadout:
        g.reset_loadout()
    if loadout_name:
        g.load_loadout(loadout_name)
    if sk is not None:
        g.set_skill(sk)
    if client:
        for u in g.units:
            u.set_client()
    if frequency_mhz is not None:
        loadouts.apply_group_frequency(g, float(frequency_mhz))
    if callsign:
        from .groups import set_group_callsign
        set_group_callsign(mission_id, str(g.name), callsign)
    g.late_activation = late_activation
    if uncontrolled:
        g.uncontrolled = True
    for wp, pt in route_pts:
        _wp(m, g, pt, wp.get("altitude_m", alt), wp.get("speed_kmh", spd), wp.get("name"))
    return m, g, alt, spd


def _slots(ap, at, parking_ids, group_size, start):
    """Parking slots for parking_ids (crossroad ids from list_parking_spots); None = automatic."""
    if not parking_ids:
        return None
    if start == "runway":
        raise ValueError("parking_ids do not apply to a runway start.")
    n = min(group_size, at.group_size_max)
    if len(parking_ids) < n:
        raise ValueError(f"parking_ids: {n} aircraft need {n} spots, got {len(parking_ids)}.")
    by_id = {s.crossroad_idx: s for s in ap.parking_slots}
    out = []
    for pid in parking_ids[:n]:
        s = by_id.get(int(pid))
        if s is None:
            raise ValueError(f"Parking spot {pid} does not exist at {ap.name} (list_parking_spots).")
        if s.unit_id is not None:
            raise ValueError(f"Parking spot {pid} at {ap.name} is already taken by unit {s.unit_id}.")
        if at.helicopter and not s.helicopter or not at.helicopter and not s.airplanes:
            raise ValueError(f"Parking spot {pid} at {ap.name} does not take {'helicopters' if at.helicopter else 'planes'}.")
        if getattr(at, "large_parking_slot", False) and not s.large:
            raise ValueError(f"Parking spot {pid} at {ap.name} is too small for {at.id}.")
        out.append(s)
    return out


def _finish(m, g, alt, spd, land_at: str | None) -> None:
    """Final landing at an airfield or on a FARP/ship pad."""
    if land_at:
        mp = land_point(m, land_at, spd)
        mp.ETA_locked = False
        g.add_point(mp)


def _result(mission_id: str, m, g, note: str | None = None) -> dict[str, Any]:
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["route"] = get_route(mission_id, str(g.name))
    if note:
        d["note"] = note
    return d


_COMMON_DOC = """
    Common parameters: start = air | cold | hot | runway; airfield for a ground start, position for an air start;
    airfield can also be a FARP/helipad or a ship with a deck (list_helipads); planes only start from carriers.
    parking_ids = parking spot ids from list_parking_spots (one per aircraft, airfields only).
    route = list of {position, altitude_m?, speed_kmh?, name?} before the role leg;
    land_at = airfield, FARP or ship to land at the end.
    As in the editor, flights are unarmed unless loadout_name (list_role_loadouts) or default_loadout=True is given.
    client=True makes every aircraft playable (otherwise AI). uncontrolled=True sets cold AI flights inactive until Start.
    terrain_check=True refuses air starts below exported terrain elevation + 50 m.
"""


def _common(fn):
    fn.__doc__ = (fn.__doc__ or "") + _COMMON_DOC
    return mcp.tool()(fn)


def _orbit(m, g, alt, spd, start_pos, end_pos=None, pattern="race_track"):
    p1 = _wp(m, g, start_pos, alt, spd, "Orbit start")
    pat = task.OrbitAction.OrbitPattern.RaceTrack if end_pos and pattern == "race_track" else \
        task.OrbitAction.OrbitPattern.Circle
    p1.tasks.append(task.OrbitAction(int(alt), int(spd), pat))
    if end_pos:
        _wp(m, g, end_pos, alt, spd, "Orbit end")
    return p1


@_common
def create_cap_flight_v2(mission_id: str, country_name: str, aircraft_type: str, patrol_start: dict,
                         patrol_end: dict | None = None, engage_range_km: float = 80, group_name: str | None = None,
                         group_size: int = 2, start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None,
                         position: dict | None = None, altitude_m: float | None = None,
                         speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                         loadout_name: str | None = None, default_loadout: bool = False,
                         route: list[dict] | None = None, land_at: str | None = None,
                         frequency_mhz: float | None = None, callsign: str | None = None,
                         late_activation: bool = False, uncontrolled: bool = False,
                         terrain_check: bool = True) -> dict[str, Any]:
    """Combat Air Patrol: racetrack between patrol_start and patrol_end, engages air targets in range."""
    m, g, alt, spd = build_flight(mission_id, "CAP", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids,
                                  position=position or patrol_start, altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation,
                                  uncontrolled=uncontrolled, terrain_check=terrain_check)
    g.points[0].tasks.append(task.EngageTargets(int(engage_range_km * 1000), [task.Targets.All.Air]))
    _orbit(m, g, alt, spd, patrol_start, patrol_end)
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_fighter_sweep_flight_v2(mission_id: str, country_name: str, aircraft_type: str, sweep_points: list[dict],
                                   engage_range_km: float = 80, group_name: str | None = None,
                                   group_size: int = 2, start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None,
                                   position: dict | None = None, altitude_m: float | None = None,
                                   speed_kmh: float | None = None, skill_level: str | None = None,
                                   client: bool = False, loadout_name: str | None = None,
                                   default_loadout: bool = False, route: list[dict] | None = None,
                                   land_at: str | None = None, frequency_mhz: float | None = None,
                                   callsign: str | None = None, late_activation: bool = False,
                                   uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Fighter sweep: flies the sweep_points and engages air targets along the way."""
    m, g, alt, spd = build_flight(mission_id, "FighterSweep", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids,
                                  position=position or sweep_points[0], altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation,
                                  uncontrolled=uncontrolled, terrain_check=terrain_check)
    g.points[0].tasks.append(task.EngageTargets(int(engage_range_km * 1000), [task.Targets.All.Air]))
    for i, p in enumerate(sweep_points, 1):
        _wp(m, g, p, alt, spd, f"Sweep {i}")
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_intercept_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                               target_group: str | None = None, intercept_point: dict | None = None,
                               engage_range_km: float = 100, group_name: str | None = None, group_size: int = 2,
                               start: str = "hot", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                               altitude_m: float | None = None, speed_kmh: float | None = None,
                               skill_level: str | None = None, client: bool = False,
                               loadout_name: str | None = None, default_loadout: bool = False,
                               route: list[dict] | None = None, land_at: str | None = None,
                               frequency_mhz: float | None = None, callsign: str | None = None,
                               late_activation: bool = False, uncontrolled: bool = False,
                               terrain_check: bool = True) -> dict[str, Any]:
    """Intercept: against a target group (AttackGroup) or air targets in general around intercept_point."""
    m, g, alt, spd = build_flight(mission_id, "Intercept", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids, position=position,
                                  altitude_m=altitude_m, speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                                  loadout_name=loadout_name, default_loadout=default_loadout, route=route,
                                  land_at=land_at, frequency_mhz=frequency_mhz, callsign=callsign,
                                  late_activation=late_activation, uncontrolled=uncontrolled,
                                  terrain_check=terrain_check)
    if target_group:
        tg = find_group(m, target_group)[3]
        p = _wp(m, g, intercept_point or tg.units[0].position, alt, spd, "Intercept")
        p.tasks.append(task.AttackGroup(tg.id))
    else:
        g.points[0].tasks.append(task.EngageTargets(int(engage_range_km * 1000), [task.Targets.All.Air]))
        if intercept_point:
            _wp(m, g, intercept_point, alt, spd, "Intercept")
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_escort_flight_v2(mission_id: str, country_name: str, aircraft_type: str, escort_group: str,
                            engage_range_km: float = 60, offset_m: dict | None = None,
                            group_name: str | None = None, group_size: int = 2, start: str = "air",
                            airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                            altitude_m: float | None = None, speed_kmh: float | None = None,
                            skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                            default_loadout: bool = False, route: list[dict] | None = None,
                            land_at: str | None = None, frequency_mhz: float | None = None,
                            callsign: str | None = None, late_activation: bool = False,
                            uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Escort for escort_group up to its last waypoint. offset_m {"x":-500,"y":200,"z":300}."""
    m, g, alt, spd = build_flight(mission_id, "Escort", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids,
                                  position=position, altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation,
                                  uncontrolled=uncontrolled, terrain_check=terrain_check)
    eg = find_group(m, escort_group)[3]
    if position is None and start == "air":
        pass
    target_wp = g.points[-1] if len(g.points) > 1 else _wp(m, g, eg.units[0].position, alt, spd, "Join")
    target_wp.tasks.append(task.EscortTaskAction(eg.id, int(engage_range_km * 1000), len(eg.points),
                                                 position=offset_m or {"x": -500, "y": 0, "z": 200}))
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_cas_flight(mission_id: str, country_name: str, aircraft_type: str, target_area: dict,
                      radius_m: float = 5000, target_types: list[str] | None = None, group_name: str | None = None,
                      group_size: int = 2, start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None,
                      position: dict | None = None, altitude_m: float | None = None,
                      speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                      loadout_name: str | None = None, default_loadout: bool = False,
                      route: list[dict] | None = None, land_at: str | None = None,
                      frequency_mhz: float | None = None, callsign: str | None = None,
                      late_activation: bool = False, uncontrolled: bool = False,
                      terrain_check: bool = True) -> dict[str, Any]:
    """Close air support: orbits over target_area and engages ground targets within the radius.

    target_types defaults to ['GroundUnits']; e.g. ['GroundUnits.GroundVehicles'].
    """
    from .route import _target_type
    m, g, alt, spd = build_flight(mission_id, "CAS", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids,
                                  position=position, altitude_m=altitude_m if altitude_m is not None else 4000,
                                  speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                                  loadout_name=loadout_name, default_loadout=default_loadout, route=route,
                                  land_at=land_at, frequency_mhz=frequency_mhz, callsign=callsign,
                                  late_activation=late_activation, uncontrolled=uncontrolled,
                                  terrain_check=terrain_check)
    tp = to_point(m, target_area)
    p = _wp(m, g, tp, alt, spd, "CAS")
    p.tasks.append(task.EngageTargetsInZone(tp, int(radius_m),
                                            [_target_type(t) for t in (target_types or ["GroundUnits"])]))
    p.tasks.append(task.OrbitAction(int(alt), int(spd), task.OrbitAction.OrbitPattern.Circle))
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


def _attack_flight(mission_id, role, country_name, aircraft_type, kw, make_tasks, ingress_name="Attack"):
    m, g, alt, spd = build_flight(mission_id, role, country_name, aircraft_type, **kw)
    tasks_, target_pos = make_tasks(m)
    p = _wp(m, g, target_pos, alt, spd, ingress_name)
    p.tasks.extend(tasks_)
    _finish(m, g, alt, spd, kw["land_at"])
    return _result(mission_id, m, g)


def _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level, client,
        loadout_name, default_loadout, route, land_at, frequency_mhz, callsign, late_activation, parking_ids=None,
        uncontrolled=False, terrain_check=True):
    return dict(group_name=group_name, group_size=group_size, start=start, airfield=airfield, parking_ids=parking_ids, position=position,
                altitude_m=altitude_m, speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                loadout_name=loadout_name, default_loadout=default_loadout, route=route, land_at=land_at,
                frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation,
                uncontrolled=uncontrolled, terrain_check=terrain_check)


@_common
def create_ground_attack_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                                   target_group: str | None = None, target_point: dict | None = None,
                                   weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                                   start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                                   altitude_m: float | None = None, speed_kmh: float | None = None,
                                   skill_level: str | None = None, client: bool = False,
                                   loadout_name: str | None = None, default_loadout: bool = False,
                                   route: list[dict] | None = None, land_at: str | None = None,
                                   frequency_mhz: float | None = None, callsign: str | None = None,
                                   late_activation: bool = False, uncontrolled: bool = False,
                                   terrain_check: bool = True) -> dict[str, Any]:
    """Ground attack on a group (AttackGroup) or a point (Bombing)."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        if target_group:
            tg = find_group(m, target_group)[3]
            return [task.AttackGroup(tg.id, weapon_type=wt)], tg.units[0].position
        if target_point is None:
            raise ValueError("Give target_group or target_point.")
        tp = to_point(m, target_point)
        return [task.Bombing(tp, weapon_type=wt)], tp
    return _attack_flight(mission_id, "GroundAttack", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation, parking_ids, uncontrolled=uncontrolled, terrain_check=terrain_check),
                          mk)


@_common
def create_pinpoint_strike_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_point: dict,
                                     attack_map_object: bool = False, weapon_type: str = "Auto",
                                     group_name: str | None = None, group_size: int = 2, start: str = "air",
                                     airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                                     altitude_m: float | None = None, speed_kmh: float | None = None,
                                     skill_level: str | None = None, client: bool = False,
                                     loadout_name: str | None = None, default_loadout: bool = False,
                                     route: list[dict] | None = None, land_at: str | None = None,
                                     frequency_mhz: float | None = None, callsign: str | None = None,
                                     late_activation: bool = False, uncontrolled: bool = False,
                                     terrain_check: bool = True) -> dict[str, Any]:
    """Precision strike on a point; attack_map_object=True attacks the map object there (building, bridge)."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        tp = to_point(m, target_point)
        t = task.AttackMapObject(tp, weapon_type=wt) if attack_map_object else task.Bombing(tp, weapon_type=wt)
        return [t], tp
    return _attack_flight(mission_id, "PinpointStrike", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation, parking_ids, uncontrolled=uncontrolled, terrain_check=terrain_check),
                          mk, "Strike")


@_common
def create_runway_attack_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_airfield: str,
                                   weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                                   start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                                   altitude_m: float | None = None, speed_kmh: float | None = None,
                                   skill_level: str | None = None, client: bool = False,
                                   loadout_name: str | None = None, default_loadout: bool = False,
                                   route: list[dict] | None = None, land_at: str | None = None,
                                   frequency_mhz: float | None = None, callsign: str | None = None,
                                   late_activation: bool = False, uncontrolled: bool = False,
                                   terrain_check: bool = True) -> dict[str, Any]:
    """Runway attack on target_airfield (BombingRunway)."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        ap = _airport(m, target_airfield)
        return [task.BombingRunway(ap.id, weapon_type=wt)], ap.position
    return _attack_flight(mission_id, "RunwayAttack", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation, parking_ids, uncontrolled=uncontrolled, terrain_check=terrain_check),
                          mk, "Runway attack")


@_common
def create_antiship_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_group: str,
                              weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                              start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                              altitude_m: float | None = None, speed_kmh: float | None = None,
                              skill_level: str | None = None, client: bool = False,
                              loadout_name: str | None = None, default_loadout: bool = False,
                              route: list[dict] | None = None, land_at: str | None = None,
                              frequency_mhz: float | None = None, callsign: str | None = None,
                              late_activation: bool = False, uncontrolled: bool = False,
                              terrain_check: bool = True) -> dict[str, Any]:
    """Anti-ship attack on a ship group."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        tg = find_group(m, target_group)[3]
        return [task.AttackGroup(tg.id, weapon_type=wt)], tg.units[0].position
    return _attack_flight(mission_id, "AntishipStrike", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation, parking_ids, uncontrolled=uncontrolled, terrain_check=terrain_check),
                          mk, "Antiship")


@_common
def create_sead_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                          target_group: str | None = None, target_area: dict | None = None,
                          engage_range_km: float = 60, group_name: str | None = None, group_size: int = 2,
                          start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                          altitude_m: float | None = None, speed_kmh: float | None = None,
                          skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                          default_loadout: bool = False, route: list[dict] | None = None,
                          land_at: str | None = None, frequency_mhz: float | None = None,
                          callsign: str | None = None, late_activation: bool = False,
                          uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Suppression of enemy air defenses: a specific SAM group or air defenses in an area."""
    m, g, alt, spd = build_flight(mission_id, "SEAD", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    if target_group:
        tg = find_group(m, target_group)[3]
        p = _wp(m, g, tg.units[0].position.point_from_heading(0, 0), alt, spd, "SEAD")
        p.tasks.append(task.AttackGroup(tg.id))
    else:
        if target_area is None:
            raise ValueError("Give target_group or target_area.")
        tp = to_point(m, target_area)
        p = _wp(m, g, tp, alt, spd, "SEAD")
        p.tasks.append(task.EngageTargetsInZone(tp, int(engage_range_km * 1000),
                                                [task.Targets.All.GroundUnits.AirDefence]))
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_awacs_flight_v2(mission_id: str, country_name: str, aircraft_type: str, orbit_start: dict,
                           orbit_end: dict | None = None, group_name: str | None = None, group_size: int = 1,
                           start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                           altitude_m: float | None = 9000, speed_kmh: float | None = 600,
                           skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                           default_loadout: bool = False, route: list[dict] | None = None,
                           land_at: str | None = None, frequency_mhz: float | None = None,
                           callsign: str | None = None, late_activation: bool = False,
                           immortal: bool = False, invisible: bool = False,
                           uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """AWACS in an orbit. immortal/invisible set the usual commands for support flights."""
    m, g, alt, spd = build_flight(mission_id, "AWACS", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_start, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    if immortal:
        g.points[0].tasks.append(task.SetImmortalCommand())
    if invisible:
        g.points[0].tasks.append(task.SetInvisibleCommand())
    _orbit(m, g, alt, spd, orbit_start, orbit_end)
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_refuel_flight_v2(mission_id: str, country_name: str, aircraft_type: str, orbit_start: dict,
                            orbit_end: dict | None = None, tacan_channel: int | None = 1, tacan_band: str = "X",
                            tacan_callsign: str = "TKR", group_name: str | None = None, group_size: int = 1,
                            start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                            altitude_m: float | None = 6000, speed_kmh: float | None = 550,
                            skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                            default_loadout: bool = False, route: list[dict] | None = None,
                            land_at: str | None = None, frequency_mhz: float | None = None,
                            callsign: str | None = None, late_activation: bool = False,
                            immortal: bool = False, invisible: bool = False,
                            uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Tanker in an orbit with TACAN (default 1X 'TKR', as in the editor).

    Boom tankers (KC-135, KC10) for F-15/F-16/A-10, drogue (KC135MPRS, S-3B Tanker, IL-78M) for probes.
    Multiple tankers need different TACAN channels and frequencies.
    """
    m, g, alt, spd = build_flight(mission_id, "Refueling", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_start, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    if tacan_channel:
        g.points[0].tasks.append(task.ActivateBeaconCommand(tacan_channel, tacan_band, tacan_callsign, True,
                                                            g.units[0].id, True))
    if immortal:
        g.points[0].tasks.append(task.SetImmortalCommand())
    if invisible:
        g.points[0].tasks.append(task.SetInvisibleCommand())
    _orbit(m, g, alt, spd, orbit_start, orbit_end)
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_recon_flight_v2(mission_id: str, country_name: str, aircraft_type: str, recon_points: list[dict],
                           group_name: str | None = None, group_size: int = 1, start: str = "air",
                           airfield: str | None = None, parking_ids: list[int] | None = None, position: dict | None = None,
                           altitude_m: float | None = None, speed_kmh: float | None = None,
                           skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                           default_loadout: bool = False, route: list[dict] | None = None,
                           land_at: str | None = None, frequency_mhz: float | None = None,
                           callsign: str | None = None, late_activation: bool = False,
                           uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Reconnaissance: flies the recon_points."""
    m, g, alt, spd = build_flight(mission_id, "Reconnaissance", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or recon_points[0],
                                        altitude_m, speed_kmh, skill_level, client, loadout_name, default_loadout,
                                        route, land_at, frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    for i, p in enumerate(recon_points, 1):
        _wp(m, g, p, alt, spd, f"Recon {i}")
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_afac_flight_v2(mission_id: str, country_name: str, aircraft_type: str, orbit_point: dict,
                          target_group: str | None = None, fac_frequency_mhz: float = 30.0,
                          fac_modulation: str = "FM", fac_callsign: int = 1, group_name: str | None = None,
                          group_size: int = 1, start: str = "air", airfield: str | None = None, parking_ids: list[int] | None = None,
                          position: dict | None = None, altitude_m: float | None = 4000,
                          speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                          loadout_name: str | None = None, default_loadout: bool = False,
                          route: list[dict] | None = None, land_at: str | None = None,
                          frequency_mhz: float | None = None, callsign: str | None = None,
                          late_activation: bool = False, uncontrolled: bool = False,
                          terrain_check: bool = True) -> dict[str, Any]:
    """Airborne forward air controller (AFAC): orbits over orbit_point and assigns targets."""
    m, g, alt, spd = build_flight(mission_id, "AFAC", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_point, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    mod = task.Modulation.FM if fac_modulation.upper() == "FM" else task.Modulation.AM
    p = _wp(m, g, orbit_point, alt, spd, "FAC")
    if target_group:
        tg = find_group(m, target_group)[3]
        p.tasks.append(task.FACEngageGroup(tg.id, callsign=fac_callsign, frequency=fac_frequency_mhz, modulation=mod))
    else:
        p.tasks.append(task.FAC(callsign=fac_callsign, frequency=fac_frequency_mhz, modulation=mod))
    p.tasks.append(task.OrbitAction(int(alt), int(spd), task.OrbitAction.OrbitPattern.Circle))
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


def _troop_lift(m, g, troop_groups: list[str], pickup_position: dict, dropoff_position: dict,
               pickup_radius: float, landing_offset_m: float, board_specific_unit: bool,
               speed_kmh: float | None, altitude_m: float | None) -> dict[str, Any]:
    """Helicopter troop lift in the form ED's own missions use (checked against the shipped missions):
    Embarking (pickup) + Disembarking (drop) on the helicopter, EmbarkToTransport on the troops,
    groupsForEmbarking with 1-based keys, distribution {lead unit id: {1: gid}}, distributionFlag false,
    no troop-side DisembarkFromTransport."""
    from .route import _make_point
    if not g.units[0].unit_type.helicopter:
        raise ValueError("Only helicopters can lift troops in DCS (Embarking/Disembarking are helicopter tasks).")
    if not troop_groups:
        raise ValueError("troop_groups: name at least one ground group.")
    if not 0 <= landing_offset_m < pickup_radius:
        raise ValueError("landing_offset_m must be smaller than pickup_radius, or the troops cannot reach the helicopter.")
    troops = []
    for name in troop_groups:
        _s, _c, cat, tg = find_group(m, name)
        if cat != "vehicle":
            raise ValueError(f"'{name}' is not a ground group.")
        troops.append(tg)
    pk, dp = to_point(m, pickup_position), to_point(m, dropoff_position)
    land = pk.point_from_heading(pk.heading_between_point(dp), landing_offset_m) if landing_offset_m else pk
    ids = {i: tg.id for i, tg in enumerate(troops, 1)}
    # Troops: walk to the pickup point (if not already there) and wait to board
    for tg in troops:
        wp = tg.points[-1] if tg.points else None
        if wp is None or wp.position.distance_to_point(pk) > 1:
            wp = _make_point(m, "vehicle", tg, {"x": pk.x, "y": pk.y}, None, None, None, "Board", None, None)
            tg.points.append(wp)
        wp.tasks = [t for t in wp.tasks if getattr(t, "id", None) != "EmbarkToTransport"]
        et = task.EmbarkToTransport(pk, int(pickup_radius))
        et.params = {"x": pk.x, "y": pk.y, "zoneRadius": int(pickup_radius)}
        if board_specific_unit:
            et.params["selectedType"] = g.units[0].type
        wp.tasks.append(et)
    # Helicopter: pickup and drop waypoints, inserted before a final landing
    last = g.points[-1] if g.points else None
    tail = g.points.pop() if last is not None and last.type == "Land" and len(g.points) > 1 else None
    ref = g.points[-1]
    spd = speed_kmh if speed_kmh is not None else (ref.speed * 3.6 if ref.speed else 150)
    alt = altitude_m if altitude_m is not None else (ref.alt if ref.alt and ref.type == "Turning Point" else 100)
    p1 = _wp(m, g, land, alt, spd, "Pickup")
    emb = task.Embarking(land)
    emb.params = {"x": land.x, "y": land.y, "duration": 300, "durationFlag": False, "groupsForEmbarking": dict(ids),
                  "distributionFlag": False, "distribution": {g.units[0].id: dict(ids)}, "onStartMission": False}
    p1.tasks.append(emb)
    p2 = _wp(m, g, dp, alt, spd, "Drop")
    dis = task.Disembarking(dp)
    dis.params = {"x": dp.x, "y": dp.y, "groupsForEmbarking": dict(ids)}
    p2.tasks.append(dis)
    if tail is not None:
        g.points.append(tail)
    return {"transport": str(g.name), "troops": [str(t.name) for t in troops],
            "pickup_waypoint": g.points.index(p1), "dropoff_waypoint": g.points.index(p2),
            "landing_offset_m": landing_offset_m, "pickup_radius_m": pickup_radius,
            "landing_point": {"x": round(land.x, 1), "y": round(land.y, 1)},
            "boards": g.units[0].type if board_specific_unit else "any transport",
            "transit_speed_kmh": round(spd), "transit_altitude_m": alt}


@mcp.tool()
def make_troop_transport(mission_id: str, transport_group: str, troop_groups: list[str], pickup_position: dict,
                         dropoff_position: dict, pickup_radius: float = 200, landing_offset_m: float = 100,
                         board_specific_unit: bool = False, transit_speed_kmh: float | None = None,
                         transit_altitude_m: float | None = None) -> dict[str, Any]:
    """Wire a complete AI helicopter troop lift: the helicopter picks troop_groups up at pickup_position and
    drops them at dropoff_position.

    Adds a pickup waypoint (Embarking) and a drop waypoint (Disembarking) to the helicopter, before its final
    landing if it has one, and an EmbarkToTransport wait point at pickup_position to every troop group.
    The helicopter lands landing_offset_m from the troops towards the drop point, inside pickup_radius:
    landing exactly on the troops makes the AI balk. board_specific_unit=True lets the troops board only this
    helicopter type. Speed/altitude default to the helicopter's previous waypoint.
    """
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, transport_group)
    if cat != "helicopter":
        raise ValueError(f"'{transport_group}' is not a helicopter group.")
    return _troop_lift(m, g, troop_groups, pickup_position, dropoff_position, pickup_radius, landing_offset_m,
                       board_specific_unit, transit_speed_kmh, transit_altitude_m)


@_common
def create_transport_flight(mission_id: str, country_name: str, aircraft_type: str, destination: dict | None = None,
                            destination_airfield: str | None = None, embark_group: str | list[str] | None = None,
                            pickup_point: dict | None = None, group_name: str | None = None, group_size: int = 1,
                            start: str = "cold", airfield: str | None = None, parking_ids: list[int] | None = None,
                            position: dict | None = None, altitude_m: float | None = None,
                            speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                            loadout_name: str | None = None, default_loadout: bool = False,
                            route: list[dict] | None = None, land_at: str | None = None,
                            frequency_mhz: float | None = None, callsign: str | None = None,
                            late_activation: bool = False, pickup_radius: float = 200,
                            landing_offset_m: float = 100, board_specific_unit: bool = False,
                            uncontrolled: bool = False, terrain_check: bool = True) -> dict[str, Any]:
    """Transport flight. With embark_group (one ground group or a list; helicopters only) it becomes a complete
    troop lift: pickup at pickup_point (default: where the first troop group stands), drop at destination
    (see make_troop_transport for pickup_radius, landing_offset_m, board_specific_unit).
    destination_airfield / land_at may be an airfield, FARP or ship.
    """
    m, g, alt, spd = build_flight(mission_id, "Transport", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route,
                                        land_at or destination_airfield, frequency_mhz, callsign, late_activation,
                                        parking_ids, uncontrolled=uncontrolled, terrain_check=terrain_check))
    lift = None
    if embark_group:
        troops = [embark_group] if isinstance(embark_group, str) else list(embark_group)
        if destination is None:
            raise ValueError("A troop lift needs destination (the drop point).")
        first = find_group(m, troops[0])[3]
        pick = pickup_point or {"x": first.units[0].position.x, "y": first.units[0].position.y}
        lift = _troop_lift(m, g, troops, pick, destination, pickup_radius, landing_offset_m, board_specific_unit,
                           spd, altitude_m if altitude_m is not None else 100)
    elif destination:
        _wp(m, g, destination, alt, spd, "Destination")
    _finish(m, g, alt, spd, land_at or destination_airfield)
    out = _result(mission_id, m, g)
    if lift:
        out["troop_lift"] = lift
    return out


@_common
def create_untasked_flight(mission_id: str, country_name: str, aircraft_type: str, group_name: str | None = None,
                           group_size: int = 1, start: str = "cold", airfield: str | None = None, parking_ids: list[int] | None = None,
                           position: dict | None = None, altitude_m: float | None = None,
                           speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                           loadout_name: str | None = None, default_loadout: bool = False,
                           route: list[dict] | None = None, land_at: str | None = None,
                           frequency_mhz: float | None = None, callsign: str | None = None,
                           late_activation: bool = False, uncontrolled: bool = False,
                           terrain_check: bool = True) -> dict[str, Any]:
    """Flight without a role (task 'Nothing'), e.g. for player slots or decoration. uncontrolled: sits cold until a trigger."""
    m, g, alt, spd = build_flight(mission_id, "Nothing", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation, parking_ids,
                                        uncontrolled=uncontrolled, terrain_check=terrain_check))
    g.uncontrolled = uncontrolled
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)
