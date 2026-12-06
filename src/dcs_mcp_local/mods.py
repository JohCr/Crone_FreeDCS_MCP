"""Mod and unknown unit types: DCS export hook, registration in pydcs, placeholders.

pydcs only knows the unit types it ships with. Mods (and DCS units newer than the pydcs release)
are unknown to it: they cannot be placed, and missions containing them fail to open.

The fix has two layers:

* A hook script in Saved Games\\DCS\\Scripts\\Hooks runs in the DCS GUI on every start and writes
  the full definitions of all unit types pydcs does not know (pylons with launchers, tasks,
  radios, countermeasures, properties, weapon names) to Saved Games\\DCS\\dcs-mcp-local\\mod-export.json.
  At server start these are registered as real pydcs types, so mod aircraft can be placed,
  armed, tasked and given loadouts (payload files in the mod's UnitPayloads folder are picked up).
* Without an export, open_miz still works: unknown types found in a mission get minimal
  placeholder types so the mission can be opened, edited and saved without losing those units.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import dcs
from dcs import helicopters, planes, ships, unittype, vehicles, weapons_data

from . import paths

log = logging.getLogger(__name__)

HOOK_NAME = "dcs-mcp-local-mod-export.lua"

# id -> info about everything this module registered (so it can be listed and not mistaken for pydcs types)
REGISTERED: dict[str, dict[str, Any]] = {}
LAST_AUTOLOAD: dict[str, Any] = {"state": "not run"}

_MAPS = {
    "plane": (planes.plane_map, planes.PlaneType),
    "helicopter": (helicopters.helicopter_map, helicopters.HelicopterType),
    "vehicle": (vehicles.vehicle_map, unittype.VehicleType),
    "ship": (ships.ship_map, unittype.ShipType),
}


def hook_path() -> Path:
    return paths.saved_games_dir() / "Scripts" / "Hooks" / HOOK_NAME


def export_dir() -> Path:
    return paths.saved_games_dir() / "dcs-mcp-local"


def export_path() -> Path:
    return export_dir() / "mod-export.json"


def status_path() -> Path:
    return export_dir() / "mod-export-status.json"


# --------------------------------------------------------------------------- #
# Hook script
# --------------------------------------------------------------------------- #
_HOOK = r"""-- dcs-mcp-local mod export hook. Installed by dcs-mcp-local (install_mod_export); safe to delete.
-- On DCS start it writes every unit type that pydcs does not know (mods, new DCS units) to
-- Saved Games\DCS\dcs-mcp-local\mod-export.json. It only reads the unit database; it changes nothing.
local ONE_TIME = __ONE_TIME__
local KNOWN = __KNOWN__

