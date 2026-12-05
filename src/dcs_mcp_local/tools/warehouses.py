"""Warehouses (Logistik) von Flugplätzen, FARPs und Trägern."""

from __future__ import annotations

from typing import Any

from ..core import find_unit, iter_groups, jsonable, mcp, mission, touch
from .read import _airport


def _target(m, name: str):
    """('airport', Airport) oder ('unit', unit_id) für FARPs/Schiffe."""
    try:
        return "airport", _airport(m, name)
    except ValueError:
        pass
    try:
        u = find_unit(m, name)[4]
    except ValueError:
        u = None
        for *_r, g in iter_groups(m):
            if str(g.name) == name and g.units:
                u = g.units[0]
    if u is None:
        raise ValueError(f"'{name}' ist weder Flugplatz noch FARP/Schiff mit Warehouse.")
    m.update_warehouses()
    if int(u.id) not in m.warehouses.warehouses:
        raise ValueError(f"'{name}' hat kein Warehouse (nur FARPs und Schiffe mit Deck).")
    return "unit", int(u.id)


def _get(m, kind, ref) -> dict:
    return ref.dict() if kind == "airport" else m.warehouses.warehouses[ref]


def _put(m, kind, ref, d: dict) -> None:
    if kind == "airport":
        ref.load_from_dict(d)
    else:
        m.warehouses.warehouses[ref] = d


def _summary(d: dict) -> dict[str, Any]:
    ac = d.get("aircrafts", {}) or {}
    return {
        "coalition": d.get("coalition"),
        "unlimited": {"munitions": d.get("unlimitedMunitions"), "aircraft": d.get("unlimitedAircrafts"),
                      "fuel": d.get("unlimitedFuel")},
        "fuel_init_t": {k: (d.get(k) or {}).get("InitFuel") for k in ("jet_fuel", "gasoline", "diesel",
                                                                      "methanol_mixture")},
        "dynamic_spawn": d.get("dynamicSpawn"), "dynamic_cargo": d.get("dynamicCargo"),
        "allow_hot_start": d.get("allowHotStart"),
        "aircraft": {cat: {k: v.get("initialAmount") for k, v in (ac.get(cat) or {}).items()}
                     for cat in ("planes", "helicopters")},
        "weapons_entries": len(d.get("weapons") or {}),
        "suppliers": jsonable(d.get("suppliers")),
        "size": d.get("size"), "periodicity": d.get("periodicity"), "speed": d.get("speed"),
        "operating_levels": {"air": d.get("OperatingLevel_Air"), "fuel": d.get("OperatingLevel_Fuel"),
                             "equipment": d.get("OperatingLevel_Eqp")},
    }


@mcp.tool()
def list_warehouses(mission_id: str, only_limited: bool = False) -> list[dict[str, Any]]:
    """Alle Warehouses: Flugplätze und FARPs/Träger."""
    m = mission(mission_id)
    m.update_warehouses()
    out = []
    for a in m.terrain.airport_list():
        d = a.dict()
        if only_limited and d["unlimitedMunitions"] and d["unlimitedAircrafts"] and d["unlimitedFuel"]:
            continue
        out.append({"kind": "airport", "name": a.name, "id": a.id, "coalition": d["coalition"],
                    "unlimited_all": d["unlimitedMunitions"] and d["unlimitedAircrafts"] and d["unlimitedFuel"]})
    for uid, d in m.warehouses.warehouses.items():
        out.append({"kind": "unit", "unit_id": uid, "coalition": d.get("coalition")})
    return out


@mcp.tool()
def get_warehouse(mission_id: str, name: str, raw: bool = False) -> dict[str, Any]:
    """Warehouse eines Flugplatzes oder FARP/Schiffs (Name der Einheit/Gruppe). raw=True liefert die Lua-Tabelle."""
    m = mission(mission_id)
    kind, ref = _target(m, name)
    d = _get(m, kind, ref)
    return jsonable(d) if raw else {"name": name, "kind": kind, **_summary(d)}


