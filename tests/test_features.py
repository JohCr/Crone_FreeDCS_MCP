"""Pad starts and landings, parking spots, troop lift, SAM site options, trains and the newer validate checks.

Usage: uv run python tests/test_features.py   (writes only to tests/out)
"""

import os
import sys
import tempfile
from pathlib import Path

from dcs import action, triggers

from dcs_mcp_local import tools  # noqa: F401
from dcs_mcp_local.core import mission, read_miz_tables
from dcs_mcp_local.tools import flights, groups, read, report, route, session, sites

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
RESULTS: list[bool] = []


def ok(name, cond, info=""):
    RESULTS.append(bool(cond))
    print(("OK  " if cond else "FAIL"), name, str(info)[:200])


def raises(fn, *a, contains="", **kw):
    try:
        fn(*a, **kw)
    except ValueError as e:
        return contains in str(e)
    return False


def tasks_of(m_table, side, cat):
    out = []
    for c in m_table["coalition"][side]["country"].values():
        for g in (c.get(cat) or {}).get("group", {}).values():
            for p in g["route"]["points"].values():
                out += [t for t in p["task"]["params"]["tasks"].values()]
    return out


# --------------------------------------------------------------------------- #
# Pad starts, pad landings, parking spots
# --------------------------------------------------------------------------- #
mid = session.new_miz("Caucasus")["mission_id"]
sites.create_farp(mid, "USA", {"lat": 42.0, "lon": 42.3}, name="FARP Alpha")
groups.add_ship_group(mid, "USA", "CVN_71", {"lat": 42.0, "lon": 41.0}, group_name="CVN")
ok("list_helipads finds the FARP", any(p["name"] == "FARP Alpha" for p in read.list_helipads(mid)))

h = flights.create_untasked_flight(mid, "USA", "UH-1H", start="cold", airfield="FARP Alpha", group_name="Huey",
                                   land_at="CVN")
r0, rl = h["route"][0], h["route"][-1]
ok("helicopter starts on the FARP", r0["type"] == "TakeOffParking" and r0["helipad_id"] and r0["link_unit"], r0)
ok("helicopter lands on the carrier", rl["type"] == "Land" and rl["helipad_id"] == rl["link_unit"], rl)
navy = flights.create_cap_flight_v2(mid, "USA", "FA-18C_hornet", patrol_start={"lat": 42.3, "lon": 41.3},
                                    start="hot", airfield="CVN", group_name="Navy")
ok("plane starts from the carrier", navy["route"][0]["type"] == "TakeOffParkingHot"
   and navy["route"][0]["helipad_id"], navy["route"][0])
ok("plane refused on a FARP", raises(flights.create_cap_flight_v2, mid, "USA", "F-16C_50",
                                     patrol_start={"lat": 42.3, "lon": 41.3}, start="cold", airfield="FARP Alpha",
                                     contains="only carriers"))

spots = [s["id"] for s in read.list_parking_spots(mid, "Batumi", "F-16C_50", free_only=True)[:2]]
flights.create_cap_flight_v2(mid, "USA", "F-16C_50", patrol_start={"lat": 42.3, "lon": 41.3}, start="cold",
                             airfield="Batumi", parking_ids=spots, group_name="Viper")
ok("parking_ids used", [u["parking"] for u in read.get_group(mid, "Viper")["units"]] == spots,
   read.get_group(mid, "Viper")["units"])
ok("taken parking spot refused", raises(flights.create_cap_flight_v2, mid, "USA", "F-16C_50",
                                        patrol_start={"lat": 42.3, "lon": 41.3}, start="cold", airfield="Batumi",
                                        parking_ids=spots, contains="already taken"))
ok("unknown parking spot refused", raises(flights.create_cap_flight_v2, mid, "USA", "F-16C_50",
                                          patrol_start={"lat": 42.3, "lon": 41.3}, start="cold", airfield="Batumi",
                                          parking_ids=[999999, 999998], contains="does not exist"))
wp = route.add_waypoint(mid, "Viper", waypoint_type="land", airfield="FARP Alpha")
ok("add_waypoint land on a FARP", wp[-1]["type"] == "Land" and wp[-1]["helipad_id"], wp[-1])

# --------------------------------------------------------------------------- #
# Troop lift
# --------------------------------------------------------------------------- #
groups.add_vehicle_group(mid, "USA", "Soldier M4", {"lat": 42.02, "lon": 42.32}, group_name="Squad", group_size=4)
groups.add_vehicle_group(mid, "USA", "Soldier M4", {"lat": 42.021, "lon": 42.321}, group_name="Squad 2",
                         group_size=4)
lift = flights.create_transport_flight(mid, "USA", "UH-1H", start="cold", airfield="FARP Alpha", group_name="Lift",
                                       embark_group=["Squad", "Squad 2"], destination={"lat": 42.2, "lon": 42.5},
                                       land_at="FARP Alpha", board_specific_unit=True)
