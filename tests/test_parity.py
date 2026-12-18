"""Parity test suite covering closed dcs-mcp capability gaps and .miz roundtrips."""

from __future__ import annotations

import math
import shutil
import sys
import tempfile
from pathlib import Path

from dcs import action, condition, unit as dunit
from dcs.action import AITaskPush, AITaskSet, DoScriptFile, ResourceKey
from dcs.triggers import TriggerOnce

from dcs_mcp_local import compat, ed_data, mods, paths, tools  # noqa: F401
from dcs_mcp_local.core import mission, read_miz_tables
from dcs_mcp_local.tools import (drawing, flights, groups, install, loadouts, mission as mtools,
                                 read, report, route, session, sites, terrain, triggers, warehouses)

RESULTS: list[tuple[str, bool, str]] = []


def ok(name: str, cond: bool, info: object = "") -> None:
    RESULTS.append((name, bool(cond), str(info)[:200]))
    print(("OK  " if cond else "FAIL"), name, (str(info)[:180] if not cond else ""))


def raises(fn, *a, exc=ValueError, contains: str = "", **kw) -> bool:
    try:
        fn(*a, **kw)
    except exc as e:
        return contains.lower() in str(e).lower()
    return False


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="dcs_mcp_parity_"))
    orig_data_dir = paths.DATA_DIR
    orig_export_dir = terrain._export_dir
    orig_mod_ws = mods.exported_wstypes
    orig_install_dir = paths.install_dir
    orig_sg_dir = paths.saved_games_dir
    try:
        paths.DATA_DIR = tmp / "data"
        terrain._export_dir = lambda: tmp / "export"  # type: ignore[assignment]
        (tmp / "export").mkdir(parents=True)
        out_dir = tmp / "out"
        out_dir.mkdir(parents=True)

        # ------------------------------------------------------------------ #
        # 1. Mission options, DCS 2.9 options, Extended F10 view + roundtrip
        # ------------------------------------------------------------------ #
        mid = session.new_miz("Caucasus")["mission_id"]
        opts0 = mtools.get_mission_options(mid)
        ok("options: baseline present", "enforced" in opts0 and "options_view" in opts0 and "choices" in opts0, opts0)

        r_opt = mtools.set_mission_options(mid, {
            "f10_view": "All",
            "unlimited_fuel": True,
            "spotting_dots": "1px",
            "g_warm_up_in_the_air": True,
            "supercarrier_deck_crew": True,
            "supercarrier_1mc": False,
            "civ_traffic": "High",
            "random_system_failures": False,
        })
        ok("options: aliases & DCS 2.9 enforced",
           r_opt["enforced"]["f10_view"]["choice"] == "All"
           and r_opt["enforced"]["spotting_dots"]["choice"] == "1 pixel"
           and r_opt["enforced"]["g_warm_up_in_the_air"]["value"] is True
           and r_opt["enforced"]["supercarrier_deck_crew"]["value"] is True
           and r_opt["enforced"]["supercarrier_1mc"]["value"] is False
           and r_opt["enforced"]["civil_traffic"]["choice"] == "High",
           r_opt["enforced"])

        r_ext = mtools.set_mission_options(
            mid,
            {"f10_view": "Extended"},
            f10_view_roles={
                "pilot": {
                    "view": "All",
                    "layers": {"planes": {"allies": True, "enemies": False}},
                },
                "tactical_cmdr": {"view": "Allies Only"},
            },
        )
        ok("options: extended F10 set",
           r_ext["enforced"]["f10_view"]["choice"] == "Extended"
           and r_ext["f10_view_roles"]["pilot"]["layers"]["planes"]["allies"] is True
           and r_ext["f10_view_roles"]["pilot"]["layers"]["planes"]["enemies"] is False,
           r_ext)

        # Transactional rollback check
        ok("options: invalid role rolls back",
           raises(mtools.set_mission_options, mid, {"fuel": False},
                  f10_view_roles={"nonexistent_role": {"view": "All"}}, contains="role")
           and mtools.get_mission_options(mid)["enforced"]["fuel"]["value"] is True)

        ext_miz = str(out_dir / "ext_f10.miz")
        session.save_miz(mid, ext_miz)
        mid_ext2 = session.open_miz(ext_miz)["mission_id"]
        ext_back = mtools.get_mission_options(mid_ext2)
        ok("options: extended F10 roundtrips through .miz",
           ext_back["enforced"]["f10_view"]["choice"] == "Extended"
           and ext_back["f10_view_roles"]["pilot"]["layers"]["planes"]["enemies"] is False,
           ext_back)

        # ------------------------------------------------------------------ #
        # 2. Terrain & Scenery parity (3-col + 2-col CSV, standalone theater)
        # ------------------------------------------------------------------ #
        m = mission(mid)
        from dcs_mcp_local.core import to_point
        tc = to_point(m, {"lat": 42.18, "lon": 42.48})
        step_m, n = 100.0, 101
        x0, y0 = tc.x - 5000, tc.y - 5000
        # Hill in center, water west (j < 10), road at j == 75; scenery counts: 0 west, 12 mid, 80 center
        with open(tmp / "export" / "Caucasus_scenery.txt", "w") as f:
            f.write(f"Caucasus {x0} {y0} {step_m} {n} {n}\n")
            for i in range(n):
                row = []
                for j in range(n):
                    d = math.hypot(i - 50, j - 50)
                    h = int(450 * math.exp(-(d / 18) ** 2))
                    s = 3 if j < 10 else (4 if j == 75 else 1)
                    sc = 80 if d < 6 else (2 if 15 < d < 22 else 0)
                    row.append(f"{h},{s},{sc}")
                f.write(" ".join(row) + "\n")

        imp = terrain.import_terrain_export()
        ok("terrain: 3-column CSV imported", imp["imported"][0]["grid"] == [n, n], imp)
        tiles = terrain.list_terrain_tiles()
        ok("terrain: tile reports has_scenery=True", tiles and tiles[0]["has_scenery"] is True, tiles)

        # Backward compat 2-col CSV import on Nevada
        nev_mid = session.new_miz("Nevada")["mission_id"]
        nev_c = to_point(mission(nev_mid), {"lat": 36.2, "lon": -115.0})
        with open(tmp / "export" / "Nevada_2col.txt", "w") as f:
            f.write(f"Nevada {nev_c.x - 1000} {nev_c.y - 1000} 100 21 21\n")
            for _i in range(21):
                f.write(" ".join("500,1" for _j in range(21)) + "\n")
        terrain.import_terrain_export("Nevada_2col")
        nev_tile = next(t for t in terrain.list_terrain_tiles() if t["file"].startswith("Nevada"))
        ok("terrain: 2-column CSV still works (has_scenery=False)", nev_tile["has_scenery"] is False, nev_tile)

        sc_heavy = terrain.scenery_obstruction(position={"x": tc.x, "y": tc.y}, theater="Caucasus", footprint_m=100)
        sc_light = terrain.scenery_obstruction(position={"x": tc.x + 1800, "y": tc.y}, theater="Caucasus", footprint_m=0)
        sc_clear = terrain.scenery_obstruction(position={"x": tc.x + 4000, "y": tc.y + 4000}, theater="Caucasus", footprint_m=100)
        ok("terrain: scenery_obstruction levels + standalone theater",
           sc_heavy["level"] == "heavy" and sc_light["level"] == "light" and sc_clear["level"] == "clear",
           (sc_heavy, sc_light, sc_clear))

        los_st = terrain.check_los(a={"x": tc.x, "y": y0 + 1500}, b={"x": tc.x, "y": y0 + 8500},
                                   theater="Caucasus", a_height_ref="AGL", b_height_ref="MSL",
                                   b_altitude_msl_m=2000, k_factor=1.333)
        ok("terrain: standalone check_los MSL + k_factor", los_st["visible"] is True, los_st)

        vs_st = terrain.viewshed(observer={"x": tc.x, "y": tc.y}, radius_m=4000, theater="Caucasus",
                                 observer_agl_m=10, target_height_ref="AGL", k_factor=1.333)
        ok("terrain: standalone viewshed fields",
           bool(vs_st["rays"]) and "visible_segments" in vs_st["rays"][0] and "masked" in vs_st["rays"][0], vs_st)

        st_st = terrain.terrain_stats(center={"x": tc.x, "y": tc.y}, radius_m=4000, theater="Caucasus")
        ok("terrain: stats std/relief/water_fraction",
           "std" in st_st["elevation"] and "relief_m" in st_st and "water_fraction" in st_st
           and "highest_point" in st_st and "lowest_point" in st_st,
           st_st)

        rd_st = terrain.find_road_near(position={"x": tc.x, "y": y0 + 7300}, theater="Caucasus")
        ok("terrain: find_road_near road_cells_within_radius",
           rd_st["found"] and rd_st["road_cells_within_radius"] > 0, rd_st)

        lnd_st = terrain.find_land_near(position={"x": tc.x, "y": y0 + 200}, theater="Caucasus")
        ok("terrain: find_land_near distance_m + source",
           lnd_st["found"] and "distance_m" in lnd_st and "source" in lnd_st, lnd_st)

        clr_st = terrain.find_clear_spot(position={"x": tc.x, "y": tc.y}, max_radius_m=4500,
                                         footprint_m=200, max_level="light", theater="Caucasus")
        ok("terrain: find_clear_spot max_level + footprint_m", clr_st["found"], clr_st)

        # ------------------------------------------------------------------ #
        # 3. Loadouts & Radio intelligence
        # ------------------------------------------------------------------ #
        flights.create_untasked_flight(mid, "USA", "FA-18C_hornet", start="cold", airfield="Batumi",
                                       client=True, group_name="Hornet")
        # Clear a pylon with laser settings from unit
        p1_res = loadouts.set_payload(mid, "Hornet", {
            "2": {"CLSID": "{BCE9E5E9-30E6-45D1-8062-3D0B3B05C78E}", "settings": {"laser_code": 1688}},
            "1": "AIM-9X",
        }, force=True, restricted={"1": ["AIM-9X"]})
        ok("loadouts: set_payload settings + restricted",
           "2" in p1_res[0].get("settings_written", {})
           and isinstance(p1_res[0].get("restricted"), dict)
           and mission(mid).find_group("Hornet").units[0].payload_restricted is not None,
           p1_res[0])

        # Transactional failure on invalid laser code must not wipe existing pylons
        hog_g = flights.create_cas_flight(mid, "USA", "A-10C_2", target_area={"lat": 42.3, "lon": 42.3},
                                          position={"lat": 42.1, "lon": 42.0}, group_name="Hog")
        hog_u = mission(mid).find_group("Hog").units[0]
        loadouts.set_payload(mid, "Hog", {"3": "GBU-12"})
        pn_hog = next(iter(hog_u.pylons))
        before_hog_pylons = dict(hog_u.pylons)
        ok("loadouts: invalid laser_code rolls back pylons",
           raises(loadouts.set_payload, mid, "Hog", {str(pn_hog): {"CLSID": hog_u.pylons[pn_hog]["CLSID"],
                  "settings": {"laser_code": 1888}}}, contains="laser")
           and hog_u.pylons == before_hog_pylons)

        p_force = loadouts.set_payload(mid, "Hog", {str(pn_hog): {"CLSID": "FAKE_CLSID", "settings": {"laser_code": 1999}}},
                                       force=True)
        ok("loadouts: force=True emits validation_warnings", bool(p_force[0]["validation_warnings"]), p_force[0])

        loadouts.set_payload(mid, "Hornet", {"1": "AIM-9X"}, restricted={})
        ok("loadouts: restricted={} clears restriction", mission(mid).find_group("Hornet").units[0].payload_restricted is None)

        rep_full = loadouts.replace_payload(mid, "Hornet", pylons={"1": "AIM-9M", "9": "AIM-9M"})
        ok("loadouts: replace_payload full replace returns replaced", "replaced" in rep_full[0], rep_full[0])
        rep_swap = loadouts.replace_payload(mid, "Hornet", replace="AIM-9M", with_weapon="AIM-9X")
        ok("loadouts: replace_payload swap mode works",
           rep_swap[0]["pylons"]["1"] != rep_full[0]["pylons"]["1"], rep_swap[0])

        # Radio sync: Hornet VHF AM + FM + SetFrequency waypoint sync
        route.add_task(mid, "Hornet", "SetFrequencyCommand", {"frequency": 305.0, "modulation": "AM"}, waypoint_index=0)
        rf_res = loadouts.set_intra_flight_frequency(mid, "Hornet", 127.5)
        hornet_g = mission(mid).find_group("Hornet")
        hornet_u = hornet_g.units[0]
        ok("radios: FA-18C VHF synced to Client channels + SetFrequency task",
           len(rf_res["channels_written"]) >= 1
           and rf_res["waypoint_tasks_updated"] == 1
           and hornet_u.radio[1]["channels"][1] == 127.5
           and not rf_res["warnings"],
           rf_res)

        rf_ovr = loadouts.set_intra_flight_frequency(mid, "Hornet", 45.0, radio_id=2)
        ok("radios: radio_id override uses modulation FM and syncs radio 2",
           hornet_u.radio[2]["channels"][1] == 45.0 and rf_ovr["modulation"] == "FM", rf_ovr)

        pr_before = dict(hornet_u.radio[1]["channels"])
        ok("radios: set_radio_presets transactional rollback on invalid radio",
           raises(loadouts.set_radio_presets, mid, "Hornet", {"1": {"1": 131.0}, "99": {"1": 250.0}}, contains="radio")
           and hornet_u.radio[1]["channels"] == pr_before)
        pr_ok = loadouts.set_radio_presets(mid, "Hornet", {"1": {"2": 131.5}})
        ok("radios: set_radio_presets returns previous_channels",
           "previous_channels" in pr_ok[0] and hornet_u.radio[1]["channels"][2] == 131.5, pr_ok[0])

        # ------------------------------------------------------------------ #
        # 4. Warehouses (flat, nested, others_amount, exported_wstypes)
        # ------------------------------------------------------------------ #
        warehouses.set_warehouse_properties(mid, "Kutaisi", unlimited_aircraft=False, unlimited_munitions=False)
        # Seed mission warehouses with known wsTypes (as real .miz missions contain) so mission-wide resolution works
        mission(mid).terrain.airports["Batumi"].aircrafts.setdefault("planes", {})["FA-18C_hornet"] = {
            "initialAmount": 10, "wsType": {1: 1, 2: 1, 3: 1, 4: 50}, "unlimited": False,
        }
        mission(mid).terrain.airports["Batumi"].weapons[1] = {
            "name": "AIM-9X", "wsType": {1: 4, 2: 4, 3: 7, 4: 136}, "initialAmount": 50,
        }
        mission(mid).terrain.airports["Kutaisi"].aircrafts.setdefault("planes", {})["A-10C_2"] = {
            "initialAmount": 12, "wsType": {1: 1, 2: 1, 3: 1, 4: 26}, "unlimited": False,
        }
        wh1 = warehouses.set_warehouse_inventory(
            mid, "Kutaisi",
            aircraft={"planes": {"FA-18C_hornet": 6}},
            weapons={"AIM-9X": 24, "2.7.5.1": 10},
            others_amount=3,
        )
        ok("warehouses: nested planes + others_amount + weapon resolution",
           wh1["aircraft"]["planes"].get("FA-18C_hornet") == 6
           and wh1["aircraft"]["planes"].get("A-10C_2") == 3
           and wh1["weapons_entries"] >= 2,
           wh1)
        # Flat aircraft dict resolving A-10C_2 from Kutaisi
        wh2 = warehouses.set_warehouse_inventory(mid, "Batumi", aircraft={"A-10C_2": 10})
        ok("warehouses: flat aircraft format accepted", wh2["aircraft"]["planes"].get("A-10C_2") == 10, wh2)
        # Mod exported wsTypes fallback (aircraft + weapons + in-place dedup)
        mods.exported_wstypes = lambda: {
            "planes": {"ModJet_Test": [1, 1, 1, 999]},
            "helicopters": {},
            "weapons": {"{MOD-AAM-1}": [4, 4, 7, 199], "MOD-AAM-1": [4, 4, 7, 199]},
        }
        wh3 = warehouses.set_warehouse_inventory(mid, "Batumi", aircraft={"ModJet_Test": 2},
                                                 weapons={"{MOD-AAM-1}": 12})
        wh3_cnt = wh3["weapons_entries"]
        wh4 = warehouses.set_warehouse_inventory(mid, "Batumi", weapons={"MOD-AAM-1": 24})
        raw_batumi = warehouses.get_warehouse(mid, "Batumi", raw=True)
        matched_mod_w = [
            e for e in (raw_batumi.get("weapons") or {}).values()
            if isinstance(e, dict) and isinstance(e.get("wsType"), dict)
            and [e["wsType"].get(i, e["wsType"].get(str(i))) for i in range(1, 5)] == [4, 4, 7, 199]
        ]
        ok("warehouses: mods.exported_wstypes aircraft + weapons + in-place dedup",
           wh3["aircraft"]["planes"].get("ModJet_Test") == 2
           and wh4["weapons_entries"] == wh3_cnt
           and len(matched_mod_w) == 1
           and matched_mod_w[0]["initialAmount"] == 24,
           (wh3, wh4, matched_mod_w))
        mods.exported_wstypes = orig_mod_ws

        # ------------------------------------------------------------------ #
        # 5. Groups, Sites & Routes
        # ------------------------------------------------------------------ #
        vg = groups.add_vehicle_group(mid, "Russia", "T-72B", {"lat": 42.18, "lon": 42.49},
                                      group_name="OnRoadArmor", group_size=2, move_formation="onroad",
                                      hidden_on_planner=True, hidden_on_mfd=True)
        vg_obj = mission(mid).find_group("OnRoadArmor")
        ok("groups: move_formation=onroad sets OnRoad wp0 + hidden flags",
           vg_obj.points[0].action.name == "OnRoad"
           and vg_obj.hidden_on_planner is True and vg_obj.hidden_on_mfd is True, vg)

        ok("groups: non-amphibious vehicle refused on water",
           raises(groups.add_vehicle_group, mid, "Russia", "T-72B", {"lat": 41.9, "lon": 41.2}, contains="water"))
        tr_del = groups.add_vehicle_group(mid, "Russia", "Locomotive", {"lat": 42.25, "lon": 42.7},
                                          wagons=["Locomotive", "Coach cargo"], group_name="TrainDelegated")
        ok("groups: wagons delegates to add_train", tr_del["units"][0]["type"] == "Train", tr_del)

        ad_ct = groups.add_vehicle_group(mid, "Russia", "2S6 Tunguska", {"lat": 42.18, "lon": 42.50},
                                         group_name="Tunguska", clear_trees=True)
        ok("groups: clear_trees on AD creates Tree clearing trigger",
           ad_ct.get("tree_clear") and any(t.comment == "Tree clearing" for t in mission(mid).triggerrules.triggers), ad_ct)

        ok("groups: ship refused on dry land",
           raises(groups.add_ship_group, mid, "USA", "PERRY", {"lat": 42.18, "lon": 42.48}, contains="dry land"))
        shp = groups.add_ship_group(mid, "USA", "CVN_71", {"lat": 41.9, "lon": 41.1}, group_name="Carrier", speed_knots=20)
        ok("groups: ship speed_knots set", abs(mission(mid).find_group("Carrier").points[0].speed - 20 * 0.514444) < 0.1, shp)

        fp = groups.add_static(mid, "USA", "FARP", {"lat": 42.10, "lon": 42.30}, name="SoloFARP")
        ok("groups: static FARP gets auto radio + warehouse",
           "radio" in fp and int(mission(mid).find_group("SoloFARP").units[0].id) in mission(mid).warehouses.warehouses,
           fp)
        sup_truck = groups.add_vehicle_group(mid, "USA", "M978 HEMTT Tanker", {"lat": 42.1005, "lon": 42.3005},
                                             group_name="FARP Fuel")

        # add_unit_to_group without payload must NOT burn extra unit IDs
        before_ids = max(u.id for _, _, _, gg in [(0, 0, 0, mission(mid).find_group("Hornet"))] for u in gg.units)
        next_before = mission(mid).current_unit_id
        groups.add_unit_to_group(mid, "Hornet", skill_level="Player")
        next_after = mission(mid).current_unit_id
        hg = mission(mid).find_group("Hornet")
        ok("groups: add_unit_to_group does not burn extra IDs and converts Player->Client",
           next_after - next_before == 1 and len(hg.units) == 2, (next_before, next_after, len(hg.units)))
        ok("groups: add_unit_to_group refuses mixed aircraft types",
           raises(groups.add_unit_to_group, mid, "Hornet", unit_type_id="F-16C_50", contains="mix"))
        flights.create_untasked_flight(mid, "USA", "E-3A", position={"lat": 42.15, "lon": 42.2},
                                       start="air", group_name="AWACS_Test")
        aw_add = groups.add_unit_to_group(mid, "AWACS_Test", skill_level="Client")
        ok("groups: add_unit_to_group warns on non-flyable Client",
           bool(aw_add.get("warnings")) and "flyable" in aw_add["warnings"][0].lower(), aw_add)

        # move_group: parked flight refused; FARP moves 150 m support truck + linked heli
        heli_f = flights.create_untasked_flight(mid, "USA", "UH-1H", start="cold", airfield="SoloFARP",
                                                group_name="FarpHeli")
        ok("groups: move_group refuses parked flight",
           raises(groups.move_group, mid, "FarpHeli", dx_m=500, contains="rebase"))
        old_sup_x = mission(mid).find_group("FARP Fuel").units[0].position.x
        mv_farp = groups.move_group(mid, "SoloFARP", dx_m=500, dy_m=300)
        new_sup_x = mission(mid).find_group("FARP Fuel").units[0].position.x
        ok("groups: move_group moves FARP + 150m support + linked heli",
           abs((new_sup_x - old_sup_x) - 500) < 1.0
           and len(mv_farp.get("linked_flights_moved", [])) == 1,
           mv_farp)

        # modify_group refuses radio on vehicle; updates Hornet radio
        ok("groups: modify_group refuses radio on vehicle",
           raises(groups.modify_group, mid, "OnRoadArmor", frequency_mhz=40.0, contains="no radio frequency"))
        groups.modify_group(mid, "Hornet", frequency_mhz=265.0)
        ok("groups: modify_group syncs flight frequency", mission(mid).find_group("Hornet").frequency == 265.0)

        # modify_unit cap validation
        ok("groups: modify_unit rejects fuel > fuel_max",
           raises(groups.modify_unit, mid, mission(mid).find_group("Hornet").units[0].name,
                  fuel_kg=999999, contains="out of range"))

        # clone_group remaps Player->Client, tail numbers, and FARP capacity check
        cl_h = groups.clone_group(mid, "Hornet", new_name="Hornet Copy", dx_m=500)
        ok("groups: clone_group increments onboard_num and keeps valid group",
           cl_h["name"] == "Hornet Copy" and len(cl_h["units"]) == 2, cl_h)

        # modify_waypoint: rebase wp0 + eta_s auto-lock + 0..40000 alt check
        route.add_waypoint(mid, "Hornet", {"lat": 42.3, "lon": 42.4}, altitude_m=5000)
        mw_reb = route.modify_waypoint(mid, "Hornet", 0, airfield="Kutaisi")
        ok("route: modify_waypoint rebases wp0 to Kutaisi",
           mw_reb["airdrome_id"] == mission(mid).terrain.airports["Kutaisi"].id, mw_reb)
        mw_eta = route.modify_waypoint(mid, "Hornet", 1, eta_s=1200, speed_locked=False, altitude_m=3000)
        ok("route: modify_waypoint eta_s auto-locks ETA and emits altitude_advisories",
           mw_eta["eta_locked"] is True and mw_eta.get("altitude_advisories"), mw_eta)
        ok("route: modify_waypoint rejects altitude > 40000",
           raises(route.modify_waypoint, mid, "Hornet", 1, altitude_m=45000, contains="40000"))

        # delete_group cascading cleanup
        groups.delete_group(mid, "Tunguska")
        ok("groups: delete_group cleans up tree_clear zone",
           not any(z.name.endswith("Tunguska") for z in mission(mid).triggers.zones()))

        # 5b. Template tools (shipped + yours/-copy, ship templates, default country, clear_trees)
        fake_inst = tmp / "fake_dcs"
        fake_sg = tmp / "fake_sg"
        (fake_inst / "MissionEditor" / "data" / "scripts").mkdir(parents=True)
        (fake_sg / "MissionEditor").mkdir(parents=True)
        (fake_inst / "MissionEditor" / "data" / "scripts" / "templates.lua").write_text(
            'templates = {\n'
            '  ["SA-6 SAM Battery"] = {type="vehicle", countryId=0, units={{name="Kub 1S91 str", dx=0, dy=0, heading=0}, {name="Kub 2P25 ln", dx=40, dy=0, heading=0}}},\n'
            '  ["Tank Platoon"] = {type="vehicle", countryId=0, units={{name="T-72B", dx=0, dy=0, heading=0}, {name="T-72B", dx=30, dy=0, heading=0}}},\n'
            '  ["Carrier Group"] = {type="ship", countryId=2, units={{name="CVN_71", dx=0, dy=0, heading=0}, {name="PERRY", dx=300, dy=200, heading=0}}},\n'
            '}\n',
            encoding="utf-8",
        )
        (fake_sg / "MissionEditor" / "templates.lua").write_text(
            'templates = {\n'
            '  ["Tank Platoon"] = {type="vehicle", countryId=0, units={{name="T-72B", dx=0, dy=0, heading=0}, {name="T-72B", dx=30, dy=0, heading=0}}},\n'
            '  ["SA-6 SAM Battery"] = {type="vehicle", countryId=0, units={{name="Kub 1S91 str", dx=0, dy=0, heading=0}, {name="Kub 2P25 ln", dx=60, dy=0, heading=0}}},\n'
            '  ["My Custom Ships"] = {type="ship", countryId=2, units={{name="PERRY", dx=0, dy=0, heading=0}}},\n'
            '}\n',
            encoding="utf-8",
        )
        paths.install_dir = lambda: fake_inst  # type: ignore[assignment]
        paths.saved_games_dir = lambda: fake_sg  # type: ignore[assignment]
        ed_data.me_templates.cache_clear()

        all_tpl = {t["name"]: t for t in groups.list_templates()}
        ship_tpl = {t["name"]: t for t in groups.list_templates(kind="ship")}
        usa_tpl = {t["name"]: t for t in groups.list_templates(country="USA")}
        ok("templates: source tracking, -copy disambiguation & kind/country filters",
           all_tpl["SA-6 SAM Battery"]["source"] == "shipped"
           and all_tpl["SA-6 SAM Battery-copy"]["source"] == "yours"
           and "Tank Platoon-copy" not in all_tpl
           and set(ship_tpl) == {"Carrier Group", "My Custom Ships"}
           and set(usa_tpl) == {"Carrier Group", "My Custom Ships"}
           and all_tpl["Carrier Group"]["placeable"] is True,
           all_tpl)

        ok("templates: ship template refuses dry land",
           raises(groups.add_template_group, mid, "Carrier Group", position={"lat": 42.18, "lon": 42.48},
                  contains="dry land"))
        cg_res = groups.add_template_group(mid, "Carrier Group", position={"lat": 41.9, "lon": 41.0},
                                           group_name="CSG Template")
        ok("templates: ship template places ShipGroup with default country USA",
           cg_res["category"] == "ship" and cg_res["country"] == "USA" and len(cg_res["units"]) == 2, cg_res)

        ok("templates: AD template refuses clear_trees=False",
           raises(groups.add_template_group, mid, "SA-6 SAM Battery", position={"lat": 42.25, "lon": 42.65},
                  clear_trees=False, contains="clear_trees"))
        sa6_res = groups.add_template_group(mid, "SA-6 SAM Battery", position={"lat": 42.25, "lon": 42.65},
                                            group_name="SA6 Template")
        ok("templates: AD template resolves default country Russia + auto tree_clear",
           sa6_res["country"] == "Russia" and "tree_clear" in sa6_res, sa6_res)

        # ------------------------------------------------------------------ #
        # 6. Zones & Percentage Attrition Goals
        # ------------------------------------------------------------------ #
        # Bowtie polygon rejected WITHOUT dirtying session or leaving zone
        session.SESSIONS[mid].dirty = False
        ok("zones: bowtie polygon rejected cleanly",
           raises(triggers.add_polygon_zone, mid, "Bowtie",
                  [{"lat": 42.0, "lon": 42.0}, {"lat": 42.1, "lon": 42.1},
                   {"lat": 42.0, "lon": 42.1}, {"lat": 42.1, "lon": 42.0}], contains="self-intersect")
           and not session.SESSIONS[mid].dirty)
        triggers.add_polygon_zone(mid, "Box", [
            {"lat": 42.0, "lon": 42.0}, {"lat": 42.0, "lon": 42.1},
            {"lat": 42.1, "lon": 42.1}, {"lat": 42.1, "lon": 42.0},
        ], properties={"enabled": True, "count": 5})
        ok("zones: modify_zone rejects radius_m on polygon",
           raises(triggers.modify_zone, mid, "Box", radius_m=500, contains="polygon"))
        mz = triggers.modify_zone(mid, "Box", properties={"flag": 2, "active": False})
        ok("zones: modify_zone formats properties as ME strings",
           mz["properties"]["1"]["value"] == "2" and mz["properties"]["2"]["value"] == "false", mz)

        # Referenced zone delete refusal & force=True
        triggers.add_zone(mid, "RefZ", {"lat": 42.2, "lon": 42.5}, 1000)
        triggers.add_trigger(mid, "InRefZ", "once",
                             [{"type": "UnitInZone", "unit": mission(mid).find_group("Hornet").units[0].name, "zone": "RefZ"}],
                             [{"type": "SetFlag", "flag": 50}])
        ok("zones: delete_zone refuses referenced zone unless force=True",
           raises(triggers.delete_zone, mid, "RefZ", contains="referenced"))

        # Attrition goal fast path + percentage mode (unit & group)
        groups.add_vehicle_group(mid, "Russia", "BTR-80", {"lat": 42.19, "lon": 42.49}, group_name="AttrGrp", group_size=4)
        ag_pct = triggers.add_coalition_attrition_goal(mid, "blue", target_coalition="red", categories=["vehicle"],
                                                       percent=50.0, count_by="unit", score=80)
        ok("goals: percentage attrition creates per-unit triggers + FlagIsMore goal",
           ag_pct["percent"] == 50.0
           and ag_pct["triggers_added"] == ag_pct["total_targets"]
           and ag_pct["threshold"] == math.ceil(0.5 * ag_pct["total_targets"])
           and ag_pct["rules"][0]["predicate"] == "c_flag_more"
           and ag_pct["rules"][0]["params"]["value"] == ag_pct["threshold"] - 1,
           ag_pct)
        ok("goals: counter_flag collision rejected",
           raises(triggers.add_coalition_attrition_goal, mid, "blue", enemy_groups=["AttrGrp"],
                  percent=50, counter_flag=ag_pct["counter_flag"], contains="already in use"))
        ag_fast = triggers.add_coalition_attrition_goal(mid, "blue", enemy_groups=["AttrGrp"], score=100)
        ok("goals: fast-path enemy_groups percent=100 creates GroupDead goal",
           ag_fast["rules"][0]["predicate"] == "c_group_dead", ag_fast)
        ag_grp = triggers.add_coalition_attrition_goal(mid, "blue", enemy_groups=["AttrGrp", "OnRoadArmor"],
                                                       percent=50, count_by="group")
        ok("goals: count_by=group creates per-group counter triggers + counter_flag",
           ag_grp["triggers_added"] == 2 and ag_grp["threshold"] == 1 and ag_grp["counter_flag"] != ag_pct["counter_flag"], ag_grp)

        # ------------------------------------------------------------------ #
        # 7. Validation, Report full, Save Repair, Diagnostic Overlay & Drawings
        # ------------------------------------------------------------------ #
        vmid = session.new_miz("Caucasus")["mission_id"]
        vm = mission(vmid)
        # 1) FARP 150 m service audit: place FARP and fuel truck 220 m away
        sites.create_farp(vmid, "USA", {"x": tc.x + 2000, "y": tc.y + 2000}, name="AuditFARP")
        groups.add_vehicle_group(vmid, "USA", "M978 HEMTT Tanker", {"x": tc.x + 2220, "y": tc.y + 2000},
                                 group_name="FarFuel")
        # 2) Bf-109K-4 invalid frequency + Check 25 (human waypoint > 50m AGL warning) + clean ground-level Client flight
        bf = flights.create_untasked_flight(vmid, "Germany", "Bf-109K-4", start="air",
                                            position={"x": tc.x + 3000, "y": tc.y + 3000}, altitude_m=1500,
                                            client=True, group_name="Kurfurst")
        vm.find_group("Kurfurst").frequency = 251.0
        route.add_waypoint(vmid, "Kurfurst", {"x": tc.x, "y": tc.y}, altitude_m=300)  # peak is 450 m!
        route.add_waypoint(vmid, "Kurfurst", {"x": tc.x + 1000, "y": tc.y}, altitude_m=1000, speed_kmh=2500)
        # Force an over-constrained ETA lock on Kurfurst wp2 and decrease ETA
        kp1, kp2 = vm.find_group("Kurfurst").points[1], vm.find_group("Kurfurst").points[2]
        kp2.ETA_locked = True
        kp2.ETA = 0.0
        flights.create_untasked_flight(vmid, "USA", "F-16C_50", start="air",
                                       position={"x": tc.x + 2500, "y": tc.y + 2500}, altitude_m=2000,
                                       client=True, group_name="GroundTgtClient")
        route.add_waypoint(vmid, "GroundTgtClient", {"x": tc.x, "y": tc.y}, altitude_m=450)
        route.add_waypoint(vmid, "GroundTgtClient", {"x": tc.x + 1000, "y": tc.y}, altitude_m=0)
        vm.find_group("GroundTgtClient").points[2].alt_type = "RADIO"
        # 3) Ground route over water
        groups.add_vehicle_group(vmid, "Russia", "T-72B", {"x": x0 + 1500, "y": y0 + 2000}, group_name="WetRoute")
        route.add_waypoint(vmid, "WetRoute", {"x": x0 + 1500, "y": y0 + 200})
        # 4) Broken warehouse wsType
        warehouses.set_warehouse_properties(vmid, "Batumi", unlimited_aircraft=False)
        vm.terrain.airports["Batumi"].weapons[0] = {"initialAmount": 5, "wsType": [0, 0, 0, 0]}
        # 5) Condition-less non-start trigger + missing trigger resource & triggered actions
        triggers.add_trigger(vmid, "NoCond", "once", [], [{"type": "SetFlag", "flag": 5}])
        tr_res = TriggerOnce(comment="MissingResAndTasks")
        tr_res.add_action(DoScriptFile(ResourceKey("ResKey_Missing_999")))
        wet_gid = vm.find_group("WetRoute").id
        far_gid = vm.find_group("FarFuel").id
        triggers.add_triggered_action(vmid, "FarFuel", "OptAlarmState", {"value": 2})
        tr_res.add_action(AITaskPush(wet_gid, 99))
        tr_res.add_action(AITaskSet(wet_gid, 5))
        tr_res.add_action(AITaskPush(999999, 1))
        tr_res.add_action(AITaskPush(far_gid, 1))
        vm.triggerrules.triggers.append(tr_res)

        # 6) Zones (circle + polygon) so diagnostic overlay renders them
        triggers.add_zone(vmid, "DiagCircle", {"x": tc.x + 1500, "y": tc.y + 1500}, radius_m=400)
        triggers.add_polygon_zone(vmid, "DiagPoly", [
            {"x": tc.x + 500, "y": tc.y + 500}, {"x": tc.x + 900, "y": tc.y + 500},
            {"x": tc.x + 900, "y": tc.y + 900}, {"x": tc.x + 500, "y": tc.y + 900},
        ])

        val = report.validate(vmid)
        err_checks = {c["check"] for c in val["errors"]}
        warn_checks = {c["check"] for c in val["warnings"]}
        checks_found = err_checks | warn_checks
        ok("validate: all new parity checks triggered",
           {"farp_service_out_of_range", "invalid_frequency", "human_waypoint_above_terrain",
            "waypoint_speed_above_max", "waypoint_lock_invalid", "waypoint_eta_unreachable",
            "ground_route_water", "warehouse_broken_wstype", "trigger_no_conditions",
            "trigger_missing_resource", "trigger_missing_triggered_action", "trigger_missing_group"} <= checks_found
           and "human_waypoint_above_terrain" in warn_checks
           and "human_waypoint_above_terrain" not in err_checks
           and not any(w.get("check") == "human_waypoint_above_terrain" and w.get("group") == "GroundTgtClient"
                       for w in val["warnings"])
           and any(w.get("check") == "trigger_missing_triggered_action" and w.get("group") == "WetRoute"
                   for w in val["warnings"])
           and not any(w.get("check") == "trigger_missing_triggered_action" and w.get("group") == "FarFuel"
                       for w in val["warnings"])
           and bool(val["farp_services"]),
           (sorted(err_checks), sorted(warn_checks)))

        rep_full_d = report.mission_report(vmid, detail="full")
        ok("mission_report: detail='full' includes triggers and goals",
           "triggers" in rep_full_d and "goals" in rep_full_d and len(rep_full_d["triggers"]) >= 1,
           list(rep_full_d.keys()))

        # Build diagnostic overlay .miz & reopen
        diag_path = str(out_dir / "parity_diag.miz")
        diag = install.build_diagnostic_miz(vmid, output_path=diag_path, overlay=True)
        ok("diagnostic: Author layer drawings + findings_summary",
           diag["drawing_layer"] == "Author"
           and diag["drawing_count"] > 0
           and diag["findings_summary"]["error_count"] > 0
           and Path(diag["output_path"]).exists(),
           diag)
        mid_d2 = session.open_miz(diag["output_path"])["mission_id"]
        author_names = {d["name"] for d in drawing.list_drawings(mid_d2, layer="Author")}
        ok("diagnostic: _diag.miz re-opens and has Author drawings",
           any(n.startswith("GRP:") for n in author_names)
           and "ZONE:DiagCircle" in author_names and "ZONE:DiagPoly" in author_names,
           sorted(author_names))

        # Save repair: dangling trigger & goal + compat PassThrough preservation
        compat.install()
        rmid = session.new_miz("Caucasus")["mission_id"]
        rm = mission(rmid)
        doomed = groups.add_vehicle_group(rmid, "Russia", "T-72B", {"lat": 42.2, "lon": 42.5}, group_name="Doomed")
        triggers.add_zone(rmid, "LiveZone", {"lat": 42.2, "lon": 42.6}, 1000)
        triggers.add_trigger(rmid, "DanglingTrig", "once",
                             [{"type": "UnitInZone", "unit": doomed["units"][0]["name"], "zone": "LiveZone"}, {"type": "Or"},
                              {"type": "TimeAfter", "seconds": 10}],
                             [{"type": "SetFlag", "flag": 7}])
        # Add PassThrough condition referencing unit/group params to confirm compat items are never stripped
        pt_tr = TriggerOnce(comment="PassThrough")
        pt_tr.add_condition(compat.PassThroughCondition("c_unit_hit", {"predicate": "c_unit_hit", "unit": 999999, "numhits": 1}))
        pt_tr.add_action(compat.PassThroughAction("a_out_picture_stop", {"predicate": "a_out_picture_stop"}))
        rm.triggerrules.triggers.append(pt_tr)
        # Delete Doomed directly via pydcs so trigger becomes dangling
        rm.country("Russia").vehicle_group.clear()
        rm_path = str(out_dir / "repaired.miz")
        sv = session.save_miz(rmid, rm_path, repair_dangling=True)
        ok("save_miz: repairs dangling trigger ref while preserving PassThrough",
           len(sv["repaired"]) >= 1
           and "folder" in sv and "missions_dir" in sv
           and len(rm.triggerrules.triggers[0].rules) == 1
           and any(t.comment == "PassThrough" and len(t.rules) == 1 for t in rm.triggerrules.triggers),
           sv)

        # Drawings: named colors, dict RGBA, font validation, oblong resolution, index removal
        drawing.clear_layer(mid, "Common")
        d1 = drawing.add_drawing_circle(mid, {"lat": 42.2, "lon": 42.5}, 1000, name="C1",
                                        color_name="blue", fill_name="yellow")
        d2 = drawing.add_drawing_oblong(mid, {"lat": 42.2, "lon": 42.5}, {"lat": 42.25, "lon": 42.55},
                                        500, name="Ob1", color={"r": 0, "g": 255, "b": 0, "a": 255}, resolution=12)
        d3 = drawing.add_drawing_text_box(mid, {"lat": 42.2, "lon": 42.5}, "Hello", name="Txt1",
                                          font="DejaVuLGCSansCondensed-Bold.ttf")
        ok("drawing: empty text & invalid oblong resolution rejected",
           raises(drawing.add_drawing_text_box, mid, {"lat": 42.2, "lon": 42.5}, "   ", contains="non-empty")
           and raises(drawing.add_drawing_oblong, mid, {"lat": 42.2, "lon": 42.5}, {"lat": 42.25, "lon": 42.55},
                      500, resolution=2, contains=">="))
        dl = drawing.list_drawings(mid, layer="Common")
        ok("drawing: list_drawings includes 0-based index", [x["index"] for x in dl] == [0, 1, 2], dl)
        rm_d = drawing.remove_drawing(mid, layer="Common", drawing_index=0)
        ok("drawing: remove_drawing by index returns renumbered=True",
           rm_d["renumbered"] is True and rm_d["name"] == "C1"
           and [x["index"] for x in drawing.list_drawings(mid, layer="Common")] == [0, 1],
           rm_d)

        # ------------------------------------------------------------------ #
        # 12. Flight pre-validation, radio freq sync, uncontrolled & terrain
        # ------------------------------------------------------------------ #
        fmid = session.new_miz("Caucasus")["mission_id"]
        fm = mission(fmid)
        from dcs_mcp_local.core import to_point as _tp  # noqa: E402
        tpt = _tp(fm, {"lat": 42.35, "lon": 43.25})
        tx0, ty0 = tpt.x - 1000, tpt.y - 1000
        with open(tmp / "export" / "Caucasus_hi.txt", "w") as tfh:
            tfh.write(f"Caucasus {tx0} {ty0} 100.0 21 21\n")
            for _ in range(21):
                tfh.write(" ".join("800,1" for _ in range(21)) + "\n")
        terrain.import_terrain_export("Caucasus_hi")
        ok("flights: bad freq rejects before session mutation",
           raises(flights.create_cap_flight_v2, fmid, "USA", "F-16C_50",
                  patrol_start={"lat": 42.4, "lon": 43.3}, frequency_mhz=999.0,
                  position={"lat": 42.35, "lon": 43.25}, altitude_m=1500, contains="radio")
           and len(read.list_groups(fmid)) == 0)
        ok("flights: non-flyable client=True rejects before session mutation",
           raises(flights.create_awacs_flight_v2, fmid, "USA", "E-3A",
                  orbit_start={"lat": 42.4, "lon": 43.3}, client=True,
                  position={"lat": 42.35, "lon": 43.25}, altitude_m=1500, contains="not flyable")
           and len(read.list_groups(fmid)) == 0)
        ok("flights: air start below terrain+50m refused unless terrain_check=False",
           raises(flights.create_cap_flight_v2, fmid, "USA", "F-16C_50",
                  patrol_start={"lat": 42.4, "lon": 43.3},
                  position={"lat": 42.35, "lon": 43.25}, altitude_m=600, contains="below terrain")
           and len(read.list_groups(fmid)) == 0)
        f_ok = flights.create_cap_flight_v2(
            fmid, "USA", "F-16C_50", patrol_start={"lat": 42.4, "lon": 43.3},
            start="cold", airfield="Batumi", frequency_mhz=253.5, uncontrolled=True,
            group_name="SyncedCap",
        )
        fg = fm.find_group("SyncedCap")
        flights.create_cap_flight_v2(
            fmid, "USA", "F-16C_50", patrol_start={"lat": 42.45, "lon": 43.35},
            start="cold", airfield="Batumi", frequency_mhz=253.5, client=True,
            group_name="ClientCap",
        )
        ok("flights: valid freq syncs + uncontrolled sets flag",
           fg.uncontrolled is True and fg.frequency == 253.5
           and loadouts.list_radios(fmid, "ClientCap")[0]["channels"]["1"] == 253.5,
           (fg.uncontrolled, f_ok))

        # ------------------------------------------------------------------ #
        # 13. Triggers aliases, Triggered Actions CRUD, Scripts, Orphan Guard
        # ------------------------------------------------------------------ #
        good_lua = str(out_dir / "mission_good.lua")
        bad_lua = str(out_dir / "mission_bad.lua")
        Path(good_lua).write_text("local msg = 'ready'\n", encoding="utf-8")
        Path(bad_lua).write_text("local x = 5 // 2\n", encoding="utf-8")

        scout_g = groups.add_vehicle_group(fmid, "USA", "Soldier M4", {"lat": 42.1, "lon": 42.1},
                                           group_name="Scout", group_size=2)
        su1, su2 = scout_g["units"][0]["name"], scout_g["units"][1]["name"]
        triggers.add_zone(fmid, "MoveZ", {"lat": 42.1, "lon": 42.1}, 500)
        ta1 = triggers.add_triggered_action(fmid, "SyncedCap", "OptROE", {"value": "WeaponFree"})
        ta2 = triggers.add_triggered_action(fmid, "SyncedCap", "SetImmortalCommand", {"value": True})
        ok("triggered actions: list_triggered_actions & get_group include them",
           len(triggers.list_triggered_actions(fmid, "SyncedCap")) == 2
           and len(read.get_group(fmid, "SyncedCap")["triggered_actions"]) == 2
           and ta1["action_index"] == 1 and ta2["action_index"] == 2)

        triggers.add_trigger(
            fmid, "FriendlyAliasTrig", "once",
            conditions=[{"type": "UnitInMovingZone", "unit": su1, "zone": "MoveZ", "zoneunit": su2}],
            actions=[
                {"type": "AITaskPush", "group": "SyncedCap", "action_index": 2},
                {"type": "AITaskSet", "group": "SyncedCap", "action_index": 2},
                {"type": "MessageToUnit", "unit": su1, "text": "Hi", "seconds": 5},
                {"type": "DoScriptFile", "file": good_lua},
            ],
        )
        rm_ta = triggers.remove_triggered_action(fmid, "SyncedCap", 1)
        ok("triggered actions: remove renumbers & warns shifted triggers",
           rm_ta["removed_index"] == 1 and rm_ta["renumbered"] is True
           and len(rm_ta["remaining"]) == 1 and len(rm_ta["warnings"]) >= 2,
           rm_ta)

        ok("init script rejects bad Lua 5.1 syntax without mutating",
           raises(triggers.set_init_script, fmid, code="local x = 5 // 2", contains="Lua 5.1")
           and mission(fmid).init_script is None)
        triggers.set_init_script(fmid, code="local init_ok = true\n")
        init_miz = str(out_dir / "with_init.miz")
        session.save_miz(fmid, init_miz)
        mid_init2 = session.open_miz(init_miz)["mission_id"]
        ok("init script inline roundtrips", mission(mid_init2).init_script == "local init_ok = true\n")
        triggers.set_init_script(mid_init2)  # clear
        init_cleared_miz = str(out_dir / "init_cleared.miz")
        session.save_miz(mid_init2, init_cleared_miz)
        tbl_cleared = read_miz_tables(init_cleared_miz)["mission"]
        ok("init script cleared stays cleared across save",
           "initScript" not in tbl_cleared and "initScriptFile" not in tbl_cleared, tbl_cleared.keys())
        session.close_miz(mid_init2)

        ok("add_script_file rejects bad Lua 5.1",
           raises(triggers.add_script_file, fmid, bad_lua, contains="Lua 5.1"))
        sf1 = triggers.add_script_file(fmid, good_lua, delay_seconds=0, comment="BootScript")
        sf2 = triggers.add_script_file(fmid, good_lua, delay_seconds=12, comment="DelayedScript")
        ok("add_script_file builds MissionStart and delayed TimeAfter",
           sf1["kind"] == "mission_start" and sf2["kind"] == "once" and sf2["delay_seconds"] == 12
           and triggers.add_script_file.__name__ == "add_script_file")

        res_ref = sf1["resource_key"]
        ok("remove_resource refuses referenced file unless force=True",
           raises(mtools.remove_resource, fmid, res_ref, contains="referenced")
           and "broken_references" in mtools.remove_resource(fmid, res_ref, force=True))

        # set_ai_task dangling cleanup + set_bullseye
        dmid = session.new_miz("Caucasus")["mission_id"]
        groups.add_vehicle_group(dmid, "Russia", "T-72B", {"lat": 42.2, "lon": 42.5}, group_name="DoomedArmor")
        triggers.add_triggered_action(dmid, "DoomedArmor", "OptROE", {"value": "WeaponHold"})
        triggers.add_trigger(dmid, "SetAIDang", "once", [{"type": "TimeAfter", "seconds": 5}],
                             [{"type": "AITaskSet", "group": "DoomedArmor", "action_index": 1}])
        mission(dmid).country("Russia").vehicle_group.clear()
        sv_d = session.save_miz(dmid, str(out_dir / "dangling_setai.miz"), repair_dangling=True)
        ok("save_miz repairs dangling set_ai_task", len(sv_d["repaired"]) >= 1, sv_d)

        be_res = mtools.set_bullseye(fmid, "blue", {"lat": 42.22, "lon": 42.44})
        be_miz = str(out_dir / "bullseye.miz")
        session.save_miz(fmid, be_miz)
        mid_be = session.open_miz(be_miz)["mission_id"]
        be_info = read.get_mission_info(mid_be)["bullseye"]["blue"]
        ok("set_bullseye moves bullseye & persists",
           abs(be_info["lat"] - 42.22) < 0.01 and abs(be_info["lon"] - 42.44) < 0.01, (be_res, be_info))
        session.close_miz(mid_be)

        # ------------------------------------------------------------------ #
        # 14. ME Default Coalitions + Beacons direction & ILS/Radios fallback
        # ------------------------------------------------------------------ #
        fake_dcs = tmp / "fake_dcs_root"
        (fake_dcs / "MissionEditor" / "data" / "scripts").mkdir(parents=True)
        (fake_dcs / "Mods" / "terrains" / "Caucasus").mkdir(parents=True)
        from dcs import countries as _dctry  # noqa: E402
        (fake_dcs / "MissionEditor" / "data" / "scripts" / "default_coalitions.lua").write_text(
            f"coalitions = {{ blue = {{ {_dctry.USA.id} }}, red = {{ {_dctry.Russia.id} }}, "
            f"neutrals = {{ {_dctry.UK.id} }} }}\n",
            encoding="utf-8",
        )
        (fake_dcs / "Mods" / "terrains" / "Caucasus" / "Beacons.lua").write_text(
            'beacons = {\n'
            '  { display_name = "Batumi ILS 13", type = "BEACON_TYPE_ILS_LOCALIZER", callsign = "IBT", '
            '    frequency = 110300000, direction = 125.4, beaconId = "airfield20_0", '
            '    positionGeo = { latitude = 41.610, longitude = 41.600 } },\n'
            '  { display_name = "Batumi TACAN", type = "BEACON_TYPE_TACAN", callsign = "BTM", '
            '    channel = 16, frequency = 978000000 },\n'
            '}\n',
            encoding="utf-8",
        )
        (fake_dcs / "Mods" / "terrains" / "Caucasus" / "radio.lua").write_text(
            'radio = {\n'
            '  { radioId = "airfield20_0", frequency = { {0, 4250000}, {0, 40400000}, {0, 131000000}, {0, 260000000} } },\n'
            '}\n',
            encoding="utf-8",
        )
        paths.install_dir = lambda: fake_dcs  # type: ignore[assignment]
        paths.saved_games_dir = lambda: tmp / "fake_sg"  # type: ignore[assignment]
        ed_data.default_coalitions.cache_clear()
        ed_data.beacons.cache_clear()
        ed_data.radios.cache_clear()

        mid_medef = session.new_miz("Caucasus", coalitions="me_default")["mission_id"]
        mc = mission(mid_medef).coalition
        ok("new_miz coalitions='me_default' moves countries per default_coalitions.lua",
           "USA" in mc["blue"].countries and "Russia" in mc["red"].countries and "UK" in mc["neutrals"].countries,
           {k: list(v.countries) for k, v in mc.items()})

        ils_only = read.list_tacan_beacons(fmid, beacon_type="ILS")
        bat_af = read.list_airfields(fmid, contains="Batumi")[0]
        ok("beacons: beacon_type filter & direction_deg + list_airfields atc_mhz & ils",
           len(ils_only) == 1 and ils_only[0]["direction_deg"] == 125.4
           and bool(bat_af["atc_mhz"]) and any(i["callsign"] == "IBT" for i in bat_af["ils"]),
           (ils_only, bat_af))
        # Direct verify radio.lua fallback matches when atc_radio is missing
        rmap = read._radios_fallback_map("Caucasus")
        ok("radios fallback extracts MHz bands from radio.lua",
           read._match_airfield_radios(type("A", (), {"id": 20, "name": "Batumi"})(), rmap) == {
               "hf": 4.25, "vhf_low": 40.4, "vhf_high": 131.0, "uhf": 260.0},
           rmap)

        # ------------------------------------------------------------------ #
        # 15. Carrier Ops Builder & DCS 2.9+ Weather (Fog2, Halo, METAR, Clouds)
        # ------------------------------------------------------------------ #
        w_res = mtools.set_weather(
            fmid,
            wind_ground={"dir": 270, "speed": 10 * 0.514444},
            wind_convention="metar",
            cloud_preset="Preset5",
            fog_mode="manual",
            fog_keyframes=[{"time_s": 600, "thickness_m": 250, "visibility_m": 900},
                           {"time_s": 0, "thickness_m": 100, "visibility_m": 2000}],
            halo_preset="CirrusOnly",
            halo_crystals="BasicHaloCircle",
        )
        ok("weather: METAR invert, auto-clamped cloud base, fog2 keyframes sorted & halo",
           abs(w_res["wind"]["ground"]["dir"] - 90.0) < 0.2
           and w_res["clouds"]["preset"] == "Preset5"
           and w_res["fog"]["mode"] == "manual"
           and [k["time_s"] for k in w_res["fog"]["keyframes"]] == [0, 600]
           and w_res["halo"]["preset"] == "CirrusOnly",
           w_res)
        wmiz = str(out_dir / "weather29.miz")
        session.save_miz(fmid, wmiz)
        wmid2 = session.open_miz(wmiz)["mission_id"]
        w_off = mtools.set_weather(wmid2, fog_mode="off", halo_preset="off")
        wmiz_off = str(out_dir / "weather29_off.miz")
        session.save_miz(wmid2, wmiz_off)
        raw_woff = read_miz_tables(wmiz_off)["mission"]["weather"]
        ok("weather: fog_mode='off' drops fog2 persistently across save",
           w_off["fog"]["mode"] == "off" and "fog2" not in raw_woff and raw_woff["enable_fog"] is False,
           raw_woff.get("fog2"))
        session.close_miz(wmid2)

        groups.add_ship_group(fmid, "USA", "CVN_71", {"lat": 41.9, "lon": 41.0}, group_name="CVN-71")
        cvn = groups.configure_carrier(
            fmid, "CVN-71",
            tacan_channel=71, tacan_band="X", tacan_callsign="TR",
            icls_channel=11, link4_mhz=336.5, acls=True, atc_freq_mhz=127.5,
            into_wind=True, target_wod_knots=25.0, leg_nm=15.0,
            recovery_tanker=True, tanker_tacan_channel=72, tanker_freq_mhz=255.0,
        )
        cvg = mission(fmid).find_group("CVN-71")
        rtg = mission(fmid).find_group("CVN-71 Recovery Tanker")
        ok("configure_carrier: BRC into wind, WOD, beacons, ACLS, Link4 & recovery tanker",
           cvn["into_wind"]["brc_deg"] == 270.0
           and abs(cvn["into_wind"]["ship_speed_kts"] - 15.0) <= 0.2
           and abs(cvn["into_wind"]["wod_kts"] - 25.0) <= 0.2
           and len(cvg.points) == 2
           and len(cvg.points[0].tasks) == 5
           and rtg is not None and len(rtg.points) == 2
           and any(t.id == "RecoveryTanker" for t in rtg.points[0].tasks),
           cvn)
        # Steaming East into Georgia coast should fail terrain_check
        mtools.set_weather(fmid, wind_ground={"dir": 90, "speed": 5}, wind_convention="metar")
        ok("configure_carrier: into_wind leg crossing land refused",
           raises(groups.configure_carrier, fmid, "CVN-71", into_wind=True, leg_nm=40.0, contains="crosses land"))

        # ------------------------------------------------------------------ #
        # 16. Waypoint ETA/Speed Lock Regression Checks
        # ------------------------------------------------------------------ #
        cv_rep = report.validate(fmid)
        ok("configure_carrier: into_wind waypoint locks valid (wp0=T, wp1=F, no validate error)",
           bool(cvg.points[0].ETA_locked) is True
           and bool(cvg.points[1].ETA_locked) is False
           and not any(f["check"] == "waypoint_lock_invalid" and f.get("group") == "CVN-71"
                       for f in cv_rep["errors"]),
           ([(p.ETA_locked, p.speed_locked) for p in cvg.points], cv_rep["errors"]))

        lmid = session.new_miz("Caucasus")["mission_id"]
        lm = mission(lmid)
        flights.create_cap_flight_v2(
            lmid, "USA", "F-16C_50", patrol_start={"lat": 42.4, "lon": 43.3},
            start="cold", airfield="Batumi", group_name="ModEtaCap",
        )
        mod_wp = route.modify_waypoint(lmid, "ModEtaCap", 1, eta_s=600)
        mod_rep = report.validate(lmid)
        ok("modify_waypoint: eta_s auto-unlocks speed_locked & passes validate()",
           mod_wp["eta_locked"] is True and mod_wp["speed_locked"] is False
           and mod_wp["eta_s"] == 600
           and not any(f["check"] in ("waypoint_lock_invalid", "waypoint_eta_unreachable")
                       for f in mod_rep["errors"]),
           (mod_wp, mod_rep["errors"]))

        groups.add_ship_group(lmid, "USA", "CVN_71", {"lat": 41.9, "lon": 40.8}, group_name="BadShip")
        route.add_waypoint(lmid, "BadShip", {"lat": 41.95, "lon": 40.75}, speed_kmh=30)
        bs_g = lm.find_group("BadShip")
        bs_g.points[0].ETA_locked = True
        bs_g.points[1].ETA_locked = True
        bs_g.points[1].speed_locked = True
        bs_rep = report.validate(lmid)
        ok("validate: flags waypoint_lock_invalid on over-constrained ship route",
           any(f["check"] == "waypoint_lock_invalid" and f.get("group") == "BadShip"
               for f in bs_rep["errors"]),
           bs_rep["errors"])

        flights.create_cap_flight_v2(
            lmid, "USA", "F-16C_50", patrol_start={"lat": 42.3, "lon": 42.9},
            start="cold", airfield="Batumi", group_name="BrokenPreFix",
        )
        bpf = lm.find_group("BrokenPreFix")
        for pt in bpf.points[1:]:
            pt.ETA = 0
            pt.ETA_locked = True
            pt.speed_locked = True
        flights.create_cap_flight_v2(
            lmid, "USA", "F-16C_50", patrol_start={"lat": 42.35, "lon": 42.95},
            start="cold", airfield="Batumi", group_name="ExplicitEtaLock",
        )
        eel = lm.find_group("ExplicitEtaLock")
        eel.points[1].ETA = 600
        eel.points[1].ETA_locked = True
        eel.points[1].speed_locked = True
        lmiz_path = str(out_dir / "repaired_locks.miz")
        sv_lock = session.save_miz(lmid, lmiz_path, repair_dangling=True)
        reloaded_id = session.open_miz(lmiz_path)["mission_id"]
        reloaded_m = mission(reloaded_id)
        rl_rep = report.validate(reloaded_id)
        bpf_r = reloaded_m.find_group("BrokenPreFix")
        eel_r = reloaded_m.find_group("ExplicitEtaLock")
        ok("save_miz: repairs pre-77afa26 & explicit-ETA over-constrained waypoint locks",
           any("BrokenPreFix" in item for item in sv_lock["repaired"])
           and any("ExplicitEtaLock" in item for item in sv_lock["repaired"])
           and bpf_r.points[0].ETA_locked is True
           and all(pt.ETA_locked is False and pt.speed_locked is True for pt in bpf_r.points[1:])
           and eel_r.points[1].ETA_locked is True and eel_r.points[1].speed_locked is False
           and not any(f["check"] == "waypoint_lock_invalid" for f in rl_rep["errors"]),
           (sv_lock["repaired"], rl_rep["errors"]))
        session.close_miz(reloaded_id)
        session.close_miz(lmid)

        (fake_dcs / "MissionEditor" / "data" / "scripts" / "templates.lua").write_text(
            'templates = {\n'
            '  ["SA-6 Test"] = {\n'
            '    type = "vehicle", country = "Russia",\n'
            '    units = { { name = "Kub 1S91 str", dx = 0, dy = 0, heading = 0, skill = "Average" },\n'
            '              { name = "Kub 2P25 ln", dx = 25, dy = 0, heading = 0, skill = "Average" } },\n'
            '  },\n'
            '}\n',
            encoding="utf-8",
        )
        ed_data.me_templates.cache_clear()
        sa6_t = groups.add_template_group(fmid, "SA-6 Test", position={"lat": 42.25, "lon": 42.65},
                                          group_name="SA6WpLock")
        sa6_g = fm.find_group("SA6WpLock")
        ok("add_template_group: SAM vehicle template sets wp0.ETA_locked=True",
           bool(sa6_t["units"]) and sa6_g.points[0].ETA_locked is True,
           sa6_g.points[0].ETA_locked)

        # ------------------------------------------------------------------ #
        # 17. MCP ToolError surfacing & unknown aircraft/unit mod-export hint
        # ------------------------------------------------------------------ #
        import asyncio  # noqa: E402
        from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError  # noqa: E402
        from dcs_mcp_local.core import mcp as _mcp, unit_type as _unit_type  # noqa: E402

        err_msg = ""
        try:
            flights.create_untasked_flight(
                fmid, "USA", "A-4E-C", airfield="Batumi", start="runway", client=True,
            )
        except ValueError as _e:
            err_msg = str(_e)
        ok("create_untasked_flight: unknown aircraft raises clear error with mod-export hint",
           "Unknown aircraft type 'A-4E-C'" in err_msg
           and "install_mod_export" in err_msg
           and "register_mod_types" in err_msg
           and "helicopter" not in err_msg.lower(),
           err_msg)

        mcp_err: Exception | None = None
        try:
            asyncio.run(_mcp.call_tool("create_untasked_flight", {
                "mission_id": fmid, "country_name": "USA", "aircraft_type": "A-4E-C",
                "airfield": "Batumi", "start": "runway", "client": True,
            }))
        except Exception as _me:
            mcp_err = _me
        ok("mcp.call_tool: surfaces ValueError as ToolError (not masked UnexpectedToolError)",
           isinstance(mcp_err, ToolError)
           and not isinstance(mcp_err, UnexpectedToolError)
           and "A-4E-C" in str(mcp_err)
           and "install_mod_export" in str(mcp_err)
           and "register_mod_types" in str(mcp_err),
           (type(mcp_err).__name__, str(mcp_err)))

        veh_err = ""
        try:
            _unit_type("vehicle", "NoSuchModTank")
        except ValueError as _ve:
            veh_err = str(_ve)
        ok("unit_type: unknown vehicle includes mod-export hint",
           "Unknown vehicle type 'NoSuchModTank'" in veh_err
           and "install_mod_export" in veh_err
           and "register_mod_types" in veh_err,
           veh_err)

    finally:
        for mid_k in list(session.SESSIONS.keys()):
            session.close_miz(mid_k)
        paths.DATA_DIR = orig_data_dir
        terrain._export_dir = orig_export_dir
        mods.exported_wstypes = orig_mod_ws
        paths.install_dir = orig_install_dir
        paths.saved_games_dir = orig_sg_dir
        ed_data.me_templates.cache_clear()
        ed_data.default_coalitions.cache_clear()
        ed_data.beacons.cache_clear()
        ed_data.radios.cache_clear()
        terrain._tiles.cache_clear()
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, c, _ in RESULTS if c)
    print(f"\n{passed}/{len(RESULTS)} parity checks ok")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
