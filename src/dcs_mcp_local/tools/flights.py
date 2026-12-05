"""Flight builders: one call creates the group, start, route and matching tasks for a role."""

from __future__ import annotations

from typing import Any

import dcs
from dcs import task
from dcs.mission import StartType
from dcs.point import MovingPoint, PointAction, PointProperties

from ..core import (country, find_group, find_unit, group_dict, main_task, mcp, to_point, touch,
                    unique_group_name, unit_type)
from .groups import skill
from .read import _airport, get_route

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
                 frequency_mhz: float | None, callsign: str | None, late_activation: bool):
    m = touch(mission_id)
    ctry = country(m, country_name)
    at = _aircraft(aircraft_type)
    mt = main_task(role) if role != "Nothing" else task.Nothing
    if mt not in at.tasks and mt is not task.Nothing:
        raise ValueError(f"{at.id} cannot fly the role {role} according to DCS: {[t.name for t in at.tasks]}")
    name = unique_group_name(m, group_name or f"{role} {at.id}")
    heli = at.helicopter
    alt = altitude_m if altitude_m is not None else (300 if heli else 6000)
    spd = speed_kmh if speed_kmh is not None else (200 if heli else 750)
    if start == "air":
        if position is None:
            raise ValueError("An air start needs position.")
        g = m.flight_group_inflight(ctry, name, at, to_point(m, position), int(alt), speed=spd, maintask=mt,
                                    group_size=group_size)
    else:
        if not airfield:
            raise ValueError("A ground start needs airfield (list_airfields).")
        if start not in _STARTS:
            raise ValueError(f"start: air, {', '.join(_STARTS)}")
        g = m.flight_group_from_airport(ctry, name, at, _airport(m, airfield), maintask=mt,
                                        start_type=_STARTS[start], group_size=group_size)
    if not default_loadout:
        g.reset_loadout()
    if loadout_name:
        g.load_loadout(loadout_name)
    if skill_level:
        g.set_skill(skill(skill_level))
    if client:
        for u in g.units:
            u.set_client()
    if frequency_mhz:
        g.set_frequency(frequency_mhz)
    if callsign:
        from .groups import set_group_callsign
        set_group_callsign(mission_id, str(g.name), callsign)
    g.late_activation = late_activation
    for wp in route or []:
        _wp(m, g, wp["position"], wp.get("altitude_m", alt), wp.get("speed_kmh", spd), wp.get("name"))
    return m, g, alt, spd


def _finish(m, g, alt, spd, land_at: str | None) -> None:
    if land_at:
        ap = _airport(m, land_at)
        g.land_at(ap)


def _result(mission_id: str, m, g, note: str | None = None) -> dict[str, Any]:
    s, c, cat, gg = find_group(m, str(g.name))
    d = group_dict(s, c, cat, gg)
    d["route"] = get_route(mission_id, str(g.name))
    if note:
        d["note"] = note
    return d


