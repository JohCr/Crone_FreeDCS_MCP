"""Mod support test: runs the real hook script in Lua against a simulated DCS unit database,
registers the export and uses the mod types like any other type (only writes to temp/out dirs).

Usage: uv run python tests/test_mods.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

from lupa import LuaRuntime

from dcs_mcp_local import mods, tools  # noqa: F401
from dcs_mcp_local.tools import flights, loadouts, read, session
from dcs_mcp_local.tools import mods as mod_tools

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
tmp = Path(tempfile.mkdtemp(prefix="dcs-mcp-mods-"))
(tmp / "Mods" / "aircraft" / "Test Jet").mkdir(parents=True)
mods.export_dir = lambda: tmp / "dcs-mcp-local"  # type: ignore[assignment]
mods.hook_path = lambda: tmp / "Scripts" / "Hooks" / mods.HOOK_NAME  # type: ignore[assignment]
mods.local_mod_folders = lambda: ["aircraft/Test Jet"]  # type: ignore[assignment]

FAKE_DB = r"""
db = {Units = {
  Planes = {Plane = {
    {type = "F-16C_50", DisplayName = "F-16C (known to pydcs, must be skipped)", wsType = {1, 1, 1, 55}},
    {type = "TEST_MOD_JET", DisplayName = "Test Mod Jet", _origin = "Test Jet by Somebody",
     wsType = {1, 1, 1, 901},
     Countries = {"USA", "Germany"}, HumanCockpit = true,
     M_fuel_max = 5000, V_max_h = 600, height = 5.1, length = 17.2, wing_span = 11.0,
     TACAN = true, EPLRS = true,
     HumanRadio = {frequency = 305.0, modulation = 0},
     passivCounterm = {SingleChargeTotal = 120, chaff = {default = 60, chargeSz = 1},
                       flare = {default = 30, chargeSz = 2}},
     panelRadio = {{name = "UHF", range = {min = 225, max = 399.975},
                    channels = {{default = 305.0}, {default = 264.0}, {default = 265.0}}}},
     AddPropAircraft = {{id = "HelmetMountedDevice", control = "comboList", label = "HMD", defValue = 1,
                         values = {{id = 0, dispName = "None"}, {id = 1, dispName = "JHMCS"}}}},
     Tasks = {{WorldID = 11, Name = "CAP"}, {WorldID = 32, Name = "Ground Attack"}},
     DefaultTask = {WorldID = 11, Name = "CAP"},
     Pylons = {
       {Number = 1, DisplayName = "1", Launchers = {{CLSID = "{6CEB49FC-DED8-4DED-B053-E1F033FF72D3}"},
                                                   {CLSID = "{MOD-AAM-1}"}}},
       {Number = 2, DisplayName = "2", Launchers = {{CLSID = "{MOD-AAM-1}"}}},
     }},
  }},
  Helicopters = {Helicopter = {
    {type = "TEST_MOD_HELO", DisplayName = "Test Mod Helo", rotor_diameter = 14, M_fuel_max = 1000,
     Tasks = {{WorldID = 35, Name = "Transport"}}, DefaultTask = {WorldID = 35, Name = "Transport"}, Pylons = {}},
  }},
  Cars = {Car = {{type = "TEST_MOD_TRUCK", DisplayName = "Test Mod Truck"}}},
  Ships = {Ship = {{type = "TEST_MOD_BOAT", DisplayName = "Test Mod Boat"}}},
},
Weapons = {ByCLSID = {
  ["{MOD-AAM-1}"] = {displayName = "MOD-AAM \"Stinger\"\nMk1", Weight = 123.5, attribute = {4, 4, 7, 199}},
  ["{6CEB49FC-DED8-4DED-B053-E1F033FF72D3}"] = {displayName = "AIM-9M", wsTypeOfWeapon = {4, 4, 7, 136}},
}}}
"""

RESULTS: list[tuple[str, bool, str]] = []


def ok(name, cond, info=""):
    RESULTS.append((name, bool(cond), str(info)[:200]))
    print(("OK  " if cond else "FAIL"), name, str(info)[:200])


def run_hook(text: str, with_db: bool = True) -> None:
    rt = LuaRuntime(unpack_returned_tuples=True)
    g = rt.globals()
    write = str(tmp) + os.sep

    def mode(p):
        return "directory" if os.path.isdir(p) else ("file" if os.path.isfile(p) else None)

    g.py_write, g.py_mkdir, g.py_mode = write, lambda p: os.makedirs(p, exist_ok=True), mode
    g.py_list = lambda p: rt.table_from(os.listdir(p) if os.path.isdir(p) else [])
    rt.execute(r"""
      local lfs_stub = {
        writedir = function() return py_write end,
        mkdir = function(p) py_mkdir(p) end,
        attributes = function(p, a) local m = py_mode(p) if not m then return nil end
                       if a then return m end return {mode = m} end,
        dir = function(p) local items = py_list(p) local i = 0 return function() i = i + 1 return items[i] end end,
      }
      function require(name) if name == 'lfs' then return lfs_stub end error('no module ' .. name) end
    """)
    if with_db:
        rt.execute(FAKE_DB)
    rt.execute(text)


# 1) Hook script without a reachable database: must not raise, must report the problem
run_hook(mods.hook_text(), with_db=False)
st = json.loads(mods.status_path().read_text(encoding="utf-8"))
ok("hook: no db -> status error, no crash", st["ok"] is False and "not reachable" in st["error"], st)

# 2) Hook script with the simulated database
run_hook(mods.hook_text())
st = json.loads(mods.status_path().read_text(encoding="utf-8"))
ok("hook: status ok", st["ok"] is True and st["units"] == 4, st)
data = json.loads(mods.export_path().read_text(encoding="utf-8"))
ids = {u["id"] for u in data["units"]}
ok("export: only unknown types", ids == {"TEST_MOD_JET", "TEST_MOD_HELO", "TEST_MOD_TRUCK", "TEST_MOD_BOAT"}, ids)
ok("export: mod folders", data["mods"] == ["aircraft/Test Jet"], data["mods"])
ok("export: weapon name with quotes/newline survives JSON", data["weapons"]["{MOD-AAM-1}"]["name"]
   == 'MOD-AAM "Stinger"\nMk1', data["weapons"])
ws_out = mods.exported_wstypes()
ok("export: warehouse_wstypes includes aircraft + weapons",
   data["warehouse_wstypes"]["planes"].get("F-16C_50") == [1, 1, 1, 55]
   and data["warehouse_wstypes"]["weapons"].get("{MOD-AAM-1}") == [4, 4, 7, 199]
   and ws_out["planes"].get("TEST_MOD_JET") == [1, 1, 1, 901]
   and ws_out["weapons"].get("{MOD-AAM-1}") == [4, 4, 7, 199]
   and ws_out["weapons"].get("AIM-9M") == [4, 4, 7, 136],
   ws_out)

# 3) One-time hook removes itself after a successful run
hp = mods.hook_path()
hp.parent.mkdir(parents=True, exist_ok=True)
hp.write_text(mods.hook_text(one_time=True), encoding="utf-8")
run_hook(hp.read_text(encoding="utf-8"))
ok("hook: one_time deletes itself", not hp.exists())

# 4) Install tool + status
res = mod_tools.install_mod_export()
ok("install_mod_export writes hook", mods.hook_path().exists() and "TEST_MOD_JET" not in res["installed"], res["installed"])
stat = mod_tools.mod_export_status()
ok("mod_export_status current", stat["state"] == "current" and stat["unit_types_in_export"] == 4, stat["state"])

# 5) Register and use the types
reg = mod_tools.register_mod_types()
ok("register_mod_types", set(reg["registered"]) == ids and not reg["failed"], reg)
types = {t["id"]: t for t in mod_tools.list_mod_types()}
ok("list_mod_types", types["TEST_MOD_JET"]["source"] == "export" and types["TEST_MOD_JET"]["pylons"] == 2, types)
from dcs import planes  # noqa: E402

jet = planes.plane_map["TEST_MOD_JET"]
ok("type attrs", jet.fuel_max == 5000 and jet.tacan and jet.chaff == 60 and jet.panel_radio[1]["channels"][2] == 264.0,
   vars(jet).keys())
ok("type tasks", jet.task_default.name == "CAP" and {t.name for t in jet.tasks} >= {"CAP", "Ground Attack"},
   jet.tasks)
w = loadouts.list_weapons("TEST_MOD_JET")
names = {x["name"] for ws in w["pylons"].values() for x in ws}
ok("list_weapons shows mod + stock weapon", 'MOD-AAM "Stinger"\nMk1' in names and any("AIM-9M" in n for n in names),
   names)

mid = session.new_miz("Caucasus")["mission_id"]
f = flights.create_cap_flight_v2(mid, "USA", "TEST_MOD_JET", patrol_start={"lat": 42.3, "lon": 42.2},
                                 patrol_end={"lat": 42.5, "lon": 42.0}, start="cold", airfield="Batumi",
                                 client=True, group_name="Modded")
ok("create_cap_flight_v2 with mod jet", f.get("group") == "Modded" or "Modded" in json.dumps(f), f)
r = loadouts.set_payload(mid, "Modded", {"1": "AIM-9M", "2": "{MOD-AAM-1}"})
ok("set_payload mod weapon", r is not None)
u = read.get_group(mid, "Modded")["units"][0]
ok("pylons set", u["pylons"].get(2) == "{MOD-AAM-1}" or u["pylons"].get("2") == "{MOD-AAM-1}", u["pylons"])
helo = flights.create_untasked_flight(mid, "USA", "TEST_MOD_HELO", position={"lat": 42.2, "lon": 42.1}, start="air",
                                      group_name="Helo")
ok("helicopter mod type", helo is not None)
path = str(OUT / "mods_test.miz")
session.save_miz(mid, path=path)

# 6) Reopen with the types still registered: no placeholders
r2 = session.open_miz(path)
ok("reopen: no placeholders", "placeholder_types" not in r2, r2.get("placeholder_types"))

# 7) Reopen in a "fresh" server without the export: placeholders keep the units
for tid in list(mods.REGISTERED):
    mods._MAPS[mods.REGISTERED[tid]["category"]][0].pop(tid, None)
    mods.REGISTERED.pop(tid)
r3 = session.open_miz(path)
ph = {p["id"] for p in r3.get("placeholder_types", [])}
ok("reopen without export: placeholders", ph == {"TEST_MOD_JET", "TEST_MOD_HELO"}, ph)
path2 = str(OUT / "mods_test_placeholder_resaved.miz")
session.save_miz(r3["mission_id"], path=path2)
from dcs_mcp_local.core import read_miz_tables  # noqa: E402


def payloads(p):
    m = read_miz_tables(p)["mission"]
    return {u["type"]: u.get("payload", {}).get("pylons") for s in m["coalition"].values()
            for c in s.get("country", {}).values() for cat in ("plane", "helicopter")
            for g in (c.get(cat) or {}).get("group", {}).values() for u in g["units"].values()}


ok("placeholder save keeps payload", payloads(path) == payloads(path2), payloads(path2))

# 8) Autoload at server start
mods.autoload()
ok("autoload", mods.LAST_AUTOLOAD["state"] == "ok" and mods.LAST_AUTOLOAD["registered"] == 4, mods.LAST_AUTOLOAD)

failed = [r for r in RESULTS if not r[1]]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} ok")
sys.exit(1 if failed else 0)
