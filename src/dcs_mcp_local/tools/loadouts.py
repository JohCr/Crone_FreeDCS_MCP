"""Bewaffnung und Funk von Flugzeugen."""

from __future__ import annotations

from typing import Any

from dcs import weapons_data

from ..core import find_group, jsonable, main_task, mcp, mission, touch, unit_type


def _flying(type_id: str):
    try:
        return unit_type("plane", type_id)
    except ValueError:
        return unit_type("helicopter", type_id)


def _pylon_classes(t) -> dict[int, Any]:
    out = {}
    for name in dir(t):
        if name.startswith("Pylon") and name[5:].isdigit():
            out[int(name[5:])] = getattr(t, name)
    return dict(sorted(out.items()))


def _weapons_on(pylon_cls) -> list[dict]:
    out = []
    for k in dir(pylon_cls):
        if k.startswith("_"):
            continue
        v = getattr(pylon_cls, k)
        if isinstance(v, tuple) and len(v) == 2 and isinstance(v[1], dict):
            out.append({"clsid": v[1].get("clsid"), "name": v[1].get("name"), "weight_kg": v[1].get("weight")})
    return out


def _resolve_weapon(t, pylon: int, weapon: str) -> dict:
    allowed = _weapons_on(_pylon_classes(t).get(pylon, object))
    for w in allowed:
        if weapon in (w["clsid"], w["name"]) or weapon.lower() == str(w["name"]).lower():
            return {"clsid": w["clsid"], "name": w["name"]}
    hits = [w["name"] for w in allowed if weapon.lower() in str(w["name"]).lower()]
    starts = sorted((h for h in hits if str(h).lower().startswith(weapon.lower())), key=len)
    pick = hits[0] if len(hits) == 1 else (starts[0] if starts else None)
    if pick is not None:
        w = next(w for w in allowed if w["name"] == pick)
        return {"clsid": w["clsid"], "name": w["name"]}
    raise ValueError(f"Waffe '{weapon}' passt nicht an Pylon {pylon} von {t.id}. Ähnlich: {hits[:10]} "
                     f"(list_weapons).")


@mcp.tool()
def list_weapons(aircraft_type: str, pylon: int | None = None, contains: str | None = None) -> dict[str, Any]:
    """Waffen je Pylon für einen Flugzeugtyp (CLSID und Name)."""
    t = _flying(aircraft_type)
    out = {}
    for num, cls in _pylon_classes(t).items():
        if pylon is not None and num != pylon:
            continue
        ws = _weapons_on(cls)
        if contains:
            ws = [w for w in ws if contains.lower() in str(w["name"]).lower()]
        out[str(num)] = ws
    return {"aircraft": t.id, "pylons": out}


@mcp.tool()
def list_weapon_settings(aircraft_type: str, weapon: str | None = None) -> list[dict[str, Any]]:
    """Waffen-Einstellungen (Zünder, Laser-Code ...), wie sie in den Standard-Loadouts dieses Typs vorkommen."""
    t = _flying(aircraft_type)
    t.load_payloads()
    seen: dict[str, dict] = {}
    for p in (t.payloads or {}).values():
        for pyl in p.get("pylons", {}).values():
            if "settings" in pyl:
                cid = pyl["CLSID"]
                name = (weapons_data.weapon_ids.get(cid) or {}).get("name", cid)
                if weapon and weapon.lower() not in f"{cid} {name}".lower():
                    continue
                seen.setdefault(cid, {"clsid": cid, "name": name, "settings": jsonable(pyl["settings"])})
    return list(seen.values())


@mcp.tool()
def list_role_loadouts(aircraft_type: str, role: str | None = None) -> list[dict[str, Any]]:
    """Gespeicherte Loadouts aus der Payload-Bibliothek (DCS + Saved Games), optional nach Rolle (CAP, CAS, SEAD ...)."""
    t = _flying(aircraft_type)
    t.load_payloads()
    tid = main_task(role).id if role else None
    out = []
    for name, p in sorted((t.payloads or {}).items()):
        tasks = [x for x in (p.get("tasks") or {}).values()] if isinstance(p.get("tasks"), dict) else (p.get("tasks") or [])
        if tid is not None and tasks and tid not in tasks:
            continue
        weapons = []
        for pyl in p.get("pylons", {}).values():
            w = weapons_data.weapon_ids.get(pyl["CLSID"])
            weapons.append(f'{pyl["num"]}: {w["name"] if w else pyl["CLSID"]}')
        out.append({"name": name, "tasks": tasks, "pylons": sorted(weapons)})
    return out


def _units(m, group_name: str, unit_name: str | None):
    _s, _c, cat, g = find_group(m, group_name)
    if cat not in ("plane", "helicopter"):
        raise ValueError("Bewaffnung gibt es nur für Flugzeuge/Hubschrauber.")
    us = [u for u in g.units if unit_name is None or str(u.name) == unit_name]
    if not us:
        raise ValueError(f"Einheit '{unit_name}' nicht in {group_name}.")
    return g, us


def _payload_out(us) -> list[dict]:
    return [{"unit": str(u.name), "pylons": {
        str(k): (weapons_data.weapon_ids.get(v.get("CLSID")) or {}).get("name", v.get("CLSID"))
        for k, v in sorted(u.pylons.items())}} for u in us]