local ok_main, err_main = pcall(function()
  local lfs = require('lfs')
  local WRITE = lfs.writedir()
  local SEP = WRITE:sub(-1)
  if SEP ~= '\\' and SEP ~= '/' then SEP = '/' end
  local OUT_DIR = WRITE .. 'dcs-mcp-local'
  local HOOK_FILE = WRITE .. 'Scripts' .. SEP .. 'Hooks' .. SEP .. '__HOOK_NAME__'
  local exported = false

  local function esc(s)
    s = tostring(s)
    s = s:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n'):gsub('\r', '\\r'):gsub('\t', '\\t')
    s = s:gsub('%c', function(c) return string.format('\\u%04x', c:byte()) end)
    return s
  end

  local function is_array(t)
    local n = 0
    for k in pairs(t) do
      if type(k) ~= 'number' then return false, 0 end
      n = n + 1
    end
    for i = 1, n do if t[i] == nil then return false, 0 end end
    return true, n
  end

  local function to_json(v, depth)
    depth = depth or 0
    if depth > 12 then return 'null' end
    local tv = type(v)
    if tv == 'string' then return '"' .. esc(v) .. '"' end
    if tv == 'number' then
      if v ~= v or v == math.huge or v == -math.huge then return 'null' end
      return string.format('%.10g', v)
    end
    if tv == 'boolean' then return tostring(v) end
    if tv == 'table' then
      local arr, n = is_array(v)
      local parts = {}
      if arr then
        for i = 1, n do parts[#parts + 1] = to_json(v[i], depth + 1) end
        return '[' .. table.concat(parts, ',') .. ']'
      end
      for k, x in pairs(v) do
        if type(k) == 'string' or type(k) == 'number' then
          parts[#parts + 1] = '"' .. esc(k) .. '":' .. to_json(x, depth + 1)
        end
      end
      return '{' .. table.concat(parts, ',') .. '}'
    end
    return 'null'
  end

  local function num(x) if type(x) == 'number' then return x end return nil end
  local function str(x) if type(x) == 'string' then return x end return nil end

  local function task_of(t)
    if type(t) ~= 'table' then return nil end
    return {name = str(t.Name) or str(t.name), id = num(t.WorldID)}
  end

  local function weapon_info(W, clsid)
    local w = type(W) == 'table' and W[clsid] or nil
    if type(w) ~= 'table' then return {name = clsid} end
    return {name = str(w.displayName) or str(w.DisplayName) or str(w.Name) or str(w.name) or clsid,
            weight = num(w.Weight) or num(w.weight)}
  end

  local function pylons(u, W, weapons)
    local out = {}
    if type(u.Pylons) ~= 'table' then return out end
    for _, p in ipairs(u.Pylons) do
      if type(p) == 'table' and num(p.Number) then
        local ls = {}
        if type(p.Launchers) == 'table' then
          for _, l in ipairs(p.Launchers) do
            local c = type(l) == 'table' and str(l.CLSID) or nil
            if c then
              ls[#ls + 1] = c
              if weapons[c] == nil then weapons[c] = weapon_info(W, c) end
            end
          end
        end
        out[#out + 1] = {number = p.Number, name = str(p.DisplayName), launchers = ls}
      end
    end
    return out
  end

  local function counterm(u)
    local p = u.passivCounterm
    if type(p) ~= 'table' then return nil end
    local function part(x)
      if type(x) == 'table' then return {default = num(x.default), size = num(x.chargeSz)} end
      return nil
    end
    return {total = num(p.SingleChargeTotal), chaff = part(p.chaff), flare = part(p.flare)}
  end

  local function radios(u)
    local out = {}
    if type(u.panelRadio) ~= 'table' then return out end
    for i, r in ipairs(u.panelRadio) do
      if type(r) == 'table' then
        local ch = {}
        if type(r.channels) == 'table' then
          for j, c in ipairs(r.channels) do
            ch[j] = (type(c) == 'table' and num(c.default)) or num(c) or 0
          end
        end
        local range = type(r.range) == 'table' and r.range or {}
        out[#out + 1] = {name = str(r.name), channels = ch, min = num(range.min), max = num(range.max)}
      end
    end
    return out
  end

  local function props(u)
    local out = {}
    if type(u.AddPropAircraft) ~= 'table' then return out end
    for _, p in ipairs(u.AddPropAircraft) do
      if type(p) == 'table' and p.id ~= nil then
        local vals = {}
        if type(p.values) == 'table' then
          for _, v in ipairs(p.values) do
            if type(v) == 'table' then vals[#vals + 1] = {id = v.id, name = str(v.dispName)} end
          end
        end
        local def = p.defValue
        if type(def) == 'table' or type(def) == 'function' then def = nil end
        out[#out + 1] = {id = p.id, label = str(p.label), control = str(p.control), default = def,
                         min = num(p.min), max = num(p.max), values = vals}
      end
    end
    return out
  end

  local function wstype_arr(w)
    if type(w) == 'table' then
      local a, b, c, d = num(w[1]), num(w[2]), num(w[3]), num(w[4])
      if a and b and c and d and a > 0 then return {a, b, c, d} end
    end
    return nil
  end

  local function unit(cat, u, W, weapons)
    local o = {category = cat, id = u.type, name = str(u.DisplayName) or str(u.Name) or u.type,
               origin = str(u._origin)}
    local ws = wstype_arr(u.wsType)
    if ws then o.ws_type = ws end
    if type(u.Countries) == 'table' then
      local cs = {}
      for _, c in ipairs(u.Countries) do if type(c) == 'string' then cs[#cs + 1] = c end end
      o.countries = cs
    end
    if cat == 'plane' or cat == 'helicopter' then
      local tasks = {}
      if type(u.Tasks) == 'table' then
        for _, t in ipairs(u.Tasks) do tasks[#tasks + 1] = task_of(t) end
      end
      o.tasks = tasks
      o.default_task = task_of(u.DefaultTask)
      o.pylons = pylons(u, W, weapons)
      o.fuel_max = num(u.M_fuel_max)
      local v = num(u.V_max_h) or num(u.V_max_sea_level)
      o.max_speed_kmh = v and v * 3.6 or nil
      o.height = num(u.height)
      o.length = num(u.length)
      o.width = num(u.wing_span) or num(u.rotor_diameter)
      o.counterm = counterm(u)
      o.tacan = u.TACAN == true
      o.eplrs = u.EPLRS == true
      if type(u.HumanRadio) == 'table' then
        o.radio = {frequency = num(u.HumanRadio.frequency), modulation = num(u.HumanRadio.modulation)}
      end
      o.panel_radio = radios(u)
      o.properties = props(u)
      if u.HumanCockpit ~= nil then o.human_cockpit = u.HumanCockpit == true end
      o.livery = str(u.livery_entry)
    end
    return o
  end

  local function status(ok, err, trigger, how, count)
    pcall(function()
      lfs.mkdir(OUT_DIR)
      local f = io.open(OUT_DIR .. SEP .. 'mod-export-status.json', 'w')
      if f then
        f:write(to_json({ok = ok, error = err and tostring(err) or nil, trigger = trigger, source = how,
                         units = count, time = os.date('!%Y-%m-%dT%H:%M:%SZ')}))
        f:close()
      end
    end)
  end

  local function find_db()
    local ok, v = pcall(function() return db end)
    if ok and type(v) == 'table' and type(v.Units) == 'table' then return v, 'db' end
    ok, v = pcall(function() return _G.db end)
    if ok and type(v) == 'table' and type(v.Units) == 'table' then return v, '_G.db' end
    return nil, nil
  end

  local CATS = {plane = {'Planes', 'Plane'}, helicopter = {'Helicopters', 'Helicopter'},
                vehicle = {'Cars', 'Car'}, ship = {'Ships', 'Ship'}}

  local function export(trigger)
    if exported then return end
    local how, count = nil, 0
    local ok, err = pcall(function()
      local entries, weapons, W = {}, {}, nil
      local ws_ac = {planes = {}, helicopters = {}, weapons = {}}
      local D
      D, how = find_db()
      if D then
        W = type(D.Weapons) == 'table' and D.Weapons.ByCLSID or nil
        for cat, path in pairs(CATS) do
          local t = type(D.Units[path[1]]) == 'table' and D.Units[path[1]][path[2]] or nil
          if type(t) == 'table' then
            for _, u in pairs(t) do
              if type(u) == 'table' and type(u.type) == 'string' then
                if cat == 'plane' or cat == 'helicopter' then
                  local ws = wstype_arr(u.wsType)
                  if ws then ws_ac[cat .. 's'][u.type] = ws end
                end
                if not KNOWN[u.type] then
                  entries[#entries + 1] = unit(cat, u, W, weapons)
                end
              end
            end
          end
        end
      else
        local okm, M = pcall(require, 'me_db_api')
        if okm and type(M) == 'table' and type(M.unit_by_type) == 'table' and next(M.unit_by_type) then
          how = 'me_db_api'
          W = M.weapon_by_CLSID
          for id, u in pairs(M.unit_by_type) do
            if type(u) == 'table' and type(id) == 'string' and (u.Pylons or u.M_fuel_max) then
              local cat = u.rotor_diameter and 'helicopter' or 'plane'
              local ws = wstype_arr(u.wsType)
              if ws then ws_ac[cat .. 's'][id] = ws end
              if not KNOWN[id] then
                entries[#entries + 1] = unit(cat, u, W, weapons)
              end
            end
          end
        end
      end
      if not how then error('unit database not reachable yet') end
      if type(W) == 'table' then
        for clsid, w in pairs(W) do
          if type(clsid) == 'string' and type(w) == 'table' then
            local ws = wstype_arr(w.wsTypeOfWeapon) or wstype_arr(w.wsType) or wstype_arr(w.attribute)
            if ws then
              ws_ac.weapons[clsid] = ws
              local dn = str(w.displayName) or str(w.DisplayName) or str(w.Name) or str(w.name)
              if dn and dn ~= '' and ws_ac.weapons[dn] == nil then
                ws_ac.weapons[dn] = ws
              end
            end
          end
        end
      end
      count = #entries
      local mods = {}
      for _, sub in ipairs({'aircraft', 'tech'}) do
        local base = WRITE .. 'Mods' .. SEP .. sub
        if lfs.attributes(base) then
          for d in lfs.dir(base) do
            if d ~= '.' and d ~= '..' and lfs.attributes(base .. SEP .. d, 'mode') == 'directory' then
              mods[#mods + 1] = sub .. '/' .. d
            end
          end
        end
      end
      local okv, ver = pcall(function() return __DCS_VERSION__ end)
      lfs.mkdir(OUT_DIR)
      local f = assert(io.open(OUT_DIR .. SEP .. 'mod-export.json', 'w'))
      f:write(to_json({format = 2, dcs_version = okv and str(ver) or nil, source = how, trigger = trigger,
                       time = os.date('!%Y-%m-%dT%H:%M:%SZ'), mods = mods, units = entries, weapons = weapons,
                       warehouse_wstypes = ws_ac}))
      f:close()
      exported = true
    end)
    status(ok, err, trigger, how, count)
    if ok and ONE_TIME then os.remove(HOOK_FILE) end
  end

  export('load')
  if not exported then
    local cb = {}
    function cb.onMissionLoadEnd() export('onMissionLoadEnd') end
    function cb.onSimulationStart() export('onSimulationStart') end
    local api = (type(Sim) == 'table' and Sim) or (type(DCS) == 'table' and DCS) or nil
    if api and api.setUserCallbacks then api.setUserCallbacks(cb) end
  end
end)
if not ok_main and log and log.write then
  pcall(log.write, 'DCS-MCP-LOCAL', log.ERROR, tostring(err_main))
end
"""


def _known_ids() -> list[str]:
    ids = set()
    for table, _base in _MAPS.values():
        ids |= {k for k in table if k not in REGISTERED}
    return sorted(ids)


def hook_text(one_time: bool = False) -> str:
    known = "{" + ",".join(f"[{json.dumps(k)}]=true" for k in _known_ids()) + "}"
    return (_HOOK.replace("__KNOWN__", known).replace("__ONE_TIME__", "true" if one_time else "false")
            .replace("__HOOK_NAME__", HOOK_NAME))


# --------------------------------------------------------------------------- #
# Reading the export
# --------------------------------------------------------------------------- #
def _read_json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8", errors="replace"))


def load_export() -> dict[str, Any] | None:
    p = export_path()
    if not p.exists():
        return None
    data = _read_json(p)
    if isinstance(data.get("weapons"), list):  # an empty Lua table is written as []
        data["weapons"] = {}
    return data


def local_mod_folders() -> list[str]:
    out = set()
    for sub in ("aircraft", "tech"):
        base = paths.saved_games_dir() / "Mods" / sub
        if base.exists():
            out |= {f"{sub}/{d.name}" for d in base.iterdir() if d.is_dir()}
    return sorted(out)


def mod_state() -> dict[str, Any]:
    status = None
    if status_path().exists():
        try:
            status = _read_json(status_path())
        except Exception as e:  # noqa: BLE001
            status = {"unreadable": str(e)}
    base = {"hook_installed": hook_path().exists(), "export": str(export_path()), "last_hook_run": status,
            "registered": len(REGISTERED), "autoload": LAST_AUTOLOAD}
    try:
        data = load_export()
    except Exception as e:  # noqa: BLE001
        return {"state": "unreadable", "error": str(e), **base}
    if data is None:
        return {"state": "none", **base}
    exported = set(data.get("mods") or [])
    local = set(local_mod_folders())
    added, removed = sorted(local - exported), sorted(exported - local)
    return {"state": "stale" if added or removed else "current", "mods": sorted(exported),
            "unit_types_in_export": len(data.get("units") or []), "added_since": added,
            "removed_since": removed, "export_time": data.get("time"), "export_source": data.get("source"),
            **base}


# --------------------------------------------------------------------------- #
# Registering types
# --------------------------------------------------------------------------- #
def _main_tasks() -> tuple[dict[int, Any], dict[str, Any]]:
    by_id, by_name = {}, {}
    for cls in dcs.task.MainTask.map.values():
        if cls.id is not None:
            by_id[int(cls.id)] = cls
        by_name[cls.name] = cls
        by_name[cls.internal_name] = cls
    return by_id, by_name


def _task_cls(t: dict | None, by_id, by_name):
    if not isinstance(t, dict):
        return None
    if t.get("id") is not None and int(t["id"]) in by_id:
        return by_id[int(t["id"])]
    return by_name.get(t.get("name"))


def _weapon(clsid: str, weapons: dict) -> dict[str, Any]:
    known = weapons_data.weapon_ids.get(clsid)
    if known:
        return known
    w = weapons.get(clsid) or {}
    entry = {"clsid": clsid, "name": w.get("name") or clsid, "weight": w.get("weight")}
    weapons_data.weapon_ids[clsid] = entry  # so names resolve everywhere (list_weapons, get_unit ...)
    return entry


def _class_name(type_id: str) -> str:
    return "Mod_" + "".join(c if c.isalnum() else "_" for c in type_id)


def _flying_type(u: dict, base, weapons: dict):
    by_id, by_name = _main_tasks()
    tasks = [c for c in (_task_cls(t, by_id, by_name) for t in u.get("tasks") or []) if c is not None]
    default = _task_cls(u.get("default_task"), by_id, by_name) or (tasks[0] if tasks else dcs.task.Nothing)
    if default not in tasks:
        tasks.insert(0, default)
    attrs: dict[str, Any] = {
        "id": u["id"], "name": u.get("name") or u["id"],
        "flyable": u.get("human_cockpit") is not False,
        "group_size_max": 4,
        "tasks": tasks, "task_default": default,
        "fuel_max": float(u.get("fuel_max") or 0),
        "max_speed": float(u.get("max_speed_kmh") or 500),
        "height": float(u.get("height") or 0), "width": float(u.get("width") or 0),
        "length": float(u.get("length") or 0),
        "tacan": bool(u.get("tacan")), "eplrs": bool(u.get("eplrs")),
        "radio_frequency": float(((u.get("radio") or {}).get("frequency")) or 251),
        "livery_name": u.get("livery") or u["id"],
        "payloads": None,
        "property_defaults": {p["id"]: p.get("default") for p in u.get("properties") or []
                              if p.get("default") is not None},
        "properties": {},
        "pylons": set(),
    }
    cm = u.get("counterm") or {}
    if cm:
        attrs["charge_total"] = int(cm.get("total") or 0)
        attrs["chaff"] = int(((cm.get("chaff") or {}).get("default")) or 0)
        attrs["flare"] = int(((cm.get("flare") or {}).get("default")) or 0)
        attrs["chaff_charge_size"] = int(((cm.get("chaff") or {}).get("size")) or 1)
        attrs["flare_charge_size"] = int(((cm.get("flare") or {}).get("size")) or 2)
    radios = u.get("panel_radio") or []
    if isinstance(radios, list) and radios:
        attrs["panel_radio"] = {
            i: {"channels": {j: f for j, f in enumerate(r.get("channels") or [], 1)}}
            for i, r in enumerate(radios, 1) if isinstance(r, dict)}
    for p in u.get("pylons") or []:
        n = int(p["number"])
        attrs["pylons"].add(n)
        pyl = {}
        for i, clsid in enumerate(p.get("launchers") or []):
            pyl[f"W{i:03d}"] = (n, _weapon(clsid, weapons))
        attrs[f"Pylon{n}"] = type(f"Pylon{n}", (), pyl)
    return type(_class_name(u["id"]), (base,), attrs)


def _register(category: str, cls, info: dict[str, Any]) -> None:
    table, _base = _MAPS[category]
    table[cls.id] = cls
    REGISTERED[cls.id] = {"category": category, **info}


def register_export(data: dict[str, Any], replace: bool = True) -> dict[str, Any]:
    """Register all unit types from an export. Types pydcs ships with are never replaced."""
    weapons = data.get("weapons") or {}
    added, skipped, failed = [], [], []
    seen = set()
    for u in data.get("units") or []:
        tid, cat = u.get("id"), u.get("category")
        if not tid or cat not in _MAPS or tid in seen:
            continue
        seen.add(tid)
        table, base = _MAPS[cat]
        if tid in table and (tid not in REGISTERED or not replace):
            skipped.append(tid)
            continue
        try:
            if cat in ("plane", "helicopter"):
                cls = _flying_type(u, base, weapons)
            else:
                cls = type(_class_name(tid), (base,), {"id": tid, "name": u.get("name") or tid})
            _register(cat, cls, {"source": "export", "name": u.get("name") or tid, "origin": u.get("origin"),
                                 "pylons": len(u.get("pylons") or []), "tasks": [t.name for t in
                                                                                  getattr(cls, "tasks", [])]})
            added.append(tid)
        except Exception as e:  # noqa: BLE001
            failed.append({"id": tid, "error": str(e)})
    return {"registered": added, "count": len(added), "already_known": skipped, "failed": failed}


def register_placeholder(category: str, type_id: str, pylons: set[int] | None = None) -> None:
    """Minimal type so a mission with this unit can be opened and saved. No weapons or task data."""
    table, base = _MAPS[category]
    if type_id in table:
        return
    attrs: dict[str, Any] = {"id": type_id, "name": type_id}
    if category in ("plane", "helicopter"):
        attrs.update({"flyable": True, "group_size_max": 4, "tasks": [dcs.task.Nothing],
                      "task_default": dcs.task.Nothing, "pylons": set(pylons or ()), "payloads": None,
                      "property_defaults": {}, "properties": {}, "livery_name": type_id})
    _register(category, type(_class_name(type_id), (base,), attrs), {"source": "placeholder", "name": type_id})


def unknown_types_in_mission(mission_table: dict[str, Any]) -> dict[str, tuple[str, set[int]]]:
    """type id -> (category, pylon numbers used) for every unit type in the raw mission pydcs does not know."""
    out: dict[str, tuple[str, set[int]]] = {}
    for side in ((mission_table.get("coalition") or {}).values()):
        for ctry in ((side or {}).get("country") or {}).values() if isinstance(side, dict) else []:
            for cat in ("plane", "helicopter", "vehicle", "ship"):
                for g in ((ctry.get(cat) or {}).get("group") or {}).values():
                    for u in (g.get("units") or {}).values():
                        t = u.get("type")
                        if not t or t in _MAPS[cat][0]:
                            continue
                        _c, pyl = out.setdefault(t, (cat, set()))
                        for k in ((u.get("payload") or {}).get("pylons") or {}):
                            try:
                                pyl.add(int(k))
                            except (TypeError, ValueError):
                                pass
    return out


def exported_wstypes() -> dict[str, dict[str, list[int]]]:
    """Warehouse wsType arrays for planes/helicopters/weapons exported by the DCS hook, if available."""
    out: dict[str, dict[str, list[int]]] = {"planes": {}, "helicopters": {}, "weapons": {}}
    try:
        data = load_export()
    except Exception:  # noqa: BLE001
        return out
    if not data:
        return out
    ws = data.get("warehouse_wstypes")
    if isinstance(ws, dict):
        for cat in ("planes", "helicopters", "weapons"):
            if isinstance(ws.get(cat), dict):
                for k, v in ws[cat].items():
                    if isinstance(v, list) and len(v) == 4:
                        try:
                            vals = [int(x) for x in v]
                        except (TypeError, ValueError):
                            continue
                        if all(x >= 0 for x in vals) and vals[0] > 0:
                            out[cat][str(k)] = vals
    for u in data.get("units") or []:
        tid, cat, w = u.get("id"), u.get("category"), u.get("ws_type")
        if tid and cat in ("plane", "helicopter") and isinstance(w, list) and len(w) == 4:
            try:
                vals = [int(x) for x in w]
            except (TypeError, ValueError):
                continue
            if all(x >= 0 for x in vals) and vals[0] > 0:
                out[cat + "s"].setdefault(str(tid), vals)
    return out


def autoload() -> dict[str, Any]:
    """Register types from an existing export (called once at server start)."""
    global LAST_AUTOLOAD
    try:
        data = load_export()
        if data is None:
            LAST_AUTOLOAD = {"state": "no export"}
        else:
            res = register_export(data)
            LAST_AUTOLOAD = {"state": "ok", "registered": res["count"], "failed": res["failed"]}
    except Exception as e:  # noqa: BLE001
        LAST_AUTOLOAD = {"state": "error", "error": str(e)}
        log.warning("mod export autoload failed: %s", e)
    return LAST_AUTOLOAD
