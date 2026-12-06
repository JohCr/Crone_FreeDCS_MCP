"""Read ED data from the local DCS installation (Lua files in an embedded Lua sandbox).

Only reads files from your own installation; none of it is distributed with the project.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

from . import paths

_PRELUDE = r"""
local names = {}
setmetatable(_G, {__index = function(t, k) return k end})
function dofile(...) return nil end
function require(...) return {translate = function(s) return s end} end
function _(s) return s end
gettext = {translate = function(s) return s end}
"""


def _lua():
    try:
        from lupa import LuaRuntime  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("Package 'lupa' is missing: uv add lupa") from e
    rt = LuaRuntime(unpack_returned_tuples=True)
    rt.execute(_PRELUDE)
    return rt


def _to_py(obj: Any, depth: int = 0) -> Any:
    if depth > 40:
        return None
    if hasattr(obj, "items") and type(obj).__name__.startswith("_Lua"):
        items = list(obj.items())
        if items and all(isinstance(k, (int, float)) and float(k).is_integer() for k, _ in items):
            keys = sorted(int(k) for k, _ in items)
            if keys == list(range(1, len(keys) + 1)):
                return [_to_py(obj[k], depth + 1) for k in keys]
        return {(int(k) if isinstance(k, float) and k.is_integer() else k): _to_py(v, depth + 1) for k, v in items}
    if callable(obj):
        return None
    return obj


def run_lua_file(path: Path, *globals_wanted: str) -> dict[str, Any]:
    rt = _lua()
    code = path.read_text(encoding="utf-8", errors="ignore")
    rt.execute(code)
    g = rt.globals()
    return {name: _to_py(g[name]) for name in globals_wanted}


def install_file(*rel: str) -> Path | None:
    root = paths.install_dir()
    if root is None:
        return None
    p = root.joinpath(*rel)
    return p if p.exists() else None


# --------------------------------------------------------------------------- #
@functools.lru_cache(maxsize=None)
def me_templates_detailed() -> dict[str, Any]:
    """MissionEditor/data/scripts/templates.lua plus user-saved templates with _source ('shipped'|'yours')."""
    out: dict[str, Any] = {}
    f = install_file("MissionEditor", "data", "scripts", "templates.lua")
    if f:
        for name, tmpl in (run_lua_file(f, "templates")["templates"] or {}).items():
            if isinstance(tmpl, dict):
                out[str(name)] = {**tmpl, "_source": "shipped"}
    user = paths.saved_games_dir() / "MissionEditor" / "templates.lua"
    if user.exists():
        try:
            for name, tmpl in (run_lua_file(user, "templates")["templates"] or {}).items():
                if not isinstance(tmpl, dict):
                    continue
                key = str(name)
                if key in out:
                    shipped_raw = {k: v for k, v in out[key].items() if k != "_source"}
                    if shipped_raw == tmpl:
                        continue
                    cand = f"{key}-copy"
                    n = 2
                    while cand in out:
                        cand = f"{key}-copy-{n}"
                        n += 1
                    key = cand
                out[key] = {**tmpl, "_source": "yours"}
        except Exception:
            pass
    return out


def me_templates() -> dict[str, Any]:
    """MissionEditor/data/scripts/templates.lua plus user-saved templates."""
    return {k: {kk: vv for kk, vv in v.items() if kk != "_source"}
            for k, v in me_templates_detailed().items()}


me_templates.cache_clear = me_templates_detailed.cache_clear  # type: ignore[attr-defined]


def template_country(tmpl: dict[str, Any]) -> str | None:
    """Resolve country name from a Mission Editor template dict."""
    if isinstance(tmpl.get("country"), str) and tmpl["country"]:
        return tmpl["country"]
    cid = tmpl.get("countryId")
    if cid is not None:
        try:
            from dcs import countries
            cls = countries.country_dict.get(int(cid))
            if cls is not None:
                return str(cls.name)
        except (TypeError, ValueError):
            pass
    return None


def _terrain_folder(theater: str) -> Path | None:
    root = paths.install_dir()
    if root is None:
        return None
    base = root / "Mods" / "terrains"
    if not base.exists():
        return None
    want = theater.lower().replace(" ", "")
    aliases = {"marianaislandswwii": "marianaswwii", "marianaswwii": "marianaswwii"}
    alias = aliases.get(want)
    for d in base.iterdir():
        dlow = d.is_dir() and d.name.lower().replace(" ", "")
        if dlow and (dlow in (want, want.replace("map", ""), want + "map") or (alias and dlow == alias)):
            return d
    for d in base.iterdir():
        if d.is_dir() and want[:5] in d.name.lower():
            return d
    return None


@functools.lru_cache(maxsize=None)
def beacons(theater: str) -> list[dict[str, Any]]:
    folder = _terrain_folder(theater)
    if not folder:
        return []
    f = next((p for p in folder.iterdir() if p.name.lower() == "beacons.lua"), None)
    if not f:
        return []
    return run_lua_file(f, "beacons")["beacons"] or []


@functools.lru_cache(maxsize=None)
def radios(theater: str) -> list[dict[str, Any]]:
    folder = _terrain_folder(theater)
    if not folder:
        return []
    f = next((p for p in folder.iterdir() if p.name.lower() == "radio.lua"), None)
    if not f:
        return []
    return run_lua_file(f, "radio")["radio"] or []


@functools.lru_cache(maxsize=None)
def weather_presets() -> dict[str, Path]:
    d = install_file("MissionEditor", "data", "scripts", "weather")
    if not d:
        return {}
    return {p.stem: p for p in sorted(d.glob("*.lua"))}


def weather_preset(name: str) -> dict[str, Any]:
    presets = weather_presets()
    key = next((k for k in presets if k.lower() == name.lower()), None)
    if key is None:
        raise ValueError(f"Unknown weather preset '{name}'. Available: {list(presets)}")
    rt = _lua()
    rt.execute(presets[key].read_text(encoding="utf-8", errors="ignore"))
    g = rt.globals()
    for cand in ("vdata", "weather", "preset", "data"):
        if g[cand] is not None and not isinstance(g[cand], str):
            return _to_py(g[cand])
    raise ValueError(f"Could not read preset '{key}'.")


@functools.lru_cache(maxsize=None)
def default_coalitions() -> dict[str, list]:
    for f in (paths.saved_games_dir() / "MissionEditor" / "default_coalitions.lua",
              install_file("MissionEditor", "data", "scripts", "default_coalitions.lua")):
        if f and Path(f).exists():
            try:
                rt = _lua()
                rt.execute(Path(f).read_text(encoding="utf-8", errors="ignore"))
                g = rt.globals()
                for cand in ("coalitions", "default_coalitions", "data"):
                    if g[cand] is not None and not isinstance(g[cand], str):
                        return _to_py(g[cand])
            except Exception:
                continue
    return {}
