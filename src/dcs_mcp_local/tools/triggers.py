"""Trigger zones, trigger rules, group triggered actions, mission goals."""

from __future__ import annotations

import inspect
import math
import os
from typing import Any

from dcs import action, condition, goals, mapping, triggers
from dcs.translation import ResourceKey, String

from ..core import find_group, find_unit, iter_groups, jsonable, mcp, mission, point_out, session, to_point, touch
from .read import _airport

COND_BY_NAME = {cls.__name__: cls for cls in condition.condition_map.values()}
COND_BY_NAME.update({k: v for k, v in condition.condition_map.items()})
ACT_BY_NAME = {cls.__name__: cls for cls in action.actions_map.values()}
ACT_BY_NAME.update({k: v for k, v in action.actions_map.items()})
_EVENTS = {e.name.lower(): e for e in triggers.Event}
_KINDS = {"once": triggers.TriggerOnce, "continuous": triggers.TriggerContinious,
          "mission_start": triggers.TriggerStart, "condition": triggers.TriggerCondition}


def _zone(m, name: str):
    z = next((z for z in m.triggers.zones() if z.name == name), None)
    if z is None:
        raise ValueError(f"Zone '{name}' not found (list_zones).")
    return z


def _zone_dict(z) -> dict[str, Any]:
    d = {"name": z.name, "id": z.id, **point_out(z.position), "hidden": z.hidden,
         "color": jsonable(z.color), "properties": jsonable(z.properties)}
    verts = getattr(z, "verticies", None)
    if verts:
        d["shape"] = "polygon"
        d["vertices"] = [point_out(v) for v in verts]
    else:
        d["shape"] = "circle"
        d["radius_m"] = z.radius
    if z.link_unit_id:
        d["linked_unit_id"] = z.link_unit_id
    return d


def _color(rgba: list[float] | None):
    if not rgba:
        return None
    return {i + 1: float(v) for i, v in enumerate(rgba)}


def _format_zone_prop(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:.15f}".rstrip("0").rstrip(".")
    return str(v)


def _walk_zone_refs(obj: Any, z_id: int, z_name: str, where: str, pred: str | None, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("zone", "zone_id", "zoneId"):
                if isinstance(v, int) and not isinstance(v, bool) and v == z_id:
                    out.append({"where": where, "predicate": pred, "ref_type": "int"})
                elif isinstance(v, str) and v == z_name:
                    out.append({"where": where, "predicate": pred, "ref_type": "str"})
            else:
                _walk_zone_refs(v, z_id, z_name, where, pred, out)
    elif isinstance(obj, list):
        for it in obj:
            _walk_zone_refs(it, z_id, z_name, where, pred, out)


def _zone_references(m, z) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for i, t in enumerate(m.triggerrules.triggers):
        for kind, lst in (("condition", t.rules), ("action", t.actions)):
            for item in lst:
                d = item.dict() if hasattr(item, "dict") else {}
                _walk_zone_refs(d, z.id, z.name, f"trigger[{i}] '{t.comment}' ({kind})", d.get("predicate"), refs)
    for side, gls in m.goals.goals.items():
        for i, gl in enumerate(gls):
            for r in gl.rules:
                d = r.dict() if hasattr(r, "dict") else {}
                _walk_zone_refs(d, z.id, z.name, f"goal {side}[{i}] '{gl.comment}'", d.get("predicate"), refs)
    for *_r, cat, g in iter_groups(m):
        for pi, pt in enumerate(getattr(g, "points", [])):
            for t in getattr(pt, "tasks", []):
                td = t.dict() if hasattr(t, "dict") else {}
                _walk_zone_refs(td, z.id, z.name, f"group '{g.name}' wp[{pi}] task '{td.get('id')}'", td.get("id"), refs)
        for ti, t in enumerate(getattr(g, "tasks", [])):
            td = t.dict() if hasattr(t, "dict") else {}
            _walk_zone_refs(td, z.id, z.name, f"group '{g.name}' triggered_action[{ti}]", td.get("id"), refs)
    return refs


def _seg_intersect(a1, a2, b1, b2) -> bool:
    def ccw(p1, p2, p3):
        return (p3.y - p1.y) * (p2.x - p1.x) - (p2.y - p1.y) * (p3.x - p1.x)
    d1 = ccw(a1, a2, b1)
    d2 = ccw(a1, a2, b2)
    d3 = ccw(b1, b2, a1)
    d4 = ccw(b1, b2, a2)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))


