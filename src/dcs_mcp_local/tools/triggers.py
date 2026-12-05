"""Trigger zones, trigger rules, group triggered actions, mission goals."""

from __future__ import annotations

import inspect
from typing import Any

from dcs import action, condition, goals, mapping, triggers
from dcs.translation import String

from ..core import find_group, find_unit, jsonable, mcp, mission, point_out, to_point, touch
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


# --------------------------------------------------------------------------- #
# Zones
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_zones(mission_id: str) -> list[dict[str, Any]]:
    """All trigger zones (circle or polygon)."""
    return [_zone_dict(z) for z in mission(mission_id).triggers.zones()]


@mcp.tool()
def add_zone(mission_id: str, name: str, position: dict, radius_m: float = 1500, hidden: bool = False,
             color_rgba: list[float] | None = None, properties: dict[str, str] | None = None,
             linked_unit: str | None = None) -> dict[str, Any]:
    """Circular trigger zone. color_rgba 0..1, e.g. [1, 0, 0, 0.15]. linked_unit makes it move with a unit."""
    m = touch(mission_id)
    if any(z.name == name for z in m.triggers.zones()):
        raise ValueError(f"Zone '{name}' already exists.")
    props = {i + 1: {"key": k, "value": v} for i, (k, v) in enumerate((properties or {}).items())}
    z = m.triggers.add_triggerzone(to_point(m, position), radius_m, hidden, name, _color(color_rgba), props)
    if linked_unit:
        z.link_unit_id = find_unit(m, linked_unit)[4].id
    return _zone_dict(z)


@mcp.tool()
def add_polygon_zone(mission_id: str, name: str, vertices: list[dict], hidden: bool = False,
                     color_rgba: list[float] | None = None) -> dict[str, Any]:
    """Polygon zone (quad point in the editor means 4 corners; DCS also accepts more)."""
    m = touch(mission_id)
    if any(z.name == name for z in m.triggers.zones()):
        raise ValueError(f"Zone '{name}' already exists.")
    pts = [to_point(m, v) for v in vertices]
    if len(pts) < 3:
        raise ValueError("Mindestens 3 Ecken.")
    cx = sum(p.x for p in pts) / len(pts)
    cy = sum(p.y for p in pts) / len(pts)
    z = m.triggers.add_triggerzone_quad(mapping.Point(cx, cy, m.terrain), pts, hidden, name, _color(color_rgba))
    return _zone_dict(z)


@mcp.tool()
def modify_zone(mission_id: str, name: str, new_name: str | None = None, position: dict | None = None,
                radius_m: float | None = None, hidden: bool | None = None,
                color_rgba: list[float] | None = None) -> dict[str, Any]:
    """Rename or move a zone, change radius/visibility/color."""
    m = touch(mission_id)
    z = _zone(m, name)
    if new_name:
        if any(o.name == new_name for o in m.triggers.zones()):
            raise ValueError(f"'{new_name}' is already taken.")
        z.name = new_name
    if position:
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
    return _zone_dict(z)


@mcp.tool()
def delete_zone(mission_id: str, name: str) -> dict[str, str]:
    """Delete a zone (validate reports triggers that use it)."""
    m = touch(mission_id)
    z = _zone(m, name)
    m.triggers._zones.remove(z)
    return {"deleted": name}


# --------------------------------------------------------------------------- #
# Building conditions and actions
# --------------------------------------------------------------------------- #
def _conv(m, pname: str, value: Any) -> Any:
    low = pname.lower()
    if isinstance(value, str):
        if low == "unit":
            return find_unit(m, value)[4].id
        if low in ("group", "group_id"):
            return find_group(m, value)[3].id
        if low in ("zone", "zone_id"):
            return _zone(m, value).id
        if low in ("text", "radiotext", "comment", "message"):
            return m.string(value)
        if low in ("airdromelist",):
            return [_airport(m, value).id]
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
    kwargs = {}
    for p in sig.parameters:
        if p == "self":
            continue
        for key in (p, p.lstrip("_")):
            if key in spec:
                kwargs[p] = _conv(m, p, spec.pop(key))
                break
    if spec:
        raise ValueError(f"{cls.__name__}: unknown parameters {list(spec)}; allowed "
                         f"{[p for p in sig.parameters if p != 'self']}")
    if "text" in sig.parameters and "text" not in kwargs:
        kwargs["text"] = m.string("")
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


@mcp.tool()
def add_coalition_attrition_goal(mission_id: str, coalition: str, enemy_groups: list[str],
                                 score: int = 100, comment: str | None = None) -> dict[str, Any]:
    """Attrition goal: points when all the listed enemy groups are destroyed."""
    conds = [{"type": "GroupDead", "group": g} for g in enemy_groups]
    return add_goal(mission_id, coalition, comment or f"Destroy {len(enemy_groups)} groups", score, conds)