_COMMON_DOC = """
    Common parameters: start = air | cold | hot | runway; airfield for a ground start, position for an air start;
    route = list of {position, altitude_m?, speed_kmh?, name?} before the role leg; land_at = airfield at the end.
    As in the editor, flights are unarmed unless loadout_name (list_role_loadouts) or default_loadout=True is given.
    client=True makes every aircraft playable (otherwise AI).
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
                         group_size: int = 2, start: str = "air", airfield: str | None = None,
                         position: dict | None = None, altitude_m: float | None = None,
                         speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                         loadout_name: str | None = None, default_loadout: bool = False,
                         route: list[dict] | None = None, land_at: str | None = None,
                         frequency_mhz: float | None = None, callsign: str | None = None,
                         late_activation: bool = False) -> dict[str, Any]:
    """Combat Air Patrol: racetrack between patrol_start and patrol_end, engages air targets in range."""
    m, g, alt, spd = build_flight(mission_id, "CAP", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield,
                                  position=position or patrol_start, altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation)
    g.points[0].tasks.append(task.EngageTargets(int(engage_range_km * 1000), [task.Targets.All.Air]))
    _orbit(m, g, alt, spd, patrol_start, patrol_end)
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_fighter_sweep_flight_v2(mission_id: str, country_name: str, aircraft_type: str, sweep_points: list[dict],
                                   engage_range_km: float = 80, group_name: str | None = None,
                                   group_size: int = 2, start: str = "air", airfield: str | None = None,
                                   position: dict | None = None, altitude_m: float | None = None,
                                   speed_kmh: float | None = None, skill_level: str | None = None,
                                   client: bool = False, loadout_name: str | None = None,
                                   default_loadout: bool = False, route: list[dict] | None = None,
                                   land_at: str | None = None, frequency_mhz: float | None = None,
                                   callsign: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Fighter sweep: flies the sweep_points and engages air targets along the way."""
    m, g, alt, spd = build_flight(mission_id, "FighterSweep", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield,
                                  position=position or sweep_points[0], altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation)
    g.points[0].tasks.append(task.EngageTargets(int(engage_range_km * 1000), [task.Targets.All.Air]))
    for i, p in enumerate(sweep_points, 1):
        _wp(m, g, p, alt, spd, f"Sweep {i}")
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_intercept_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                               target_group: str | None = None, intercept_point: dict | None = None,
                               engage_range_km: float = 100, group_name: str | None = None, group_size: int = 2,
                               start: str = "hot", airfield: str | None = None, position: dict | None = None,
                               altitude_m: float | None = None, speed_kmh: float | None = None,
                               skill_level: str | None = None, client: bool = False,
                               loadout_name: str | None = None, default_loadout: bool = False,
                               route: list[dict] | None = None, land_at: str | None = None,
                               frequency_mhz: float | None = None, callsign: str | None = None,
                               late_activation: bool = False) -> dict[str, Any]:
    """Intercept: against a target group (AttackGroup) or air targets in general around intercept_point."""
    m, g, alt, spd = build_flight(mission_id, "Intercept", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield, position=position,
                                  altitude_m=altitude_m, speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                                  loadout_name=loadout_name, default_loadout=default_loadout, route=route,
                                  land_at=land_at, frequency_mhz=frequency_mhz, callsign=callsign,
                                  late_activation=late_activation)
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
                            airfield: str | None = None, position: dict | None = None,
                            altitude_m: float | None = None, speed_kmh: float | None = None,
                            skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                            default_loadout: bool = False, route: list[dict] | None = None,
                            land_at: str | None = None, frequency_mhz: float | None = None,
                            callsign: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Escort for escort_group up to its last waypoint. offset_m {"x":-500,"y":200,"z":300}."""
    m, g, alt, spd = build_flight(mission_id, "Escort", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield,
                                  position=position, altitude_m=altitude_m, speed_kmh=speed_kmh,
                                  skill_level=skill_level, client=client, loadout_name=loadout_name,
                                  default_loadout=default_loadout, route=route, land_at=land_at,
                                  frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation)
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
                      group_size: int = 2, start: str = "air", airfield: str | None = None,
                      position: dict | None = None, altitude_m: float | None = None,
                      speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                      loadout_name: str | None = None, default_loadout: bool = False,
                      route: list[dict] | None = None, land_at: str | None = None,
                      frequency_mhz: float | None = None, callsign: str | None = None,
                      late_activation: bool = False) -> dict[str, Any]:
    """Close air support: orbits over target_area and engages ground targets within the radius.

    target_types defaults to ['GroundUnits']; e.g. ['GroundUnits.GroundVehicles'].
    """
    from .route import _target_type
    m, g, alt, spd = build_flight(mission_id, "CAS", country_name, aircraft_type, group_name=group_name,
                                  group_size=group_size, start=start, airfield=airfield,
                                  position=position, altitude_m=altitude_m if altitude_m is not None else 4000,
                                  speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                                  loadout_name=loadout_name, default_loadout=default_loadout, route=route,
                                  land_at=land_at, frequency_mhz=frequency_mhz, callsign=callsign,
                                  late_activation=late_activation)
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
        loadout_name, default_loadout, route, land_at, frequency_mhz, callsign, late_activation):
    return dict(group_name=group_name, group_size=group_size, start=start, airfield=airfield, position=position,
                altitude_m=altitude_m, speed_kmh=speed_kmh, skill_level=skill_level, client=client,
                loadout_name=loadout_name, default_loadout=default_loadout, route=route, land_at=land_at,
                frequency_mhz=frequency_mhz, callsign=callsign, late_activation=late_activation)


@_common
def create_ground_attack_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                                   target_group: str | None = None, target_point: dict | None = None,
                                   weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                                   start: str = "air", airfield: str | None = None, position: dict | None = None,
                                   altitude_m: float | None = None, speed_kmh: float | None = None,
                                   skill_level: str | None = None, client: bool = False,
                                   loadout_name: str | None = None, default_loadout: bool = False,
                                   route: list[dict] | None = None, land_at: str | None = None,
                                   frequency_mhz: float | None = None, callsign: str | None = None,
                                   late_activation: bool = False) -> dict[str, Any]:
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
                              late_activation), mk)


@_common
def create_pinpoint_strike_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_point: dict,
                                     attack_map_object: bool = False, weapon_type: str = "Auto",
                                     group_name: str | None = None, group_size: int = 2, start: str = "air",
                                     airfield: str | None = None, position: dict | None = None,
                                     altitude_m: float | None = None, speed_kmh: float | None = None,
                                     skill_level: str | None = None, client: bool = False,
                                     loadout_name: str | None = None, default_loadout: bool = False,
                                     route: list[dict] | None = None, land_at: str | None = None,
                                     frequency_mhz: float | None = None, callsign: str | None = None,
                                     late_activation: bool = False) -> dict[str, Any]:
    """Precision strike on a point; attack_map_object=True attacks the map object there (building, bridge)."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        tp = to_point(m, target_point)
        t = task.AttackMapObject(tp, weapon_type=wt) if attack_map_object else task.Bombing(tp, weapon_type=wt)
        return [t], tp
    return _attack_flight(mission_id, "PinpointStrike", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation), mk, "Strike")


