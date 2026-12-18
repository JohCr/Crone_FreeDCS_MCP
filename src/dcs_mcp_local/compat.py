"""Compatibility with missions newer than pydcs 1.0.0: unknown trigger predicates and country ids.

pydcs looks trigger actions and conditions up in `dcs.action.actions_map` / `dcs.condition.condition_map`
and countries in `dcs.countries.country_dict`; an entry it does not know makes the whole mission
unloadable. Here unknown predicates load as pass-through objects that keep every parameter verbatim and
write the same Lua call into `trig` that the Mission Editor wrote, and unknown country ids get a minimal
`Country` subclass.
"""

from __future__ import annotations

import copy
import datetime
import re
from typing import Any

import dcs
from dcs import action, condition, countries, mapping
from dcs.country import Country
from dcs.lua.serialize import dumps
from dcs.terrain.marianaislands.marianaislands import MarianaIslands, PARAMETERS as _MARIANA_PARAMS
from dcs.terrain.terrain import MapView, Terrain, TransverseMercator

# Temp-copy-only key: normalized_copy stores the original Lua call of an unknown predicate here.
CALL_KEY = "__dcs_mcp_call"

# Parameter order of the Mission Editor (MissionEditor/modules/me_trigrules.lua), used only when the
# original call is not available (e.g. the trig table is missing).
_PARAM_ORDER = {
    "a_user_draw_show": ("coalitionlist", "rolelist"),
    "a_user_draw_hide": ("coalitionlist", "rolelist"),
    "a_effect_smoke_stop": ("name",),
    "a_shelling_zone": ("zone", "TNT", "shells_count"),
    "a_unit_set_life_percentage": ("unit", "life_percents"),
    "a_out_picture_stop": (),
    "c_group_member_fuel_less": ("group", "fuel_percent", "members_number"),
    "c_group_member_fuel_higher": ("group", "fuel_percent", "members_number"),
    "c_unit_hit": ("unit", "numhits"),
}
# Keys the ME stores on every action/condition without passing them to the call
_NOT_PARAMS = {"predicate", "ai_task", "meters", "zone", "coalitionlist", "unitType", "KeyDict_text",
               "KeyDict_radiotext", "KeyDict_comment", CALL_KEY}

KNOWN_ACTIONS = frozenset(action.actions_map)
KNOWN_CONDITIONS = frozenset(condition.condition_map)


def _fallback_call(data: dict) -> str:
    pred = data.get("predicate", "")
    keys = _PARAM_ORDER.get(pred)
    if keys is None:
        keys = tuple(k for k in data if k not in _NOT_PARAMS)
    return f"{pred}(" + ", ".join(dumps(data[k]) for k in keys if k in data) + ")"


class PassThroughAction(action.Action):
    """A trigger action pydcs does not know. Keeps the parameters and the original Lua call."""

    def __init__(self, predicate: str, data: dict | None = None, call: str | None = None) -> None:
        super().__init__(predicate)
        self.data = dict(data or {"predicate": predicate})
        self.call = call
        self.params = [v for k, v in self.data.items() if k not in _NOT_PARAMS]

    @classmethod
    def create_from_dict(cls, d, mission):
        data = dict(d)
        call = data.pop(CALL_KEY, None)
        return cls(data["predicate"], data, call)

    def dict(self) -> dict:
        return copy.deepcopy(self.data)

    def __repr__(self) -> str:
        return self.call or _fallback_call(self.data)


class PassThroughCondition(condition.Condition):
    """A trigger condition pydcs does not know. Keeps the parameters and the original Lua call."""

    def __init__(self, predicate: str, data: dict | None = None, call: str | None = None) -> None:
        super().__init__(predicate)
        self.data = dict(data or {"predicate": predicate})
        self.call = call
        self.params = [v for k, v in self.data.items() if k not in _NOT_PARAMS]

    @classmethod
    def create_from_dict(cls, d, mission):
        data = dict(d)
        call = data.pop(CALL_KEY, None)
        return cls(data["predicate"], data, call)

    def dict(self) -> dict:
        return copy.deepcopy(self.data)

    def __repr__(self) -> str:
        return self.call or _fallback_call(self.data)


class _PassThroughMap(dict):
    """actions_map / condition_map that answers unknown predicates with a pass-through class.
    Iteration and .get() are unchanged, so tools listing the known predicates see only real ones."""

    def __init__(self, base: dict, fallback: type) -> None:
        super().__init__(base)
        self._fallback = fallback

    def __missing__(self, key):
        if isinstance(key, str) and key:
            return self._fallback
        raise KeyError(key)


