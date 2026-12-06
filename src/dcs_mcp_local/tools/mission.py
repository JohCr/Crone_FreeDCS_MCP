"""Mission-wide settings: briefing, time, weather, options, airfields, pictures, kneeboards, resources."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any

from dcs.forcedoptions import ForcedOptions
from dcs.weather import CloudPreset, Halo, Weather, Wind

from .. import ed_data
from ..core import jsonable, mcp, mission, point_out, session, to_point, touch, unit_type
from .read import _airport


@mcp.tool()
def set_briefing(mission_id: str, description: str | None = None, blue_task: str | None = None,
                 red_task: str | None = None, neutral_task: str | None = None,
                 sortie: str | None = None) -> dict[str, str]:
    """Set briefing texts (only the fields passed)."""
    m = touch(mission_id)
    if description is not None:
        m.set_description_text(description)
    if blue_task is not None:
        m.set_description_bluetask_text(blue_task)
    if red_task is not None:
        m.set_description_redtask_text(red_task)
    if neutral_task is not None:
        m.set_description_neutralstask_text(neutral_task)
    if sortie is not None:
        m.set_sortie_text(sortie)
    return {"description": str(m.description_text()), "blue_task": str(m.description_bluetask_text()),
            "red_task": str(m.description_redtask_text()), "sortie": str(m.sortie_text())}


@mcp.tool()
def set_start_time(mission_id: str, start: str) -> dict[str, str]:
    """Start date and time (mission local time), ISO format, e.g. '2024-06-21T05:30:00'."""
    m = touch(mission_id)
    t = dt.datetime.fromisoformat(start)
    m.start_time = t.replace(tzinfo=m.start_time.tzinfo) if t.tzinfo is None else t
    return {"start_time": m.start_time.replace(tzinfo=None).isoformat()}


def _weather_dict(w: Weather) -> dict[str, Any]:
    fog2 = w.unknown_values.get("fog2")
    keyframes: list[dict[str, int]] = []
    if isinstance(fog2, dict) and fog2.get("mode") == 2:
        fog_mode = "auto"
    elif isinstance(fog2, dict) and fog2.get("mode") == 4:
        fog_mode = "manual"
        manual = fog2.get("manual")
        if isinstance(manual, dict):
            for k in sorted(manual, key=lambda x: int(x) if str(x).isdigit() else 0):
                kf = manual[k]
                if isinstance(kf, dict):
                    keyframes.append({
                        "time_s": int(kf.get("time", 0)),
                        "thickness_m": int(kf.get("thickness", 0)),
                        "visibility_m": int(kf.get("visibility", 0)),
                    })
        elif isinstance(manual, list):
            for kf in manual:
                if isinstance(kf, dict):
                    keyframes.append({
                        "time_s": int(kf.get("time", 0)),
                        "thickness_m": int(kf.get("thickness", 0)),
                        "visibility_m": int(kf.get("visibility", 0)),
                    })
    elif w.enable_fog:
        fog_mode = "legacy"
    else:
        fog_mode = "off"
    return {
        "name": w.name, "temperature_c": w.season_temperature, "qnh_mmhg": w.qnh,
        "wind": {"ground": w.wind_at_ground.dict(), "2000m": w.wind_at_2000.dict(), "8000m": w.wind_at_8000.dict()},
        "turbulence_ground": w.turbulence_at_ground, "visibility_m": w.visibility_distance,
        "clouds": {"preset": getattr(w.clouds_preset, "name", None), "base_m": w.clouds_base,
                   "thickness_m": w.clouds_thickness, "density": w.clouds_density,
                   "precipitation": w.clouds_iprecptns.name},
        "fog": {"enabled": w.enable_fog, "mode": fog_mode, "thickness_m": w.fog_thickness,
                "visibility_m": w.fog_visibility, "keyframes": keyframes},
        "halo": {"preset": str(w.halo.preset),
                 "crystals": str(w.halo.crystals) if w.halo.crystals is not None else None},
        "dust": {"enabled": w.enable_dust, "density": w.dust_density},
    }


def _resolve_enum(enum_cls, value: str, label: str):
    low = value.strip().lower()
    for member in enum_cls:
        if member.name.lower() == low or str(member.value).lower() == low:
            return member
    opts = sorted({str(m.value) for m in enum_cls})
    raise ValueError(f"Unknown {label} '{value}'. Allowed: {opts}")


@mcp.tool()
def list_weather_presets() -> dict[str, Any]:
    """Mission Editor weather presets (from your installation) and pydcs cloud presets."""
    from dcs.cloud_presets import Clouds
    return {"weather_presets": list(ed_data.weather_presets()),
            "cloud_presets": [c.value.name for c in Clouds]}


@mcp.tool()
def set_weather(mission_id: str, preset: str | None = None, temperature_c: float | None = None,
                qnh_mmhg: float | None = None, wind_ground: dict | None = None, wind_2000: dict | None = None,
                wind_8000: dict | None = None, turbulence: float | None = None, visibility_m: int | None = None,
                cloud_preset: str | None = None, cloud_base_m: int | None = None,
                cloud_thickness_m: int | None = None, cloud_density: int | None = None,
                precipitation: str | None = None, fog: bool | None = None, fog_thickness_m: int | None = None,
                fog_visibility_m: int | None = None, dust: bool | None = None,
                dust_density: int | None = None, fog_mode: str | None = None,
                fog_keyframes: list[dict] | None = None, halo_preset: str | None = None,
                halo_crystals: str | None = None, wind_convention: str = "dcs") -> dict[str, Any]:
    """Set the weather. preset = Mission Editor preset (list_weather_presets), then individual values.

    Wind as {"speed": m/s, "dir": degrees}; wind_convention='dcs' means blowing TO (default),
    'metar' means blowing FROM (automatically adds 180 deg). precipitation: None_, Rain, Thunderstorm.
    cloud_preset e.g. 'Preset4'; if cloud_base_m is omitted, base auto-clamps into the preset range.
    DCS 2.9+ options: fog_mode ('off'|'auto'|'manual'|'legacy'), fog_keyframes=[{time_s, thickness_m, visibility_m}],
    halo_preset ('off'|'auto'|'AtmoHighClouds'|'VolumetricOnly'|'HighClouds'|'CirrusOnly') & halo_crystals.
    """
    conv = wind_convention.lower().strip()
    if conv not in ("dcs", "metar"):
        raise ValueError(f"Unknown wind_convention '{wind_convention}'; use 'dcs' or 'metar'.")
    parsed_fog_mode = fog_mode.lower().strip() if fog_mode is not None else None
    if fog_keyframes is not None and parsed_fog_mode is None:
        parsed_fog_mode = "manual"
    if parsed_fog_mode is not None and parsed_fog_mode not in ("off", "auto", "manual", "legacy"):
        raise ValueError(f"Unknown fog_mode '{fog_mode}'; use 'off', 'auto', 'manual', or 'legacy'.")
    parsed_kfs: list[dict[str, int]] | None = None
    if fog_keyframes is not None:
        if not fog_keyframes:
            raise ValueError("fog_keyframes must contain at least one keyframe.")
        parsed_kfs = []
        for idx, kf in enumerate(fog_keyframes):
            t_s = kf.get("time_s", kf.get("time", 0))
            thk = kf.get("thickness_m", kf.get("thickness", 200))
            vis = kf.get("visibility_m", kf.get("visibility", 1000))
            if t_s < 0 or not (0 <= thk <= 5000) or not (0 <= vis <= 100000):
                raise ValueError(f"fog_keyframes[{idx}] out of range (time>=0, 0<=thickness<=5000, 0<=visibility<=100000): {kf}")
            parsed_kfs.append({"time_s": int(t_s), "thickness_m": int(thk), "visibility_m": int(vis)})
        parsed_kfs.sort(key=lambda x: x["time_s"])
    resolved_halo_preset = _resolve_enum(Halo.Preset, halo_preset, "halo_preset") if halo_preset is not None else None
    resolved_halo_crystals = _resolve_enum(Halo.Crystals, halo_crystals, "halo_crystals") if halo_crystals is not None else None
    cp_obj = CloudPreset.by_name(cloud_preset) if cloud_preset else None
    p_data = ed_data.weather_preset(preset) if preset else None
    precip_val = Weather.Preceptions[precipitation] if precipitation else None

    m = mission(mission_id)
    w = m.weather
    # Pre-validate cloud_base_m when explicitly supplied
    if cp_obj is not None and cloud_base_m is not None:
        cp_obj.validate_base(cloud_base_m)
    # Pre-validate halo combination
    if resolved_halo_preset is not None or resolved_halo_crystals is not None:
        hp = resolved_halo_preset if resolved_halo_preset is not None else w.halo.preset
        if hp in (Halo.Preset.Off, Halo.Preset.Auto):
            hc = None
        elif resolved_halo_crystals is not None:
            hc = resolved_halo_crystals
        else:
            hc = w.halo.crystals if w.halo.crystals is not None else Halo.Crystals.AllKinds
        Halo(hp, hc).validate_halo()

    touch(mission_id)
    s = session(mission_id)
    orig_w = s.original.get("mission", {}).get("weather") if isinstance(getattr(s, "original", None), dict) else None
    if p_data:
        wind = p_data.get("wind", {})
        for key, attr in (("atGround", "wind_at_ground"), ("at2000", "wind_at_2000"), ("at8000", "wind_at_8000")):
            if key in wind:
                setattr(w, attr, Wind(wind[key].get("dir", 0), wind[key].get("speed", 0)))
        w.turbulence_at_ground = p_data.get("groundTurbulence", w.turbulence_at_ground)
        w.season_temperature = p_data.get("season", {}).get("temperature", w.season_temperature)
        w.qnh = p_data.get("qnh", w.qnh)
        w.visibility_distance = p_data.get("visibility", {}).get("distance", w.visibility_distance)
        c = p_data.get("clouds", {})
        w.clouds_base, w.clouds_thickness = c.get("base", w.clouds_base), c.get("thickness", w.clouds_thickness)
        w.clouds_density = c.get("density", w.clouds_density)
        w.clouds_iprecptns = Weather.Preceptions(c.get("iprecptns", 0))
        w.clouds_preset = CloudPreset.by_name(c["preset"]) if c.get("preset") else None
        w.enable_fog = p_data.get("enable_fog", False)
        w.name = p_data.get("name", preset)
    for attr, val in (("season_temperature", temperature_c), ("qnh", qnh_mmhg),
                      ("turbulence_at_ground", turbulence), ("visibility_distance", visibility_m),
                      ("clouds_base", cloud_base_m), ("clouds_thickness", cloud_thickness_m),
                      ("clouds_density", cloud_density), ("enable_fog", fog), ("fog_thickness", fog_thickness_m),
                      ("fog_visibility", fog_visibility_m), ("enable_dust", dust), ("dust_density", dust_density)):
        if val is not None:
            setattr(w, attr, val)
    for attr, val in (("wind_at_ground", wind_ground), ("wind_at_2000", wind_2000), ("wind_at_8000", wind_8000)):
        if val is not None:
            d_deg = float(val.get("dir", 0))
            if conv == "metar":
                d_deg = (d_deg + 180.0) % 360.0
            setattr(w, attr, Wind(d_deg, val.get("speed", 0)))
    if cp_obj is not None:
        w.clouds_preset = cp_obj
        if cloud_base_m is None:
            w.clouds_base = max(cp_obj.min_base, min(cp_obj.max_base, w.clouds_base))
        w.clouds_preset.validate_base(w.clouds_base)
    if precip_val is not None:
        w.clouds_iprecptns = precip_val
    if parsed_fog_mode == "off":
        w.enable_fog = False
        w.unknown_values.pop("fog2", None)
        if isinstance(orig_w, dict):
            orig_w.pop("fog2", None)
    elif parsed_fog_mode == "auto":
        w.enable_fog = False
        w.unknown_values["fog2"] = {"mode": 2}
        if isinstance(orig_w, dict) and isinstance(orig_w.get("fog2"), dict):
            orig_w["fog2"].pop("manual", None)
    elif parsed_fog_mode == "manual":
        w.enable_fog = False
        if parsed_kfs is not None:
            manual = {i: {"time": kf["time_s"], "thickness": kf["thickness_m"], "visibility": kf["visibility_m"]}
                      for i, kf in enumerate(parsed_kfs, 1)}
        else:
            thk = int(fog_thickness_m if fog_thickness_m is not None else (w.fog_thickness or 200))
            vis = int(fog_visibility_m if fog_visibility_m is not None else (w.fog_visibility or 1000))
            manual = {1: {"time": 0, "thickness": thk, "visibility": vis}}
        w.unknown_values["fog2"] = {"mode": 4, "manual": manual}
    elif parsed_fog_mode == "legacy":
        if fog is None:
            w.enable_fog = True
        w.unknown_values.pop("fog2", None)
        if isinstance(orig_w, dict):
            orig_w.pop("fog2", None)
    if resolved_halo_preset is not None or resolved_halo_crystals is not None:
        hp = resolved_halo_preset if resolved_halo_preset is not None else w.halo.preset
        if hp in (Halo.Preset.Off, Halo.Preset.Auto):
            hc = None
        elif resolved_halo_crystals is not None:
            hc = resolved_halo_crystals
        else:
            hc = w.halo.crystals if w.halo.crystals is not None else Halo.Crystals.AllKinds
        w.halo = Halo(hp, hc)
        w.halo.validate_halo()
    return _weather_dict(w)


_OPTION_KEYS = {k: k for k in vars(ForcedOptions()).keys() if k != "unknown_options"}

_OPTION_ALIASES = {
    "f10_view": "options_view",
    "crash_auto_recovery": "permit_crash",
    "simplified_flight_model": "easy_flight",
    "unlimited_fuel": "fuel",
    "unlimited_weapons": "weapons",
    "radio_assists": "radio",
    "random_system_failures": "accidental_failures",
    "f10_map_user_marks": "user_marks",
    "g_effects": "geffect",
    "civ_traffic": "civil_traffic",
}

_VIEW_CHOICES: dict[str, ForcedOptions.Views | str] = {
    "map only": ForcedOptions.Views.OnlyMap,
    "onlymap": ForcedOptions.Views.OnlyMap,
    "optview_onlymap": ForcedOptions.Views.OnlyMap,
    "my a/c": ForcedOptions.Views.MyAircraft,
    "my aircraft": ForcedOptions.Views.MyAircraft,
    "myaircraft": ForcedOptions.Views.MyAircraft,
    "optview_myaircraft": ForcedOptions.Views.MyAircraft,
    "fog of war": ForcedOptions.Views.Allies,
    "allies": ForcedOptions.Views.Allies,
    "optview_allies": ForcedOptions.Views.Allies,
    "allies only": ForcedOptions.Views.OnlyAllies,
    "onlyallies": ForcedOptions.Views.OnlyAllies,
    "optview_onlyallies": ForcedOptions.Views.OnlyAllies,
    "all": ForcedOptions.Views.All,
    "optview_all": ForcedOptions.Views.All,
    "extended": "optview_extended",
    "optview_extended": "optview_extended",
}
_VIEW_LABELS = {
    "optview_onlymap": "Map Only",
    "optview_myaircraft": "My A/C",
    "optview_allies": "Fog of War",
    "optview_onlyallies": "Allies Only",
    "optview_all": "All",
    "optview_extended": "Extended",
}

_LABEL_CHOICES = {
    "no labels": ForcedOptions.Labels.None_,
    "none_": ForcedOptions.Labels.None_,
    "none": ForcedOptions.Labels.None_,
    "0": ForcedOptions.Labels.None_,
    "full": ForcedOptions.Labels.Full,
    "1": ForcedOptions.Labels.Full,
    "abbreviated": ForcedOptions.Labels.Abbreviate,
    "abbreviate": ForcedOptions.Labels.Abbreviate,
    "2": ForcedOptions.Labels.Abbreviate,
    "symbol only": ForcedOptions.Labels.DotOnly,
    "dotonly": ForcedOptions.Labels.DotOnly,
    "3": ForcedOptions.Labels.DotOnly,
    "dot neutral": ForcedOptions.Labels.NeutralDot,
    "neutraldot": ForcedOptions.Labels.NeutralDot,
    "4": ForcedOptions.Labels.NeutralDot,
}

_GEFFECT_CHOICES = {
    "none": ForcedOptions.GEffect.None_,
    "none_": ForcedOptions.GEffect.None_,
    "reduced": ForcedOptions.GEffect.Game,
    "game": ForcedOptions.GEffect.Game,
    "realistic": ForcedOptions.GEffect.Realistic,
}

_CIV_CHOICES = {
    "off": ForcedOptions.CivilTraffic.Off,
    "": ForcedOptions.CivilTraffic.Off,
    "low": ForcedOptions.CivilTraffic.Low,
    "medium": ForcedOptions.CivilTraffic.Medium,
    "high": ForcedOptions.CivilTraffic.High,
}

_SPOTTING_CHOICES = {
    "off": 0,
    "0": 0,
    "1 pixel": 1,
    "1_pixel": 1,
    "1px": 1,
    "one_pixel": 1,
    "1": 1,
    "2 pixels": 2,
    "2_pixels": 2,
    "2px": 2,
    "two_pixels": 2,
    "2": 2,
    "auto": 3,
    "3": 3,
}
_SPOTTING_LABELS = {0: "OFF", 1: "1 pixel", 2: "2 pixels", 3: "AUTO"}

_EXTENDED_ROLES = {
    1: "pilot",
    2: "jtac_operator",
    3: "tactical_cmdr",
    4: "observer",
    5: "spectator",
    6: "airboss_lso",
}
_ROLE_BY_NAME = {
    "pilot": 1,
    "jtac_operator": 2,
    "jtac": 2,
    "forward_observer": 2,
    "tactical_cmdr": 3,
    "tactical_commander": 3,
    "observer": 4,
    "spectator": 5,
    "airboss_lso": 6,
    "airboss": 6,
}
_LAYER_KINDS = ("planes", "helicopters", "ground", "naval", "weapons")
_LAYER_SIDES = ("allies", "enemies", "neutral")

_BOOL_KEYS = {
    "permit_crash", "external_views", "easy_flight", "easy_radar", "immortal", "fuel", "weapons",
    "easy_communication", "radio", "unrestricted_satnav", "padlock", "wake_turbulence",
    "accidental_failures", "mini_hud", "cockpit_visual_recon_mode", "user_marks",
    "cockpit_status_bar", "battle_damage_assessment",
}
_EXTRA_OPTION_KEYS = {"spotting_dots", "g_warm_up_in_the_air", "supercarrier_deck_crew", "supercarrier_1mc"}


def _default_extended_views() -> dict[int, dict[str, Any]]:
    return {
        rid: {"f10ViewOption": "optview_all", "visibleUnitLayersMask": {bit: True for bit in range(15)}}
        for rid in _EXTENDED_ROLES
    }


def _decode_extended_roles(ext: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(ext, dict):
        ext = {}
    for rid, rname in _EXTENDED_ROLES.items():
        entry = ext.get(rid) if rid in ext else ext.get(str(rid), {})
        if not isinstance(entry, dict):
            entry = {}
        val = entry.get("f10ViewOption", "optview_all")
        mask = entry.get("visibleUnitLayersMask") or {}
        layers: dict[str, dict[str, bool]] = {}
        for r_idx, kind in enumerate(_LAYER_KINDS):
            row: dict[str, bool] = {}
            for c_idx, side in enumerate(_LAYER_SIDES):
                bit = r_idx * len(_LAYER_SIDES) + c_idx
                v = mask.get(bit, mask.get(str(bit), True)) if isinstance(mask, dict) else True
                row[side] = bool(v)
            layers[kind] = row
        out[rname] = {"view": _VIEW_LABELS.get(val, val), "value": val, "layers": layers}
    return out


def _resolve_choice(table: dict[str, Any], raw: Any, label: str):
    if isinstance(raw, int) and not isinstance(raw, bool):
        key = str(raw)
        if key in table:
            return table[key]
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in table:
            return table[key]
    if hasattr(raw, "value"):
        return raw
    raise ValueError(f"Invalid value {raw!r} for '{label}'.")


@mcp.tool()
def get_mission_options(mission_id: str) -> dict[str, Any]:
    """Forced options (forcedOptions): labels, external views, invulnerability etc. None = not forced."""
    f = mission(mission_id).forced_options
    unk = dict(f.unknown_options or {})
    out: dict[str, Any] = {}
    for k in _OPTION_KEYS:
        v = getattr(f, k)
        out[k] = v.name if hasattr(v, "name") else v
    is_extended = f.options_view is None and unk.get("optionsView") == "optview_extended"
    if is_extended:
        out["options_view"] = "Extended"

    sd_val = unk.get("spottingDot")
    gw_val = unk.get("gWarmUp")
    sc = unk.get("Supercarrier") if isinstance(unk.get("Supercarrier"), dict) else {}
    sc_crew = sc.get("deck_crew") if "deck_crew" in sc else None
    sc_1mc = sc.get("speakers_enabled") if "speakers_enabled" in sc else None

    out["spotting_dots"] = _SPOTTING_LABELS.get(sd_val, sd_val) if sd_val is not None else None
    out["g_warm_up_in_the_air"] = gw_val
    out["supercarrier_deck_crew"] = sc_crew
    out["supercarrier_1mc"] = sc_1mc

    handled_unk = {"optionsView", "optionsViewExtended", "spottingDot", "gWarmUp"}
    rem_unk = {k: v for k, v in unk.items() if k not in handled_unk}
    if "Supercarrier" in rem_unk and isinstance(rem_unk["Supercarrier"], dict):
        rem_sc = {k: v for k, v in rem_unk["Supercarrier"].items() if k not in ("deck_crew", "speakers_enabled")}
        if rem_sc:
            rem_unk["Supercarrier"] = rem_sc
        else:
            rem_unk.pop("Supercarrier", None)
    out["unknown_options"] = jsonable(rem_unk if rem_unk else {})

    enforced: dict[str, Any] = {}
    left_to_player: list[str] = []
    for k in sorted(_OPTION_KEYS):
        v = out[k]
        if v is None:
            left_to_player.append(k)
        elif k == "options_view":
            raw_v = "optview_extended" if is_extended else getattr(f.options_view, "value", v)
            enforced["f10_view"] = {"value": raw_v, "choice": _VIEW_LABELS.get(raw_v, v)}
        else:
            raw_v = getattr(getattr(f, k), "value", v)
            enforced[k] = {"value": raw_v, "choice": v}
    for k, raw_v in (("spotting_dots", sd_val), ("g_warm_up_in_the_air", gw_val),
                     ("supercarrier_deck_crew", sc_crew), ("supercarrier_1mc", sc_1mc)):
        if raw_v is None:
            left_to_player.append(k)
        else:
            enforced[k] = {"value": raw_v, "choice": out[k]}
    out["enforced"] = enforced
    out["left_to_the_player"] = sorted(left_to_player)
    if is_extended:
        out["f10_view_is_extended"] = True
        out["f10_view_roles"] = _decode_extended_roles(unk.get("optionsViewExtended"))

    out["choices"] = {
        "options_view": [e.name for e in ForcedOptions.Views] + ["Extended"],
        "f10_view": ["Map Only", "My A/C", "Fog of War", "Allies Only", "All", "Extended"],
        "labels": [e.name for e in ForcedOptions.Labels],
        "civil_traffic": [e.name for e in ForcedOptions.CivilTraffic],
        "geffect": [e.name for e in ForcedOptions.GEffect],
        "spotting_dots": ["OFF", "AUTO", "1 pixel", "2 pixels"],
    }
    return out


@mcp.tool()
def set_mission_options(mission_id: str, options: dict[str, Any] | None = None,
                        f10_view_roles: dict[str, Any] | None = None) -> dict[str, Any]:
    """Set forced options, e.g. {"labels": "Full", "external_views": false, "f10_view": "Extended"}.

    A null value lifts the forcing. Supports Extended F10 View via f10_view='Extended' and f10_view_roles.
    For keys see get_mission_options.
    """
    m = mission(mission_id)
    f = m.forced_options
    unk = dict(f.unknown_options or {})

    parsed_opts: list[tuple[str, Any]] = []
    target_view_extended = (f.options_view is None and unk.get("optionsView") == "optview_extended")

    for raw_k, v in (options or {}).items():
        k = _OPTION_ALIASES.get(raw_k, raw_k)
        if k not in _OPTION_KEYS and k not in _EXTRA_OPTION_KEYS:
            allowed = sorted(set(_OPTION_KEYS) | set(_OPTION_ALIASES) | _EXTRA_OPTION_KEYS)
            raise ValueError(f"Unknown option '{raw_k}': {allowed}")
        if v is None:
            parsed_opts.append((k, None))
            if k == "options_view":
                target_view_extended = False
            continue
        if k == "options_view":
            resolved = _resolve_choice(_VIEW_CHOICES, v, raw_k)
            parsed_opts.append((k, resolved))
            target_view_extended = (resolved == "optview_extended")
        elif k == "labels":
            parsed_opts.append((k, _resolve_choice(_LABEL_CHOICES, v, raw_k)))
        elif k == "geffect":
            parsed_opts.append((k, _resolve_choice(_GEFFECT_CHOICES, v, raw_k)))
        elif k == "civil_traffic":
            parsed_opts.append((k, _resolve_choice(_CIV_CHOICES, v, raw_k)))
        elif k == "birds":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not float(v).is_integer() or not (0 <= int(v) <= 1000):
                raise ValueError(f"'birds' must be an integer 0..1000, got {v!r}.")
            parsed_opts.append((k, int(v)))
        elif k in _BOOL_KEYS:
            if not isinstance(v, bool):
                raise ValueError(f"'{raw_k}' must be a boolean (or null), got {v!r}.")
            parsed_opts.append((k, v))
        elif k == "spotting_dots":
            parsed_opts.append((k, _resolve_choice(_SPOTTING_CHOICES, v, raw_k)))
        elif k in ("g_warm_up_in_the_air", "supercarrier_deck_crew", "supercarrier_1mc"):
            if not isinstance(v, bool):
                raise ValueError(f"'{raw_k}' must be a boolean (or null), got {v!r}.")
            parsed_opts.append((k, v))

    parsed_roles: dict[int, dict[str, Any]] = {}
    if f10_view_roles is not None:
        if not target_view_extended:
            raise ValueError("f10_view_roles requires f10_view='Extended' (already set or passed in options).")
        if not isinstance(f10_view_roles, dict):
            raise ValueError("f10_view_roles must be a dict mapping role name -> {view?, layers?}.")
        for rkey, spec in f10_view_roles.items():
            if isinstance(rkey, int) and rkey in _EXTENDED_ROLES:
                rid = rkey
            elif isinstance(rkey, str) and rkey.isdigit() and int(rkey) in _EXTENDED_ROLES:
                rid = int(rkey)
            else:
                rid = _ROLE_BY_NAME.get(str(rkey).strip().lower())
            if rid is None:
                raise ValueError(f"Unknown f10_view role '{rkey}': {list(_EXTENDED_ROLES.values())}")
            if not isinstance(spec, dict):
                raise ValueError(f"Role '{rkey}' setting must be a dict {{view?, layers?}}.")
            extra_keys = set(spec) - {"view", "layers"}
            if extra_keys:
                raise ValueError(f"Unknown keys for role '{rkey}': {sorted(extra_keys)}")
            r_update: dict[str, Any] = {}
            if "view" in spec and spec["view"] is not None:
                rv = _resolve_choice(_VIEW_CHOICES, spec["view"], f"f10_view_roles.{rkey}.view")
                if rv == "optview_extended":
                    raise ValueError(f"Role '{rkey}' view cannot be 'Extended'.")
                r_update["view"] = rv.value if hasattr(rv, "value") else rv
            if "layers" in spec and spec["layers"] is not None:
                if not isinstance(spec["layers"], dict):
                    raise ValueError(f"Role '{rkey}' layers must be a dict.")
                bit_updates: dict[int, bool] = {}
                for kind, side_map in spec["layers"].items():
                    k_low = str(kind).strip().lower()
                    if k_low not in _LAYER_KINDS:
                        raise ValueError(f"Unknown layer kind '{kind}': {_LAYER_KINDS}")
                    if not isinstance(side_map, dict):
                        raise ValueError(f"Layer '{kind}' must map side -> bool.")
                    r_idx = _LAYER_KINDS.index(k_low)
                    for side, flag in side_map.items():
                        s_low = {"neutrals": "neutral"}.get(str(side).strip().lower(), str(side).strip().lower())
                        if s_low not in _LAYER_SIDES:
                            raise ValueError(f"Unknown layer side '{side}': {_LAYER_SIDES}")
                        if not isinstance(flag, bool):
                            raise ValueError(f"Layer '{kind}.{side}' must be boolean.")
                        c_idx = _LAYER_SIDES.index(s_low)
                        bit_updates[r_idx * len(_LAYER_SIDES) + c_idx] = flag
                r_update["bits"] = bit_updates
            parsed_roles[rid] = r_update

    touch(mission_id)
    changed: list[str] = []
    for k, val in parsed_opts:
        if k == "options_view":
            if val == "optview_extended":
                f.options_view = None
                f.unknown_options["optionsView"] = "optview_extended"
                if not isinstance(f.unknown_options.get("optionsViewExtended"), dict):
                    f.unknown_options["optionsViewExtended"] = _default_extended_views()
            else:
                f.options_view = val
                f.unknown_options.pop("optionsView", None)
                f.unknown_options.pop("optionsViewExtended", None)
            changed.append("options_view")
        elif k == "spotting_dots":
            if val is None:
                f.unknown_options.pop("spottingDot", None)
            else:
                f.unknown_options["spottingDot"] = val
            changed.append(k)
        elif k == "g_warm_up_in_the_air":
            if val is None:
                f.unknown_options.pop("gWarmUp", None)
            else:
                f.unknown_options["gWarmUp"] = val
            changed.append(k)
        elif k in ("supercarrier_deck_crew", "supercarrier_1mc"):
            sc_key = "deck_crew" if k == "supercarrier_deck_crew" else "speakers_enabled"
            sc_tbl = dict(f.unknown_options.get("Supercarrier") or {})
            if val is None:
                sc_tbl.pop(sc_key, None)
            else:
                sc_tbl[sc_key] = val
            if sc_tbl:
                f.unknown_options["Supercarrier"] = sc_tbl
            else:
                f.unknown_options.pop("Supercarrier", None)
            changed.append(k)
        else:
            setattr(f, k, val)
            changed.append(k)

    if parsed_roles:
        ext = f.unknown_options.setdefault("optionsViewExtended", _default_extended_views())
        for rid, upd in parsed_roles.items():
            entry = ext.setdefault(rid, {"f10ViewOption": "optview_all", "visibleUnitLayersMask": {b: True for b in range(15)}})
            if "view" in upd:
                entry["f10ViewOption"] = upd["view"]
            if "bits" in upd:
                mask = entry.setdefault("visibleUnitLayersMask", {b: True for b in range(15)})
                mask.update(upd["bits"])
        changed.append("f10_view_roles")

    res = get_mission_options(mission_id)
    res["changed"] = sorted(set(changed))
    return res


@mcp.tool()
def set_airbase_coalition(mission_id: str, airfield: str, coalition: str) -> dict[str, str]:
    """Assign an airfield to a side: blue, red, neutral."""
    m = touch(mission_id)
    a = _airport(m, airfield)
    a.set_coalition({"neutrals": "NEUTRAL", "neutral": "NEUTRAL"}.get(coalition.lower(), coalition.upper()))
    return {"airfield": a.name, "coalition": a.coalition}


# --------------------------------------------------------------------------- #
# Files inside the .miz: pictures, kneeboards, resources
# --------------------------------------------------------------------------- #
def _check_file(path: str) -> str:
    p = os.path.abspath(os.path.expandvars(path))
    if not os.path.isfile(p):
        raise ValueError(f"File '{p}' does not exist.")
    return p


@mcp.tool()
def add_briefing_picture(mission_id: str, coalition: str, image_path: str) -> dict[str, Any]:
    """Attach a briefing picture (jpg/png) for one side."""
    m = touch(mission_id)
    p = _check_file(image_path)
    side = coalition.lower()
    key = {"blue": m.add_picture_blue, "red": m.add_picture_red}.get(side, m.add_picture_neutral)(p)
    return {"coalition": side, "resource_key": key.key}


def _pictures(m) -> dict[str, list]:
    return {"blue": m.pictureFileNameB, "red": m.pictureFileNameR, "neutral": m.pictureFileNameN}


@mcp.tool()
def remove_briefing_picture(mission_id: str, coalition: str, index: int) -> dict[str, Any]:
    """Remove a briefing picture of one side (index from 0)."""
    m = touch(mission_id)
    lst = _pictures(m)[coalition.lower().rstrip("s")]
    key = lst.pop(index)
    return {"removed": str(getattr(key, "key", key))}


@mcp.tool()
def set_briefing_pictures(mission_id: str, coalition: str, image_paths: list[str]) -> dict[str, Any]:
    """Replace all briefing pictures of one side (order = display order)."""
    m = touch(mission_id)
    lst = _pictures(m)[coalition.lower().rstrip("s")]
    lst.clear()
    return {"coalition": coalition, "pictures": [add_briefing_picture(mission_id, coalition, p)["resource_key"]
                                                 for p in image_paths]}


@mcp.tool()
def add_kneeboard_image(mission_id: str, image_path: str) -> dict[str, Any]:
    """Kneeboard page for all aircraft (KNEEBOARD/IMAGES in the .miz)."""
    s = session(mission_id)
    p = _check_file(image_path)
    arc = f"KNEEBOARD/IMAGES/{Path(p).name}"
    s.extra_files[arc] = p
    s.removed_files.discard(arc)
    s.dirty = True
    return {"added": arc}


@mcp.tool()
def add_aircraft_kneeboard(mission_id: str, aircraft_type: str, image_path: str) -> dict[str, Any]:
    """Kneeboard page for one aircraft type only (applies to all aircraft of that type, both sides)."""
    s = session(mission_id)
    p = _check_file(image_path)
    try:
        t = unit_type("plane", aircraft_type)
    except ValueError:
        t = unit_type("helicopter", aircraft_type)
    arc = f"KNEEBOARD/{t.id}/IMAGES/{Path(p).name}"
    s.extra_files[arc] = p
    s.removed_files.discard(arc)
    s.dirty = True
    return {"added": arc}


def _zip_entries(s) -> list[str]:
    import zipfile
    names = []
    if s.source_path and os.path.exists(s.source_path):
        with zipfile.ZipFile(s.source_path) as z:
            names = z.namelist()
    return names


@mcp.tool()
def list_kneeboards(mission_id: str) -> list[str]:
    """Kneeboard pages of the mission (from the file and newly added)."""
    s = session(mission_id)
    names = {n for n in _zip_entries(s) if n.upper().startswith("KNEEBOARD/")} | {
        n for n in s.extra_files if n.upper().startswith("KNEEBOARD/")}
    names |= {f"KNEEBOARD/{t.id}/IMAGES/{p.name}" for t, pages in s.mission.aircraft_kneeboards.items() for p in pages}
    return sorted(n for n in names - s.removed_files if not n.endswith("/"))


@mcp.tool()
def remove_kneeboard(mission_id: str, entry: str) -> dict[str, str]:
    """Remove a kneeboard page (path as in list_kneeboards)."""
    s = session(mission_id)
    s.extra_files.pop(entry, None)
    s.removed_files.add(entry)
    s.dirty = True
    return {"removed": entry}


@mcp.tool()
def list_resources(mission_id: str) -> list[dict[str, Any]]:
    """Embedded files (scripts, sounds, pictures) with resource key, plus all entries of the .miz."""
    s = session(mission_id)
    files = s.mission.map_resource.files.get("DEFAULT", {})
    res = [{"resource_key": k, "file": os.path.basename(v)} for k, v in files.items()]
    res += [{"zip_entry": n} for n in _zip_entries(s) if not n.startswith("l10n/") and n not in (
        "mission", "options", "warehouses", "theatre")]
    return res


@mcp.tool()
def add_resource(mission_id: str, file_path: str) -> dict[str, str]:
    """Embed a file (Lua script, sound, picture). Use the resource_key e.g. in DoScriptFile or sound actions."""
    m = touch(mission_id)
    key = m.map_resource.add_resource_file(_check_file(file_path))
    return {"resource_key": key.key, "file": os.path.basename(file_path)}


def _resource_references(m, resource_key: str) -> list[str]:
    refs: list[str] = []

    def _has_key(obj: Any) -> bool:
        if isinstance(obj, str):
            return obj == resource_key
        if isinstance(obj, dict):
            return any(_has_key(v) for v in obj.values())
        if isinstance(obj, (list, tuple)):
            return any(_has_key(v) for v in obj)
        return False

    for ti, tr in enumerate(m.triggerrules.triggers):
        for act in tr.actions:
            rk = getattr(act, "file_res_key", None)
            if (rk is not None and getattr(rk, "key", str(rk)) == resource_key) or (
                hasattr(act, "dict") and _has_key(act.dict())
            ):
                refs.append(f"trigger {ti} ('{tr.comment}')")
    if getattr(m, "init_script_file", None) is not None:
        ik = getattr(m.init_script_file, "key", m.init_script_file)
        if ik == resource_key:
            refs.append("initScriptFile")
    for side, pics in (("blue", m.pictureFileNameB), ("red", m.pictureFileNameR), ("neutral", m.pictureFileNameN)):
        for p in pics:
            if getattr(p, "key", p) == resource_key:
                refs.append(f"briefing picture ({side})")
    return refs


@mcp.tool()
def remove_resource(mission_id: str, resource_key: str, force: bool = False) -> dict[str, Any]:
    """Remove an embedded file by resource key; refuses if still referenced unless force=True."""
    m = mission(mission_id)
    files = m.map_resource.files.get("DEFAULT", {})
    if resource_key not in files:
        raise ValueError(f"'{resource_key}' not found: {list(files)}")
    refs = _resource_references(m, resource_key)
    if refs and not force:
        raise ValueError(f"Resource '{resource_key}' is still referenced by: {refs}. Pass force=True to remove anyway.")
    touch(mission_id)
    del files[resource_key]
    out: dict[str, Any] = {"removed": resource_key}
    if refs:
        out["broken_references"] = refs
    return out


@mcp.tool()
def set_bullseye(mission_id: str, coalition: str, position: dict) -> dict[str, Any]:
    """Move a coalition's bullseye (blue, red, neutrals) to position ({"lat":..,"lon":..} or {"x":..,"y":..})."""
    from dcs import coalition as _dcoal
    side = {"neutral": "neutrals"}.get(coalition.lower().strip(), coalition.lower().strip())
    m = mission(mission_id)
    if side not in ("blue", "red", "neutrals"):
        raise ValueError(f"Unknown coalition '{coalition}': ['blue', 'red', 'neutrals']")
    pt = to_point(m, position)
    touch(mission_id)
    if side not in m.coalition:
        m.coalition[side] = _dcoal.Coalition(side, {"x": pt.x, "y": pt.y})
    else:
        m.coalition[side].bullseye = {"x": pt.x, "y": pt.y}
    return {"coalition": side, **point_out(pt)}
