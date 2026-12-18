"""Sessions: create, open, save, close."""

from __future__ import annotations

import copy
import os
import tempfile
from typing import Any

import dcs

from .. import compat, mods, paths
from ..core import (SESSIONS, iter_groups, mcp, new_session, normalized_copy, read_miz_tables, restore_missing,
                    rewrite_miz_table, session, terrain_class, terrain_classes)
from .read import summarize_mission

# Areas pydcs models completely and that the user changes deliberately: don't "repair" them
_NO_RESTORE = {"trig", "trigrules", "result", "goals", "drawings", "coalition_restore_skip"}


def _resolve_path(path: str, must_exist: bool) -> str:
    p = os.path.expandvars(os.path.expanduser(path))
    if not os.path.isabs(p):
        folder = paths.missions_dir()
        p = os.path.join(folder, p)
    if not p.lower().endswith(".miz"):
        p += ".miz"
    if must_exist and not os.path.exists(p):
        folder = os.path.dirname(p)
        listing = sorted(f for f in os.listdir(folder) if f.lower().endswith(".miz"))[:40] if os.path.isdir(folder) else []
        raise ValueError(f"'{p}' does not exist. .miz files in {folder}: {listing}")
    return p


@mcp.tool()
def list_theaters() -> list[str]:
    """All maps this pydcs version knows (for new_miz)."""
    return sorted(c.__name__ for c in terrain_classes().values())


@mcp.tool()
def new_miz(terrain: str, coalitions: str = "pydcs") -> dict[str, Any]:
    """Create a new empty mission on a map, e.g. 'Caucasus', 'Syria', 'PersianGulf'.

    coalitions: 'pydcs' (default) keeps pydcs' standard blue/red/neutral countries;
    'me_default' applies your DCS Mission Editor default_coalitions.lua when present.
    """
    mode = coalitions.lower().strip()
    if mode not in ("pydcs", "me_default"):
        raise ValueError(f"Unknown coalitions mode '{coalitions}'; use 'pydcs' or 'me_default'.")
    cls = terrain_class(terrain)
    m = dcs.Mission(cls())
    mid = new_session(m, None, dirty=True)
    res: dict[str, Any] = {"mission_id": mid, "theater": cls.__name__, **summarize_mission(mid)}
    if mode == "me_default":
        from .groups import apply_default_coalitions
        res["coalitions"] = apply_default_coalitions(mid)
    return res


@mcp.tool()
def open_miz(path: str) -> dict[str, Any]:
    """Open an existing .miz. A bare file name is looked up in the DCS missions folder.

    The session lives in memory until close_miz; save_miz does not close it.
    """
    p = _resolve_path(path, must_exist=True)
    original = read_miz_tables(p)
    compat.install()
    compat.check_theatre(original.get("mission") or {})
    unknown_countries = compat.register_unknown_countries(original.get("mission") or {})
    # Unit types pydcs does not know (mods without an export): minimal placeholders so nothing is lost.
    placeholders = []
    for tid, (cat, pylons) in mods.unknown_types_in_mission(original.get("mission") or {}).items():
        mods.register_placeholder(cat, tid, pylons)
        placeholders.append({"id": tid, "category": cat})
    # Lua files pydcs' parser cannot read are re-serialized into a temp copy first.
    tmp, repaired = normalized_copy(p)
    try:
        m = dcs.Mission()
        status = m.load_file(tmp or p)
        m.filename = p
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
    mid = new_session(m, p, original=original)
    out = {"mission_id": mid, "source_path": p,
           "load_messages": [str(getattr(s, "message", s)) for s in status]}
    if placeholders:
        out["placeholder_types"] = placeholders
        out["placeholder_note"] = ("These unit types are unknown to pydcs (mods?). They are kept and saved, but "
                                   "have no weapon/task data. install_mod_export imports the real definitions.")
    if repaired:
        out["repaired_lua_files"] = repaired
    if unknown_countries:
        out["unknown_countries"] = unknown_countries
    return {**out, **summarize_mission(mid)}