@mcp.tool()
def apply_loadout_from_library(mission_id: str, group_name: str, loadout_name: str,
                               unit_name: str | None = None) -> list[dict]:
    """Benanntes Loadout (list_role_loadouts) auf alle Einheiten der Gruppe oder eine Einheit laden."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        u.unit_type.load_payloads()
        if u.unit_type.loadout_by_name(loadout_name) is None:
            names = list((u.unit_type.payloads or {}).keys())[:30]
            raise ValueError(f"Loadout '{loadout_name}' gibt es für {u.type} nicht. Vorhanden: {names}")
        u.reset_loadout()
        for entry in u.unit_type.loadout_by_name(loadout_name):
            u.load_pylon(entry)
    return _payload_out(us)


@mcp.tool()
def set_payload(mission_id: str, group_name: str, pylons: dict[str, str], unit_name: str | None = None,
                fuel_percent: float | None = None, chaff: int | None = None, flare: int | None = None,
                gun_percent: int | None = None) -> list[dict]:
    """Einzelne Pylone belegen: pylons = {"1": "AIM-9M", "5": "<CLSID>"}; übrige Pylone bleiben.

    Waffenname oder CLSID; list_weapons zeigt, was an welchen Pylon passt.
    """
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        for num, weapon in pylons.items():
            n = int(num)
            if not weapon:
                u.pylons.pop(n, None)
                continue
            w = _resolve_weapon(u.unit_type, n, weapon)
            u.pylons[n] = {"CLSID": w["clsid"]}
        if fuel_percent is not None:
            u.fuel = int(u.unit_type.fuel_max * fuel_percent / 100)
        for attr, val in (("chaff", chaff), ("flare", flare), ("gun", gun_percent)):
            if val is not None:
                setattr(u, attr, val)
    return _payload_out(us)


@mcp.tool()
def clear_payload(mission_id: str, group_name: str, unit_name: str | None = None) -> list[dict]:
    """Alle Pylone leeren."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        u.reset_loadout()
    return _payload_out(us)


@mcp.tool()
def replace_payload(mission_id: str, group_name: str, replace: str, with_weapon: str,
                    unit_name: str | None = None) -> list[dict]:
    """Eine Waffe überall durch eine andere ersetzen (z. B. 'AIM-9M' -> 'AIM-9X')."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    changed = 0
    for u in us:
        for n, v in list(u.pylons.items()):
            cur = (weapons_data.weapon_ids.get(v.get("CLSID")) or {}).get("name", "")
            if replace.lower() in cur.lower() or replace == v.get("CLSID"):
                u.pylons[n] = {"CLSID": _resolve_weapon(u.unit_type, n, with_weapon)["clsid"]}
                changed += 1
    if not changed:
        raise ValueError(f"'{replace}' ist an keinem Pylon geladen.")
    return _payload_out(us)


# --------------------------------------------------------------------------- #
# Funk
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_radios(mission_id: str, group_name: str) -> list[dict[str, Any]]:
    """Funkgeräte und Preset-Kanäle der ersten Einheit (für Client-Flugzeuge mit einstellbaren Presets)."""
    m = mission(mission_id)
    _g, us = _units(m, group_name, None)
    u = us[0]
    if u.radio is None:
        u.set_radio_preset() if getattr(u.unit_type, "panel_radio", None) else None
    if not u.radio:
        return []
    return [{"radio": rid, "channels": {str(k): v for k, v in sorted(r["channels"].items())}}
            for rid, r in u.radio.items()]


@mcp.tool()
def num_radio_channels(aircraft_type: str) -> dict[str, int]:
    """Anzahl Preset-Kanäle je Funkgerät eines Typs."""
    t = _flying(aircraft_type)
    pr = getattr(t, "panel_radio", None) or {}
    return {str(k): len(v.get("channels", {})) for k, v in pr.items()}


@mcp.tool()
def set_radio_channel_preset(mission_id: str, group_name: str, radio: int, channel: int, frequency_mhz: float,
                             unit_name: str | None = None) -> list[dict]:
    """Einen Preset-Kanal setzen (alle Einheiten der Gruppe oder eine)."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        if u.radio is None:
            u.set_radio_preset()
        u.set_radio_channel_preset(radio, channel, frequency_mhz)
    return list_radios(mission_id, group_name)


@mcp.tool()
def set_radio_presets(mission_id: str, group_name: str, presets: dict[str, dict[str, float]],
                      unit_name: str | None = None) -> list[dict]:
    """Mehrere Presets auf einmal: {"1": {"1": 251.0, "2": 252.0}, "2": {"1": 124.0}} (Funkgerät -> Kanal -> MHz)."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        if u.radio is None:
            u.set_radio_preset()
        for rid, chans in presets.items():
            for ch, f in chans.items():
                u.set_radio_channel_preset(int(rid), int(ch), float(f))
    return list_radios(mission_id, group_name)


@mcp.tool()
def reset_radio_presets(mission_id: str, group_name: str) -> list[dict]:
    """Presets auf die Werkseinstellung des Typs zurücksetzen."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, None)
    for u in us:
        u.radio = None
        u.set_radio_preset()
    return list_radios(mission_id, group_name)


@mcp.tool()
def set_default_preset_channel(mission_id: str, group_name: str, frequency_mhz: float) -> dict[str, Any]:
    """Frequenz, auf der das Cockpit beim Start steht (DCS legt sie auf den ersten passenden Kanal)."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, None)
    for u in us:
        u.set_default_preset_channel(frequency_mhz)
    return {"group": group_name, "default_mhz": frequency_mhz}


@mcp.tool()
def set_intra_flight_frequency(mission_id: str, group_name: str, frequency_mhz: float,
                               modulation: str = "AM") -> dict[str, Any]:
    """Gruppenfrequenz (Flight-Frequenz der KI / Funk der Gruppe)."""
    m = touch(mission_id)
    g, _us = _units(m, group_name, None)
    g.set_frequency(frequency_mhz)
    g.modulation = 0 if modulation.upper() == "AM" else 1
    return {"group": group_name, "frequency_mhz": g.frequency, "modulation": modulation.upper()}
