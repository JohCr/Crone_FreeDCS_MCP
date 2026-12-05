"""Prüfungen vor dem Speichern: validate (schnell) und mission_report (ausführlich)."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from dcs import unit as dunit

from ..core import iter_groups, mcp, mission, point_out
from .terrain import sample

_PADS = {"FARP": 4, "SINGLE_HELIPAD": 1, "Invisible FARP": 1, "FARP_SINGLE_01": 1}
_DROGUE_TANKERS = {"KC135MPRS", "KC130", "KC130J", "S-3B Tanker", "IL-78M", "KC10Extender"}
_BOOM_TANKERS = {"KC-135", "KC10Extender"}
_PROBE = {"FA-18C_hornet", "F-14A-135-GR", "F-14B", "AV8BNA", "Su-33", "M-2000C", "Mirage-F1EE", "JF-17",
          "Su-24M", "Su-24MR", "MiG-31", "Tu-142", "Tu-95MS", "Tu-160", "Su-30", "A-4E-C", "Rafale_M",
          "F-35B", "F-35C", "C-101CC", "E-2C"}
_RECEPTACLE = {"F-16C_50", "F-16A", "F-16C bl.52d", "F-15C", "F-15E", "F-15ESE", "A-10A", "A-10C", "A-10C_2",
               "B-1B", "B-52H", "F-117A", "E-3A", "KC-135", "C-17A", "F-4E-45MC", "F-22A"}


def _refs(obj) -> list[tuple[str, Any]]:
    """Alle (schlüssel, wert)-Paare einer Bedingung/Aktion als Dict."""
    d = obj.dict() if hasattr(obj, "dict") else {}
    return list(d.items())


def _checks(m) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    th = m.terrain.__class__.__name__

    def err(check, msg, **kw):
        errors.append({"check": check, "message": msg, **kw})

    def warn(check, msg, **kw):
        warnings.append({"check": check, "message": msg, **kw})

    groups = list(iter_groups(m))
    gnames = Counter(str(g.name) for *_r, g in groups)
    for n, c in gnames.items():
        if c > 1:
            err("duplicate_group_name", f"Gruppenname '{n}' kommt {c}x vor.")
    unames = Counter(str(u.name) for *_r, g in groups for u in g.units)
    for n, c in unames.items():
        if c > 1:
            err("duplicate_unit_name", f"Einheitenname '{n}' kommt {c}x vor.")
    zone_names = Counter(z.name for z in m.triggers.zones())
    for n, c in zone_names.items():
        if c > 1:
            warn("duplicate_zone_name", f"Zone '{n}' kommt {c}x vor; der Editor benennt die übrigen um.")

    group_ids = {g.id for *_r, g in groups}
    unit_ids = {u.id for *_r, g in groups for u in g.units}
    zone_ids = {z.id for z in m.triggers.zones()}

    # Platzierung: Boden/Statics nicht im Wasser, Schiffe nicht an Land
    for side, c, cat, g in groups:
        for u in g.units[:8]:
            if cat in ("vehicle", "static", "ship"):
                s = sample(th, u.position)
                if cat == "ship" and not s["is_water"]:
                    err("ship_on_land", f"Schiff {u.name} steht an Land.", group=str(g.name), **point_out(u.position))
                elif cat in ("vehicle", "static") and s["is_water"] and "FARP" not in u.type:
                    warn("unit_in_water", f"{u.name} ({u.type}) steht laut {s['source']} im Wasser.",
                         group=str(g.name), **point_out(u.position))
            if cat in ("plane", "helicopter") and g.points and g.points[0].type == "Turning Point":
                s = sample(th, u.position)
                if s.get("available") and u.alt < s["elevation_m"] + 50:
                    err("air_start_below_terrain", f"{u.name} startet in {u.alt} m, Gelände {s['elevation_m']} m.",
                        group=str(g.name))

    # Flüge
    tacans: dict[tuple, list[str]] = defaultdict(list)
    freqs: dict[float, list[str]] = defaultdict(list)
    for side, c, cat, g in groups:
        if cat not in ("plane", "helicopter"):
            continue
        u0 = g.units[0]
        human = u0.skill in (dunit.Skill.Client, dunit.Skill.Player)
        if not g.points:
            err("no_waypoints", f"Flug {g.name} hat keinen Wegpunkt 0.")
            continue
        if len(g.points) == 1 and not human and g.task not in ("Nothing",):
            warn("single_waypoint", f"KI-Flug {g.name} ({g.task}) hat nur Wegpunkt 0 – er fliegt nirgendwohin.")
        if g.task in ("CAS", "SEAD", "Ground Attack", "Pinpoint strike", "Antiship Strike", "Runway Attack",
                      "CAP", "Intercept", "Fighter Sweep", "Escort") and not any(u.pylons for u in g.units) \
                and not human:
            warn("unarmed_combat_flight", f"KI-Flug {g.name} ({g.task}) ist unbewaffnet.")
        for p in g.points:
            for t in p.tasks:
                td = t.dict()
                prm = td.get("params", {})
                act = prm.get("action", {}) if isinstance(prm, dict) else {}
                if act.get("id") == "ActivateBeacon":
                    ap = act.get("params", {})
                    tacans[(ap.get("channel"), ap.get("modeChannel"))].append(str(g.name))
                for key in ("groupId",):
                    gid = (prm.get(key) if isinstance(prm, dict) else None)
                    if gid is not None and gid not in group_ids:
                        warn("task_missing_group", f"Task {td.get('id')} in {g.name} zeigt auf Gruppe {gid}, "
                                                   f"die es nicht gibt.")
                for key in ("unitId",):
                    uid = (prm.get(key) if isinstance(prm, dict) else None)
                    if uid is not None and uid not in unit_ids:
                        warn("task_missing_unit", f"Task {td.get('id')} in {g.name} zeigt auf Einheit {uid}.")
            if getattr(p, "link_unit", None) and p.link_unit not in unit_ids:
                warn("waypoint_missing_unit", f"Wegpunkt von {g.name} ist an Einheit {p.link_unit} gebunden, "
                                              f"die fehlt.")
        if g.task in ("Refueling", "AWACS"):
            freqs[g.frequency].append(str(g.name))
        if human and getattr(g, "frequency", None):
            rf = getattr(u0.unit_type, "radio_frequency", None)
            if not g.frequency or g.frequency <= 0:
                err("invalid_frequency", f"Client-Flug {g.name} hat keine gültige Frequenz.")
            elif rf and g.frequency > 400:
                err("invalid_frequency", f"Client-Flug {g.name}: {g.frequency} MHz ist zu hoch.")
    for key, names in tacans.items():
        if len(names) > 1:
            warn("tacan_clash", f"TACAN {key[0]}{key[1]} von mehreren Flügen genutzt: {names}")
    for f, names in freqs.items():
        if len(names) > 1:
            warn("support_frequency_clash", f"{f} MHz von mehreren Unterstützern genutzt: {names}")

    # Luftbetankung: passt das Betankungssystem? (handgepflegte, nicht vollständige Typlisten)
    tankers = {u.type for side, c, cat, g in groups if cat == "plane" and g.task == "Refueling" for u in g.units}
    has_drogue = bool(tankers & _DROGUE_TANKERS)
    has_boom = bool(tankers & _BOOM_TANKERS)
    probe = sorted({str(g.name) for side, c, cat, g in groups if cat == "plane" and g.units[0].type in _PROBE})
    boom = sorted({str(g.name) for side, c, cat, g in groups if cat == "plane" and g.units[0].type in _RECEPTACLE})
    if probe and not has_drogue:
        warn("no_drogue_tanker", f"Sonden-Flugzeuge {probe} haben keinen Korb-Tanker (KC135MPRS, KC130, "
                                 f"S-3B Tanker, IL-78M) – falls sie tanken sollen.")
    if boom and tankers and not has_boom:
        warn("no_boom_tanker", f"Boom-Flugzeuge {boom} haben keinen Boom-Tanker (KC-135, KC10Extender).")

    # Parkplätze doppelt belegt
    used: dict[tuple, list[str]] = defaultdict(list)
    for side, c, cat, g in groups:
        if cat in ("plane", "helicopter") and g.points and getattr(g.points[0], "airdrome_id", None):
            for u in g.units:
                if u.parking is not None:
                    used[(g.points[0].airdrome_id, u.parking)].append(str(u.name))
    for (ap, slot), names in used.items():
        if len(names) > 1:
            err("parking_clash", f"Parkplatz {slot} auf Flugplatz {ap} mehrfach belegt: {names}")

    # FARP-Kapazität
    farps = {}
    for side, c, cat, g in groups:
        if cat == "static":
            for u in g.units:
                if isinstance(u, dunit.BaseFARP):
                    farps[u.id] = (str(u.name), _PADS.get(u.type, 4 if "FARP" == u.type else 1))
    at_farp: Counter = Counter()
    for side, c, cat, g in groups:
        if cat == "helicopter" and g.points and getattr(g.points[0], "helipad_id", None) in farps:
            at_farp[g.points[0].helipad_id] += len(g.units)
    for fid, n in at_farp.items():
        name, pads = farps[fid]
        if n > pads:
            err("farp_over_capacity", f"FARP {name} hat {pads} Pads, aber {n} Luftfahrzeuge.")

    # Trigger und Goals: Verweise
    def check_refs(where, items):
        for it in items:
            for k, v in _refs(it):
                if k in ("unit",) and isinstance(v, int) and v not in unit_ids:
                    warn("trigger_missing_unit", f"{where}: {it.dict().get('predicate')} -> Einheit {v} fehlt.")
                if k in ("group",) and isinstance(v, int) and v not in group_ids:
                    warn("trigger_missing_group", f"{where}: {it.dict().get('predicate')} -> Gruppe {v} fehlt.")
                if k in ("zone",) and isinstance(v, int) and v not in zone_ids:
                    warn("trigger_missing_zone", f"{where}: {it.dict().get('predicate')} -> Zone {v} fehlt.")
    for i, t in enumerate(m.triggerrules.triggers):
        check_refs(f"Trigger {i} '{t.comment}'", list(t.rules) + list(t.actions))
        if t.rules and t.rules[-1].dict().get("predicate") == "or":
            warn("trigger_ends_with_or", f"Trigger {i} '{t.comment}' endet mit ODER.")
    for side, lst in m.goals.goals.items():
        for i, gl in enumerate(lst):
            check_refs(f"Goal {side}[{i}] '{gl.comment}'", gl.rules)
            if any(r.dict().get("predicate") == "or" for r in gl.rules):
                warn("goal_with_or", f"Goal {side}[{i}] enthält ODER, das der Editor nicht bauen kann.")
    return errors, warnings


@mcp.tool()
def validate(mission_id: str) -> dict[str, Any]:
    """Schnelle Prüfung: doppelte Namen, Schiffe an Land, Einheiten im Wasser, Luftstart unter Gelände,
    doppelt belegte Parkplätze, FARP-Kapazität, Client-Frequenzen, TACAN-/Frequenz-Konflikte,
    Verweise in Tasks/Triggern/Goals auf fehlende Gruppen, Einheiten, Zonen."""
    m = mission(mission_id)
    errors, warnings = _checks(m)
    groups = list(iter_groups(m))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "group_count": len(groups),
            "unit_count": sum(len(g.units) for *_r, g in groups)}


@mcp.tool()
def mission_report(mission_id: str) -> dict[str, Any]:
    """Ausführlicher Bericht vor dem Speichern: validate plus Übersicht je Flug (Start, Rolle, Bewaffnung,
    Route, Funk) und je Seite, damit sich prüfen lässt, ob die Mission dem Wunsch entspricht."""
    from .read import get_route, summarize_mission
    m = mission(mission_id)
    v = validate(mission_id)
    flights = []
    for side, c, cat, g in iter_groups(m):
        if cat not in ("plane", "helicopter"):
            continue
        u0 = g.units[0]
        route = get_route(mission_id, str(g.name))
        flights.append({
            "group": str(g.name), "coalition": side, "type": u0.type, "count": len(g.units), "task": g.task,
            "start": route[0]["type"] if route else None, "airdrome_id": route[0]["airdrome_id"] if route else None,
            "human": u0.skill.value if u0.skill in (dunit.Skill.Client, dunit.Skill.Player) else "AI",
            "armed": any(u.pylons for u in g.units), "waypoints": len(route),
            "route_km": round(sum(p.get("leg_km", 0) for p in route), 1),
            "frequency_mhz": getattr(g, "frequency", None),
            "tasks": sorted({t["id"] for p in route for t in p["tasks"]}),
            "late_activation": g.late_activation, "uncontrolled": getattr(g, "uncontrolled", None),
        })
    return {"verdict": "ok" if v["ok"] else "errors", **v, "summary": summarize_mission(mission_id),
            "flights": flights}