def _validate_polygon_vertices(pts: list[mapping.Point]) -> None:
    if len(pts) < 3:
        raise ValueError("Polygon requires at least 3 vertices.")
    area2 = sum(pts[i].x * pts[(i + 1) % len(pts)].y - pts[(i + 1) % len(pts)].x * pts[i].y for i in range(len(pts)))
    if abs(area2) < 1e-3:
        raise ValueError("Polygon vertices are collinear / have zero area.")
    n = len(pts)
    for i in range(n):
        a1, a2 = pts[i], pts[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1, b2 = pts[j], pts[(j + 1) % n]
            if _seg_intersect(a1, a2, b1, b2):
                raise ValueError("Polygon edges self-intersect (bowtie geometry).")


# --------------------------------------------------------------------------- #
# Zones
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_zones(mission_id: str) -> list[dict[str, Any]]:
    """All trigger zones (circle or polygon)."""
    return [_zone_dict(z) for z in mission(mission_id).triggers.zones()]


@mcp.tool()
def add_zone(mission_id: str, name: str, position: dict, radius_m: float = 1500, hidden: bool = False,
             color_rgba: list[float] | None = None, properties: dict[str, Any] | None = None,
             linked_unit: str | None = None) -> dict[str, Any]:
    """Circular trigger zone. color_rgba 0..1, e.g. [1, 0, 0, 0.15]. linked_unit makes it move with a unit."""
    m = touch(mission_id)
    if any(z.name == name for z in m.triggers.zones()):
        raise ValueError(f"Zone '{name}' already exists.")
    props = {i + 1: {"key": str(k), "value": _format_zone_prop(v)} for i, (k, v) in enumerate((properties or {}).items())}
    z = m.triggers.add_triggerzone(to_point(m, position), radius_m, hidden, name, _color(color_rgba), props)
    if linked_unit:
        z.link_unit_id = find_unit(m, linked_unit)[4].id
    return _zone_dict(z)


@mcp.tool()
def add_polygon_zone(mission_id: str, name: str, vertices: list[dict], hidden: bool = False,
                     color_rgba: list[float] | None = None,
                     properties: dict[str, Any] | None = None) -> dict[str, Any]:
    """Polygon zone (quad point in the editor means 4 corners; DCS also accepts more)."""
    m = mission(mission_id)
    if any(z.name == name for z in m.triggers.zones()):
        raise ValueError(f"Zone '{name}' already exists.")
    pts = [to_point(m, v) for v in vertices]
    _validate_polygon_vertices(pts)
    touch(mission_id)
    cx = sum(p.x for p in pts) / len(pts)
    cy = sum(p.y for p in pts) / len(pts)
    props = {i + 1: {"key": str(k), "value": _format_zone_prop(v)} for i, (k, v) in enumerate((properties or {}).items())}
    z = m.triggers.add_triggerzone_quad(mapping.Point(cx, cy, m.terrain), pts, hidden, name, _color(color_rgba), props)
    return _zone_dict(z)


@mcp.tool()
def modify_zone(mission_id: str, name: str, new_name: str | None = None, position: dict | None = None,
                radius_m: float | None = None, hidden: bool | None = None,
                color_rgba: list[float] | None = None, properties: dict[str, Any] | None = None,
                vertices: list[dict] | None = None) -> dict[str, Any]:
    """Rename or move a zone, change radius/vertices (polygon)/visibility/color/properties transactionally."""
    m = mission(mission_id)
    z = _zone(m, name)
    is_poly = bool(getattr(z, "verticies", None))
    if is_poly and radius_m is not None:
        raise ValueError(f"Zone '{name}' is a polygon zone and has no radius_m.")
    if not is_poly and vertices is not None:
        raise ValueError(f"Zone '{name}' is a circle zone and cannot accept polygon vertices.")
    if new_name:
        if any(o is not z and o.name == new_name for o in m.triggers.zones()):
            raise ValueError(f"'{new_name}' is already taken.")
        str_refs = [r for r in _zone_references(m, z) if r["ref_type"] == "str"]
        if str_refs:
            raise ValueError(f"Cannot rename zone '{name}'; referenced by string name in {str_refs}.")
    new_pts = None
    if vertices is not None:
        new_pts = [to_point(m, v) for v in vertices]
        _validate_polygon_vertices(new_pts)
    if properties is not None and not isinstance(properties, dict):
        raise ValueError("properties must be a dict {key: value}.")

    touch(mission_id)
    if new_name:
        z.name = new_name
    if new_pts is not None:
        z.verticies = new_pts
        z.position = mapping.Point(sum(v.x for v in new_pts) / len(new_pts),
                                   sum(v.y for v in new_pts) / len(new_pts), m.terrain)
    elif position:
        p = to_point(m, position)
        if getattr(z, "verticies", None):
            dx, dy = p.x - z.position.x, p.y - z.position.y
            z.verticies = [mapping.Point(v.x + dx, v.y + dy, m.terrain) for v in z.verticies]
        z.position = p
    if radius_m is not None:
        z.radius = radius_m
    if hidden is not None:
        z.hidden = hidden
    if color_rgba:
        z.color = _color(color_rgba)
    if properties is not None:
        z.properties = {i + 1: {"key": str(k), "value": _format_zone_prop(v)} for i, (k, v) in enumerate(properties.items())}
    return _zone_dict(z)


@mcp.tool()
def delete_zone(mission_id: str, name: str, force: bool = False) -> dict[str, Any]:
    """Delete a zone. Refuses deletion if referenced by triggers/goals/tasks unless force=True."""
    m = mission(mission_id)
    z = _zone(m, name)
    refs = _zone_references(m, z)
    if refs and not force:
        raise ValueError(f"Zone '{name}' (id={z.id}) is still referenced: {refs}. Pass force=True to delete anyway.")
    touch(mission_id)
    zd = _zone_dict(z)
    m.triggers._zones.remove(z)
    return {"deleted": name, "zone": zd, "references_orphaned": refs}


# --------------------------------------------------------------------------- #
# Building conditions and actions
# --------------------------------------------------------------------------- #
def _conv(m, pname: str, value: Any) -> Any:
    if isinstance(value, ResourceKey):
        return value
    low = pname.lower()
    if isinstance(value, str):
        if low in ("unit", "unit_id", "unitid", "zoneunit"):
            return find_unit(m, value)[4].id
        if low in ("group", "group_id", "groupid"):
            return find_group(m, value)[3].id
        if low in ("zone", "zone_id", "zoneid"):
            return _zone(m, value).id
        if low in ("text", "radiotext", "comment", "message"):
            return m.string(value)
        if low in ("airdromelist",):
            return [_airport(m, value).id]
        if low == "file_res_key":
            files = m.map_resource.files.get("DEFAULT", {})
            if value in files or value.startswith("ResKey_"):
                return ResourceKey(value)
            p = os.path.abspath(os.path.expandvars(os.path.expanduser(value)))
            if os.path.isfile(p):
                return m.map_resource.add_resource_file(p)
            raise ValueError(f"Resource key or existing file not found: '{value}'")
    if isinstance(value, list) and low == "airdromelist":
        return [_airport(m, v).id if isinstance(v, str) else v for v in value]
    return value


def _build(m, table: dict, kind: str, spec: dict):
    spec = dict(spec)
    name = spec.pop("type", None) or spec.pop("predicate", None)
    cls = table.get(name) or next((c for k, c in table.items() if k.lower() == str(name).lower()), None)
    if cls is None:
        raise ValueError(f"Unknown {kind} '{name}'. list_trigger_vocabulary shows all of them.")
    sig = inspect.signature(cls.__init__)
    if "group" in spec and "groupid" in sig.parameters and "groupid" not in spec:
        spec["groupid"] = spec.pop("group")
    if "group_id" in spec and "groupid" in sig.parameters and "groupid" not in spec:
        spec["groupid"] = spec.pop("group_id")
    if "action_index" in spec and "task_index" in sig.parameters and "task_index" not in spec:
        spec["task_index"] = spec.pop("action_index")
    if "file" in spec and "file_res_key" in sig.parameters and "file_res_key" not in spec:
        spec["file_res_key"] = spec.pop("file")
    if "unit" in spec and "unit_id" in sig.parameters and "unit_id" not in spec:
        spec["unit_id"] = spec.pop("unit")
    if "unit" in spec and "unitid" in sig.parameters and "unitid" not in spec:
        spec["unitid"] = spec.pop("unit")
    if "zone_id" in spec and "zone" in sig.parameters and "zone" not in spec:
        spec["zone"] = spec.pop("zone_id")
    kwargs = {}
    for p in sig.parameters:
        if p == "self":
            continue
        for key in (p, p.lstrip("_")):
            if key in spec:
                val = spec.pop(key)
                if cls is action.DoScript and p == "text":
                    kwargs[p] = "" if val is None else str(val)
                else:
                    kwargs[p] = _conv(m, p, val)
                break
    if spec:
        raise ValueError(f"{cls.__name__}: unknown parameters {list(spec)}; allowed "
                         f"{[p for p in sig.parameters if p != 'self']}")
    if "text" in sig.parameters and "text" not in kwargs:
        kwargs["text"] = "" if cls is action.DoScript else m.string("")
    return cls(**kwargs)


@mcp.tool()
def list_trigger_vocabulary(kind: str = "condition", contains: str | None = None) -> list[dict[str, Any]]:
    """Conditions (kind='condition') or actions (kind='action') with parameters for add_trigger.

    Parameter values: units, groups, zones and airfields by name; texts as plain strings.
    """
    table = condition.condition_map if kind.startswith("cond") else action.actions_map
    out = []
    for pred, cls in sorted(table.items()):
        if contains and contains.lower() not in f"{pred} {cls.__name__}".lower():
            continue
        sig = inspect.signature(cls.__init__)
        out.append({"type": cls.__name__, "predicate": pred,
                    "params": [p.lstrip("_") for p in sig.parameters if p != "self"]})
    return out


def _cond_dict(c) -> dict:
    d = c.dict()
    return {"predicate": d.get("predicate"), "params": jsonable({k: v for k, v in d.items() if k != "predicate"})}


def _trig_dict(i: int, t) -> dict[str, Any]:
    return {"index": i, "comment": t.comment, "kind": t.predicate, "event": t.eventlist.name,
            "conditions": [_cond_dict(c) for c in t.rules],
            "actions": [{"predicate": a.dict().get("predicate"),
                         "params": jsonable({k: v for k, v in a.dict().items() if k != "predicate"})}
                        for a in t.actions]}


@mcp.tool()
def list_triggers(mission_id: str) -> list[dict[str, Any]]:
    """All trigger rules with conditions and actions (index from 0)."""
    m = mission(mission_id)
    return [_trig_dict(i, t) for i, t in enumerate(m.triggerrules.triggers)]


@mcp.tool()
def add_trigger(mission_id: str, comment: str, kind: str = "once", conditions: list[dict] | None = None,
                actions: list[dict] | None = None, event: str = "noevent") -> dict[str, Any]:
    """Create a trigger rule.

    kind: once, continuous, mission_start, condition. conditions/actions: list of
    {"type": "<class name or predicate>", ...parameters}. Examples:
      conditions=[{"type": "UnitInZone", "unit": "Enfield 1-1", "zone": "Target"}]
      actions=[{"type": "MessageToAll", "text": "Target reached", "seconds": 10}, {"type": "SetFlag", "flag": 1}]
    For OR between conditions insert {"type": "Or"}.
    """
    m = touch(mission_id)
    cls = _KINDS.get(kind.lower())
    if cls is None:
        raise ValueError(f"kind: {list(_KINDS)}")
    ev = _EVENTS.get(event.lower().replace("_", ""), triggers.Event.NoEvent)
    t = cls(ev, comment) if cls is not triggers.TriggerStart else cls(comment=comment)
    for c in conditions or []:
        t.add_condition(_build(m, COND_BY_NAME, "condition", c))
    for a in actions or []:
        t.add_action(_build(m, ACT_BY_NAME, "action", a))
    m.triggerrules.triggers.append(t)
    return _trig_dict(len(m.triggerrules.triggers) - 1, t)


def _trigger(m, index_or_comment: int | str):
    trs = m.triggerrules.triggers
    if isinstance(index_or_comment, int) or str(index_or_comment).isdigit():
        return int(index_or_comment), trs[int(index_or_comment)]
    for i, t in enumerate(trs):
        if t.comment == index_or_comment:
            return i, t
    raise ValueError(f"Trigger '{index_or_comment}' not found (list_triggers).")


@mcp.tool()
def modify_trigger(mission_id: str, trigger: int | str, comment: str | None = None,
                   add_conditions: list[dict] | None = None, add_actions: list[dict] | None = None,
                   remove_condition_indices: list[int] | None = None,
                   remove_action_indices: list[int] | None = None,
                   replace_conditions: list[dict] | None = None,
                   replace_actions: list[dict] | None = None) -> dict[str, Any]:
    """Change a trigger (index or comment): rename, add, remove or replace conditions/actions."""
    m = touch(mission_id)
    i, t = _trigger(m, trigger)
    if comment:
        t.comment = comment
    if replace_conditions is not None:
        t.rules = [_build(m, COND_BY_NAME, "condition", c) for c in replace_conditions]
    if replace_actions is not None:
        t.actions = [_build(m, ACT_BY_NAME, "action", a) for a in replace_actions]
    for idx in sorted(remove_condition_indices or [], reverse=True):
        del t.rules[idx]
    for idx in sorted(remove_action_indices or [], reverse=True):
        del t.actions[idx]
    for c in add_conditions or []:
        t.add_condition(_build(m, COND_BY_NAME, "condition", c))
    for a in add_actions or []:
        t.add_action(_build(m, ACT_BY_NAME, "action", a))
    return _trig_dict(i, t)


@mcp.tool()
def delete_trigger(mission_id: str, trigger: int | str) -> dict[str, Any]:
    """Delete a trigger (index or comment)."""
    m = touch(mission_id)
    i, t = _trigger(m, trigger)
    del m.triggerrules.triggers[i]
    return {"deleted": t.comment, "index": i}


def _triggered_action_dicts(g) -> list[dict[str, Any]]:
    out = []
    for i, t in enumerate(getattr(g, "tasks", []) or [], 1):
        d = t.dict() if hasattr(t, "dict") else {}
        out.append({
            "action_index": i,
            "id": d.get("id", getattr(t, "id", type(t).__name__)),
            "enabled": d.get("enabled", True),
            "params": jsonable(d.get("params", {})),
        })
    return out


@mcp.tool()
def add_triggered_action(mission_id: str, group_name: str, task_type: str, params: dict | None = None) -> dict:
    """Create a 'Triggered Action' on a group (in the editor: Group > Triggered Actions).

    Fire it with the trigger action {"type": "AITaskPush", "group": "<group>", "action_index": <no. from 1>}.
    """
    from .route import build_task
    m = touch(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    t = build_task(m, task_type, params)
    g.add_trigger_action(t)
    return {"group": group_name, "action_index": len(g.tasks), "task": t.id}


@mcp.tool()
def list_triggered_actions(mission_id: str, group_name: str) -> list[dict[str, Any]]:
    """List Triggered Actions on a group with their 1-based action_index."""
    m = mission(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    return _triggered_action_dicts(g)


@mcp.tool()
def remove_triggered_action(mission_id: str, group_name: str, action_index: int) -> dict[str, Any]:
    """Remove a group's Triggered Action by 1-based action_index, renumbering remaining actions and scanning triggers."""
    m = mission(mission_id)
    _s, _c, _cat, g = find_group(m, group_name)
    tasks = getattr(g, "tasks", None)
    if tasks is None:
        raise ValueError(f"Group '{group_name}' has no triggered actions.")
    if not 1 <= action_index <= len(tasks):
        raise ValueError(f"action_index {action_index} out of range 1..{len(tasks)} for '{group_name}'.")
    touch(mission_id)
    removed = tasks.pop(action_index - 1)
    for idx, t in enumerate(tasks, 1):
        if hasattr(t, "number"):
            t.number = idx
    warnings: list[str] = []
    for ti, tr in enumerate(m.triggerrules.triggers):
        for act in tr.actions:
            ad = act.dict() if hasattr(act, "dict") else {}
            for key in ("ai_task", "set_ai_task"):
                val = ad.get(key)
                if isinstance(val, (list, tuple)) and len(val) >= 2:
                    tgid, tidx = val[0], val[1]
                elif isinstance(val, dict):
                    tgid, tidx = val.get(1), val.get(2)
                else:
                    continue
                if tgid == g.id and isinstance(tidx, int) and not isinstance(tidx, bool):
                    if tidx == action_index:
                        warnings.append(f"Trigger {ti} ('{tr.comment}') {ad.get('predicate')} references removed action #{action_index}.")
                    elif tidx > action_index:
                        warnings.append(f"Trigger {ti} ('{tr.comment}') {ad.get('predicate')} references #{tidx}, now #{tidx - 1} after removal.")
    return {
        "group": str(g.name),
        "removed_index": action_index,
        "removed_id": removed.dict().get("id") if hasattr(removed, "dict") else getattr(removed, "id", None),
        "renumbered": True,
        "remaining": _triggered_action_dicts(g),
        "warnings": warnings,
    }


@mcp.tool()
def set_init_script(mission_id: str, code: str | None = None, file_path: str | None = None) -> dict[str, Any]:
    """Set or clear the mission Initialization Script (runs before mission start).

    Pass inline Lua code, a local file_path to embed, or neither (both None) to clear.
    Validates Lua 5.1 syntax before mutating the session.
    """
    from .report import lua_syntax_error
    if code is not None and file_path is not None:
        raise ValueError("Pass either code or file_path, not both.")
    resolved = None
    if code is not None:
        err = lua_syntax_error(code.lstrip("\ufeff"), "initScript")
        if err:
            raise ValueError(f"Lua 5.1 syntax error in init script: {err}")
    elif file_path is not None:
        resolved = os.path.abspath(os.path.expandvars(os.path.expanduser(file_path)))
        if not os.path.isfile(resolved):
            raise ValueError(f"Script file '{resolved}' does not exist.")
        with open(resolved, "rb") as fh:
            text = fh.read().decode("utf-8", "replace").lstrip("\ufeff")
        err = lua_syntax_error(text, os.path.basename(resolved))
        if err:
            raise ValueError(f"Lua 5.1 syntax error in '{os.path.basename(resolved)}': {err}")

    m = touch(mission_id)
    s = session(mission_id)
    orig_m = s.original.get("mission") if isinstance(getattr(s, "original", None), dict) else None
    if code is None and resolved is None:
        m.init_script = None
        m.init_script_file = None
        if isinstance(orig_m, dict):
            orig_m.pop("initScript", None)
            orig_m.pop("initScriptFile", None)
        return {"mode": "cleared"}
    if code is not None:
        m.init_script = code
        m.init_script_file = None
        if isinstance(orig_m, dict):
            orig_m.pop("initScriptFile", None)
        return {"mode": "inline", "bytes": len(code.encode("utf-8"))}
    rk = m.map_resource.add_resource_file(resolved)
    m.init_script_file = rk.key
    m.init_script = None
    if isinstance(orig_m, dict):
        orig_m.pop("initScript", None)
    return {"mode": "file", "resource_key": rk.key, "file": os.path.basename(resolved)}


@mcp.tool()
def add_script_file(mission_id: str, file_path: str, delay_seconds: int = 0,
                    comment: str | None = None) -> dict[str, Any]:
    """Embed a Lua script file (checked for Lua 5.1 syntax) and create a MISSION START or delayed ONCE DO SCRIPT FILE trigger."""
    from .report import lua_syntax_error
    if delay_seconds < 0:
        raise ValueError("delay_seconds must be >= 0.")
    resolved = os.path.abspath(os.path.expandvars(os.path.expanduser(file_path)))
    if not os.path.isfile(resolved):
        raise ValueError(f"Script file '{resolved}' does not exist.")
    with open(resolved, "rb") as fh:
        text = fh.read().decode("utf-8", "replace").lstrip("\ufeff")
    err = lua_syntax_error(text, os.path.basename(resolved))
    if err:
        raise ValueError(f"Lua 5.1 syntax error in '{os.path.basename(resolved)}': {err}")

    m = touch(mission_id)
    rk = m.map_resource.add_resource_file(resolved)
    label = comment or f"Load script {os.path.basename(resolved)}"
    if delay_seconds > 0:
        tr = triggers.TriggerOnce(triggers.Event.NoEvent, label)
        tr.add_condition(condition.TimeAfter(int(delay_seconds)))
        kind = "once"
    else:
        tr = triggers.TriggerStart(comment=label)
        kind = "mission_start"
    tr.add_action(action.DoScriptFile(rk))
    m.triggerrules.triggers.append(tr)
    return {
        "trigger_index": len(m.triggerrules.triggers) - 1,
        "comment": label,
        "kind": kind,
        "delay_seconds": int(delay_seconds),
        "resource_key": rk.key,
        "file": os.path.basename(resolved),
    }


@mcp.tool()
def clear_scene_objects_in_zone(mission_id: str, zone_name: str, objects: str = "all") -> dict[str, Any]:
    """Remove trees/buildings in a zone at mission start (trigger 'Remove scene objects').

    objects: all or trees (as in the editor).
    """
    m = touch(mission_id)
    z = _zone(m, zone_name)
    mask = action.RemoveSceneObjectsMask.TREES_ONLY if objects.lower().startswith("tree") else \
        action.RemoveSceneObjectsMask.ALL
    t = triggers.TriggerStart(comment=f"Clear scene objects: {zone_name}")
    t.add_action(action.RemoveSceneObjects(mask, z.id))
    m.triggerrules.triggers.append(t)
    return _trig_dict(len(m.triggerrules.triggers) - 1, t)


# --------------------------------------------------------------------------- #
# Goals
# --------------------------------------------------------------------------- #
_SIDES = {"blue": "blue", "red": "red", "offline": "offline", "neutral": "offline", "all": "offline"}


def _goal_dict(side: str, i: int, gl) -> dict[str, Any]:
    return {"coalition": side, "index": i, "comment": gl.comment, "score": gl.score,
            "rules": [_cond_dict(r) for r in gl.rules]}


@mcp.tool()
def list_goals(mission_id: str) -> list[dict[str, Any]]:
    """Mission goals per side (index from 0 within the side)."""
    m = mission(mission_id)
    return [_goal_dict(side, i, gl) for side, lst in m.goals.goals.items() for i, gl in enumerate(lst)]


@mcp.tool()
def get_goal(mission_id: str, coalition: str, index: int) -> dict[str, Any]:
    """One mission goal."""
    m = mission(mission_id)
    side = _SIDES[coalition.lower()]
    return _goal_dict(side, index, m.goals.goals[side][index])


@mcp.tool()
def add_goal(mission_id: str, coalition: str, comment: str, score: int, conditions: list[dict]) -> dict[str, Any]:
    """Mission goal with points. coalition: blue, red or offline (both).

    conditions as in add_trigger, e.g. [{"type": "GroupDead", "group": "SA-11 Site"}].
    """
    m = touch(mission_id)
    side = _SIDES[coalition.lower()]
    gl = goals.Goal(comment, score)
    for c in conditions:
        gl.rules.append(_build(m, COND_BY_NAME, "condition", c))
    getattr(m.goals, f"add_{side}")(gl)
    return _goal_dict(side, len(m.goals.goals[side]) - 1, gl)


@mcp.tool()
def modify_goal(mission_id: str, coalition: str, index: int, comment: str | None = None,
                score: int | None = None, replace_conditions: list[dict] | None = None) -> dict[str, Any]:
    """Change a mission goal."""
    m = touch(mission_id)
    side = _SIDES[coalition.lower()]
    gl = m.goals.goals[side][index]
    if comment is not None:
        gl.comment = comment
    if score is not None:
        gl.score = score
    if replace_conditions is not None:
        gl.rules = [_build(m, COND_BY_NAME, "condition", c) for c in replace_conditions]
    return _goal_dict(side, index, gl)


@mcp.tool()
def delete_goal(mission_id: str, coalition: str, index: int) -> dict[str, Any]:
    """Delete a mission goal."""
    m = touch(mission_id)
    side = _SIDES[coalition.lower()]
    gl = m.goals.goals[side].pop(index)
    return {"deleted": gl.comment, "coalition": side}


def _collect_flags_from_obj(obj: Any, out: set[int]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "flag":
                if isinstance(v, int) and not isinstance(v, bool):
                    out.add(v)
                elif isinstance(v, str) and v.isdigit():
                    out.add(int(v))
            else:
                _collect_flags_from_obj(v, out)
    elif isinstance(obj, list):
        for it in obj:
            _collect_flags_from_obj(it, out)


def _used_flags(m) -> set[int]:
    used: set[int] = set()
    for t in m.triggerrules.triggers:
        for item in list(t.rules) + list(t.actions):
            _collect_flags_from_obj(item.dict() if hasattr(item, "dict") else {}, used)
    for gls in m.goals.goals.values():
        for gl in gls:
            for item in gl.rules:
                _collect_flags_from_obj(item.dict() if hasattr(item, "dict") else {}, used)
    return used


_VALID_ATTRITION_CATS = frozenset({"plane", "helicopter", "vehicle", "ship", "static"})
_TARGET_SIDES = {"blue": "blue", "red": "red", "neutrals": "neutrals", "neutral": "neutrals"}


@mcp.tool()
def add_coalition_attrition_goal(
    mission_id: str,
    coalition: str,
    enemy_groups: list[str] | None = None,
    score: int = 100,
    comment: str | None = None,
    percent: float = 100.0,
    target_coalition: str | None = None,
    categories: list[str] | None = None,
    count_by: str = "unit",
    counter_flag: int | None = None,
) -> dict[str, Any]:
    """Attrition goal for a coalition.

    Specify either enemy_groups=[...] OR target_coalition='red'/'blue'/'neutrals' (with optional categories).
    percent=100 with enemy_groups only builds a direct GroupDead goal (backward-compatible).
    With percent < 100 or target_coalition/categories/counter_flag, creates per-unit or per-group
    TriggerOnce counter triggers incrementing counter_flag and a FlagIsMore goal at ceil(percent% * total).
    """
    m = mission(mission_id)
    side_key = coalition.lower()
    if side_key not in _SIDES:
        raise ValueError(f"Unknown coalition '{coalition}': blue, red, offline.")
    side = _SIDES[side_key]
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not (0 < float(percent) <= 100):
        raise ValueError(f"percent must be in (0, 100], got {percent!r}.")
    percent_f = float(percent)
    if isinstance(score, bool) or not isinstance(score, int) or not (-100 <= score <= 100):
        raise ValueError(f"score must be an int in [-100, 100], got {score!r}.")
    cby = count_by.lower()
    if cby not in ("unit", "group"):
        raise ValueError(f"count_by must be 'unit' or 'group', got {count_by!r}.")

    has_groups = enemy_groups is not None
    has_tc = target_coalition is not None
    if has_groups == has_tc:
        raise ValueError("Specify exactly one of enemy_groups or target_coalition.")
    if has_groups and not enemy_groups:
        raise ValueError("enemy_groups must be non-empty.")

    norm_cats: set[str] | None = None
    if categories is not None:
        norm_cats = set()
        for c in categories:
            cl = str(c).lower()
            if cl not in _VALID_ATTRITION_CATS:
                raise ValueError(f"Invalid category '{c}': {sorted(_VALID_ATTRITION_CATS)}.")
            norm_cats.add(cl)

    if (
        enemy_groups is not None
        and percent_f == 100.0
        and target_coalition is None
        and categories is None
        and counter_flag is None
    ):
        deduped = list(dict.fromkeys(enemy_groups))
        conds = [{"type": "GroupDead", "group": g} for g in deduped]
        return add_goal(mission_id, coalition, comment or f"Destroy {len(deduped)} groups", score, conds)

    target_groups = []
    if enemy_groups is not None:
        for gn in dict.fromkeys(enemy_groups):
            _s, _c, cat, g = find_group(m, gn)
            if norm_cats is None or cat in norm_cats:
                target_groups.append(g)
    else:
        tc_key = str(target_coalition).lower()
        if tc_key not in _TARGET_SIDES:
            raise ValueError(f"Unknown target_coalition '{target_coalition}': blue, red, neutrals.")
        tc_side = _TARGET_SIDES[tc_key]
        for s_side, _c, cat, g in iter_groups(m):
            if s_side == tc_side and (norm_cats is None or cat in norm_cats):
                target_groups.append(g)

    if not target_groups:
        raise ValueError("No matching target groups found for attrition goal.")

    if cby == "unit":
        targets = [("unit", u) for g in target_groups for u in g.units]
    else:
        targets = [("group", g) for g in target_groups]
    if not targets:
        raise ValueError("No targets found for attrition goal.")

    used = _used_flags(m)
    if counter_flag is not None:
        if isinstance(counter_flag, bool) or not isinstance(counter_flag, int) or counter_flag < 1:
            raise ValueError(f"counter_flag must be a positive integer, got {counter_flag!r}.")
        if counter_flag in used:
            raise ValueError(f"counter_flag {counter_flag} is already in use.")
        flag = counter_flag
    else:
        flag = 1
        while flag in used:
            flag += 1

    threshold = max(1, math.ceil(percent_f / 100.0 * len(targets)))
    touch(mission_id)

    for kind_t, obj in targets:
        tr = triggers.TriggerOnce(triggers.Event.NoEvent, f"Attrition counter #{flag}: {obj.name}")
        if kind_t == "unit":
            tr.add_condition(condition.UnitDead(obj.id))
        else:
            tr.add_condition(condition.GroupDead(obj.id))
        tr.add_action(action.IncreaseFlag(flag, 1))
        m.triggerrules.triggers.append(tr)

    goal_comment = comment or f"Destroy {percent_f:g}% of {len(targets)} {cby}(s)"
    gl = goals.Goal(goal_comment, score)
    gl.rules.append(condition.FlagIsMore(flag, threshold - 1))
    getattr(m.goals, f"add_{side}")(gl)
    gd = _goal_dict(side, len(m.goals.goals[side]) - 1, gl)
    return {
        **gd,
        "counter_flag": flag,
        "percent": percent_f,
        "count_by": cby,
        "total_targets": len(targets),
        "threshold": threshold,
        "triggers_added": len(targets),
    }