def _dangling_reason(item: Any, unit_ids: set[int], group_ids: set[int], zone_ids: set[int]) -> str | None:
    if type(item).__module__.endswith("compat"):
        return None
    d = item.dict() if hasattr(item, "dict") else {}

    def walk(obj: Any) -> str | None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("unit", "unit_id", "zoneunit") and isinstance(v, int) and not isinstance(v, bool) and v not in unit_ids:
                    return f"missing unit {v}"
                if k in ("group", "group_id") and isinstance(v, int) and not isinstance(v, bool) and v not in group_ids:
                    return f"missing group {v}"
                if k in ("ai_task", "set_ai_task"):
                    gid = v[0] if isinstance(v, (list, tuple)) and v else (v.get(1) if isinstance(v, dict) else None)
                    if isinstance(gid, int) and not isinstance(gid, bool) and gid not in group_ids:
                        return f"missing group {gid}"
                if k in ("zone", "zone_id") and isinstance(v, int) and not isinstance(v, bool) and v not in zone_ids:
                    return f"missing zone {v}"
                r = walk(v)
                if r:
                    return r
        elif isinstance(obj, list):
            for it in obj:
                r = walk(it)
                if r:
                    return r
        return None

    return walk(d)


def _is_or_item(c: Any) -> bool:
    if getattr(c, "predicate", None) == "or":
        return True
    try:
        return isinstance(c.dict(), dict) and c.dict().get("predicate") == "or"
    except Exception:
        return False


def _cleanup_dangling_triggers_and_goals(m: dcs.Mission) -> tuple[list[str], list[str]]:
    groups = list(iter_groups(m))
    group_ids = {g.id for *_r, g in groups}
    unit_ids = {u.id for *_r, g in groups for u in g.units}
    zone_ids = {z.id for z in m.triggers.zones()}
    repaired: list[str] = []
    warnings: list[str] = []

    kept_triggers = []
    for t in m.triggerrules.triggers:
        orig_had_conds = bool(t.rules)
        orig_had_acts = bool(t.actions)
        had_trailing_or = bool(t.rules) and _is_or_item(t.rules[-1])

        new_rules = []
        removed_cond = False
        for c in t.rules:
            reason = _dangling_reason(c, unit_ids, group_ids, zone_ids)
            if reason:
                removed_cond = True
                pred = (c.dict() if hasattr(c, "dict") else {}).get("predicate", "?")
                repaired.append(f"trigger '{t.comment}' removed condition {pred} ({reason})")
            else:
                new_rules.append(c)

        new_actions = []
        for a in t.actions:
            reason = _dangling_reason(a, unit_ids, group_ids, zone_ids)
            if reason:
                pred = (a.dict() if hasattr(a, "dict") else {}).get("predicate", "?")
                repaired.append(f"trigger '{t.comment}' removed action {pred} ({reason})")
            else:
                new_actions.append(a)

        if removed_cond or (new_rules and (_is_or_item(new_rules[0]) or _is_or_item(new_rules[-1]))):
            if had_trailing_or and not removed_cond:
                warnings.append(f"Trigger '{t.comment}' had a trailing OR condition that was removed on save.")
            norm_rules = []
            for r in new_rules:
                if _is_or_item(r):
                    if not norm_rules or _is_or_item(norm_rules[-1]):
                        continue
                norm_rules.append(r)
            while norm_rules and _is_or_item(norm_rules[-1]):
                norm_rules.pop()
            new_rules = norm_rules

        t.rules = new_rules
        t.actions = new_actions

        if (orig_had_acts and not new_actions) or (orig_had_conds and not new_rules and not new_actions):
            repaired.append(f"trigger '{t.comment}' dropped (empty after dangling reference cleanup)")
            continue
        if orig_had_conds and not new_rules and t.predicate != "triggerStart":
            warnings.append(f"Trigger '{t.comment}' has no conditions left after removing dangling references.")
        kept_triggers.append(t)
    m.triggerrules.triggers = kept_triggers

    for side, lst in list(m.goals.goals.items()):
        kept_goals = []
        for gl in lst:
            orig_had_rules = bool(gl.rules)
            new_gl_rules = []
            for r in gl.rules:
                reason = _dangling_reason(r, unit_ids, group_ids, zone_ids)
                if reason:
                    pred = (r.dict() if hasattr(r, "dict") else {}).get("predicate", "?")
                    repaired.append(f"goal {side} '{gl.comment}' removed condition {pred} ({reason})")
                else:
                    new_gl_rules.append(r)
            gl.rules = new_gl_rules
            if orig_had_rules and not new_gl_rules:
                repaired.append(f"goal {side} '{gl.comment}' dropped (no conditions left)")
                continue
            kept_goals.append(gl)
        m.goals.goals[side] = kept_goals

    return repaired, warnings