class Iraq(Terrain):
    center = {"lat": 33.257089, "long": 44.223899}
    temperature = [
        (4, 16), (6, 19), (10, 24), (16, 31), (21, 37), (25, 42),
        (27, 45), (27, 45), (23, 41), (17, 34), (10, 25), (6, 18),
    ]

    def __init__(self) -> None:
        super().__init__(
            "Iraq",
            TransverseMercator(
                central_meridian=45,
                false_easting=72290.0,
                false_northing=-3680057.0,
                scale_factor=0.9996,
            ),
            bounds=mapping.Rectangle(600000, -650000, -600000, 600000, self),
            map_view_default=MapView(mapping.Point(0, 0, self), self, 1000000),
            utc_offset=datetime.timezone(datetime.timedelta(hours=3)),
        )


class MarianaIslandsWWII(Terrain):
    center = dict(MarianaIslands.center)
    temperature = list(MarianaIslands.temperature)

    def __init__(self) -> None:
        super().__init__(
            "MarianaIslandsWWII",
            _MARIANA_PARAMS,
            bounds=mapping.Rectangle(1000 * 10000, -1000 * 1000, -300 * 1000, 500 * 1000, self),
            map_view_default=MapView(mapping.Point(76432, 48051, self), self, 1000000),
            utc_offset=datetime.timezone(datetime.timedelta(hours=10)),
        )


EXTRA_TERRAINS: dict[str, type[Terrain]] = {
    "Iraq": Iraq,
    "MarianaIslandsWWII": MarianaIslandsWWII,
}

_PATCHED_FORCED_OPTIONS = False
_PATCHED_EXTRA_TERRAINS = False
_PATCHED_DOSCRIPT = False


def _doscript_text(val: Any) -> str:
    if isinstance(val, str):
        return val
    str_fn = getattr(val, "str", None)
    if callable(str_fn):
        return str(str_fn())
    return "" if val is None else str(val)


