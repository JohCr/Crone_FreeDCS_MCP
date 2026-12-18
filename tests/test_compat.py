"""Compatibility tests for missions newer/older than pydcs 1.0.0:
unknown countries, unknown trigger predicates, missing ME defaults, unsupported maps.

Usage: uv run python tests/test_compat.py   (writes only to tests/out)
"""

from __future__ import annotations

import copy
import sys
import zipfile
from pathlib import Path
from typing import Any

from dcs import countries

from dcs_mcp_local import compat, tools  # noqa: F401
from dcs_mcp_local.core import SESSIONS, mission, read_miz_tables, rewrite_miz_table
from dcs_mcp_local.tools import flights, groups, raw, read, session, triggers

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
RESULTS: list[tuple[str, bool, str]] = []


def ok(name: str, cond: Any, info: Any = "") -> None:
    RESULTS.append((name, bool(cond), str(info)[:200]))
    print(("OK  " if cond else "FAIL"), name, str(info)[:200])


def raises(fn, *a, exc=ValueError, contains: str = "", **kw) -> bool:
    try:
        fn(*a, **kw)
    except exc as e:
        return contains in str(e)
    return False


def _build_miz(filename: str, setup=None, mutate=None, extra_zip: dict[str, bytes] | None = None) -> str:
    mid = session.new_miz("Caucasus")["mission_id"]
    if setup is not None:
        setup(mid)
    dst = OUT / filename
    session.save_miz(mid, path=str(dst))
    session.close_miz(mid)
    if mutate is not None:
        tables = read_miz_tables(str(dst))
        mutate(tables["mission"])
        rewrite_miz_table(str(dst), "mission", tables["mission"])
    if extra_zip:
        with zipfile.ZipFile(dst, "a", zipfile.ZIP_DEFLATED) as z:
            for arc, data in extra_zip.items():
                if arc not in z.namelist():
                    z.writestr(arc, data)
    return str(dst)


# --------------------------------------------------------------------------- #
# 1) Unknown country IDs (coalitions-only placeholder, named country, upgrade)
# --------------------------------------------------------------------------- #
def _mutate_countries(m: dict) -> None:
    neutrals = m["coalitions"]["neutrals"]
    neutrals[max(neutrals, default=0) + 1] = 93
    red_list = m["coalitions"]["red"]
    red_list[max(red_list, default=0) + 1] = 99
    red_countries = m["coalition"]["red"]["country"]
    red_countries[max(red_countries, default=0) + 1] = {
        "id": 99,
        "name": "Testistan",
        "vehicle": {
            "group": {
                1: {
                    "visible": False,
                    "tasks": {},
                    "uncontrollable": False,
                    "task": "Ground Nothing",
                    "groupId": 500,
                    "start_time": 0,
                    "hidden": False,
                    "units": {
                        1: {
                            "type": "T-72B",
                            "transportable": {"randomTransportable": False},
                            "unitId": 500,
                            "skill": "Average",
                            "y": 600000,
                            "x": -300000,
                            "name": "Testistan Tank 1",
                            "heading": 0,
                            "playerCanDrive": False,
                            "psi": 0,
                        }
                    },
                    "y": 600000,
                    "x": -300000,
                    "name": "Testistan Armor",
                    "route": {
                        "points": {
                            1: {
                                "alt": 10,
                                "type": "Turning Point",
                                "ETA": 0,
                                "alt_type": "BARO",
                                "formation_template": "",
                                "y": 600000,
                                "x": -300000,
                                "name": "",
                                "ETA_locked": False,
                                "speed": 0,
                                "action": "Off Road",
                                "task": {"id": "ComboTask", "params": {"tasks": {}}},
                                "speed_locked": True,
                            }
                        }
                    },
                }
            }
        },
    }


countries_miz = _build_miz("compat_countries.miz", mutate=_mutate_countries)
r_ctry = session.open_miz(countries_miz)
mid_c = r_ctry["mission_id"]
ok("unknown countries listed",
   {"id": 93, "name": "Country 93"} in r_ctry.get("unknown_countries", [])
   and {"id": 99, "name": "Testistan"} in r_ctry.get("unknown_countries", []),
   r_ctry.get("unknown_countries"))
grp_t = read.get_group(mid_c, "Testistan Armor")
ok("unknown named country loads group", grp_t["country"] == "Testistan", grp_t.get("country"))

countries_saved = str(OUT / "compat_countries_saved.miz")
session.save_miz(mid_c, path=countries_saved)
session.close_miz(mid_c)

tbl_c = read_miz_tables(countries_saved)["mission"]
ok("save keeps country 93 in neutrals",
   93 in tbl_c["coalitions"]["neutrals"].values(),
   list(tbl_c["coalitions"]["neutrals"].values())[-5:])