def _repair_waypoint_locks(m: dcs.Mission) -> list[str]:
    """Repair over-constrained or missing waypoint ETA/speed locks across all routes."""
    repaired: list[str] = []
    for _side, _c, cat, g in iter_groups(m):
        if cat not in ("plane", "helicopter", "vehicle", "ship"):
            continue
        pts = getattr(g, "points", None) or []
        if not pts:
            continue
        anchors = [i for i, pt in enumerate(pts) if bool(getattr(pt, "ETA_locked", False))]
        if not anchors:
            pts[0].ETA_locked = True
            repaired.append(f"route '{g.name}' WP0: set ETA_locked=True (missing time anchor)")
        while True:
            anchors = [i for i, pt in enumerate(pts) if bool(getattr(pt, "ETA_locked", False))]
            bad_pair = next(
                ((a, b) for a, b in zip(anchors, anchors[1:])
                 if all(bool(getattr(pts[k], "speed_locked", True)) for k in range(a + 1, b + 1))),
                None,
            )
            if bad_pair is None:
                break
            a, b = bad_pair
            eta_a = float(getattr(pts[a], "ETA", 0) or 0)
            eta_b = float(getattr(pts[b], "ETA", 0) or 0)
            if eta_b <= eta_a:
                pts[b].ETA_locked = False
                repaired.append(f"route '{g.name}' WP{b}: cleared invalid ETA_locked (ETA {eta_b:g}s <= WP{a} ETA {eta_a:g}s)")
            else:
                pts[b].speed_locked = False
                repaired.append(f"route '{g.name}' WP{b}: unlocked speed_locked to honor ETA {eta_b:g}s")
        anchors = [i for i, pt in enumerate(pts) if bool(getattr(pt, "ETA_locked", False))]
        for i, pt in enumerate(pts):
            if not bool(getattr(pt, "ETA_locked", False)) and not bool(getattr(pt, "speed_locked", True)):
                if not (anchors[0] < i < anchors[-1]):
                    pt.speed_locked = True
                    repaired.append(f"route '{g.name}' WP{i}: set speed_locked=True (unbounded unlocked speed)")
    return repaired


@mcp.tool()
def save_miz(mission_id: str, path: str | None = None, repair_dangling: bool = True) -> dict[str, Any]:
    """Write the session as a .miz (atomically). Without path the opened file is overwritten.

    When saving an opened file, keys pydcs does not know are restored from the original
    (`preserved`) so nothing gets lost. With repair_dangling=True (default), triggers/goals
    referencing deleted units, groups or zones and invalid waypoint ETA/speed locks are
    repaired before writing.
    """
    s = session(mission_id)
    if path:
        target = _resolve_path(path, must_exist=False)
    elif s.source_path:
        target = s.source_path
    else:
        raise ValueError("New mission: please give a path (a file name is enough, it goes to the DCS missions folder).")
    repaired_refs: list[str] = []
    save_warnings: list[str] = []
    if repair_dangling:
        repaired_refs, save_warnings = _cleanup_dangling_triggers_and_goals(s.mission)
        repaired_refs += _repair_waypoint_locks(s.mission)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".miz", dir=os.path.dirname(target))
    os.close(fd)
    preserved: list[str] = []
    try:
        s.mission.save(tmp)
        if s.original:
            new_tables = read_miz_tables(tmp)
            for name, orig in s.original.items():
                if name not in new_tables:
                    continue
                if name == "mission":
                    trimmed = {k: v for k, v in orig.items() if k not in _NO_RESTORE}
                    rep = restore_missing(trimmed, new_tables[name], "mission")
                    rep += _restore_triggers(orig, new_tables[name])
                else:
                    rep = restore_missing(orig, new_tables[name], name)
                if rep:
                    preserved += rep
                    rewrite_miz_table(tmp, name, new_tables[name])
        files_kept = _merge_files(s, tmp)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    s.source_path, s.dirty = target, False
    s.mission.filename = target
    s.original = read_miz_tables(target)
    return {
        "saved": target,
        "folder": os.path.dirname(target),
        "missions_dir": paths.missions_dir(),
        "preserved_count": len(preserved),
        "preserved": preserved[:50],
        "files_carried_over": files_kept,
        "repaired": repaired_refs,
        "warnings": save_warnings,
    }


