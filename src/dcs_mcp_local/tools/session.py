"""Sessions: anlegen, öffnen, speichern, schließen."""

from __future__ import annotations

import os
import tempfile
from typing import Any

import dcs

from .. import paths
from ..core import (SESSIONS, mcp, new_session, read_miz_tables, restore_missing, rewrite_miz_table, session,
                    terrain_class, terrain_classes)
from .read import summarize_mission

# Bereiche, die pydcs vollständig modelliert und die der Nutzer gezielt ändert: nicht "reparieren"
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
        raise ValueError(f"'{p}' gibt es nicht. .miz-Dateien in {folder}: {listing}")
    return p


@mcp.tool()
def list_theaters() -> list[str]:
    """Alle Karten, die diese pydcs-Version kennt (für new_miz)."""
    return sorted(c.__name__ for c in terrain_classes().values())


@mcp.tool()
def new_miz(terrain: str) -> dict[str, Any]:
    """Neue leere Mission auf einer Karte anlegen, z. B. 'Caucasus', 'Syria', 'PersianGulf'.

    Sonst bleibt alles auf Editor-Standard: keine Gruppen, kein Briefing, keine Trigger.
    """
    cls = terrain_class(terrain)
    m = dcs.Mission(cls())
    mid = new_session(m, None, dirty=True)
    return {"mission_id": mid, "theater": cls.__name__, **summarize_mission(mid)}


@mcp.tool()
def open_miz(path: str) -> dict[str, Any]:
    """Bestehende .miz öffnen. Ein reiner Dateiname wird im DCS-Missionsordner gesucht.

    Die Session lebt im Speicher bis close_miz; save_miz schließt sie nicht.
    """
    p = _resolve_path(path, must_exist=True)
    original = read_miz_tables(p)
    m = dcs.Mission()
    status = m.load_file(p)
    mid = new_session(m, p, original=original)
    return {
        "mission_id": mid, "source_path": p,
        "load_messages": [str(getattr(s, "message", s)) for s in status],
        **summarize_mission(mid),
    }


@mcp.tool()
def save_miz(mission_id: str, path: str | None = None) -> dict[str, Any]:
    """Session als .miz schreiben (atomar). Ohne path wird die geöffnete Datei überschrieben.

    Beim Speichern einer geöffneten Datei werden Schlüssel, die pydcs nicht kennt, aus dem Original
    zurückgesetzt (`preserved`), damit nichts verloren geht.
    """
    s = session(mission_id)
    if path:
        target = _resolve_path(path, must_exist=False)
    elif s.source_path:
        target = s.source_path
    else:
        raise ValueError("Neue Mission: bitte path angeben (Dateiname reicht, landet im DCS-Missionsordner).")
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
    """Trigger-Regeln, die seit dem Öffnen gleich geblieben sind, bekommen verlorene Schlüssel zurück
    (z. B. start_delay); geänderte Regeln bleiben, wie sie sind. Von 'trig' nur fehlende Top-Level-Schlüssel."""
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
    """Zip-Einträge des Originals, die pydcs nicht schreibt (Kneeboards, Skripte außerhalb l10n ...),
    sowie neu hinzugefügte Dateien in die neue .miz übernehmen."""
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
    """Session aus dem Speicher werfen. Ungespeicherte Änderungen gehen verloren."""
    s = session(mission_id)
    del SESSIONS[mission_id]
    return {"closed": mission_id, "had_unsaved_changes": s.dirty}


@mcp.tool()
def list_sessions() -> list[dict[str, Any]]:
    """Alle offenen Sessions."""
    return [{"mission_id": k, "theater": s.mission.terrain.__class__.__name__, "path": s.source_path,
             "dirty": s.dirty} for k, s in SESSIONS.items()]