def install() -> None:
    global _PATCHED_FORCED_OPTIONS, _PATCHED_EXTRA_TERRAINS, _PATCHED_DOSCRIPT
    if not isinstance(action.actions_map, _PassThroughMap):
        action.actions_map = _PassThroughMap(action.actions_map, PassThroughAction)
    if not isinstance(condition.condition_map, _PassThroughMap):
        condition.condition_map = _PassThroughMap(condition.condition_map, PassThroughCondition)
    if not _PATCHED_DOSCRIPT:
        def _doscript_init(self, text: Any = "") -> None:
            action.Action.__init__(self, action.DoScript.predicate)
            script = _doscript_text(text)
            self.text = script
            self.params.append(script)

        def _doscript_dict(self) -> dict[str, Any]:
            return {"predicate": self.predicate, "text": _doscript_text(self.text)}

        def _doscript_repr(self) -> str:
            return f"{self.predicate}({dumps(_doscript_text(self.text))})"

        def _doscript_create_from_dict(cls, d: dict[str, Any], mission):
            raw = d.get("text", "")
            default_strings = (
                (getattr(mission, "translation", None) and mission.translation.strings.get("DEFAULT")) or {}
            )
            if isinstance(raw, str) and raw in default_strings and ("KeyDict_text" in d or raw.startswith("DictKey_")):
                raw = default_strings[raw]
            elif not raw and isinstance(d.get("KeyDict_text"), str) and d["KeyDict_text"] in default_strings:
                raw = default_strings[d["KeyDict_text"]]
            return cls("" if raw is None else str(raw))

        action.DoScript.__init__ = _doscript_init  # type: ignore[method-assign]
        action.DoScript.dict = _doscript_dict  # type: ignore[method-assign]
        action.DoScript.__repr__ = _doscript_repr  # type: ignore[method-assign]
        action.DoScript.create_from_dict = classmethod(_doscript_create_from_dict)  # type: ignore[assignment]
        _PATCHED_DOSCRIPT = True
    if not _PATCHED_FORCED_OPTIONS:
        from dcs.forcedoptions import ForcedOptions

        orig_load = ForcedOptions.load_from_dict
        orig_dict = ForcedOptions.dict

        def _load_from_dict(self, d):
            if isinstance(d, dict) and d.get("optionsView") == "optview_extended":
                d_copy = {k: v for k, v in d.items() if k != "optionsView"}
                orig_load(self, d_copy)
                self.options_view = None
                self.unknown_options["optionsView"] = "optview_extended"
            else:
                orig_load(self, d)

        def _dict(self):
            res = orig_dict(self)
            if self.options_view is not None:
                res.pop("optionsViewExtended", None)
            elif "optionsView" in self.unknown_options:
                res["optionsView"] = self.unknown_options["optionsView"]
                if "optionsViewExtended" in self.unknown_options:
                    res["optionsViewExtended"] = copy.deepcopy(self.unknown_options["optionsViewExtended"])
            return res

        ForcedOptions.load_from_dict = _load_from_dict  # type: ignore[method-assign]
        ForcedOptions.dict = _dict  # type: ignore[method-assign]
        _PATCHED_FORCED_OPTIONS = True
    if not _PATCHED_EXTRA_TERRAINS:
        from dcs import mission as _dmis, terrain as _dter

        for tname, tcls in EXTRA_TERRAINS.items():
            setattr(_dter, tname, tcls)

        orig_load_file = _dmis.Mission.load_file

        def _load_file_with_extra_terrains(self, filename: str, bypass_triggers: bool = False):
            orig_loads = _dmis.lua.loads
            orig_caucasus = _dter.Caucasus

            def _wrapped_loads(data: str, *args, **kwargs):
                res = orig_loads(data, *args, **kwargs)
                if isinstance(res, dict) and isinstance(res.get("mission"), dict):
                    mis = res["mission"]
                    trg = mis.get("triggers")
                    if trg is None:
                        mis["triggers"] = {"zones": {}}
                    elif isinstance(trg, dict):
                        trg.setdefault("zones", {})
                    for k in ("trigrules", "goals", "failures", "forcedOptions"):
                        if mis.get(k) is None:
                            mis[k] = {}
                    th = mis.get("theatre")
                    if isinstance(th, str) and th in EXTRA_TERRAINS:
                        mis["theatre"] = "Caucasus"
                        _dter.Caucasus = EXTRA_TERRAINS[th]  # type: ignore[misc]
                return res

            _dmis.lua.loads = _wrapped_loads
            try:
                return orig_load_file(self, filename, bypass_triggers=bypass_triggers)
            finally:
                _dmis.lua.loads = orig_loads
                _dter.Caucasus = orig_caucasus

        _dmis.Mission.load_file = _load_file_with_extra_terrains  # type: ignore[method-assign]
        _PATCHED_EXTRA_TERRAINS = True


# --------------------------------------------------------------------------- #
# Original Lua calls from the trig table
# --------------------------------------------------------------------------- #
def find_calls(code: str, name: str) -> list[str]:
    """All calls `name(...)` in a Lua snippet, in order, skipping string contents."""
    out: list[str] = []
    i, n = 0, len(code)
    quote = None
    while i < n:
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if code.startswith(name, i) and (i == 0 or not (code[i - 1].isalnum() or code[i - 1] in "_.:")):
            j = i + len(name)
            while j < n and code[j] in " \t":
                j += 1
            if j < n and code[j] == "(":
                end = _close_paren(code, j)
                if end is not None:
                    out.append(code[i:end + 1])
                    i = end + 1
                    continue
        i += 1
    return out


def _close_paren(code: str, start: int) -> int | None:
    depth, quote, i = 0, None, start
    while i < len(code):
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _sorted_items(d: Any) -> list[tuple[Any, Any]]:
    if not isinstance(d, dict):
        return []
    return sorted(d.items(), key=lambda kv: (isinstance(kv[0], str), kv[0]))