def _trig_sig(rule: dict) -> tuple:
    acts = rule.get("actions") or {}
    conds = rule.get("rules") or {}
    return (rule.get("comment"), rule.get("predicate"),
            tuple(a.get("predicate") for _, a in sorted(acts.items())),
            tuple(c.get("predicate") for _, c in sorted(conds.items())))


def _restore_triggers(orig: dict, new: dict) -> list[str]:
    """Trigger rules that are unchanged since opening get their lost keys back
    (e.g. start_delay); changed rules stay as they are. From 'trig' only missing top-level keys."""
    rep: list[str] = []
    o_rules, n_rules = orig.get("trigrules") or {}, new.get("trigrules") or {}
    pool = {}
    for k, r in o_rules.items():
        pool.setdefault(_trig_sig(r), []).append(r)
    for k, r in n_rules.items():
        cands = pool.get(_trig_sig(r))
        if cands:
            orig_rule = cands.pop(0)
            acts = orig_rule.get("actions")
            if isinstance(acts, dict) and any(
                    isinstance(a, dict) and a.get("predicate") == "a_do_script" and "KeyDict_text" in a
                    for a in acts.values()):
                orig_rule = copy.deepcopy(orig_rule)
                for a in (orig_rule.get("actions") or {}).values():
                    if isinstance(a, dict) and a.get("predicate") == "a_do_script":
                        a.pop("KeyDict_text", None)
            rep += restore_missing(orig_rule, r, f"mission.trigrules[{k}]")
    o_trig, n_trig = orig.get("trig") or {}, new.get("trig")
    if isinstance(n_trig, dict):
        for k, v in o_trig.items():
            if k not in n_trig:
                n_trig[k] = v
                rep.append(f"mission.trig.{k}")
    return rep


def _merge_files(s, tmp: str) -> list[str]:
    """Copy zip entries of the original that pydcs does not write (kneeboards, scripts outside l10n ...),
    as well as newly added files, into the new .miz."""
    import zipfile
    with zipfile.ZipFile(tmp) as z:
        present = set(z.namelist())
    carried: list[str] = []
    with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED) as out:
        if s.source_path and os.path.exists(s.source_path):
            with zipfile.ZipFile(s.source_path) as src:
                for item in src.infolist():
                    n = item.filename
                    if n in present or n in s.removed_files or n.endswith("/") or n.startswith("l10n/"):
                        continue
                    out.writestr(item, src.read(n))
                    present.add(n)
                    carried.append(n)
        for arc, local in s.extra_files.items():
            if arc not in present:
                out.write(local, arc)
                present.add(arc)
    s.extra_files.clear()
    return carried


@mcp.tool()
def close_miz(mission_id: str) -> dict[str, Any]:
    """Drop the session from memory. Unsaved changes are lost."""
    s = session(mission_id)
    del SESSIONS[mission_id]
    return {"closed": mission_id, "had_unsaved_changes": s.dirty}


@mcp.tool()
def list_sessions() -> list[dict[str, Any]]:
    """All open sessions."""
    return [{"mission_id": k, "theater": s.mission.terrain.__class__.__name__, "path": s.source_path,
             "dirty": s.dirty} for k, s in SESSIONS.items()]
