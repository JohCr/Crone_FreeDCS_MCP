"""Warehouses (logistics) of airfields, FARPs and carriers."""

from __future__ import annotations

from typing import Any

from ..core import find_unit, iter_groups, jsonable, mcp, mission, touch
from .read import _airport


def _target(m, name: str):
    """('airport', Airport) or ('unit', unit_id) for FARPs/ships."""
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
        raise ValueError(f"'{name}' is neither an airfield nor a FARP/ship with a warehouse.")
    m.update_warehouses()
    if int(u.id) not in m.warehouses.warehouses:
        raise ValueError(f"'{name}' has no warehouse (only FARPs and ships with a deck).")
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
    """All warehouses: airfields and FARPs/carriers."""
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
    """Warehouse of an airfield or FARP/ship (name of the unit/group). raw=True returns the Lua table."""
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
    """Basic warehouse settings: unlimited yes/no, fuel (tons), dynamic spawn, resupply interval."""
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


def _norm_wstype(ws: Any) -> dict[int, int] | None:
    if isinstance(ws, (list, tuple)) and len(ws) == 4:
        try:
            vals = [int(x) for x in ws]
        except (TypeError, ValueError):
            return None
        return {i: v for i, v in enumerate(vals, 1)}
    if isinstance(ws, dict) and len(ws) == 4:
        out: dict[int, int] = {}
        for i in range(1, 5):
            raw = ws.get(i, ws.get(str(i)))
            if raw is None or isinstance(raw, bool):
                return None
            try:
                out[i] = int(raw)
            except (TypeError, ValueError):
                return None
        return out
    return None


def _parse_dotted_wstype(key: str) -> dict[int, int] | None:
    parts = key.strip().split(".")
    if len(parts) != 4:
        return None
    try:
        vals = [int(p) for p in parts]
    except ValueError:
        return None
    if any(v < 0 for v in vals):
        return None
    return {i: v for i, v in enumerate(vals, 1)}


def _wstype_dotted(ws: Any) -> str | None:
    norm = _norm_wstype(ws)
    if norm is None:
        return None
    return ".".join(str(norm[i]) for i in range(1, 5))


def _collect_mission_wstypes(m) -> tuple[dict[str, dict[str, dict[int, int]]], dict[str, dict[int, int]]]:
    """Harvest known aircraft & weapon wsTypes from all warehouses in the mission plus mod-export.json."""
    from .. import mods
    ac_ws: dict[str, dict[str, dict[int, int]]] = {"planes": {}, "helicopters": {}}
    wp_ws: dict[str, dict[int, int]] = {}

    sources = [a.dict() for a in m.terrain.airport_list()] + list((m.warehouses.warehouses or {}).values())
    for d in sources:
        if not isinstance(d, dict):
            continue
        acs = d.get("aircrafts") or {}
        for cat in ("planes", "helicopters"):
            for tid, entry in (acs.get(cat) or {}).items():
                if isinstance(entry, dict):
                    norm = _norm_wstype(entry.get("wsType"))
                    if norm:
                        ac_ws[cat].setdefault(str(tid), norm)
        ws = d.get("weapons") or {}
        iter_w = ws.values() if isinstance(ws, dict) else (ws if isinstance(ws, list) else [])
        for entry in iter_w:
            if not isinstance(entry, dict):
                continue
            norm = _norm_wstype(entry.get("wsType"))
            if not norm:
                continue
            dot = _wstype_dotted(norm)
            if dot:
                wp_ws.setdefault(dot, norm)
            for k in ("CLSID", "name"):
                v = entry.get(k)
                if isinstance(v, str) and v:
                    wp_ws.setdefault(v, norm)

    exp = mods.exported_wstypes()
    for cat in ("planes", "helicopters"):
        for tid, arr in (exp.get(cat) or {}).items():
            norm = _norm_wstype(arr)
            if norm:
                ac_ws[cat].setdefault(tid, norm)
    for wk, arr in (exp.get("weapons") or {}).items():
        norm = _norm_wstype(arr)
        if norm:
            wp_ws.setdefault(wk, norm)
            dot = _wstype_dotted(norm)
            if dot:
                wp_ws.setdefault(dot, norm)
    return ac_ws, wp_ws


def _aircraft_cat(tid: str) -> str | None:
    from ..core import unit_maps
    maps = unit_maps()
    if tid in maps["plane"]:
        return "planes"
    if tid in maps["helicopter"]:
        return "helicopters"
    return None