mid_c2 = session.open_miz(countries_saved)["mission_id"]
ok("reopen saved countries mission",
   read.get_group(mid_c2, "Testistan Armor")["country"] == "Testistan")
session.close_miz(mid_c2)

# Upgrade placeholder "Country 93" -> "NewNation" when a later mission names it
def _mutate_country_93_named(m: dict) -> None:
    red_list = m["coalitions"]["red"]
    red_list[max(red_list, default=0) + 1] = 93
    red_countries = m["coalition"]["red"]["country"]
    red_countries[max(red_countries, default=0) + 1] = {"id": 93, "name": "NewNation"}


upgrade_miz = _build_miz("compat_countries_upgrade.miz", mutate=_mutate_country_93_named)
r_upg = session.open_miz(upgrade_miz)
ok("placeholder country upgraded to real name",
   countries.country_dict[93].name == "NewNation"
   and "Country 93" not in countries.countries_by_name
   and countries.countries_by_name.get("NewNation") is countries.country_dict[93]
   and {"id": 93, "name": "NewNation"} in r_upg.get("unknown_countries", []),
   {"dict_name": countries.country_dict[93].name, "added": r_upg.get("unknown_countries")})
ok("upgraded country appears in mission coalition",
   "NewNation" in read.get_mission_info(r_upg["mission_id"])["coalitions"]["red"])
session.close_miz(r_upg["mission_id"])


# --------------------------------------------------------------------------- #
# 2) Unknown trigger actions & conditions (trigrules + goals + fallback + raw)
# --------------------------------------------------------------------------- #
def _setup_triggers(mid: str) -> None:
    groups.add_vehicle_group(mid, "Russia", "T-72B", {"lat": 42.1, "lon": 42.1}, group_name="Trig Armor")
    triggers.add_zone(mid, "Trig Zone", {"lat": 42.1, "lon": 42.1}, radius_m=500)


def _mutate_triggers(m: dict) -> None:
    russia = next(c for c in m["coalition"]["red"]["country"].values() if c["name"] == "Russia")
    trig_g = next(iter(russia["vehicle"]["group"].values()))
    gid = trig_g["groupId"]
    uid = trig_g["units"][1]["unitId"]
    zid = m["triggers"]["zones"][1]["zoneId"]
    m["trigrules"] = {
        1: {
            "comment": "Unknown actions",
            "colorItem": "0xffffffff",
            "eventlist": "",
            "predicate": "triggerOnce",
            "rules": {
                1: {
                    "predicate": "c_group_member_fuel_less",
                    "group": gid,
                    "fuel_percent": 25,
                    "members_number": 1,
                },
            },
            "actions": {
                1: {"predicate": "a_user_draw_show", "coalitionlist": "blue", "rolelist": "all"},
                2: {"predicate": "a_shelling_zone", "zone": zid, "TNT": 100, "shells_count": 5},
                3: {"predicate": "a_shelling_zone", "zone": zid, "TNT": 250, "shells_count": 12},
                4: {"predicate": "a_unit_set_life_percentage", "unit": uid, "life_percents": 50},
                5: {"predicate": "a_effect_smoke_stop", "name": "smoke1"},
            },
        }
    }
    m["trig"] = {
        "conditions": {1: f"return(c_group_member_fuel_less({gid}, 25, 1) )"},
        "actions": {
            1: (f'a_user_draw_show("blue", "all");a_shelling_zone({zid}, 100, 5);'
                f'a_shelling_zone({zid}, 250, 12);a_unit_set_life_percentage({uid}, 50);'
                f'a_effect_smoke_stop("smoke1"); mission.trig.func[1]=nil;')
        },
        "func": {1: "if mission.trig.conditions[1]() then mission.trig.actions[1]() end"},
        "flag": {1: True},
        "events": {},
        "custom": {},
        "customStartup": {},
        "funcStartup": {},
    }
    m["goals"] = {
        1: {
            "side": "BLUE",
            "score": 100,
            "predicate": "score",
            "comment": "Fuel goal",
            "rules": {
                1: {
                    "predicate": "c_group_member_fuel_less",
                    "group": gid,
                    "fuel_percent": 30,
                    "members_number": 1,
                }
            },
        }
    }
    m["result"] = {
        "total": 1,
        "blue": {
            "conditions": {1: f"return(c_group_member_fuel_less({gid}, 30, 1) )"},
            "actions": {1: "a_set_mission_result(100)"},
            "func": {1: "if mission.result.blue.conditions[1]() then mission.result.blue.actions[1]() end"},
        },
        "red": {"conditions": {}, "actions": {}, "func": {}},
        "offline": {"conditions": {}, "actions": {}, "func": {}},
    }


