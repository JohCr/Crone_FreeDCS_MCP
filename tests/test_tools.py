"""Funktionstest: baut eine komplette Mission über (fast) alle Tools und prüft Speichern/Laden.

Aufruf:  uv run python tests/test_tools.py
Die Tools werden direkt aufgerufen (gleiche Funktionen, die der MCP-Server anbietet).
"""

from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

from dcs_mcp_local import tools  # noqa: F401
from dcs_mcp_local.tools import (drawing, flights, geometry, groups, install, loadouts, mission, raw, read,
                                 report, route, session, sites, terrain, triggers, warehouses)

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
RESULTS: list[tuple[str, bool, str]] = []

BATUMI = {"lat": 41.61, "lon": 41.60}
KUTAISI = {"lat": 42.18, "lon": 42.48}
FRONT = {"lat": 42.25, "lon": 42.70}
SEA = {"lat": 41.90, "lon": 41.20}


def step(label, fn, *a, **kw):
    try:
        r = fn(*a, **kw)
        RESULTS.append((label, True, json.dumps(r, default=str)[:160]))
        return r
    except Exception as e:  # noqa: BLE001
        RESULTS.append((label, False, f"{type(e).__name__}: {e}"))
        traceback.print_exc(limit=3)
        return None


def main() -> int:
    mid = step("new_miz", session.new_miz, "Caucasus")["mission_id"]
    s = lambda label, fn, *a, **kw: step(label, fn, mid, *a, **kw)  # noqa: E731

    # Lesen / Katalog
    step("list_theaters", session.list_theaters)
    step("list_unit_types", read.list_unit_types, "plane", contains="F-16")
    s("list_airfields", read.list_airfields, contains="Batumi")
    s("list_parking_spots", read.list_parking_spots, "Batumi", aircraft_type="F-16C_50", free_only=True)
    s("list_runways", read.list_runways, "Kutaisi")
    s("list_tacan_beacons", read.list_tacan_beacons, contains="TACAN")
    step("list_templates", groups.list_templates, contains="SA-")
    step("list_weapons", loadouts.list_weapons, "F-16C_50", pylon=3)
    step("list_role_loadouts", loadouts.list_role_loadouts, "F-16C_50", role="CAP")
    step("list_weapon_settings", loadouts.list_weapon_settings, "FA-18C_hornet")
    step("num_radio_channels", loadouts.num_radio_channels, "F-16C_50")
    step("list_liveries", groups.list_liveries, "F-16C_50")
    step("list_task_types", route.list_task_types, contains="Opt")
    step("list_trigger_vocabulary", triggers.list_trigger_vocabulary, "action", contains="message")
    step("list_weather_presets", mission.list_weather_presets)
    step("list_drawing_icons", drawing.list_drawing_icons)

    # Mission-weit
    s("set_start_time", mission.set_start_time, "2024-06-21T06:30:00")
    s("set_weather", mission.set_weather, preset="Summer. Clouds & wind")
    s("set_weather_fields", mission.set_weather, wind_ground={"speed": 4, "dir": 270}, temperature_c=24)
    s("set_mission_options", mission.set_mission_options, {"labels": "Full", "external_views": True})
    s("get_mission_options", mission.get_mission_options)
    s("set_briefing", mission.set_briefing, description="Testmission", blue_task="CAP und Strike")
    s("set_airbase_coalition", mission.set_airbase_coalition, "Kutaisi", "blue")
    s("set_country_coalition", groups.set_country_coalition, "Ukraine", "blue")

    # Bodengruppen, Schiffe, Statics, Vorlagen
    s("add_vehicle_group", groups.add_vehicle_group, "Russia", "T-72B", FRONT, group_name="Armor", group_size=4,
      formation="vee", skill_level="High")
    s("add_ship_group", groups.add_ship_group, "USA", "PERRY", SEA, group_name="Frigate")
    s("add_static", groups.add_static, "Russia", "FARP Tent", {"lat": 42.26, "lon": 42.72}, name="Tent")
    s("add_unit_to_group", groups.add_unit_to_group, "Armor")
    s("clone_group", groups.clone_group, "Armor", new_name="Armor 2", dx_m=800)
    s("move_group", groups.move_group, "Armor 2", dx_m=100, dy_m=50)
    s("modify_group", groups.modify_group, "Armor 2", late_activation=True, hidden=True)
    s("modify_unit", groups.modify_unit, "Armor-1" if False else read.get_group(mid, "Armor")["units"][0]["name"],
      heading_deg=90)
    s("make_troop_transport", groups.make_troop_transport, "Armor 2")
    s("add_template_group", groups.add_template_group, "SA-6 SAM Battery", "Russia", {"lat": 42.35, "lon": 42.9})
    for k in ("sa2", "sa3", "sa5", "sa10", "sa11", "hawk", "patriot", "nasams", "rapier"):
        side = "USA" if k in ("hawk", "patriot", "nasams", "rapier") else "Russia"
        s(f"create_{k}_site", getattr(sites, f"create_{k}_site"), side, {"lat": 42.4 + len(k) * 0.03, "lon": 43.1},
          heading_deg=240)
    s("create_ewr", sites.create_ewr, "Russia", {"lat": 42.6, "lon": 43.3})
    s("create_farp", sites.create_farp, "USA", {"lat": 42.05, "lon": 42.3}, name="FARP London",
      services=["fuel", "ammo"])

    # Flüge
    common = dict(country_name="USA")
    s("cap", flights.create_cap_flight_v2, aircraft_type="F-16C_50", patrol_start={"lat": 42.3, "lon": 42.2},
      patrol_end={"lat": 42.5, "lon": 42.0}, group_name="Viper CAP", start="cold", airfield="Batumi",
      loadout_name=None, default_loadout=True, **common)
    s("sweep", flights.create_fighter_sweep_flight_v2, aircraft_type="FA-18C_hornet",
      sweep_points=[{"lat": 42.6, "lon": 42.6}, {"lat": 42.8, "lon": 43.0}], group_name="Sweep",
      position=KUTAISI, **common)
    s("intercept", flights.create_intercept_flight_v2, country_name="Russia", aircraft_type="MiG-29S",
      intercept_point={"lat": 42.8, "lon": 42.2}, start="hot", airfield="Mineralnye Vody", group_name="Fulcrum")
    s("escort", flights.create_escort_flight_v2, aircraft_type="F-15C", escort_group="Viper CAP",
      position=BATUMI, group_name="Eagle Escort", **common)
    s("cas", flights.create_cas_flight, aircraft_type="A-10C_2", target_area=FRONT, position=KUTAISI,
      group_name="Hog", **common)
    s("ground_attack", flights.create_ground_attack_flight_v2, aircraft_type="F-16C_50", target_group="Armor",
      position=KUTAISI, group_name="Strike GA", **common)
    s("pinpoint", flights.create_pinpoint_strike_flight_v2, aircraft_type="F-16C_50",
      target_point={"lat": 42.3, "lon": 42.8}, position=KUTAISI, group_name="Pinpoint", **common)
    s("runway", flights.create_runway_attack_flight_v2, aircraft_type="F-15ESE", target_airfield="Sochi-Adler",
      position=KUTAISI, group_name="Runway", **common)
    s("antiship", flights.create_antiship_flight_v2, country_name="Russia", aircraft_type="Su-24M",
      target_group="Frigate", position={"lat": 43.5, "lon": 40.5}, group_name="Fencer")
    s("sead", flights.create_sead_flight_v2, aircraft_type="F-16C_50", target_group="SA-11 SAM Battery",
      position=KUTAISI, group_name="Weasel", **common)
    s("awacs", flights.create_awacs_flight_v2, aircraft_type="E-3A", orbit_start={"lat": 41.9, "lon": 42.0},
      orbit_end={"lat": 41.7, "lon": 42.5}, group_name="Magic", immortal=True, **common)
    s("tanker", flights.create_refuel_flight_v2, aircraft_type="KC-135", orbit_start={"lat": 41.95, "lon": 41.9},
      orbit_end={"lat": 41.75, "lon": 42.4}, tacan_channel=40, tacan_band="Y", tacan_callsign="TX1",
      group_name="Texaco", frequency_mhz=251.0, **common)
    s("recon", flights.create_recon_flight_v2, aircraft_type="MiG-25RBT", country_name="Russia",
      recon_points=[{"lat": 42.4, "lon": 42.5}], group_name="Foxbat")
    s("afac", flights.create_afac_flight_v2, aircraft_type="OH58D", orbit_point=FRONT, position=KUTAISI,
      group_name="Kiowa", altitude_m=500, **common)
    s("transport", flights.create_transport_flight, aircraft_type="UH-1H", embark_group="Armor 2",
      destination={"lat": 42.1, "lon": 42.4}, start="cold", airfield="Kutaisi", group_name="Huey", **common)
    s("untasked", flights.create_untasked_flight, aircraft_type="F-16C_50", start="cold", airfield="Kutaisi",
      group_name="Player", client=True, **common)

    # Flugdetails
    s("set_group_callsign", groups.set_group_callsign, "Player", "Enfield", 1)
    s("set_livery", groups.set_livery, "Player", "default")
    s("apply_loadout", loadouts.apply_loadout_from_library, "Weasel",
      next(x["name"] for x in loadouts.list_role_loadouts("F-16C_50", "SEAD")))
    s("set_payload", loadouts.set_payload, "Player", {"1": "AIM-9X", "9": "AIM-9X"})
    s("replace_payload", loadouts.replace_payload, "Player", "AIM-9X", "AIM-9M")
    s("clear_payload", loadouts.clear_payload, "Hog")
    s("list_radios", loadouts.list_radios, "Player")
    s("set_radio_channel_preset", loadouts.set_radio_channel_preset, "Player", 1, 2, 251.0)
    s("set_radio_presets", loadouts.set_radio_presets, "Player", {"1": {"3": 260.0}})
    s("reset_radio_presets", loadouts.reset_radio_presets, "Player")
    s("set_default_preset_channel", loadouts.set_default_preset_channel, "Player", 305.0)
    s("set_intra_flight_frequency", loadouts.set_intra_flight_frequency, "Player", 305.0)

    # Route und Tasks
    s("add_waypoint", route.add_waypoint, "Player", {"lat": 42.4, "lon": 42.6}, altitude_m=7000)
    s("add_waypoint_land", route.add_waypoint, "Player", waypoint_type="land", airfield="Kutaisi")
    s("modify_waypoint", route.modify_waypoint, "Player", 1, speed_kmh=850)
    s("add_task", route.add_task, "Player", "OptROE", {"value": "WeaponFree"}, waypoint_index=0)
    s("add_task_engage", route.add_task, "Viper CAP", "EngageTargets",
      {"max_distance": 60000, "targets": ["Air"]}, waypoint_index=0)
    s("add_task_attack", route.add_task, "Strike GA", "AttackGroup", {"group_id": "Armor 2"}, waypoint_index=1)
    s("modify_task", route.modify_task, "Player", 0, 0, {"value": 2})
    s("set_task_enabled", route.set_task_enabled, "Player", 0, 0, False)
    s("remove_task", route.remove_task, "Player", 0, 0)
    s("set_route_vehicles", route.set_route, "Armor", [{"position": {"lat": 42.2, "lon": 42.6},
                                                       "waypoint_type": "on_road"}])
    s("remove_waypoint", route.remove_waypoint, "Player", 1)
    s("get_route", read.get_route, "Viper CAP")

    # Zonen, Trigger, Goals
    s("add_zone", triggers.add_zone, "Ziel", FRONT, 3000)
    s("add_polygon_zone", triggers.add_polygon_zone, "Sektor", [
        {"lat": 42.0, "lon": 42.0}, {"lat": 42.0, "lon": 42.5}, {"lat": 42.4, "lon": 42.5}, {"lat": 42.4, "lon": 42.0}])
    s("modify_zone", triggers.modify_zone, "Ziel", radius_m=3500)
    s("add_trigger", triggers.add_trigger, "Spieler im Ziel", "once",
      [{"type": "UnitInZone", "unit": read.get_group(mid, "Player")["units"][0]["name"], "zone": "Ziel"}],
      [{"type": "MessageToAll", "text": "Ziel erreicht", "seconds": 10}, {"type": "SetFlag", "flag": 1}])
    s("add_trigger_start", triggers.add_trigger, "Start", "mission_start", [],
      [{"type": "DoScript", "text": "env.info('hello')"}])
    s("modify_trigger", triggers.modify_trigger, "Start", add_actions=[{"type": "MessageToAll", "text": "Los"}])
    s("list_triggers", triggers.list_triggers)
    s("add_triggered_action", triggers.add_triggered_action, "Armor", "OptAlarmState", {"value": 2})
    s("clear_scene_objects_in_zone", triggers.clear_scene_objects_in_zone, "Ziel", "trees")
    s("add_goal", triggers.add_goal, "blue", "Panzer zerstört", 50, [{"type": "GroupDead", "group": "Armor"}])
    s("add_coalition_attrition_goal", triggers.add_coalition_attrition_goal, "blue", ["Armor", "Armor 2"], 100)
    s("modify_goal", triggers.modify_goal, "blue", 0, score=60)
    s("get_goal", triggers.get_goal, "blue", 0)
    s("list_goals", triggers.list_goals)
    s("delete_goal", triggers.delete_goal, "blue", 1)

    # Zeichnungen
    s("draw_line", drawing.add_drawing_line_segment, BATUMI, KUTAISI, name="Linie")
    s("draw_lines", drawing.add_drawing_line_segments, [BATUMI, KUTAISI, FRONT], layer="Blue")
    s("draw_free", drawing.add_drawing_line_freeform, [BATUMI, KUTAISI, FRONT], layer="Red")
    s("draw_circle", drawing.add_drawing_circle, FRONT, 5000, name="Kreis")
    s("draw_oval", drawing.add_drawing_oval, FRONT, 4000, 2000, 45)
    s("draw_rect", drawing.add_drawing_rectangle, FRONT, 4000, 2000, 30, color="#00ff00ff")
    s("draw_poly", drawing.add_drawing_freeform_polygon, [BATUMI, KUTAISI, FRONT])
    s("draw_arrow", drawing.add_drawing_arrow, KUTAISI, 60, 20000)
    s("draw_oblong", drawing.add_drawing_oblong, BATUMI, KUTAISI, 3000)
    s("draw_text", drawing.add_drawing_text_box, FRONT, "FEBA")
    s("draw_icon", drawing.add_drawing_icon, FRONT, drawing.list_drawing_icons()[0])
    s("list_drawings", drawing.list_drawings)
    s("remove_drawing", drawing.remove_drawing, "Kreis")
    s("clear_layer", drawing.clear_layer, "Red")

    # Geometrie
    s("distance_between", geometry.distance_between, BATUMI, KUTAISI)
    s("heading_between", geometry.heading_between, BATUMI, KUTAISI)
    s("bearing_distance_from", geometry.bearing_distance_from, BATUMI, KUTAISI)
    s("point_from_heading", geometry.point_from_heading, BATUMI, 45, 10000)
    s("midpoint", geometry.midpoint, BATUMI, KUTAISI)
    s("lerp_point", geometry.lerp_point, BATUMI, KUTAISI, 0.25)
    s("random_point_within", geometry.random_point_within, zone_name="Sektor", count=3, seed=1)
    s("point_in_zone", geometry.point_in_zone, {"lat": 42.2, "lon": 42.2}, "Sektor")
    s("points_in_zone", geometry.points_in_zone, [{"lat": 42.2, "lon": 42.2}, BATUMI], "Ziel")

    # Gelände (ohne Kachel: nur Wasser über Landmaske)
    step("is_water_sea", terrain.is_water, SEA, mission_id=mid)
    step("is_water_land", terrain.is_water, KUTAISI, mission_id=mid)
    step("sample_terrain", terrain.sample_terrain, KUTAISI, theater="Caucasus")
    step("list_terrain_tiles", terrain.list_terrain_tiles)

    # Warehouses, Ressourcen, Raw
    s("list_warehouses", warehouses.list_warehouses, only_limited=False)
    s("set_warehouse_properties", warehouses.set_warehouse_properties, "Kutaisi", unlimited_fuel=False,
      jet_fuel_t=50)
    s("get_warehouse", warehouses.get_warehouse, "Kutaisi")
    s("add_warehouse_supplier", warehouses.add_warehouse_supplier, "Kutaisi", "Batumi")
    s("remove_warehouse_supplier", warehouses.remove_warehouse_supplier, "Kutaisi", "Batumi")
    tmpimg = Path(tempfile.gettempdir()) / "dcs_mcp_test.png"
    tmpimg.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                     "1f15c4890000000a49444154789c6300010000050001"
                                     "0d0a2db40000000049454e44ae426082"))
    s("add_briefing_picture", mission.add_briefing_picture, "blue", str(tmpimg))
    s("add_kneeboard_image", mission.add_kneeboard_image, str(tmpimg))
    s("add_aircraft_kneeboard", mission.add_aircraft_kneeboard, "F-16C_50", str(tmpimg))
    s("add_resource", mission.add_resource, str(tmpimg))
    s("list_resources", mission.list_resources)
    s("get_raw_lua", raw.get_raw_lua, "weather.clouds")
    s("set_raw_lua", raw.set_raw_lua, "weather.season.temperature", 18)
    s("get_raw_lua_after", raw.get_raw_lua, "weather.season.temperature")

    # Lesen nach Aufbau
    s("summarize_mission", read.summarize_mission)
    s("get_mission_info", read.get_mission_info)
    s("list_groups", read.list_groups, coalition="blue")
    s("find_groups_by_name", read.find_groups_by_name, "armor")
    s("find_groups_near", read.find_groups_near, FRONT, 30)
    s("get_unit", read.get_unit, read.get_group(mid, "Player")["units"][0]["name"])
    s("list_helipads", read.list_helipads)

    # Prüfung, Speichern, Neuladen
    s("validate", report.validate)
    rep = s("mission_report", report.mission_report)
    path = OUT / "full_test.miz"
    s("save_miz", session.save_miz, str(path))
    s("list_kneeboards", mission.list_kneeboards)
    mid2 = step("open_miz", session.open_miz, str(path))["mission_id"]
    step("validate_reloaded", report.validate, mid2)
    step("save_again_preserve", session.save_miz, mid2, str(OUT / "full_test_resaved.miz"))
    step("build_diagnostic_miz", install.build_diagnostic_miz, mid2, keep_groups=["Player"],
         path=str(OUT / "diag.miz"))
    step("delete_group", groups.delete_group, mid2, "Armor 2")
    step("delete_zone", triggers.delete_zone, mid2, "Sektor")
    step("delete_trigger", triggers.delete_trigger, mid2, "Start")
    step("validate_after_delete", report.validate, mid2)

    # Installation
    step("get_server_version", install.get_server_version)
    step("dcs_install_report", install.dcs_install_report)
    step("mission_authoring_guide", install.mission_authoring_guide)
    step("list_sessions", session.list_sessions)
    for m_ in [x["mission_id"] for x in session.list_sessions()]:
        session.close_miz(m_)

    ok = sum(1 for r in RESULTS if r[1])
    for name, good, info in RESULTS:
        if not good:
            print(f"FAIL {name}: {info}")
    print(f"\n{ok}/{len(RESULTS)} Schritte ok")
    if rep:
        print("Report-Fehler:", [e["message"] for e in rep["errors"]])
        print("Report-Warnungen:", [w["message"] for w in rep["warnings"]][:15])
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
