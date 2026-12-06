"""Routes and tasks: set/change/delete waypoints, manage tasks on waypoints."""

from __future__ import annotations

import copy
import enum
import inspect
from typing import Any

import dcs
from dcs import mapping, task
from dcs.point import MovingPoint, PointAction, PointProperties

from ..core import find_group, find_unit, jsonable, mcp, mission, to_point, touch
from .read import _airport, get_route

# --------------------------------------------------------------------------- #
# Building tasks from name + parameters
# --------------------------------------------------------------------------- #
TASK_CLASSES = {n: o for n, o in vars(task).items()
                if inspect.isclass(o) and issubclass(o, task.Task) and o not in (task.Task, task.Option)
                and not n.startswith("_")}


def _target_type(name: str):
    node: Any = task.Targets.All
    if name in ("All", "all"):
        return node
    for part in name.replace("/", ".").split("."):
        nxt = None
        for cand in [part, part.replace(" ", "")]:
            nxt = getattr(node, cand, None) or nxt
        if nxt is None:  # search anywhere in the tree
            found = _search_target(task.Targets.All, part.lower())
            if found is None:
                raise ValueError(f"Unknown target type '{name}' (e.g. Air, GroundUnits.AirDefence, Naval).")
            return found
        node = nxt
    return node


def _search_target(node, name):
    for k in dir(node):
        if k.startswith("_") or k in ("id", "mro"):
            continue
        child = getattr(node, k)
        if k.lower() == name:
            return child
        if inspect.isclass(child):
            r = _search_target(child, name)
            if r is not None:
                return r
    return None


def _convert(m, pname: str, annot: Any, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict) and ("lat" in value or "x" in value or "lat_lon" in value):
        return to_point(m, value)
    low = pname.lower()
    if low in ("group_id", "groupid") and isinstance(value, str):
        return find_group(m, value)[3].id
    if low == "groupids" and isinstance(value, list):
        return [find_group(m, v)[3].id if isinstance(v, str) else v for v in value]
    if low in ("unit_id", "concrete_unitid") and isinstance(value, str):
        return find_unit(m, value)[4].id
    if low == "airport_id" and isinstance(value, str):
        return _airport(m, value).id
    if low == "targets" and isinstance(value, list):
        return [_target_type(v) if isinstance(v, str) else v for v in value]
    ann = annot
    if isinstance(ann, str):
        ann = getattr(task, ann.split(".")[-1].split("[")[0].replace("'", ""), None)
    if inspect.isclass(ann) and issubclass(ann, enum.Enum) and isinstance(value, str):
        for member in ann:
            if member.name.lower() == value.lower() or str(member.value).lower() == value.lower():
                return member
        raise ValueError(f"{pname}: '{value}' not in {[e.name for e in ann]}")
    return value


def build_task(m, task_type: str, params: dict | None = None):
    cls = TASK_CLASSES.get(task_type) or next(
        (c for n, c in TASK_CLASSES.items() if n.lower() == task_type.lower()), None)
    if cls is None:
        raise ValueError(f"Unknown task '{task_type}'. list_task_types shows all of them.")
    params = dict(params or {})
    sig = inspect.signature(cls.__init__)
    kwargs = {}
    if issubclass(cls, task.Option) and "value" in params and isinstance(params["value"], str):
        vals = getattr(cls, "Values", None)
        if vals is not None:
            for k in dir(vals):
                if k.lower() == params["value"].lower():
                    v = getattr(vals, k)
                    params["value"] = v.value if isinstance(v, enum.Enum) else v
                    break
    for pname, p in sig.parameters.items():
        if pname == "self" or pname not in params:
            continue
        kwargs[pname] = _convert(m, pname, p.annotation, params.pop(pname))
    if params:
        raise ValueError(f"Unknown parameters for {cls.__name__}: {list(params)}. Allowed: "
                         f"{[n for n in sig.parameters if n != 'self']}")
    return cls(**kwargs)


@mcp.tool()
def list_task_types(contains: str | None = None) -> list[dict[str, Any]]:
    """All task/command/option classes for add_task with their parameters.

    Positions as {"lat","lon"}, groups/units/airfields by name, targets as a list like
    ["Air"], ["GroundUnits.AirDefence"]; enums by name.
    """
    out = []
    for n, c in sorted(TASK_CLASSES.items()):
        if contains and contains.lower() not in n.lower():
            continue
        sig = inspect.signature(c.__init__)
        params = {k: str(v.default) if v.default is not inspect.Parameter.empty else "required"
                  for k, v in sig.parameters.items() if k != "self"}
        kind = "option" if issubclass(c, task.Option) else "command" if n.endswith("Command") or issubclass(
            c, task.WrappedAction) else "task"
        out.append({"task_type": n, "kind": kind, "params": params, "ed_id": getattr(c, "Id", None)})
    return out