triggers_miz = _build_miz("compat_triggers.miz", setup=_setup_triggers, mutate=_mutate_triggers)
orig_trig_tbl = read_miz_tables(triggers_miz)["mission"]
r_trig = session.open_miz(triggers_miz)
mid_t = r_trig["mission_id"]

repaired_str = " ".join(r_trig.get("repaired_lua_files", []))
ok("unknown predicates reported in repaired_lua_files",
   all(p in repaired_str for p in (
       "a_user_draw_show", "a_shelling_zone", "a_unit_set_life_percentage",
       "a_effect_smoke_stop", "c_group_member_fuel_less")),
   repaired_str)

lt = triggers.list_triggers(mid_t)
lg = triggers.list_goals(mid_t)
ok("list_triggers returns pass-through items",
   len(lt) == 1 and len(lt[0]["actions"]) == 5 and lt[0]["actions"][2]["params"]["TNT"] == 250,
   lt)
ok("list_goals returns pass-through condition",
   len(lg) == 1 and lg[0]["rules"][0]["predicate"] == "c_group_member_fuel_less"
   and lg[0]["rules"][0]["params"]["fuel_percent"] == 30,
   lg)

vocab_act = {x["type"] for x in triggers.list_trigger_vocabulary("action")}
vocab_cond = {x["type"] for x in triggers.list_trigger_vocabulary("condition")}
ok("vocab excludes PassThrough classes",
   "PassThroughAction" not in vocab_act and "PassThroughCondition" not in vocab_cond)

triggers_saved = str(OUT / "compat_triggers_saved.miz")
session.save_miz(mid_t, path=triggers_saved)
with zipfile.ZipFile(triggers_saved) as z:
    saved_mission_txt = z.read("mission").decode("utf-8")
ok("saved mission has no __dcs_mcp_call", compat.CALL_KEY not in saved_mission_txt)

saved_trig_tbl = read_miz_tables(triggers_saved)["mission"]
ok("trigrules params preserved verbatim",
   saved_trig_tbl["trigrules"] == orig_trig_tbl["trigrules"],
   saved_trig_tbl["trigrules"])
ok("goals params preserved verbatim",
   saved_trig_tbl["goals"] == orig_trig_tbl["goals"],
   saved_trig_tbl["goals"])
ok("trig actions Lua calls preserved verbatim",
   saved_trig_tbl["trig"]["actions"][1] == orig_trig_tbl["trig"]["actions"][1],
   saved_trig_tbl["trig"]["actions"][1])
ok("trig conditions Lua call preserved verbatim",
   saved_trig_tbl["trig"]["conditions"][1] == orig_trig_tbl["trig"]["conditions"][1],
   saved_trig_tbl["trig"]["conditions"][1])
ok("result conditions Lua call preserved verbatim",
   saved_trig_tbl["result"]["blue"]["conditions"][1] == orig_trig_tbl["result"]["blue"]["conditions"][1],
   saved_trig_tbl["result"]["blue"]["conditions"][1])

# set_raw_lua (reload_through_file) must retain original Lua call
raw.set_raw_lua(mid_t, "weather.wind.atGround.speed", 5)
triggers_after_raw = str(OUT / "compat_triggers_after_raw.miz")
session.save_miz(mid_t, path=triggers_after_raw)
after_raw_tbl = read_miz_tables(triggers_after_raw)["mission"]
ok("set_raw_lua keeps pass-through Lua calls",
   after_raw_tbl["trig"]["actions"][1] == orig_trig_tbl["trig"]["actions"][1]
   and after_raw_tbl["trig"]["conditions"][1] == orig_trig_tbl["trig"]["conditions"][1]
   and after_raw_tbl["result"]["blue"]["conditions"][1] == orig_trig_tbl["result"]["blue"]["conditions"][1],
   after_raw_tbl["trig"]["actions"][1])
session.close_miz(mid_t)

# Fallback call reconstruction when trig is missing/empty
def _strip_trig(m: dict) -> None:
    m["trig"]["actions"] = {}
    m["trig"]["conditions"] = {}
    m["result"]["blue"]["conditions"] = {}


triggers_notrig = _build_miz("compat_triggers_notrig.miz", setup=_setup_triggers,
                             mutate=lambda m: (_mutate_triggers(m), _strip_trig(m)))
r_nt = session.open_miz(triggers_notrig)
nt_saved = str(OUT / "compat_triggers_notrig_saved.miz")
session.save_miz(r_nt["mission_id"], path=nt_saved)
session.close_miz(r_nt["mission_id"])
nt_tbl = read_miz_tables(nt_saved)["mission"]
ok("fallback reconstructs ME call order when trig missing",
   'a_user_draw_show("blue", "all")' in nt_tbl["trig"]["actions"][1]
   and 'a_shelling_zone(' in nt_tbl["trig"]["actions"][1]
   and 'c_group_member_fuel_less(' in nt_tbl["trig"]["conditions"][1],
   nt_tbl["trig"]["actions"][1])