@_common
def create_runway_attack_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_airfield: str,
                                   weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                                   start: str = "air", airfield: str | None = None, position: dict | None = None,
                                   altitude_m: float | None = None, speed_kmh: float | None = None,
                                   skill_level: str | None = None, client: bool = False,
                                   loadout_name: str | None = None, default_loadout: bool = False,
                                   route: list[dict] | None = None, land_at: str | None = None,
                                   frequency_mhz: float | None = None, callsign: str | None = None,
                                   late_activation: bool = False) -> dict[str, Any]:
    """Runway attack on target_airfield (BombingRunway)."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        ap = _airport(m, target_airfield)
        return [task.BombingRunway(ap.id, weapon_type=wt)], ap.position
    return _attack_flight(mission_id, "RunwayAttack", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation), mk, "Runway attack")


@_common
def create_antiship_flight_v2(mission_id: str, country_name: str, aircraft_type: str, target_group: str,
                              weapon_type: str = "Auto", group_name: str | None = None, group_size: int = 2,
                              start: str = "air", airfield: str | None = None, position: dict | None = None,
                              altitude_m: float | None = None, speed_kmh: float | None = None,
                              skill_level: str | None = None, client: bool = False,
                              loadout_name: str | None = None, default_loadout: bool = False,
                              route: list[dict] | None = None, land_at: str | None = None,
                              frequency_mhz: float | None = None, callsign: str | None = None,
                              late_activation: bool = False) -> dict[str, Any]:
    """Anti-ship attack on a ship group."""
    wt = task.WeaponType[weapon_type] if weapon_type in task.WeaponType.__members__ else task.WeaponType.Auto

    def mk(m):
        tg = find_group(m, target_group)[3]
        return [task.AttackGroup(tg.id, weapon_type=wt)], tg.units[0].position
    return _attack_flight(mission_id, "AntishipStrike", country_name, aircraft_type,
                          _kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh, skill_level,
                              client, loadout_name, default_loadout, route, land_at, frequency_mhz, callsign,
                              late_activation), mk, "Antiship")


@_common
def create_sead_flight_v2(mission_id: str, country_name: str, aircraft_type: str,
                          target_group: str | None = None, target_area: dict | None = None,
                          engage_range_km: float = 60, group_name: str | None = None, group_size: int = 2,
                          start: str = "air", airfield: str | None = None, position: dict | None = None,
                          altitude_m: float | None = None, speed_kmh: float | None = None,
                          skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                          default_loadout: bool = False, route: list[dict] | None = None,
                          land_at: str | None = None, frequency_mhz: float | None = None,
                          callsign: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Suppression of enemy air defenses: a specific SAM group or air defenses in an area."""
    m, g, alt, spd = build_flight(mission_id, "SEAD", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation))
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
                           start: str = "air", airfield: str | None = None, position: dict | None = None,
                           altitude_m: float | None = 9000, speed_kmh: float | None = 600,
                           skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                           default_loadout: bool = False, route: list[dict] | None = None,
                           land_at: str | None = None, frequency_mhz: float | None = None,
                           callsign: str | None = None, late_activation: bool = False,
                           immortal: bool = False, invisible: bool = False) -> dict[str, Any]:
    """AWACS in an orbit. immortal/invisible set the usual commands for support flights."""
    m, g, alt, spd = build_flight(mission_id, "AWACS", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_start, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation))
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
                            start: str = "air", airfield: str | None = None, position: dict | None = None,
                            altitude_m: float | None = 6000, speed_kmh: float | None = 550,
                            skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                            default_loadout: bool = False, route: list[dict] | None = None,
                            land_at: str | None = None, frequency_mhz: float | None = None,
                            callsign: str | None = None, late_activation: bool = False,
                            immortal: bool = False, invisible: bool = False) -> dict[str, Any]:
    """Tanker in an orbit with TACAN (default 1X 'TKR', as in the editor).

    Boom tankers (KC-135, KC10) for F-15/F-16/A-10, drogue (KC135MPRS, S-3B Tanker, IL-78M) for probes.
    Multiple tankers need different TACAN channels and frequencies.
    """
    m, g, alt, spd = build_flight(mission_id, "Refueling", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_start, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation))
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
                           airfield: str | None = None, position: dict | None = None,
                           altitude_m: float | None = None, speed_kmh: float | None = None,
                           skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                           default_loadout: bool = False, route: list[dict] | None = None,
                           land_at: str | None = None, frequency_mhz: float | None = None,
                           callsign: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Reconnaissance: flies the recon_points."""
    m, g, alt, spd = build_flight(mission_id, "Reconnaissance", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or recon_points[0],
                                        altitude_m, speed_kmh, skill_level, client, loadout_name, default_loadout,
                                        route, land_at, frequency_mhz, callsign, late_activation))
    for i, p in enumerate(recon_points, 1):
        _wp(m, g, p, alt, spd, f"Recon {i}")
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)


@_common
def create_afac_flight_v2(mission_id: str, country_name: str, aircraft_type: str, orbit_point: dict,
                          target_group: str | None = None, fac_frequency_mhz: float = 30.0,
                          fac_modulation: str = "FM", fac_callsign: int = 1, group_name: str | None = None,
                          group_size: int = 1, start: str = "air", airfield: str | None = None,
                          position: dict | None = None, altitude_m: float | None = 4000,
                          speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                          loadout_name: str | None = None, default_loadout: bool = False,
                          route: list[dict] | None = None, land_at: str | None = None,
                          frequency_mhz: float | None = None, callsign: str | None = None,
                          late_activation: bool = False) -> dict[str, Any]:
    """Airborne forward air controller (AFAC): orbits over orbit_point and assigns targets."""
    m, g, alt, spd = build_flight(mission_id, "AFAC", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position or orbit_point, altitude_m,
                                        speed_kmh, skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation))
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


@_common
def create_transport_flight(mission_id: str, country_name: str, aircraft_type: str, destination: dict | None = None,
                            destination_airfield: str | None = None, embark_group: str | None = None,
                            pickup_point: dict | None = None, group_name: str | None = None, group_size: int = 1,
                            start: str = "cold", airfield: str | None = None, position: dict | None = None,
                            altitude_m: float | None = None, speed_kmh: float | None = None,
                            skill_level: str | None = None, client: bool = False, loadout_name: str | None = None,
                            default_loadout: bool = False, route: list[dict] | None = None,
                            land_at: str | None = None, frequency_mhz: float | None = None,
                            callsign: str | None = None, late_activation: bool = False) -> dict[str, Any]:
    """Transport. With embark_group (helicopters): pick up at pickup_point, drop off at destination.

    The troops need make_troop_transport first.
    """
    m, g, alt, spd = build_flight(mission_id, "Transport", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route,
                                        land_at or destination_airfield, frequency_mhz, callsign, late_activation))
    if embark_group:
        if not g.units[0].unit_type.helicopter:
            raise ValueError("Only helicopters can pick up troops.")
        eg = find_group(m, embark_group)[3]
        pick = to_point(m, pickup_point) if pickup_point else eg.units[0].position
        p1 = _wp(m, g, pick, 0, spd, "Pickup")
        p1.tasks.append(task.Embarking(pick, [eg.id], {g.units[0].id: [eg.id]}))
        eg.points[0].tasks.append(task.EmbarkToTransport(pick, 200))
        if destination:
            dp = to_point(m, destination)
            p2 = _wp(m, g, dp, 0, spd, "Drop")
            p2.tasks.append(task.Disembarking(dp, [eg.id]))
    elif destination:
        _wp(m, g, destination, alt, spd, "Destination")
    _finish(m, g, alt, spd, land_at or destination_airfield)
    return _result(mission_id, m, g)


@_common
def create_untasked_flight(mission_id: str, country_name: str, aircraft_type: str, group_name: str | None = None,
                           group_size: int = 1, start: str = "cold", airfield: str | None = None,
                           position: dict | None = None, altitude_m: float | None = None,
                           speed_kmh: float | None = None, skill_level: str | None = None, client: bool = False,
                           loadout_name: str | None = None, default_loadout: bool = False,
                           route: list[dict] | None = None, land_at: str | None = None,
                           frequency_mhz: float | None = None, callsign: str | None = None,
                           late_activation: bool = False, uncontrolled: bool = False) -> dict[str, Any]:
    """Flight without a role (task 'Nothing'), e.g. for player slots or decoration. uncontrolled: sits cold until a trigger."""
    m, g, alt, spd = build_flight(mission_id, "Nothing", country_name, aircraft_type,
                                  **_kw(group_name, group_size, start, airfield, position, altitude_m, speed_kmh,
                                        skill_level, client, loadout_name, default_loadout, route, land_at,
                                        frequency_mhz, callsign, late_activation))
    g.uncontrolled = uncontrolled
    _finish(m, g, alt, spd, land_at)
    return _result(mission_id, m, g)