# --------------------------------------------------------------------------- #
# Waypoints
# --------------------------------------------------------------------------- #
_WP_TYPES = {
    "turning_point": ("Turning Point", PointAction.TurningPoint),
    "fly_over": ("Turning Point", PointAction.FlyOverPoint),
    "land": ("Land", PointAction.Landing),
    "takeoff_runway": ("TakeOff", PointAction.FromRunway),
    "takeoff_parking": ("TakeOffParking", PointAction.FromParkingArea),
    "takeoff_parking_hot": ("TakeOffParkingHot", PointAction.FromParkingAreaHot),
    "off_road": ("Turning Point", PointAction.OffRoad),
    "on_road": ("Turning Point", PointAction.OnRoad),
    "cone": ("Turning Point", PointAction.Cone),
    "diamond": ("Turning Point", PointAction.Diamond),
    "line_abreast": ("Turning Point", PointAction.LineAbreast),
    "on_railroads": ("On Railroads", PointAction.OnRailroads),
    "land_refuel_rearm": ("LandingReFuAr", PointAction.LandingReFuAr),
    "vee": ("Turning Point", PointAction.Vee),
    "echelon_left": ("Turning Point", PointAction.EchelonLeft),
    "echelon_right": ("Turning Point", PointAction.EchelonRight),
    "custom": ("Turning Point", PointAction.Custom),
}


def _make_point(m, cat: str, g, position: dict, altitude_m: float | None, speed_kmh: float | None,
                wp_type: str | None, name: str | None, alt_type: str | None, airfield: str | None):
    p = to_point(m, position) if position else None
    ref = g.points[-1] if g.points else None
    if cat in ("plane", "helicopter"):
        if wp_type == "land" and airfield:
            from .read import land_point
            mp = land_point(m, airfield, speed_kmh)
        else:
            mp = MovingPoint(p)
            mp.alt = altitude_m if altitude_m is not None else (ref.alt if ref and ref.alt else 2000)
            mp.speed = (speed_kmh / 3.6) if speed_kmh else (ref.speed if ref and ref.speed else 500 / 3.6)
            t, a = _WP_TYPES.get(wp_type or "turning_point", _WP_TYPES["turning_point"])
            mp.type, mp.action = t, a
        mp.alt_type = alt_type or ("RADIO" if cat == "helicopter" else "BARO")
        mp.properties = PointProperties()
    else:
        mp = MovingPoint(p)
        mp.alt = 0
        train = cat == "vehicle" and g.units and g.units[0].type == "Train"
        if train:
            mp.speed = (speed_kmh / 3.6) if speed_kmh else (ref.speed if ref and ref.speed else 20 / 3.6)
            wp_type = "on_railroads"
        else:
            mp.speed = (speed_kmh or (20 if cat == "vehicle" else 30)) / 3.6
            if wp_type is None and cat == "vehicle" and ref is not None and getattr(ref, "action", None) == PointAction.OnRoad:
                wp_type = "on_road"
        t, a = _WP_TYPES.get(wp_type or "off_road", _WP_TYPES["off_road"])
        mp.type, mp.action = t, a
    mp.ETA_locked = not bool(g.points)
    if name:
        mp.name = name
    return mp


@mcp.tool()
def add_waypoint(mission_id: str, group_name: str, position: dict | None = None,
                 altitude_m: float | None = None, speed_kmh: float | None = None,
                 waypoint_type: str | None = None, index: int | None = None, name: str | None = None,
                 alt_type: str | None = None, airfield: str | None = None) -> list[dict[str, Any]]:
    """Append a waypoint (or insert it at index).

    waypoint_type: turning_point, fly_over, land (with airfield = airfield, FARP or ship), off_road, on_road, cone, diamond, line_abreast,
    vee, echelon_left, echelon_right. alt_type: BARO or RADIO. Without altitude/speed: values of the previous one.
    """
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    if cat == "static":
        raise ValueError("Statics have no route.")
    if position is None and not (waypoint_type == "land" and airfield):
        raise ValueError("Give a position (or waypoint_type='land' with airfield).")
    mp = _make_point(m, cat, g, position, altitude_m, speed_kmh, waypoint_type, name, alt_type, airfield)
    if index is None:
        g.points.append(mp)
    else:
        if index == 0:
            mp.ETA_locked = True
            if g.points:
                g.points[0].ETA_locked = False
        g.points.insert(index, mp)
    return get_route(mission_id, group_name)