ok("fallback handles c_group_member_fuel_higher and ignores KeyDict_comment",
   compat._fallback_call({
       "predicate": "c_group_member_fuel_higher",
       "members_number": 2,
       "fuel_percent": 50,
       "group": 7,
       "KeyDict_comment": "ignored",
   }) == "c_group_member_fuel_higher(7, 50, 2)")


# --------------------------------------------------------------------------- #
# 3) Missing ME defaults (value, groupName, altitude, horzAlignment + friends)
# --------------------------------------------------------------------------- #
def _setup_defaults(mid: str) -> None:
    groups.add_vehicle_group(mid, "USA", "M-1 Abrams", {"lat": 42.2, "lon": 42.2}, group_name="Target Armor")
    flights.create_untasked_flight(mid, "USA", "A-10C_2", position={"lat": 42.0, "lon": 42.0},
                                   start="air", group_name="FAC-1")
    flights.create_untasked_flight(mid, "USA", "KC135MPRS", position={"lat": 42.1, "lon": 42.1},
                                   start="air", altitude_m=4500, speed_kmh=540, group_name="Tanker-1")
    triggers.add_zone(mid, "Target Zone", {"lat": 42.2, "lon": 42.2}, radius_m=500)


def _mutate_defaults(m: dict) -> None:
    usa = next(c for c in m["coalition"]["blue"]["country"].values() if c["name"] == "USA")
    target_g = next(g for g in usa["vehicle"]["group"].values() if g["name"] == "Target Armor")
    target_gid = target_g["groupId"]
    target_uid = target_g["units"][1]["unitId"]
    zid = m["triggers"]["zones"][1]["zoneId"]

    fac_g = next(g for g in usa["plane"]["group"].values() if g["name"] == "FAC-1")
    # Missing groupName on waypoint FAC_AttackGroup + group triggered action FAC_AttackGroup
    fac_g["route"]["points"][1]["task"]["params"]["tasks"][1] = {
        "enabled": True,
        "auto": False,
        "id": "FAC_AttackGroup",
        "number": 1,
        "params": {"groupId": target_gid},
    }
    fac_g["tasks"] = {
        1: {
            "enabled": True,
            "auto": False,
            "id": "FAC_AttackGroup",
            "number": 1,
            "params": {"groupId": 999999},
        }
    }

    tanker_g = next(g for g in usa["plane"]["group"].values() if g["name"] == "Tanker-1")
    # Missing altitude and speed on RecoveryTanker while altitudeEdited=False
    tanker_g["route"]["points"][1]["task"]["params"]["tasks"][1] = {
        "enabled": True,
        "auto": False,
        "id": "RecoveryTanker",
        "number": 1,
        "params": {
            "groupId": target_gid,
            "altitudeEdited": False,
            "speedEdited": False,
        },
    }

    m["trigrules"] = {
        1: {
            "comment": "Missing defaults",
            "colorItem": "0xffffffff",
            "eventlist": "",
            "predicate": "triggerOnce",
            "rules": {
                1: {"predicate": "c_flag_equals", "flag": "1"},
                2: {"predicate": "c_dead_zone", "zone": zid},
            },
            "actions": {
                1: {"predicate": "a_add_radio_item", "radiotext": "Radio 1", "flag": "2"},
                2: {"predicate": "a_add_radio_item_for_coalition", "coalitionlist": "blue",
                    "radiotext": "Radio 2", "flag": "3"},
                3: {"predicate": "a_add_radio_item_for_group", "group": target_gid,
                    "radiotext": "Radio 3", "flag": "4"},
                4: {"predicate": "a_signal_flare", "zone": zid, "color": 0, "bearing": 90},
                5: {"predicate": "a_out_picture", "file": "ResKey_Pic_1", "seconds": 5},
                6: {"predicate": "a_out_picture_s", "coalitionlist": "blue",
                    "file": "ResKey_Pic_1", "seconds": 5},
                7: {"predicate": "a_out_text_delay", "text": "Hello", "seconds": 5},
                8: {"predicate": "a_out_text_delay_u", "unit": target_uid, "text": "Unit hello", "seconds": 5},
            },
        }
    }
    m["goals"] = {
        1: {
            "side": "BLUE",
            "score": 50,
            "predicate": "score",
            "comment": "Dead zone goal",
            "rules": {1: {"predicate": "c_dead_zone", "zone": zid}},
        }
    }