@mcp.tool()
def set_warehouse_inventory(mission_id: str, name: str, aircraft: dict[str, Any] | None = None,
                            weapons: dict[str, Any] | None = None,
                            others_amount: int | None = None) -> dict[str, Any]:
    """Set stock: aircraft {"F-16C_50": 4} or {"planes": {"F-16C_50": {"initialAmount": 4}}},
    weapons {"<CLSID, name, or 'a.b.c.d' wsType>": 20} (or {"<key>": {"initialAmount": 20, "wsType": [...]}}).

    Resolves wsType for new entries from existing warehouses in the mission, DCS mod-export.json, or dotted wsType.
    others_amount sets every unnamed existing entry in the passed category (e.g. 0 to restrict to only named types).
    Unresolved entries without a known wsType are reported under rejected_without_wstype.
    """
    m = touch(mission_id)
    kind, ref = _target(m, name)
    d = _get(m, kind, ref)
    ac_pool, wp_pool = _collect_mission_wstypes(m)

    rejected: list[str] = []
    added: list[str] = []
    named_ac: set[str] = set()
    named_wp_entries: set[int] = set()

    ac = d.setdefault("aircrafts", {})
    planes_tbl = ac.setdefault("planes", {})
    helos_tbl = ac.setdefault("helicopters", {})

    # Normalize aircraft requests into list of (expected_cat_or_None, tid, amount, explicit_ws)
    ac_reqs: list[tuple[str | None, str, int, dict[int, int] | None]] = []
    if aircraft:
        if any(k in ("planes", "helicopters") and isinstance(v, dict) for k, v in aircraft.items()):
            for cat_key in ("planes", "helicopters"):
                sub = aircraft.get(cat_key) or {}
                if not isinstance(sub, dict):
                    raise ValueError(f"aircraft['{cat_key}'] must be a dict.")
                for tid, val in sub.items():
                    if isinstance(val, dict):
                        amt = int(val["initialAmount"])
                        ews = _norm_wstype(val.get("wsType"))
                    else:
                        amt = int(val)
                        ews = None
                    ac_reqs.append((cat_key, str(tid), amt, ews))
        else:
            for tid, val in aircraft.items():
                if isinstance(val, dict):
                    amt = int(val["initialAmount"])
                    ews = _norm_wstype(val.get("wsType"))
                else:
                    amt = int(val)
                    ews = None
                ac_reqs.append((None, str(tid), amt, ews))

    for exp_cat, tid, amt, ews in ac_reqs:
        real_cat = _aircraft_cat(tid)
        if exp_cat and real_cat and real_cat != exp_cat:
            raise ValueError(f"Aircraft '{tid}' belongs to '{real_cat}', not '{exp_cat}'.")
        target_cat = exp_cat or real_cat
        if tid in planes_tbl and (exp_cat in (None, "planes")):
            planes_tbl[tid]["initialAmount"] = amt
            named_ac.add(tid)
            continue
        if tid in helos_tbl and (exp_cat in (None, "helicopters")):
            helos_tbl[tid]["initialAmount"] = amt
            named_ac.add(tid)
            continue
        # Resolve wsType for new entry
        ws_val = ews or (ac_pool.get(target_cat, {}).get(tid) if target_cat else None)
        if ws_val is None:
            for c_cand in ("planes", "helicopters"):
                if tid in ac_pool[c_cand]:
                    ws_val = ac_pool[c_cand][tid]
                    target_cat = target_cat or c_cand
                    break
        if ws_val is None or target_cat is None:
            rejected.append(tid)
            continue
        tbl = planes_tbl if target_cat == "planes" else helos_tbl
        tbl[tid] = {"initialAmount": amt, "wsType": ws_val, "unlimited": False, "linkDynTempl": 0}
        named_ac.add(tid)
        added.append(tid)

    if others_amount is not None and aircraft is not None:
        for tbl in (planes_tbl, helos_tbl):
            for tid, entry in tbl.items():
                if tid not in named_ac and isinstance(entry, dict):
                    entry["initialAmount"] = int(others_amount)

    ws_tbl = d.setdefault("weapons", {})
    for key, val in (weapons or {}).items():
        if isinstance(val, dict):
            amt = int(val["initialAmount"])
            ews = _norm_wstype(val.get("wsType"))
        else:
            amt = int(val)
            ews = None
        parsed_dot = _parse_dotted_wstype(key)
        resolved_ws = ews or parsed_dot or wp_pool.get(key)
        target_dot = _wstype_dotted(resolved_ws) if resolved_ws else None
        matched_entry = None
        matched_idx = None
        items = ws_tbl.items() if isinstance(ws_tbl, dict) else enumerate(ws_tbl)
        for idx, e in items:
            if not isinstance(e, dict):
                continue
            edot = _wstype_dotted(e.get("wsType"))
            if key in (str(e.get("wsType")), e.get("CLSID"), e.get("name")) or (target_dot and edot == target_dot):
                matched_entry = e
                matched_idx = idx
                break
        if matched_entry is not None:
            matched_entry["initialAmount"] = amt
            if matched_idx is not None:
                named_wp_entries.add(matched_idx)
            continue
        ws_val = resolved_ws
        if ws_val is None:
            rejected.append(key)
            continue
        if isinstance(ws_tbl, dict):
            next_k = max((k for k in ws_tbl if isinstance(k, int)), default=0) + 1
            ws_tbl[next_k] = {"wsType": ws_val, "initialAmount": amt}
            named_wp_entries.add(next_k)
        elif isinstance(ws_tbl, list):
            ws_tbl.append({"wsType": ws_val, "initialAmount": amt})
            named_wp_entries.add(len(ws_tbl) - 1)
        added.append(key)

    if others_amount is not None and weapons is not None:
        items = ws_tbl.items() if isinstance(ws_tbl, dict) else enumerate(ws_tbl)
        for idx, entry in items:
            if idx not in named_wp_entries and isinstance(entry, dict):
                entry["initialAmount"] = int(others_amount)

    _put(m, kind, ref, d)
    return {"name": name, **_summary(d), "rejected_without_wstype": rejected, "added": added}


@mcp.tool()
def add_warehouse_supplier(mission_id: str, name: str, supplier: str) -> dict[str, Any]:
    """Add a resupply source for a warehouse (airfield or FARP/ship)."""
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
    """Remove a resupply source."""
    m = touch(mission_id)
    kind, ref = _target(m, name)
    skind, sref = _target(m, supplier)
    d = _get(m, kind, ref)
    sid = sref.id if skind == "airport" else sref
    remaining = [v for v in (d.get("suppliers") or {}).values() if v.get("Id") != sid]
    d["suppliers"] = {i + 1: v for i, v in enumerate(remaining)}
    _put(m, kind, ref, d)
    return {"name": name, "suppliers": jsonable(d["suppliers"])}