def _resolve_rebase_target(m, airfield: str | None, airdrome_id: int | None,
                           pad_group_id: int | None, pad_unit_id: int | None):
    from ..core import iter_groups
    from .read import _is_pad, _landing_site
    if airfield is not None:
        return _landing_site(m, airfield)
    if airdrome_id is not None:
        ap = m.terrain.airport_by_id(int(airdrome_id))
        if ap is None:
            raise ValueError(f"Airdrome ID {airdrome_id} not found.")
        return "airport", ap
    if pad_group_id is not None:
        for _s, _c, pcat, pg in iter_groups(m):
            if pg.id == int(pad_group_id) and pcat in ("static", "ship") and pg.units and _is_pad(pcat, pg.units[0]):
                return "pad", (pcat, pg, pg.units[0])
        raise ValueError(f"No FARP/carrier group found with id {pad_group_id}.")
    if pad_unit_id is not None:
        for _s, _c, pcat, pg in iter_groups(m):
            if pcat in ("static", "ship"):
                for pu in pg.units:
                    if pu.id == int(pad_unit_id) and _is_pad(pcat, pu):
                        return "pad", (pcat, pg, pu)
        raise ValueError(f"No FARP/carrier unit found with id {pad_unit_id}.")
    return None


@mcp.tool()
def modify_waypoint(mission_id: str, group_name: str, index: int, position: dict | None = None,
                    altitude_m: float | None = None, speed_kmh: float | None = None,
                    waypoint_type: str | None = None, name: str | None = None, alt_type: str | None = None,
                    eta_s: float | None = None, eta_locked: bool | None = None,
                    speed_locked: bool | None = None, airfield: str | None = None,
                    airdrome_id: int | None = None, pad_group_id: int | None = None,
                    pad_unit_id: int | None = None, parking_ids: list[int] | None = None) -> dict[str, Any]:
    """Change a waypoint (index from 0). For ground groups, waypoint 0 also moves the units.

    For flights, passing airfield/airdrome_id/pad_group_id/pad_unit_id on waypoint 0 rebases the flight
    (preserving route, tasks, payload, and group id); passing it on a later waypoint sets a Landing target.
    """
    from dcs import unit as dunit
    from .flights import _slots
    from .groups import _pad_capacity, _used_farp_pads
    from .read import _check_pad_type

    m = mission(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    try:
        p = g.points[index]
    except IndexError:
        raise ValueError(f"Index {index} does not exist (0..{len(g.points) - 1}).") from None

    if altitude_m is not None and not (0 <= altitude_m <= 40000):
        raise ValueError(f"altitude_m={altitude_m} out of Mission Editor range 0..40000 m.")
    if waypoint_type and waypoint_type not in _WP_TYPES:
        raise ValueError(f"Unknown waypoint_type '{waypoint_type}': {sorted(_WP_TYPES)}")

    rebase_spec = None
    if any(x is not None for x in (airfield, airdrome_id, pad_group_id, pad_unit_id)):
        if cat not in ("plane", "helicopter"):
            raise ValueError("Rebasing (airfield/airdrome_id/pad_group_id/pad_unit_id) only applies to flights.")
        rebase_spec = _resolve_rebase_target(m, airfield, airdrome_id, pad_group_id, pad_unit_id)
        kind, site_obj = rebase_spec
        if kind == "pad":
            pcat, _pg, pu = site_obj
            _check_pad_type(pcat, pu, g.units[0].unit_type)
            if index == 0 and pcat == "static":
                cur_pad = getattr(p, "helipad_id", None)
                used = _used_farp_pads(m, pu.id) - (len(g.units) if cur_pad == pu.id else 0)
                cap = _pad_capacity(pu)
                if used + len(g.units) > cap:
                    raise ValueError(f"FARP '{pu.name}' only has {max(0, cap - used)} free pad(s) for {len(g.units)} aircraft.")
        elif kind == "airport" and index == 0 and waypoint_type != "takeoff_runway":
            ap = site_obj
            if parking_ids is not None:
                _slots(ap, g.units[0].unit_type, parking_ids, len(g.units), "cold")
            elif getattr(p, "airdrome_id", None) != ap.id:
                free = ap.free_parking_slots(g.units[0].unit_type)
                if len(free) < len(g.units):
                    raise ValueError(f"Not enough free parking spots at {ap.name} (need {len(g.units)}, free {len(free)}).")

    touch(mission_id)
    if rebase_spec is not None:
        kind, site_obj = rebase_spec
        if index == 0:
            old_ap_id = getattr(p, "airdrome_id", None)
            if old_ap_id and (kind != "airport" or site_obj.id != old_ap_id or parking_ids is not None or waypoint_type == "takeoff_runway"):
                old_ap = m.terrain.airport_by_id(old_ap_id)
                for u in g.units:
                    if old_ap and getattr(u, "parking", None) is not None:
                        old_ap.clear_parking_slot(u.parking)
                    u.parking = u.parking_id = None
            if kind == "airport":
                ap = site_obj
                p.airdrome_id = ap.id
                p.helipad_id = None
                p.link_unit = None
                p.position = copy.copy(ap.position)
                if waypoint_type == "takeoff_runway":
                    for u in g.units:
                        u.position = copy.copy(ap.position)
                    p.type, p.action = _WP_TYPES["takeoff_runway"]
                else:
                    if parking_ids is not None:
                        slots = _slots(ap, g.units[0].unit_type, parking_ids, len(g.units), "cold")
                        for u, sl in zip(g.units, slots):
                            u.set_parking(sl)
                    elif old_ap_id != ap.id or any(getattr(u, "parking", None) is None for u in g.units):
                        for u in g.units:
                            sl = ap.free_parking_slot(u.unit_type)
                            if sl is None:
                                raise ValueError(f"No free parking spots at {ap.name}.")
                            u.set_parking(sl)
                    if waypoint_type:
                        p.type, p.action = _WP_TYPES[waypoint_type]
                    elif p.type not in ("TakeOffParking", "TakeOffParkingHot"):
                        p.type, p.action = _WP_TYPES["takeoff_parking"]
            else:
                _pcat, _pg, pu = site_obj
                p.airdrome_id = None
                p.helipad_id = pu.id
                p.link_unit = pu.id
                p.position = copy.copy(pu.position)
                for idx_u, u in enumerate(g.units):
                    u.parking = u.parking_id = None
                    u.position = mapping.Point(pu.position.x, pu.position.y + idx_u * 10, m.terrain)
                if waypoint_type:
                    p.type, p.action = _WP_TYPES[waypoint_type]
                elif p.type not in ("TakeOffParking", "TakeOffParkingHot"):
                    p.type, p.action = _WP_TYPES["takeoff_parking"]
        else:
            p.type, p.action = "Land", PointAction.Landing
            if kind == "airport":
                p.airdrome_id = site_obj.id
                p.helipad_id = None
                p.link_unit = None
                p.position = copy.copy(site_obj.position)
            else:
                _pcat, _pg, pu = site_obj
                p.airdrome_id = None
                p.helipad_id = pu.id
                p.link_unit = pu.id
                p.position = copy.copy(pu.position)

    if position:
        newp = to_point(m, position)
        if index == 0 and cat in ("vehicle", "ship"):
            dx, dy = newp.x - p.position.x, newp.y - p.position.y
            for u in g.units:
                u.position = mapping.Point(u.position.x + dx, u.position.y + dy, m.terrain)
        p.position = newp
    alt_adv = None
    spd_adv = None
    if altitude_m is not None:
        if cat in ("plane", "helicopter") and g.units and g.units[0].skill in (dunit.Skill.Client, dunit.Skill.Player):
            if altitude_m > 0 and index > 0:
                alt_adv = f"Human-led flight waypoint set to {altitude_m} m; target designation uses waypoint altitude."
        elif cat in ("vehicle", "ship"):
            alt_adv = "Vehicle/ship waypoint altitude follows ground/sea surface in DCS."
        p.alt = altitude_m
    if speed_kmh is not None:
        if cat in ("plane", "helicopter") and g.units:
            max_spd = getattr(g.units[0].unit_type, "max_speed", None)
            if max_spd and speed_kmh > max_spd:
                spd_adv = f"Speed {speed_kmh} km/h exceeds {g.units[0].type} max_speed ({max_spd} km/h)."
        p.speed = speed_kmh / 3.6
    if waypoint_type and rebase_spec is None:
        p.type, p.action = _WP_TYPES[waypoint_type]
    if eta_s is not None and eta_locked is None:
        eta_locked = True
    for attr, val in (("name", name), ("alt_type", alt_type), ("ETA", eta_s), ("ETA_locked", eta_locked),
                      ("speed_locked", speed_locked)):
        if val is not None:
            setattr(p, attr, val)
    if speed_locked is None and bool(getattr(p, "ETA_locked", False)):
        norm_idx = index if index >= 0 else len(g.points) + index
        anchors = [i for i, pt in enumerate(g.points) if bool(getattr(pt, "ETA_locked", False))]
        pos = anchors.index(norm_idx)
        if pos > 0:
            prev_a = anchors[pos - 1]
            if all(bool(getattr(g.points[k], "speed_locked", True)) for k in range(prev_a + 1, norm_idx + 1)):
                p.speed_locked = False
        if pos + 1 < len(anchors):
            next_b = anchors[pos + 1]
            if all(bool(getattr(g.points[k], "speed_locked", True)) for k in range(norm_idx + 1, next_b + 1)):
                g.points[next_b].speed_locked = False
    res = get_route(mission_id, group_name)[index]
    if alt_adv:
        res["altitude_advisories"] = [alt_adv]
    if spd_adv:
        res["speed_advisories"] = [spd_adv]
    return res


@mcp.tool()
def remove_waypoint(mission_id: str, group_name: str, index: int) -> list[dict[str, Any]]:
    """Delete a waypoint (not waypoint 0: that is the start)."""
    m = touch(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    if index == 0:
        raise ValueError("Waypoint 0 is the start point and stays.")
    del g.points[index]
    return get_route(mission_id, group_name)


@mcp.tool()
def set_route(mission_id: str, group_name: str, waypoints: list[dict], keep_first: bool = True) -> list[dict]:
    """Replace the route. waypoints: list of {position, altitude_m?, speed_kmh?, waypoint_type?, name?, airfield?}.

    keep_first keeps waypoint 0 (start/parking spot).
    """
    m = touch(mission_id)
    _s, _c, cat, g = find_group(m, group_name)
    first = g.points[:1] if keep_first else []
    g.points = list(first)
    for wp in waypoints:
        g.points.append(_make_point(m, cat, g, wp.get("position"), wp.get("altitude_m"), wp.get("speed_kmh"),
                                    wp.get("waypoint_type"), wp.get("name"), wp.get("alt_type"), wp.get("airfield")))
    return get_route(mission_id, group_name)


# --------------------------------------------------------------------------- #
# Tasks
# --------------------------------------------------------------------------- #
def _point(m, group_name: str, waypoint_index: int):
    _s, _c, _cat, g = find_group(m, group_name)
    try:
        return g, g.points[waypoint_index]
    except IndexError:
        raise ValueError(f"Waypoint {waypoint_index} does not exist.") from None


@mcp.tool()
def add_task(mission_id: str, group_name: str, task_type: str, params: dict | None = None,
             waypoint_index: int = 0, position_in_list: int | None = None) -> list[dict[str, Any]]:
    """Attach a task, command or option to a waypoint (default: waypoint 0 = from the start).

    task_type: class name from list_task_types, e.g. 'EngageTargets' {"max_distance": 80000,
    "targets": ["Air"]}, 'OrbitAction' {"altitude": 7000, "speed": 700}, 'AttackGroup'
    {"group_id": "SA-11 Site"}, 'OptROE' {"value": "WeaponFree"}, 'ActivateBeaconCommand'
    {"channel": 40, "modechannel": "Y", "callsign": "TKR", "unit_id": "Texaco 1-1"}.
    """
    m = touch(mission_id)
    _g, p = _point(m, group_name, waypoint_index)
    t = build_task(m, task_type, params)
    if position_in_list is None:
        p.tasks.append(t)
    else:
        p.tasks.insert(position_in_list, t)
    return get_route(mission_id, group_name)[waypoint_index]["tasks"]


@mcp.tool()
def modify_task(mission_id: str, group_name: str, waypoint_index: int, task_index: int,
                params: dict) -> dict[str, Any]:
    """Change the parameters of an existing task (params as shown by get_route; they are merged)."""
    m = touch(mission_id)
    _g, p = _point(m, group_name, waypoint_index)
    t = p.tasks[task_index]
    t.params.update({k: _convert(m, k, None, v) if isinstance(v, (dict, str)) and k in (
        "groupId", "unitId") else v for k, v in params.items()})
    return {"id": t.id, "params": jsonable(t.params)}


@mcp.tool()
def remove_task(mission_id: str, group_name: str, waypoint_index: int, task_index: int) -> list[dict]:
    """Remove a task from a waypoint."""
    m = touch(mission_id)
    _g, p = _point(m, group_name, waypoint_index)
    del p.tasks[task_index]
    return get_route(mission_id, group_name)[waypoint_index]["tasks"]


@mcp.tool()
def set_task_enabled(mission_id: str, group_name: str, waypoint_index: int, task_index: int,
                     enabled: bool) -> dict[str, Any]:
    """Enable/disable a task without deleting it."""
    m = touch(mission_id)
    _g, p = _point(m, group_name, waypoint_index)
    t = p.tasks[task_index]
    if hasattr(t, "enabled"):
        t.enabled = enabled
    else:
        t.__dict__["enabled"] = enabled
    return {"task": t.id, "enabled": enabled}
