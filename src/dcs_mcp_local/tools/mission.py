"""Missionsweite Einstellungen: Briefing, Zeit, Wetter, Optionen, Flugplätze, Bilder, Kneeboards, Ressourcen."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any

from dcs.forcedoptions import ForcedOptions
from dcs.weather import CloudPreset, Weather, Wind

from .. import ed_data
from ..core import jsonable, mcp, mission, session, touch, unit_type
from .read import _airport


@mcp.tool()
def set_briefing(mission_id: str, description: str | None = None, blue_task: str | None = None,
                 red_task: str | None = None, neutral_task: str | None = None,
                 sortie: str | None = None) -> dict[str, str]:
    """Briefing-Texte setzen (nur übergebene Felder)."""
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
    """Startdatum und -zeit (Ortszeit der Mission), ISO-Format, z. B. '2024-06-21T05:30:00'."""
    m = touch(mission_id)
    t = dt.datetime.fromisoformat(start)
    m.start_time = t.replace(tzinfo=m.start_time.tzinfo) if t.tzinfo is None else t
    return {"start_time": m.start_time.replace(tzinfo=None).isoformat()}


def _weather_dict(w: Weather) -> dict[str, Any]:
    return {
        "name": w.name, "temperature_c": w.season_temperature, "qnh_mmhg": w.qnh,
        "wind": {"ground": w.wind_at_ground.dict(), "2000m": w.wind_at_2000.dict(), "8000m": w.wind_at_8000.dict()},
        "turbulence_ground": w.turbulence_at_ground, "visibility_m": w.visibility_distance,
        "clouds": {"preset": getattr(w.clouds_preset, "name", None), "base_m": w.clouds_base,
                   "thickness_m": w.clouds_thickness, "density": w.clouds_density,
                   "precipitation": w.clouds_iprecptns.name},
        "fog": {"enabled": w.enable_fog, "thickness_m": w.fog_thickness, "visibility_m": w.fog_visibility},
        "dust": {"enabled": w.enable_dust, "density": w.dust_density},
    }


@mcp.tool()
def list_weather_presets() -> dict[str, Any]:
    """Wetter-Presets des Mission Editors (aus deiner Installation) und Wolken-Presets von pydcs."""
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
                dust_density: int | None = None) -> dict[str, Any]:
    """Wetter setzen. preset = Mission-Editor-Preset (list_weather_presets), danach Einzelwerte.

    Wind als {"speed": m/s, "dir": Grad (woher)}. precipitation: None_, Rain, Thunderstorm.
    cloud_preset z. B. 'Preset4' (dynamische Wolken), dann cloud_base_m im erlaubten Bereich.
    """
    m = touch(mission_id)
    w = m.weather
    if preset:
        p = ed_data.weather_preset(preset)
        wind = p.get("wind", {})
        for key, attr in (("atGround", "wind_at_ground"), ("at2000", "wind_at_2000"), ("at8000", "wind_at_8000")):
            if key in wind:
                setattr(w, attr, Wind(wind[key].get("dir", 0), wind[key].get("speed", 0)))
        w.turbulence_at_ground = p.get("groundTurbulence", w.turbulence_at_ground)
        w.season_temperature = p.get("season", {}).get("temperature", w.season_temperature)
        w.qnh = p.get("qnh", w.qnh)
        w.visibility_distance = p.get("visibility", {}).get("distance", w.visibility_distance)
        c = p.get("clouds", {})
        w.clouds_base, w.clouds_thickness = c.get("base", w.clouds_base), c.get("thickness", w.clouds_thickness)
        w.clouds_density = c.get("density", w.clouds_density)
        w.clouds_iprecptns = Weather.Preceptions(c.get("iprecptns", 0))
        w.clouds_preset = CloudPreset.by_name(c["preset"]) if c.get("preset") else None
        w.enable_fog = p.get("enable_fog", False)
        w.name = p.get("name", preset)
    for attr, val in (("season_temperature", temperature_c), ("qnh", qnh_mmhg),
                      ("turbulence_at_ground", turbulence), ("visibility_distance", visibility_m),
                      ("clouds_base", cloud_base_m), ("clouds_thickness", cloud_thickness_m),
                      ("clouds_density", cloud_density), ("enable_fog", fog), ("fog_thickness", fog_thickness_m),
                      ("fog_visibility", fog_visibility_m), ("enable_dust", dust), ("dust_density", dust_density)):
        if val is not None:
            setattr(w, attr, val)
    for attr, val in (("wind_at_ground", wind_ground), ("wind_at_2000", wind_2000), ("wind_at_8000", wind_8000)):
        if val is not None:
            setattr(w, attr, Wind(val.get("dir", 0), val.get("speed", 0)))
    if cloud_preset:
        w.clouds_preset = CloudPreset.by_name(cloud_preset)
        w.clouds_preset.validate_base(w.clouds_base)
    if precipitation:
        w.clouds_iprecptns = Weather.Preceptions[precipitation]
    return _weather_dict(w)


_OPTION_KEYS = {k: k for k in vars(ForcedOptions()).keys() if k != "unknown_options"}


@mcp.tool()
def get_mission_options(mission_id: str) -> dict[str, Any]:
    """Erzwungene Optionen (forcedOptions): Labels, externe Ansichten, Unverwundbar usw. None = nicht erzwungen."""
    f = mission(mission_id).forced_options
    out = {}
    for k in _OPTION_KEYS:
        v = getattr(f, k)
        out[k] = v.name if hasattr(v, "name") else v
    out["unknown_options"] = jsonable(f.unknown_options)
    out["choices"] = {"options_view": [e.name for e in ForcedOptions.Views],
                      "labels": [e.name for e in ForcedOptions.Labels],
                      "civil_traffic": [e.name for e in ForcedOptions.CivilTraffic],
                      "geffect": [e.name for e in ForcedOptions.GEffect]}
    return out


@mcp.tool()
def set_mission_options(mission_id: str, options: dict[str, Any]) -> dict[str, Any]:
    """Erzwungene Optionen setzen, z. B. {"labels": "Full", "external_views": false, "immortal": false}.

    Wert null hebt das Erzwingen auf. Schlüssel siehe get_mission_options.
    """
    m = touch(mission_id)
    f = m.forced_options
    enums = {"options_view": ForcedOptions.Views, "labels": ForcedOptions.Labels,
             "civil_traffic": ForcedOptions.CivilTraffic, "geffect": ForcedOptions.GEffect}
    for k, v in options.items():
        if k not in _OPTION_KEYS:
            raise ValueError(f"Option '{k}' unbekannt: {sorted(_OPTION_KEYS)}")
        if k in enums and isinstance(v, str):
            v = next((e for e in enums[k] if e.name.lower() == v.lower()), None) or enums[k](v)
        setattr(f, k, v)
    return get_mission_options(mission_id)


@mcp.tool()
def set_airbase_coalition(mission_id: str, airfield: str, coalition: str) -> dict[str, str]:
    """Flugplatz einer Seite zuordnen: blue, red, neutral."""
    m = touch(mission_id)
    a = _airport(m, airfield)
    a.set_coalition({"neutrals": "NEUTRAL", "neutral": "NEUTRAL"}.get(coalition.lower(), coalition.upper()))
    return {"airfield": a.name, "coalition": a.coalition}


# --------------------------------------------------------------------------- #
# Dateien in der .miz: Bilder, Kneeboards, Ressourcen
# --------------------------------------------------------------------------- #
def _check_file(path: str) -> str:
    p = os.path.abspath(os.path.expandvars(path))
    if not os.path.isfile(p):
        raise ValueError(f"Datei '{p}' gibt es nicht.")
    return p


@mcp.tool()
def add_briefing_picture(mission_id: str, coalition: str, image_path: str) -> dict[str, Any]:
    """Briefing-Bild (jpg/png) für eine Seite anhängen."""
    m = touch(mission_id)
    p = _check_file(image_path)
    side = coalition.lower()
    key = {"blue": m.add_picture_blue, "red": m.add_picture_red}.get(side, m.add_picture_neutral)(p)
    return {"coalition": side, "resource_key": key.key}


def _pictures(m) -> dict[str, list]:
    return {"blue": m.pictureFileNameB, "red": m.pictureFileNameR, "neutral": m.pictureFileNameN}


@mcp.tool()
def remove_briefing_picture(mission_id: str, coalition: str, index: int) -> dict[str, Any]:
    """Briefing-Bild einer Seite entfernen (Index ab 0)."""
    m = touch(mission_id)
    lst = _pictures(m)[coalition.lower().rstrip("s")]
    key = lst.pop(index)
    return {"removed": str(getattr(key, "key", key))}


@mcp.tool()
def set_briefing_pictures(mission_id: str, coalition: str, image_paths: list[str]) -> dict[str, Any]:
    """Alle Briefing-Bilder einer Seite ersetzen (Reihenfolge = Anzeige)."""
    m = touch(mission_id)
    lst = _pictures(m)[coalition.lower().rstrip("s")]
    lst.clear()
    return {"coalition": coalition, "pictures": [add_briefing_picture(mission_id, coalition, p)["resource_key"]
                                                 for p in image_paths]}


@mcp.tool()
def add_kneeboard_image(mission_id: str, image_path: str) -> dict[str, Any]:
    """Kneeboard-Seite für alle Flugzeuge (KNEEBOARD/IMAGES in der .miz)."""
    s = session(mission_id)
    p = _check_file(image_path)
    arc = f"KNEEBOARD/IMAGES/{Path(p).name}"
    s.extra_files[arc] = p
    s.removed_files.discard(arc)
    s.dirty = True
    return {"added": arc}


@mcp.tool()
def add_aircraft_kneeboard(mission_id: str, aircraft_type: str, image_path: str) -> dict[str, Any]:
    """Kneeboard-Seite nur für einen Flugzeugtyp (gilt für alle Maschinen dieses Typs, beide Seiten)."""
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
    """Kneeboard-Seiten der Mission (aus der Datei und neu hinzugefügte)."""
    s = session(mission_id)
    names = {n for n in _zip_entries(s) if n.upper().startswith("KNEEBOARD/")} | {
        n for n in s.extra_files if n.upper().startswith("KNEEBOARD/")}
    names |= {f"KNEEBOARD/{t.id}/IMAGES/{p.name}" for t, pages in s.mission.aircraft_kneeboards.items() for p in pages}
    return sorted(n for n in names - s.removed_files if not n.endswith("/"))


@mcp.tool()
def remove_kneeboard(mission_id: str, entry: str) -> dict[str, str]:
    """Kneeboard-Seite entfernen (Pfad wie in list_kneeboards)."""
    s = session(mission_id)
    s.extra_files.pop(entry, None)
    s.removed_files.add(entry)
    s.dirty = True
    return {"removed": entry}


@mcp.tool()
def list_resources(mission_id: str) -> list[dict[str, Any]]:
    """Eingebettete Dateien (Skripte, Sounds, Bilder) mit Ressourcen-Schlüssel und alle Einträge der .miz."""
    s = session(mission_id)
    files = s.mission.map_resource.files.get("DEFAULT", {})
    res = [{"resource_key": k, "file": os.path.basename(v)} for k, v in files.items()]
    res += [{"zip_entry": n} for n in _zip_entries(s) if not n.startswith("l10n/") and n not in (
        "mission", "options", "warehouses", "theatre")]
    return res


@mcp.tool()
def add_resource(mission_id: str, file_path: str) -> dict[str, str]:
    """Datei (Lua-Skript, Sound, Bild) einbetten. Den resource_key nutzen z. B. DoScriptFile oder Sound-Aktionen."""
    m = touch(mission_id)
    key = m.map_resource.add_resource_file(_check_file(file_path))
    return {"resource_key": key.key, "file": os.path.basename(file_path)}


@mcp.tool()
def remove_resource(mission_id: str, resource_key: str) -> dict[str, str]:
    """Eingebettete Datei per Ressourcen-Schlüssel entfernen (Verweise darauf meldet validate nicht)."""
    m = touch(mission_id)
    files = m.map_resource.files.get("DEFAULT", {})
    if resource_key not in files:
        raise ValueError(f"'{resource_key}' nicht gefunden: {list(files)}")
    del files[resource_key]
    return {"removed": resource_key}