defaults_miz = _build_miz(
    "compat_defaults.miz",
    setup=_setup_defaults,
    mutate=_mutate_defaults,
    extra_zip={
        "l10n/DEFAULT/mapResource": 'mapResource =\n{\n\t["ResKey_Pic_1"] = "pic.png",\n}\n',
        "l10n/DEFAULT/pic.png": b"PNGDATA",
    },
)
r_def = session.open_miz(defaults_miz)
mid_d = r_def["mission_id"]
m_def = mission(mid_d)
ok("missing-defaults mission opens", mid_d in SESSIONS)

fac_tasks = m_def.find_group("FAC-1").points[0].tasks
ok("FAC_AttackGroup resolves real groupName",
   fac_tasks and fac_tasks[0].params.get("groupName") == "Target Armor",
   fac_tasks[0].params if fac_tasks else None)
fac_trig_tasks = m_def.find_group("FAC-1").tasks
ok("FAC_AttackGroup triggered action handles missing target group",
   fac_trig_tasks and fac_trig_tasks[0].params.get("groupName") == "",
   fac_trig_tasks[0].params if fac_trig_tasks else None)

tanker_tasks = m_def.find_group("Tanker-1").points[0].tasks
ok("RecoveryTanker fills altitude/speed and keeps altitudeEdited=False",
   tanker_tasks
   and tanker_tasks[0].params.get("altitude") == 4500
   and tanker_tasks[0].params.get("speed") == 150
   and tanker_tasks[0].params.get("altitudeEdited") is False,
   tanker_tasks[0].params if tanker_tasks else None)

defaults_saved = str(OUT / "compat_defaults_saved.miz")
session.save_miz(mid_d, path=defaults_saved)
session.close_miz(mid_d)

r_def2 = session.open_miz(defaults_saved)
ok("reopen saved defaults mission", len(triggers.list_triggers(r_def2["mission_id"])) == 1)
session.close_miz(r_def2["mission_id"])

# Verify zero keys from original compat_defaults.miz were lost
orig_def = read_miz_tables(defaults_miz)["mission"]
saved_def = read_miz_tables(defaults_saved)["mission"]