@mcp.tool()
def set_warehouse_properties(mission_id: str, name: str, unlimited_munitions: bool | None = None,
                             unlimited_aircraft: bool | None = None, unlimited_fuel: bool | None = None,
                             jet_fuel_t: float | None = None, gasoline_t: float | None = None,
                             diesel_t: float | None = None, methanol_t: float | None = None,
                             dynamic_spawn: bool | None = None, dynamic_cargo: bool | None = None,
                             allow_hot_start: bool | None = None, size: int | None = None,
                             periodicity_min: int | None = None, speed: float | None = None,
                             operating_level_air: int | None = None, operating_level_fuel: int | None = None,
                             operating_level_equipment: int | None = None) -> dict[str, Any]:
    """Warehouse-Grundeinstellungen: unbegrenzt ja/nein, Treibstoff (Tonnen), Dynamic Spawn, Nachschub-Takt."""
    m = touch(mission_id)
    kind, ref = _target(m, name)
    d = _get(m, kind, ref)
    for key, val in (("unlimitedMunitions", unlimited_munitions), ("unlimitedAircrafts", unlimited_aircraft),
                     ("unlimitedFuel", unlimited_fuel), ("dynamicSpawn", dynamic_spawn),
                     ("dynamicCargo", dynamic_cargo), ("allowHotStart", allow_hot_start), ("size", size),
                     ("periodicity", periodicity_min), ("speed", speed), ("OperatingLevel_Air", operating_level_air),
                     ("OperatingLevel_Fuel", operating_level_fuel),
                     ("OperatingLevel_Eqp", operating_level_equipment)):
        if val is not None:
            d[key] = val
    for key, val in (("jet_fuel", jet_fuel_t), ("gasoline", gasoline_t), ("diesel", diesel_t),
                     ("methanol_mixture", methanol_t)):
        if val is not None:
            d[key] = {"InitFuel": val}
    _put(m, kind, ref, d)
    return {"name": name, **_summary(d)}


@mcp.tool()
def set_warehouse_inventory(mission_id: str, name: str, aircraft: dict[str, int] | None = None,
                            weapons: dict[str, int] | None = None) -> dict[str, Any]:
    """Bestände setzen: aircraft {"F-16C_50": 4}, weapons {"<CLSID oder wsType-Schlüssel>": 20}.

    DCS braucht für jeden Eintrag einen wsType. Bestehende Einträge (z. B. aus einer im Editor gespeicherten
    Mission) werden aktualisiert; neue Typen ohne bekannten wsType werden abgelehnt und gemeldet.
    Bestände wirken nur, wenn 'unbegrenzt' für die Kategorie aus ist.
    """
    m = touch(mission_id)
    kind, ref = _target(m, name)
    d = _get(m, kind, ref)
    rejected = []
    ac = d.setdefault("aircrafts", {})
    for tid, n in (aircraft or {}).items():
        hit = False
        for cat in ("planes", "helicopters"):
            if tid in (ac.get(cat) or {}):
                ac[cat][tid]["initialAmount"] = n
                hit = True
        if not hit:
            rejected.append(tid)
    ws = d.setdefault("weapons", {})
    for key, n in (weapons or {}).items():
        entry = next((e for e in (ws.values() if isinstance(ws, dict) else ws)
                      if key in (str(e.get("wsType")), e.get("CLSID"), e.get("name"))), None)
        if entry is None:
            rejected.append(key)
        else:
            entry["initialAmount"] = n
    _put(m, kind, ref, d)
    return {"name": name, **_summary(d), "rejected_without_wstype": rejected}


@mcp.tool()
def add_warehouse_supplier(mission_id: str, name: str, supplier: str) -> dict[str, Any]:
    """Nachschubquelle für ein Warehouse eintragen (Flugplatz oder FARP/Schiff)."""
    m = touch(mission_id)
    kind, ref = _target(m, name)
    skind, sref = _target(m, supplier)
    d = _get(m, kind, ref)
    sup = d.setdefault("suppliers", {})
    entry = {"Id": sref.id if skind == "airport" else sref, "type": "airports" if skind == "airport" else "warehouses"}
    if entry not in sup.values():
        sup[len(sup) + 1] = entry
    _put(m, kind, ref, d)
    return {"name": name, "suppliers": jsonable(sup)}


@mcp.tool()
def remove_warehouse_supplier(mission_id: str, name: str, supplier: str) -> dict[str, Any]:
    """Nachschubquelle entfernen."""
    m = touch(mission_id)
    kind, ref = _target(m, name)
    skind, sref = _target(m, supplier)
    d = _get(m, kind, ref)
    sid = sref.id if skind == "airport" else sref
    remaining = [v for v in (d.get("suppliers") or {}).values() if v.get("Id") != sid]
    d["suppliers"] = {i + 1: v for i, v in enumerate(remaining)}
    _put(m, kind, ref, d)
    return {"name": name, "suppliers": jsonable(d["suppliers"])}