types = [w["type"] for w in lift["route"]]
ok("lift route: start, pickup, drop, land", types == ["TakeOffParking", "Turning Point", "Turning Point", "Land"],
   types)
ok("pickup inside the embark radius, off the troops",
   0 < lift["troop_lift"]["landing_offset_m"] < lift["troop_lift"]["pickup_radius_m"], lift["troop_lift"])
ok("plane cannot lift troops", raises(flights.create_transport_flight, mid, "USA", "C-130", start="cold",
                                      airfield="Batumi", embark_group="Squad", destination={"lat": 42.2, "lon": 42.5},
                                      contains="Only helicopters"))
h2 = flights.create_untasked_flight(mid, "USA", "UH-1H", start="air", position={"lat": 42.1, "lon": 42.1},
                                    group_name="Huey 2")
groups.add_vehicle_group(mid, "USA", "Soldier M4", {"lat": 42.05, "lon": 42.05}, group_name="Squad 3")
t = flights.make_troop_transport(mid, "Huey 2", ["Squad 3"], {"lat": 42.05, "lon": 42.05}, {"lat": 42.1, "lon": 42.2})
ok("make_troop_transport on an existing helicopter", t["pickup_waypoint"] == 1 and t["dropoff_waypoint"] == 2, t)
ok("landing_offset_m >= pickup_radius refused", raises(flights.make_troop_transport, mid, "Huey 2", ["Squad 3"],
                                                       {"lat": 42.05, "lon": 42.05}, {"lat": 42.1, "lon": 42.2},
                                                       pickup_radius=100, landing_offset_m=150,
                                                       contains="smaller than pickup_radius"))
groups.set_transportable(mid, "Squad 3")

# --------------------------------------------------------------------------- #
# SAM sites and EWR
# --------------------------------------------------------------------------- #
sa6 = sites.create_sa6_site(mid, "Russia", {"lat": 42.4, "lon": 43.1}, launcher_count=6, with_supply=True,
                            spacing_factor=1.5, clear_trees=True)
ok("launcher_count", len(sa6["components"]["launchers"]) == 6, sa6["components"])
ok("with_supply adds a truck", "Ural-375" in sa6["components"]["support"], sa6["components"]["support"])
ok("clear_trees zone + shared trigger", sa6["tree_clear"]["trigger_index"] == 0, sa6["tree_clear"])
sa10 = sites.create_sa10_site(mid, "Russia", {"lat": 42.5, "lon": 43.2}, launcher_count=3, clear_trees=True)
ok("second site shares the trigger", sa10["tree_clear"]["trigger_index"] == 0
   and sum(1 for x in mission(mid).triggerrules.triggers if x.comment == "Tree clearing") == 1)
base = sites.create_sa6_site(mid, "Russia", {"lat": 42.45, "lon": 43.4})
wide = sites.create_sa6_site(mid, "Russia", {"lat": 42.45, "lon": 43.6}, spacing_factor=2)
ok("spacing_factor widens the site", wide["footprint_m"] > base["footprint_m"] * 1.8,
   (base["footprint_m"], wide["footprint_m"]))
ok("site on water refused", raises(sites.create_sa2_site, mid, "Russia", {"lat": 42.5, "lon": 40.5},
                                   contains="on water"))
ewr = sites.create_ewr(mid, "USA", {"lat": 42.0, "lon": 42.0}, radar_type="FPS-117", with_guard=True)
ok("ewr with_guard", [u["type"] for u in ewr["units"]] == ["FPS-117", "Vulcan"], ewr["units"])

# --------------------------------------------------------------------------- #
# Trains
# --------------------------------------------------------------------------- #
ok("list_unit_types('train')", {"Locomotive", "Coach cargo"} <= {t["id"] for t in read.list_unit_types("train")})
tr = groups.add_train(mid, "Russia", {"lat": 42.25, "lon": 42.7}, ["Locomotive", "Coach cargo", "Coach a tank blue"],
                      group_name="Freight", route=[{"position": {"lat": 42.27, "lon": 42.75}}])
route.add_waypoint(mid, "Freight", position={"lat": 42.3, "lon": 42.8}, speed_kmh=40)
route.add_waypoint(mid, "Freight", position={"lat": 42.32, "lon": 42.85})
rt = read.get_route(mid, "Freight")
ok("train waypoints on railroads", all(w["type"] == "On Railroads" and w["action"] == "On Railroads" for w in rt), rt)
ok("train keeps the previous speed", [w["speed_kmh"] for w in rt] == [20, 20, 40, 40], [w["speed_kmh"] for w in rt])
ok("wagon must be a railway car", raises(groups.add_train, mid, "Russia", {"lat": 42.25, "lon": 42.7}, ["T-72B"],
                                         contains="Not railway cars"))
ok("first car not a locomotive warns", "warnings" in groups.add_train(mid, "Russia", {"lat": 42.26, "lon": 42.7},
                                                                      ["Coach cargo"]))