def annotate_unknown_predicates(mission: dict) -> list[str]:
    """Store the ME's original Lua call next to every unknown trigger predicate (temp copy only), so the
    pass-through objects write `trig` exactly as it was. Returns the unknown predicate names."""
    trig = mission.get("trig") if isinstance(mission.get("trig"), dict) else {}
    found: set[str] = set()
    trigrules = mission.get("trigrules") if isinstance(mission.get("trigrules"), dict) else {}
    for idx, rule in trigrules.items():
        if not isinstance(rule, dict):
            continue
        for part, known, trig_key in (("actions", KNOWN_ACTIONS, "actions"),
                                      ("rules", KNOWN_CONDITIONS, "conditions")):
            code = (trig.get(trig_key) or {}).get(idx)
            seen: dict[str, int] = {}
            for _, item in _sorted_items(rule.get(part)):
                pred = item.get("predicate") if isinstance(item, dict) else None
                if not pred or pred in known:
                    continue
                found.add(pred)
                n = seen[pred] = seen.get(pred, -1) + 1
                calls = find_calls(code, pred) if isinstance(code, str) else []
                if n < len(calls):
                    item[CALL_KEY] = calls[n]
    result = mission.get("result") if isinstance(mission.get("result"), dict) else {}
    goals = mission.get("goals") if isinstance(mission.get("goals"), dict) else {}
    side_idx: dict[str, int] = {}
    for _, goal in _sorted_items(goals):
        if not isinstance(goal, dict):
            continue
        side = str(goal.get("side") or "").lower()
        side_idx[side] = side_idx.get(side, 0) + 1
        code = ((result.get(side) or {}).get("conditions") or {}).get(side_idx[side])
        seen = {}
        for _, item in _sorted_items(goal.get("rules")):
            pred = item.get("predicate") if isinstance(item, dict) else None
            if not pred or pred in KNOWN_CONDITIONS:
                continue
            found.add(pred)
            n = seen[pred] = seen.get(pred, -1) + 1
            calls = find_calls(code, pred) if isinstance(code, str) else []
            if n < len(calls):
                item[CALL_KEY] = calls[n]
    return sorted(p for p in found if p)


# --------------------------------------------------------------------------- #
# Countries
# --------------------------------------------------------------------------- #
def _country_class(cid: int, name: str, short: str) -> type[Country]:
    def __init__(self):  # noqa: N807
        Country.__init__(self, cid, name, short)

    cls = type(re.sub(r"\W", "", name) or f"Country{cid}", (Country,),
               {"id": cid, "name": name, "shortname": short, "__init__": __init__,
                "callsign": {}, "planes": [], "helicopters": [], "_dcs_mcp_placeholder": True})
    return cls


def register_unknown_countries(mission: dict) -> list[dict[str, Any]]:
    """Give every country id pydcs 1.0.0 does not know a minimal Country class, named like in the
    mission where it has a country table there. Returns the registered ones."""
    ids: dict[int, str | None] = {}
    for side in (mission.get("coalitions") or {}).values() if isinstance(mission.get("coalitions"), dict) else []:
        for cid in (side or {}).values() if isinstance(side, dict) else []:
            if isinstance(cid, int):
                ids.setdefault(cid, None)
    for side in (mission.get("coalition") or {}).values() if isinstance(mission.get("coalition"), dict) else []:
        for ctry in ((side or {}).get("country") or {}).values() if isinstance(side, dict) else []:
            if isinstance(ctry, dict) and isinstance(ctry.get("id"), int):
                ids[ctry["id"]] = ctry.get("name") or ids.get(ctry["id"])
    added = []
    for cid, name in sorted(ids.items()):
        existing = countries.country_dict.get(cid)
        if existing is not None:
            if not (getattr(existing, "_dcs_mcp_placeholder", False)
                    and existing.name == f"Country {cid}"
                    and name and name != existing.name):
                continue
            countries.countries_by_name.pop(existing.name, None)
        name = name or f"Country {cid}"
        if name in countries.countries_by_name:
            name = f"{name} ({cid})"
        short = f"C{cid}"
        cls = _country_class(cid, name, short)
        countries.country_dict[cid] = cls
        countries.countries_by_name[name] = cls
        if short not in countries.countries_by_short_name or getattr(
                countries.countries_by_short_name[short], "_dcs_mcp_placeholder", False):
            countries.countries_by_short_name[short] = cls
        added.append({"id": cid, "name": name})
    return added


# --------------------------------------------------------------------------- #
# Theatres
# --------------------------------------------------------------------------- #
def check_theatre(mission: dict) -> None:
    theatre = mission.get("theatre")
    # theatre names pydcs 1.0.0's Mission.load_dict accepts plus EXTRA_TERRAINS registered in compat
    known = {"Caucasus", "Nevada", "Normandy", "PersianGulf", "TheChannel", "Syria", "MarianaIslands",
             "Falklands", "SinaiMap", "GermanyCW", "Kola", "Afghanistan"} | set(EXTRA_TERRAINS)
    if isinstance(theatre, str) and theatre not in known:
        raise ValueError(
            f"This mission is on the map '{theatre}', which pydcs {getattr(dcs, '__version__', '1.0.0')} "
            f"does not support (no terrain, projection or airfield data), so it cannot be opened. "
            f"Supported maps: {sorted(known)}.")

