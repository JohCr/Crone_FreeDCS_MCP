"""Sessions: create, open, save, close."""

from __future__ import annotations

import os
import tempfile
from typing import Any

import dcs

from .. import compat, mods, paths
from ..core import (SESSIONS, mcp, new_session, normalized_copy, read_miz_tables, restore_missing, rewrite_miz_table,
                    session, terrain_class, terrain_classes)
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
def new_miz(terrain: str) -> dict[str, Any]:
    """Create a new empty mission on a map, e.g. 'Caucasus', 'Syria', 'PersianGulf'.

    Everything else stays at the editor default: no groups, no briefing, no triggers.
    """
    cls = terrain_class(terrain)
    m = dcs.Mission(cls())
    mid = new_session(m, None, dirty=True)
    return {"mission_id": mid, "theater": cls.__name__, **summarize_mission(mid)}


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


@mcp.tool()
def save_miz(mission_id: str, path: str | None = None) -> dict[str, Any]:
    """Write the session as a .miz (atomically). Without path the opened file is overwritten.

    When saving an opened file, keys pydcs does not know are restored from the original
    (`preserved`) so nothing gets lost.
    """
    s = session(mission_id)
    if path:
        target = _resolve_path(path, must_exist=False)
    elif s.source_path:
        target = s.source_path
    else:
        raise ValueError("New mission: please give a path (a file name is enough, it goes to the DCS missions folder).")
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
    return {"saved": target, "preserved_count": len(preserved), "preserved": preserved[:50],
            "files_carried_over": files_kept}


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
            rep += restore_missing(cands.pop(0), r, f"mission.trigrules[{k}]")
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