ok("no railway on Marianas", raises(groups.add_train, session.new_miz("MarianaIslands")["mission_id"], "USA",
                                    {"lat": 13.4, "lon": 144.7}, ["Locomotive"], contains="no railway"))

path = str(OUT / "features_test.miz")
session.save_miz(mid, path=path)
t = read_miz_tables(path)["mission"]
heli = {x["id"]: x["params"] for x in tasks_of(t, "blue", "helicopter") if x["id"] in ("Embarking", "Disembarking")}
troop = [x["params"] for x in tasks_of(t, "blue", "vehicle") if x["id"] == "EmbarkToTransport"]
ok("Embarking as ED writes it", heli["Embarking"]["groupsForEmbarking"].get(1) is not None
   and heli["Embarking"]["distributionFlag"] is False
   and all(isinstance(v, dict) and 1 in v for v in heli["Embarking"]["distribution"].values()), heli["Embarking"])
ok("Disembarking on the helicopter", "groupsForEmbarking" in heli["Disembarking"], heli["Disembarking"])
ok("EmbarkToTransport on the troops", troop and troop[0].get("selectedType") == "UH-1H" and "zoneRadius" in troop[0],
   troop)
ok("no troop-side DisembarkFromTransport", not any(x["id"] == "DisembarkFromTransport"
                                                    for x in tasks_of(t, "blue", "vehicle")))
trains = [g["units"][1] for c in t["coalition"]["red"]["country"].values()
          for g in (c.get("vehicle") or {}).get("group", {}).values() if g["units"][1]["type"] == "Train"]
ok("train saved with wagons", trains and trains[0]["wagons"] == {1: "Locomotive", 2: "Coach cargo",
                                                                 3: "Coach a tank blue"}, trains[:1])
r2 = session.open_miz(path)
ok("reopen: trains and pads load", "placeholder_types" not in r2 and read.get_group(r2["mission_id"], "Freight"))

# --------------------------------------------------------------------------- #
# validate: new checks
# --------------------------------------------------------------------------- #
vid = session.new_miz("Caucasus")["mission_id"]
m = mission(vid)
groups.add_vehicle_group(vid, "Russia", "T-72B", {"x": 900000, "y": 0}, group_name="Faraway")
flights.create_cap_flight_v2(vid, "USA", "F-16C_50", patrol_start={"lat": 42.3, "lon": 41.3}, group_name="Viper",
                             position={"lat": 42.2, "lon": 41.5})
groups.set_livery(vid, "Viper", "no_such_livery_xyz")
m.find_group("Viper").units[1].fuel = 0
flights.create_cas_flight(vid, "USA", "A-10C_2", target_area={"lat": 42.3, "lon": 42.3}, group_name="Hog",
                          default_loadout=True, position={"lat": 42.1, "lon": 42.0})
hog = m.find_group("Hog").units[0]
pn = next(iter(hog.pylons))
hog.pylons[pn]["settings"] = {"laser_code": 1689, "arm_delay_ctrl_M904E4": -1}
trig = triggers.TriggerOnce(comment="Scripts")
trig.add_action(action.DoScript(m.string("trigger.action.outText('hi', 10")))
trig.add_action(action.DoScript(m.string("trigger.action.outText('fine', 10)")))
lua = os.path.join(tempfile.mkdtemp(), "bad.lua")
with open(lua, "w") as f:
    f.write("local x = 5 // 2\n")  # Lua 5.3 syntax: DCS runs Lua 5.1
trig.add_action(action.DoScriptFile(m.map_resource.add_resource_file(lua)))
m.triggerrules.triggers.append(trig)
v = report.validate(vid)
found = {e["check"]: e["message"] for e in v["errors"] + v["warnings"]}
ok("group_off_map", "group_off_map" in found, found.get("group_off_map"))
ok("livery_not_installed", "livery_not_installed" in found or not report._livery_index(),
   found.get("livery_not_installed"))
ok("fuel_empty", "fuel_empty" in found, found.get("fuel_empty"))
ok("weapon_laser_code", "weapon_laser_code" in found, found.get("weapon_laser_code"))
ok("weapon_fuze_value", "weapon_fuze_value" in found, found.get("weapon_fuze_value"))
lua_errs = [e for e in v["errors"] if e["check"] == "lua_syntax"]
ok("lua_syntax: DO SCRIPT and DO SCRIPT FILE, not the valid one", len(lua_errs) == 2, lua_errs)
hog.pylons[pn]["settings"] = {"laser_code": 1688}
ok("valid laser code passes", not any(e["check"].startswith("weapon") for e in report.validate(vid)["errors"]))
fuel = [f["fuel"] for f in report.mission_report(vid)["flights"]]
ok("mission_report lists fuel", all(f and f["max_kg"] for f in fuel), fuel)
ok("map extent covers every airfield", all(report._off_map_km(m, a.position) == 0 for a in m.terrain.airport_list()))

print(f"\n{sum(RESULTS)}/{len(RESULTS)} ok")
sys.exit(0 if all(RESULTS) else 1)