def _missing(a, b, path=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        if a and all(isinstance(v, dict) and "name" in v and "id" in v for v in a.values()):
            a = {v["name"]: v for v in a.values()}
            b = {v["name"]: v for v in b.values()}
        for k, v in a.items():
            if k not in b:
                out.append(f"{path}.{k}")
            else:
                out += _missing(v, b[k], f"{path}.{k}")
    return out


lost_def = _missing(orig_def, saved_def, "mission")
ok("defaults roundtrip loses zero keys", len(lost_def) == 0, lost_def)


# --------------------------------------------------------------------------- #
# 4) Extra terrains (Iraq, MarianaIslandsWWII) & genuinely unknown theatre error
# --------------------------------------------------------------------------- #
from dcs_mcp_local.core import to_point as _to_point  # noqa: E402

theaters = session.list_theaters()
ok("list_theaters includes Iraq and MarianaIslandsWWII",
   "Iraq" in theaters and "MarianaIslandsWWII" in theaters, theaters)

iraq_miz = _build_miz("compat_iraq.miz", mutate=lambda m: m.__setitem__("theatre", "Iraq"))
r_i = session.open_miz(iraq_miz)
mid_i = r_i["mission_id"]
m_i = mission(mid_i)
baghdad = _to_point(m_i, {"lat": 33.257089, "lon": 44.223899})
ok("Iraq opens & projects Baghdad datum accurately",
   m_i.terrain.miz_theatre_name == "Iraq" and abs(baghdad.x) < 1.0 and abs(baghdad.y) < 1.0,
   (baghdad.x, baghdad.y))
iraq_saved = str(OUT / "compat_iraq_saved.miz")
session.save_miz(mid_i, path=iraq_saved)
session.close_miz(mid_i)
orig_i = read_miz_tables(iraq_miz)["mission"]
saved_i = read_miz_tables(iraq_saved)["mission"]
ok("Iraq roundtrip keeps theatre and loses zero keys",
   saved_i.get("theatre") == "Iraq" and len(_missing(orig_i, saved_i, "mission")) == 0,
   saved_i.get("theatre"))

mw_miz = _build_miz("compat_marianas_wwii.miz", mutate=lambda m: m.__setitem__("theatre", "MarianaIslandsWWII"))
r_mw = session.open_miz(mw_miz)
mw_saved = str(OUT / "compat_marianas_wwii_saved.miz")
session.save_miz(r_mw["mission_id"], path=mw_saved)
session.close_miz(r_mw["mission_id"])
ok("MarianaIslandsWWII opens and roundtrips theatre",
   read_miz_tables(mw_saved)["mission"].get("theatre") == "MarianaIslandsWWII")

atlantis_miz = _build_miz("compat_atlantis.miz", mutate=lambda m: m.__setitem__("theatre", "Atlantis"))
ok("Unknown map (Atlantis) raises clear error naming map and supported maps",
   raises(session.open_miz, atlantis_miz, contains="Atlantis")
   and raises(session.open_miz, atlantis_miz, contains="Supported maps:"))

# --------------------------------------------------------------------------- #
# 5) Cold-start UnitPayloads (_globals), empty triggers={}, CJTF & roundtrip
# --------------------------------------------------------------------------- #
import shutil  # noqa: E402
import tempfile  # noqa: E402
from dcs import helicopters  # noqa: E402
from dcs.payloads import PayloadDirectories  # noqa: E402
from dcs.unittype import FlyingType  # noqa: E402

uh1h_miz = _build_miz(
    "compat_uh1h_payload.miz",
    setup=lambda mid_: flights.create_untasked_flight(
        mid_, "USA", "UH-1H", start="air", position={"lat": 42.1, "lon": 42.1}, group_name="HueyCold"
    ),
)
tmp_pay = Path(tempfile.mkdtemp(prefix="dcs_pay_test_"))
orig_preferred = PayloadDirectories.preferred
orig_cache = FlyingType._payload_cache
orig_payloads = helicopters.UH_1H.payloads
try:
    (tmp_pay / "UH-1H.lua").write_text(
        'local unitPayloads = {\n'
        '  ["name"] = "UH-1H",\n'
        '  ["unitType"] = "UH-1H",\n'
        '  ["payloads"] = {\n'
        '    [1] = {\n'
        '      ["name"] = "Cold Start Test",\n'
        '      ["pylons"] = {},\n'
        '      ["tasks"] = { [1] = CAS },\n'
        '    },\n'
        '  },\n'
        '}\n'
        'return unitPayloads\n',
        encoding="utf-8",
    )
    PayloadDirectories.set_preferred(tmp_pay)
    FlyingType._payload_cache = None
    helicopters.UH_1H.payloads = None
    r_uh = session.open_miz(uh1h_miz)
    ok("cold-start UH-1H open_miz loads UnitPayloads with _globals",
       r_uh["mission_id"] in SESSIONS
       and "Cold Start Test" in (helicopters.UH_1H.payloads or {})
       and 31 in (helicopters.UH_1H.payloads["Cold Start Test"].get("tasks") or {}).values(),
       helicopters.UH_1H.payloads)
    session.close_miz(r_uh["mission_id"])
finally:
    PayloadDirectories.preferred = orig_preferred
    FlyingType._payload_cache = orig_cache
    helicopters.UH_1H.payloads = orig_payloads
    shutil.rmtree(tmp_pay, ignore_errors=True)


def _mutate_empty_triggers(m: dict) -> None:
    m["triggers"] = {}
    m["version"] = 23


empty_trig_miz = _build_miz("compat_empty_triggers.miz", mutate=_mutate_empty_triggers)
r_et = session.open_miz(empty_trig_miz)
mid_et = r_et["mission_id"]
et_saved = str(OUT / "compat_empty_triggers_saved.miz")
session.save_miz(mid_et, path=et_saved)
et_in_sess = mid_et in SESSIONS
et_zones_open = len(mission(mid_et).triggers.zones())
session.close_miz(mid_et)
r_et2 = session.open_miz(et_saved)
et_zones_reopen = len(mission(r_et2["mission_id"]).triggers.zones())
session.close_miz(r_et2["mission_id"])
ok("empty triggers={} (v23) opens, saves & reopens without KeyError: 'zones'",
   et_in_sess and et_zones_open == 0 and et_zones_reopen == 0,
   (et_in_sess, et_zones_open, et_zones_reopen))


def _mutate_cjtf_statics(m: dict) -> None:
    neutrals_list = m["coalitions"]["neutrals"]
    m["coalitions"]["neutrals"] = {i: v for i, v in enumerate((c for c in neutrals_list.values() if c != 80), 1)}
    blue_list = m["coalitions"]["blue"]
    if 80 not in blue_list.values():
        blue_list[max(blue_list, default=0) + 1] = 80
    blue_countries = m["coalition"]["blue"]["country"]

    def _st(gid: int, name: str, x: float, y: float, extra: dict | None = None) -> dict:
        d = {
            "heading": 0, "groupId": gid, "name": name, "y": y, "x": x,
            "route": {"points": {1: {"alt": 0, "type": "", "name": "", "y": y, "x": x,
                                     "speed": 0, "formation_template": "", "action": ""}}},
            "units": {1: {"type": "FARP Tent", "unitId": gid, "y": y, "x": x,
                          "name": f"{name} Unit 1", "heading": 0, "category": "Fortifications"}},
            "dead": False,
        }
        if extra:
            d.update(extra)
        return d

    blue_countries[max(blue_countries, default=0) + 1] = {
        "id": 80,
        "name": "CJTF Blue",
        "custom_country_flag": True,
        "static": {
            "group": {
                1: _st(701, "CJTF Static A", -300000, 600000, {"custom_static_key": "keep"}),
                2: _st(702, "CJTF Static B", -300500, 600500),
            }
        },
    }


cjtf_miz = _build_miz("compat_cjtf_statics.miz", mutate=_mutate_cjtf_statics)
r_cj = session.open_miz(cjtf_miz)
mid_cj = r_cj["mission_id"]
cj_saved = str(OUT / "compat_cjtf_statics_saved.miz")
session.save_miz(mid_cj, path=cj_saved)
session.close_miz(mid_cj)
orig_cj = read_miz_tables(cjtf_miz)["mission"]
saved_cj = read_miz_tables(cj_saved)["mission"]
saved_c80 = next((c for c in saved_cj["coalition"]["blue"]["country"].values() if c.get("id") == 80), {})
ok("restore_missing preserves custom keys on CJTF Blue across pydcs rename",
   saved_c80.get("name") == "Combined Joint Task Forces Blue"
   and saved_c80.get("custom_country_flag") is True
   and any(g.get("custom_static_key") == "keep" for g in saved_c80.get("static", {}).get("group", {}).values()),
   saved_c80)

tests_dir = str(Path(__file__).resolve().parent)
if tests_dir not in sys.path:
    sys.path.insert(0, tests_dir)
from roundtrip import missing as rt_missing  # noqa: E402

swapped_cj = copy.deepcopy(saved_cj)
sw_c80 = next(c for c in swapped_cj["coalition"]["blue"]["country"].values() if c.get("id") == 80)
sg_map = sw_c80["static"]["group"]
sg_map[1], sg_map[2] = sg_map[2], sg_map[1]
lost_cj = rt_missing(orig_cj, swapped_cj, "mission")
ok("roundtrip missing() matches CJTF rename and reordered statics with 0 lost keys",
   lost_cj == [],
   lost_cj)

# --------------------------------------------------------------------------- #
# 6) DoScript literal Lua text (no dictionary key / KeyDict_text / getValueDictByKey)
# --------------------------------------------------------------------------- #
from lupa import lua51  # noqa: E402
from dcs_mcp_local import paths as _paths  # noqa: E402
from dcs_mcp_local.tools import terrain as _ttools  # noqa: E402

doscript_src = 'env.info("hello")\nlocal x = \'ok\''
doscript_miz = _build_miz(
    "compat_doscript_literal.miz",
    setup=lambda mid_: triggers.add_trigger(
        mid_, "RunLiteral", "once",
        conditions=[{"type": "TimeAfter", "seconds": 1}],
        actions=[{"type": "DoScript", "text": doscript_src}],
    ),
)
with zipfile.ZipFile(doscript_miz) as _dz:
    ds_dict_lua = _dz.read("l10n/DEFAULT/dictionary").decode("utf-8")
ds_tables = read_miz_tables(doscript_miz)["mission"]
ds_rule_act = ds_tables["trigrules"][1]["actions"][1]
ds_trig_act = ds_tables["trig"]["actions"][1]
_lua51 = lua51.LuaRuntime()
_captured_lua: list[str] = []
_lua51.globals()["a_do_script"] = lambda s: _captured_lua.append(s)
_lua51.execute(f"mission = {{ trig = {{ actions = {{ [1] = '' }}, func = {{}} }} }};\n{ds_trig_act}")
# Better: compile & run the saved trig.actions[1] string inside Lua 5.1 directly
_captured_lua.clear()
_fn, _err = _lua51.eval("function(c) return loadstring(c), nil end")(ds_trig_act)
_fn()
ok("DoScript saves literal Lua text in trigrules & trig.actions (no dictionary lookup)",
   ds_rule_act.get("text") == doscript_src
   and "KeyDict_text" not in ds_rule_act
   and "getValueDictByKey" not in ds_trig_act
   and _captured_lua == [doscript_src]
   and doscript_src not in ds_dict_lua,
   (ds_rule_act, ds_trig_act, _captured_lua))

r_ds = session.open_miz(doscript_miz)
mid_ds = r_ds["mission_id"]
ds_trigs = triggers.list_triggers(mid_ds)
ds_saved = str(OUT / "compat_doscript_literal_saved.miz")
session.save_miz(mid_ds, path=ds_saved)
session.close_miz(mid_ds)
ds_saved_tbl = read_miz_tables(ds_saved)["mission"]
with zipfile.ZipFile(ds_saved) as _dz2:
    ds_saved_dict_lua = _dz2.read("l10n/DEFAULT/dictionary").decode("utf-8")
ds_rt_lost = rt_missing(ds_tables, ds_saved_tbl, "mission")
ok("DoScript roundtrips without externalizing to dictionary or adding KeyDict_text",
   doscript_src not in ds_saved_dict_lua
   and "ActionText" not in ds_saved_dict_lua
   and ds_trigs[0]["actions"][0]["params"].get("text") == doscript_src
   and "KeyDict_text" not in ds_saved_tbl["trigrules"][1]["actions"][1]
   and "getValueDictByKey" not in ds_saved_tbl["trig"]["actions"][1]
   and ds_rt_lost == [],
   (ds_saved_dict_lua, ds_trigs, ds_rt_lost))


def _mutate_legacy_doscript(m: dict) -> None:
    m["trigrules"] = {
        1: {
            "comment": "LegacyDoScript",
            "colorItem": "0xffffffff",
            "eventlist": "",
            "predicate": "triggerOnce",
            "rules": {},
            "actions": {
                1: {"predicate": "a_do_script", "KeyDict_text": "DictKey_Translation_99", "text": "DictKey_Translation_99"},
            },
        }
    }
    m["trig"] = {
        "conditions": {},
        "actions": {1: 'a_do_script(getValueDictByKey("DictKey_Translation_99")); mission.trig.func[1]=nil;'},
        "func": {},
        "flag": {1: True},
        "events": {},
        "custom": {},
        "customStartup": {},
        "funcStartup": {},
    }


legacy_ds_miz = _build_miz(
    "compat_doscript_legacy.miz",
    mutate=_mutate_legacy_doscript,
)
# Write legacy script string directly into l10n/DEFAULT/dictionary inside the zip
import zipfile as _zf  # noqa: E402
from dcs import lua as _dlua  # noqa: E402
with _zf.ZipFile(legacy_ds_miz, "r") as _zsrc:
    _zitems = {it.filename: _zsrc.read(it.filename) for it in _zsrc.infolist()}
_dmap = _dlua.loads(_zitems["l10n/DEFAULT/dictionary"].decode("utf-8"))["dictionary"]
_dmap["DictKey_Translation_99"] = "env.info('legacy')"
_zitems["l10n/DEFAULT/dictionary"] = _dlua.dumps(_dmap, "dictionary", 1).encode("utf-8")
with _zf.ZipFile(legacy_ds_miz, "w", _zf.ZIP_DEFLATED) as _zdst:
    for _fnm, _dat in _zitems.items():
        _zdst.writestr(_fnm, _dat)

r_leg = session.open_miz(legacy_ds_miz)
mid_leg = r_leg["mission_id"]
leg_trigs = triggers.list_triggers(mid_leg)
leg_saved = str(OUT / "compat_doscript_legacy_saved.miz")
session.save_miz(mid_leg, path=leg_saved)
session.close_miz(mid_leg)
leg_saved_tbl = read_miz_tables(leg_saved)["mission"]
ok("legacy KeyDict_text DoScript upgrades cleanly to literal script on save",
   leg_trigs[0]["actions"][0]["params"].get("text") == "env.info('legacy')"
   and leg_saved_tbl["trigrules"][1]["actions"][1].get("text") == "env.info('legacy')"
   and "KeyDict_text" not in leg_saved_tbl["trigrules"][1]["actions"][1]
   and "getValueDictByKey" not in leg_saved_tbl["trig"]["actions"][1],
   (leg_trigs, leg_saved_tbl["trigrules"][1]["actions"][1], leg_saved_tbl["trig"]["actions"][1]))

tmp_ter_sg = Path(tempfile.mkdtemp(prefix="dcs_ter_sg_"))
orig_sg_for_ter = _paths.saved_games_dir
try:
    _paths.saved_games_dir = lambda: tmp_ter_sg  # type: ignore[assignment]
    tex_res = _ttools.build_terrain_export_miz("Caucasus", name="doscript_check", radius_km=1, step_m=500)
    tex_tbl = read_miz_tables(tex_res["mission"])["mission"]
    tex_rule_act = tex_tbl["trigrules"][1]["actions"][1]
    tex_trig_act = tex_tbl["trig"]["actions"][1]
    ok("build_terrain_export_miz writes literal a_do_script without KeyDict_text",
       "KeyDict_text" not in tex_rule_act
       and "getValueDictByKey" not in tex_trig_act
       and "doscript_check" in tex_rule_act.get("text", ""),
       (tex_rule_act, tex_trig_act[:120]))
finally:
    _paths.saved_games_dir = orig_sg_for_ter
    shutil.rmtree(tmp_ter_sg, ignore_errors=True)

failed = [r for r in RESULTS if not r[1]]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} ok")
sys.exit(1 if failed else 0)
