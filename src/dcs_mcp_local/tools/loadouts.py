"""Aircraft weapons and radios."""

from __future__ import annotations

from typing import Any

from dcs import task, unit as dunit, weapons_data

from ..core import find_group, jsonable, main_task, mcp, mission, touch, unit_type


def valid_laser_code(v: Any) -> bool:
    """DCS laser codes: 1111-1788, first digit 1, second 1-7, third and fourth 1-8."""
    s = str(int(v)) if isinstance(v, (int, float)) and float(v).is_integer() else str(v)
    return (len(s) == 4 and s.isdigit() and s[0] == "1" and "1" <= s[1] <= "7"
            and all("1" <= c <= "8" for c in s[2:]))


def known_settings_for_type(type_id: str) -> dict[str, set[str]]:
    """CLSID -> setting keys as they appear in the type's default loadouts."""
    from ..core import any_unit_type
    out: dict[str, set[str]] = {}
    try:
        _cat, t = any_unit_type(type_id)
        t.load_payloads()
    except Exception:  # noqa: BLE001
        return out
    for pl in (getattr(t, "payloads", None) or {}).values():
        for pyl in (pl.get("pylons") or {}).values():
            if isinstance(pyl.get("settings"), dict):
                out.setdefault(pyl.get("CLSID"), set()).update(map(str, pyl["settings"]))
    return out


def validate_weapon_settings(unit_type_obj: Any, clsid: str, settings: Any) -> tuple[list[str], bool]:
    """Validate weapon settings dict for (unit_type, clsid). Returns (errors, was_checked_against_loadouts)."""
    if not isinstance(settings, dict):
        return [f"settings must be a dict, got {type(settings).__name__}"], False
    errs: list[str] = []
    for k, v in settings.items():
        ks = str(k)
        if ks == "laser_code" and not valid_laser_code(v):
            errs.append(f"laser_code {v!r} invalid (expected 1111-1788 with digits 2 in 1..7 and 3-4 in 1..8)")
        elif ("delay" in ks or "altitude" in ks):
            try:
                num = float(v)
            except (TypeError, ValueError):
                errs.append(f"{ks}={v!r} must be numeric")
            else:
                if num < 0:
                    errs.append(f"{ks}={v!r} cannot be negative")
        elif ks.startswith("NFP_fuze_type") and not isinstance(v, str):
            errs.append(f"{ks} should be a fuze name string, got {v!r}")
    ks_map = known_settings_for_type(unit_type_obj.id)
    allowed_keys = ks_map.get(clsid)
    if allowed_keys is None:
        return errs, False
    extra = sorted(str(k) for k in settings if str(k) not in allowed_keys)
    if extra:
        errs.append(f"unknown setting key(s) {extra} for {clsid} (known: {sorted(allowed_keys)})")
    return errs, True


def _flying(type_id: str):
    try:
        return unit_type("plane", type_id)
    except ValueError:
        return unit_type("helicopter", type_id)


def _pylon_classes(t) -> dict[int, Any]:
    out = {}
    for name in dir(t):
        if name.startswith("Pylon") and name[5:].isdigit():
            out[int(name[5:])] = getattr(t, name)
    return dict(sorted(out.items()))


def _weapons_on(pylon_cls) -> list[dict]:
    out = []
    for k in dir(pylon_cls):
        if k.startswith("_"):
            continue
        v = getattr(pylon_cls, k)
        if isinstance(v, tuple) and len(v) == 2 and isinstance(v[1], dict):
            out.append({"clsid": v[1].get("clsid"), "name": v[1].get("name"), "weight_kg": v[1].get("weight")})
    return out


def _resolve_weapon(t, pylon: int, weapon: str) -> dict:
    allowed = _weapons_on(_pylon_classes(t).get(pylon, object))
    for w in allowed:
        if weapon in (w["clsid"], w["name"]) or weapon.lower() == str(w["name"]).lower():
            return {"clsid": w["clsid"], "name": w["name"]}
    hits = [w["name"] for w in allowed if weapon.lower() in str(w["name"]).lower()]
    starts = sorted((h for h in hits if str(h).lower().startswith(weapon.lower())), key=len)
    pick = hits[0] if len(hits) == 1 else (starts[0] if starts else None)
    if pick is not None:
        w = next(w for w in allowed if w["name"] == pick)
        return {"clsid": w["clsid"], "name": w["name"]}
    raise ValueError(f"Weapon '{weapon}' does not fit pylon {pylon} of {t.id}. Similar: {hits[:10]} "
                     f"(list_weapons).")


@mcp.tool()
def list_weapons(aircraft_type: str, pylon: int | None = None, contains: str | None = None) -> dict[str, Any]:
    """Weapons per pylon for an aircraft type (CLSID and name)."""
    t = _flying(aircraft_type)
    out = {}
    for num, cls in _pylon_classes(t).items():
        if pylon is not None and num != pylon:
            continue
        ws = _weapons_on(cls)
        if contains:
            ws = [w for w in ws if contains.lower() in str(w["name"]).lower()]
        out[str(num)] = ws
    return {"aircraft": t.id, "pylons": out}


@mcp.tool()
def list_weapon_settings(aircraft_type: str, weapon: str | None = None) -> list[dict[str, Any]]:
    """Weapon settings (fuzes, laser code ...) as they appear in this type's default loadouts."""
    t = _flying(aircraft_type)
    t.load_payloads()
    seen: dict[str, dict] = {}
    for p in (t.payloads or {}).values():
        for pyl in p.get("pylons", {}).values():
            if "settings" in pyl:
                cid = pyl["CLSID"]
                name = (weapons_data.weapon_ids.get(cid) or {}).get("name", cid)
                if weapon and weapon.lower() not in f"{cid} {name}".lower():
                    continue
                seen.setdefault(cid, {"clsid": cid, "name": name, "settings": jsonable(pyl["settings"])})
    return list(seen.values())


@mcp.tool()
def list_role_loadouts(aircraft_type: str, role: str | None = None) -> list[dict[str, Any]]:
    """Saved loadouts from the payload library (DCS + Saved Games), optionally filtered by role (CAP, CAS, SEAD ...)."""
    t = _flying(aircraft_type)
    t.load_payloads()
    tid = main_task(role).id if role else None
    out = []
    for name, p in sorted((t.payloads or {}).items()):
        tasks = [x for x in (p.get("tasks") or {}).values()] if isinstance(p.get("tasks"), dict) else (p.get("tasks") or [])
        if tid is not None and tasks and tid not in tasks:
            continue
        weapons = []
        for pyl in p.get("pylons", {}).values():
            w = weapons_data.weapon_ids.get(pyl["CLSID"])
            weapons.append(f'{pyl["num"]}: {w["name"] if w else pyl["CLSID"]}')
        out.append({"name": name, "tasks": tasks, "pylons": sorted(weapons)})
    return out


def _units(m, group_name: str, unit_name: str | None):
    _s, _c, cat, g = find_group(m, group_name)
    if cat not in ("plane", "helicopter"):
        raise ValueError("Weapons only exist for planes/helicopters.")
    us = [u for u in g.units if unit_name is None or str(u.name) == unit_name]
    if not us:
        raise ValueError(f"Unit '{unit_name}' is not in {group_name}.")
    return g, us


def _payload_out(us, extras: dict[int, dict[str, Any]] | None = None) -> list[dict]:
    out = []
    for u in us:
        d: dict[str, Any] = {
            "unit": str(u.name),
            "pylons": {
                str(k): (weapons_data.weapon_ids.get(v.get("CLSID")) or {}).get("name", v.get("CLSID"))
                for k, v in sorted(u.pylons.items())
            },
        }
        pset = {str(k): jsonable(v["settings"]) for k, v in sorted(u.pylons.items()) if isinstance(v, dict) and v.get("settings")}
        if pset:
            d["settings_written"] = pset
        if getattr(u, "payload_restricted", None) is not None:
            d["restricted"] = jsonable(u.payload_restricted)
        if extras and u.id in extras:
            for ek, ev in extras[u.id].items():
                if ev:
                    d[ek] = ev
        out.append(d)
    return out


def _parse_pylon_spec(u, num: int, spec: Any, force: bool) -> tuple[dict[str, Any] | None, list[str], bool]:
    """Parse pylon value (`""`, CLSID/name str, or `{CLSID, settings}`) -> (pylon_dict_or_None, warnings, checked)."""
    if spec is None or spec == "":
        return None, [], True
    settings = None
    if isinstance(spec, dict):
        weapon = spec.get("CLSID") or spec.get("clsid") or spec.get("weapon") or ""
        if not weapon:
            return None, [], True
        settings = spec.get("settings")
    elif isinstance(spec, str):
        weapon = spec
    else:
        raise ValueError(f"Pylon {num}: expected weapon name/CLSID or dict {{CLSID, settings}}, got {spec!r}.")
    warns: list[str] = []
    try:
        w = _resolve_weapon(u.unit_type, num, str(weapon))
        clsid = w["clsid"]
    except ValueError as e:
        if not force:
            raise
        warns.append(str(e))
        clsid = str(weapon)
    entry: dict[str, Any] = {"CLSID": clsid}
    checked = True
    if settings is not None:
        serrs, checked = validate_weapon_settings(u.unit_type, clsid, settings)
        if serrs:
            msg = f"Pylon {num} ({clsid}): " + "; ".join(serrs)
            if not force:
                raise ValueError(msg)
            warns.append(msg)
        if isinstance(settings, dict) and settings:
            entry["settings"] = dict(settings)
    return entry, warns, checked


def _prepare_pylons_and_restricted(us, pylons: dict[Any, Any], restricted: dict[Any, list[str]] | None,
                                   force: bool):
    """Validate everything across all target units BEFORE mutating any unit."""
    per_unit: dict[int, dict[str, Any]] = {}
    for u in us:
        planned_pylons: list[tuple[int, dict[str, Any] | None]] = []
        unit_warns: list[str] = []
        not_checked: list[int] = []
        for raw_num, spec in pylons.items():
            try:
                n = int(raw_num)
            except (TypeError, ValueError):
                raise ValueError(f"Invalid pylon number {raw_num!r}.") from None
            entry, warns, checked = _parse_pylon_spec(u, n, spec, force=force)
            planned_pylons.append((n, entry))
            unit_warns.extend(warns)
            if not checked:
                not_checked.append(n)
        planned_restricted = None
        has_restricted_update = restricted is not None
        if restricted is not None:
            if not isinstance(restricted, dict):
                raise ValueError("restricted must be a dict {pylon: [weapon_or_clsid, ...]} or {}.")
            if restricted:
                rmap: dict[int, dict[int, str]] = {}
                for raw_num, items in restricted.items():
                    n = int(raw_num)
                    cids = []
                    for it in items:
                        try:
                            cids.append(_resolve_weapon(u.unit_type, n, str(it))["clsid"])
                        except ValueError as e:
                            if not force:
                                raise
                            unit_warns.append(str(e))
                            cids.append(str(it))
                    if cids:
                        rmap[n] = {i: c for i, c in enumerate(cids, 1)}
                planned_restricted = rmap
        per_unit[u.id] = {
            "pylons": planned_pylons,
            "has_restricted": has_restricted_update,
            "restricted": planned_restricted,
            "validation_warnings": unit_warns,
            "settings_not_checked": not_checked,
        }
    return per_unit


@mcp.tool()
def apply_loadout_from_library(mission_id: str, group_name: str, loadout_name: str,
                               unit_name: str | None = None) -> list[dict]:
    """Load a named loadout (list_role_loadouts) onto all units of the group or onto one unit."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        u.unit_type.load_payloads()
        if u.unit_type.loadout_by_name(loadout_name) is None:
            names = list((u.unit_type.payloads or {}).keys())[:30]
            raise ValueError(f"Loadout '{loadout_name}' does not exist for {u.type}. Available: {names}")
        u.reset_loadout()
        for entry in u.unit_type.loadout_by_name(loadout_name):
            u.load_pylon(entry)
    return _payload_out(us)


@mcp.tool()
def set_payload(mission_id: str, group_name: str, pylons: dict[str, Any], unit_name: str | None = None,
                fuel_percent: float | None = None, chaff: int | None = None, flare: int | None = None,
                gun_percent: int | None = None, force: bool = False,
                restricted: dict[str, list[str]] | None = None) -> list[dict]:
    """Set individual pylons transactionally: {"1": "AIM-9M", "5": {"CLSID": "<CLSID>", "settings": {...}}}.

    Other pylons stay as they are. Pass "" on a pylon to clear it.
    restricted: {pylon: [weapon/CLSID, ...]} restricts player rearming ({} clears restrictions).
    force=True writes unvalidated stores/settings and returns validation_warnings instead of rejecting.
    """
    m = mission(mission_id)
    _g, us = _units(m, group_name, unit_name)
    plan = _prepare_pylons_and_restricted(us, pylons, restricted, force=force)
    touch(mission_id)
    extras: dict[int, dict[str, Any]] = {}
    for u in us:
        up = plan[u.id]
        for n, entry in up["pylons"]:
            if entry is None:
                u.pylons.pop(n, None)
            else:
                u.pylons[n] = entry
        if up["has_restricted"]:
            u.payload_restricted = up["restricted"]
        if fuel_percent is not None:
            u.fuel = int(u.unit_type.fuel_max * fuel_percent / 100)
        for attr, val in (("chaff", chaff), ("flare", flare), ("gun", gun_percent)):
            if val is not None:
                setattr(u, attr, val)
        extras[u.id] = {
            "validation_warnings": up["validation_warnings"],
            "settings_not_checked": up["settings_not_checked"],
        }
    return _payload_out(us, extras)


@mcp.tool()
def clear_payload(mission_id: str, group_name: str, unit_name: str | None = None) -> list[dict]:
    """Empty all pylons."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        u.reset_loadout()
    return _payload_out(us)


@mcp.tool()
def replace_payload(mission_id: str, group_name: str, replace: str | None = None,
                    with_weapon: str | None = None, unit_name: str | None = None,
                    pylons: dict[str, Any] | None = None, force: bool = False) -> list[dict]:
    """Replace an aircraft's payload. Two modes:

    1) Full replacement (pylons={"1": "AIM-9X", ...}): transactionally clears all pylons and sets exact pylons.
    2) Swap mode (replace='AIM-9M', with_weapon='AIM-9X'): replaces a loaded weapon on matching pylons.
    """
    m = mission(mission_id)
    _g, us = _units(m, group_name, unit_name)
    if pylons is not None:
        plan = _prepare_pylons_and_restricted(us, pylons, None, force=force)
        touch(mission_id)
        extras: dict[int, dict[str, Any]] = {}
        for u in us:
            up = plan[u.id]
            replaced_nums = sorted(u.pylons.keys())
            u.reset_loadout()
            for n, entry in up["pylons"]:
                if entry is not None:
                    u.pylons[n] = entry
            extras[u.id] = {
                "replaced": replaced_nums,
                "validation_warnings": up["validation_warnings"],
                "settings_not_checked": up["settings_not_checked"],
            }
        return _payload_out(us, extras)

    if not replace or not with_weapon:
        raise ValueError("Pass either pylons={...} (full replace) or both replace and with_weapon (swap).")
    planned_swaps: list[tuple[Any, int, dict[str, Any]]] = []
    for u in us:
        for n, v in list(u.pylons.items()):
            cur = (weapons_data.weapon_ids.get(v.get("CLSID")) or {}).get("name", "")
            if replace.lower() in cur.lower() or replace == v.get("CLSID"):
                w = _resolve_weapon(u.unit_type, n, with_weapon)
                planned_swaps.append((u, n, {"CLSID": w["clsid"]}))
    if not planned_swaps:
        raise ValueError(f"'{replace}' is not loaded on any pylon.")
    touch(mission_id)
    for u, n, val in planned_swaps:
        u.pylons[n] = val
    return _payload_out(us)


# --------------------------------------------------------------------------- #
# Radio & band intelligence
# --------------------------------------------------------------------------- #
_MULTIBAND_UHF_DEFAULTS = frozenset({
    "FA-18C_hornet", "F-14B", "F-14A-135-GR", "F-14A-135-GR-Early", "F-14A-95-GR", "F-14BU",
})


def aircraft_radio_bands(ut: Any) -> dict[int, dict[str, Any]]:
    """Derive radio frequency bands and connected intra-flight channel per radio from unit_type."""
    pr = getattr(ut, "panel_radio", None) or {}
    default_rf = getattr(ut, "radio_frequency", None)
    uid = str(getattr(ut, "id", ""))
    all_freqs = [
        float(f)
        for r in pr.values()
        if isinstance(r, dict)
        for f in (r.get("channels") or {}).values()
        if isinstance(f, (int, float))
    ]
    any_fm = any(20.0 <= f <= 88.0 for f in all_freqs)
    has_uhf = any(f >= 225.0 for f in all_freqs)
    out: dict[int, dict[str, Any]] = {}
    for rid, rdict in pr.items():
        if not isinstance(rdict, dict):
            continue
        chans = rdict.get("channels") or {}
        freqs = [float(f) for f in chans.values() if isinstance(f, (int, float)) and f >= 10.0]
        bands: list[tuple[float, float, str]] = []
        if any(20.0 <= f <= 88.0 for f in freqs):
            fm_freqs = [f for f in freqs if 20.0 <= f <= 88.0]
            if all(37.0 <= f <= 43.0 for f in fm_freqs) and len(freqs) <= 6:
                bands.append((38.0, 42.4, "AM"))
            elif min(fm_freqs) < 30.0:
                bands.append((20.0, 59.975, "FM"))
            else:
                bands.append((30.0, 87.975, "FM"))
        if any(100.0 <= f <= 174.0 for f in freqs):
            vhf_freqs = [f for f in freqs if 100.0 <= f <= 174.0]
            lo = 100.0 if any(f < 116.0 for f in vhf_freqs) else 108.0
            bands.append((lo, 156.0, "AM"))
            if has_uhf and not any_fm and not any(f < 116.0 for f in vhf_freqs):
                bands.append((30.0, 87.975, "FM"))
        if any(f >= 225.0 for f in freqs):
            bands.append((225.0, 399.975, "AM"))
            if uid in _MULTIBAND_UHF_DEFAULTS:
                if (108.0, 173.975, "AM") not in bands:
                    bands.append((108.0, 173.975, "AM"))
                if (30.0, 87.975, "FM") not in bands:
                    bands.append((30.0, 87.975, "FM"))
        conn_ch = 1
        if chans:
            if default_rf is not None and 2 in chans and float(chans[2]) == float(default_rf) and float(chans.get(1, -1)) != float(default_rf):
                conn_ch = 2
            elif 1 not in chans:
                conn_ch = min(int(k) for k in chans)
        out[int(rid)] = {"bands": bands, "connected_channel": conn_ch, "channels": chans}
    return out


def is_freq_valid_for_airframe(ut: Any, freq_mhz: float) -> bool:
    """Validate whether freq_mhz is tunable by the airframe's radios (as DCS ME checks)."""
    if isinstance(freq_mhz, bool) or not isinstance(freq_mhz, (int, float)) or freq_mhz <= 0 or freq_mhz > 400.0:
        return False
    rf = getattr(ut, "radio_frequency", None)
    uid = str(getattr(ut, "id", ""))
    if rf is not None and 2.0 <= float(rf) < 20.0 and 2.0 <= freq_mhz <= 20.0:
        return True
    bands_map = aircraft_radio_bands(ut)
    all_bands = [b for info in bands_map.values() for b in info["bands"]]
    # Strictly low-band / WWII airframes without UHF (rejects e.g. 251 MHz on Bf-109K-4 / P-51D)
    if all_bands and max(hi for _, hi, _ in all_bands) <= 156.0 \
            and (rf is None or any(lo <= float(rf) <= hi for lo, hi, _ in all_bands)) \
            and uid != "MiG-21Bis":
        return any(lo <= freq_mhz <= hi for lo, hi, _ in all_bands)
    if any(lo <= freq_mhz <= hi for lo, hi, _ in all_bands):
        return True
    if (20.0 <= freq_mhz <= 87.975) or (100.0 <= freq_mhz <= 173.975) or (225.0 <= freq_mhz <= 399.975):
        return True
    return False


def _pick_modulation(ut: Any, freq_mhz: float) -> str:
    bands_map = aircraft_radio_bands(ut)
    for info in bands_map.values():
        for lo, hi, mod in info["bands"]:
            if lo <= freq_mhz <= hi:
                return mod
    if 20.0 <= freq_mhz < 88.0:
        uid = str(getattr(ut, "id", ""))
        if any(w in uid for w in ("Bf-109", "FW-190")):
            return "AM"
        return "FM"
    return "AM"


def apply_group_frequency(g, frequency_mhz: float | None = None, modulation: str | None = None,
                          radio_id: int | None = None) -> dict[str, Any]:
    """Set group frequency & modulation like the Mission Editor, syncing Client preset channels and SetFrequency tasks."""
    u0 = g.units[0]
    freq = float(frequency_mhz) if frequency_mhz is not None else float(getattr(g, "frequency", 0) or 0)
    if freq <= 0:
        raise ValueError(f"Invalid frequency {freq} MHz (must be > 0).")
    if modulation is not None:
        mod = modulation.upper()
        if mod not in ("AM", "FM"):
            raise ValueError(f"modulation must be 'AM' or 'FM', got {modulation!r}.")
    else:
        mod = _pick_modulation(u0.unit_type, freq)

    prev_mod = "FM" if getattr(g, "modulation", 0) == 1 else "AM"
    bands_map = aircraft_radio_bands(u0.unit_type)
    warnings: list[str] = []

    if radio_id is not None:
        for u in g.units:
            if u.skill in (dunit.Skill.Client, dunit.Skill.Player):
                if u.radio is None and getattr(u.unit_type, "panel_radio", None):
                    u.set_radio_preset()
                if not u.radio or int(radio_id) not in u.radio:
                    raise ValueError(f"Unit '{u.name}' ({u.type}) has no radio {radio_id}.")

    if not is_freq_valid_for_airframe(u0.unit_type, freq):
        warnings.append(f"{freq} MHz is outside the standard radio bands of {u0.type}; Mission Editor may mark it invalid.")

    g.frequency = freq
    g.radio_set = True
    g.modulation = 0 if mod == "AM" else 1
    if mod != prev_mod:
        warnings.append(f"Group modulation changed {prev_mod} -> {mod}.")

    channels_written: list[dict[str, Any]] = []
    for u in g.units:
        if u.skill not in (dunit.Skill.Client, dunit.Skill.Player):
            continue
        if u.radio is None and getattr(u.unit_type, "panel_radio", None):
            u.set_radio_preset()
        if not u.radio:
            continue
        if radio_id is not None:
            rid = int(radio_id)
            r_bands = (bands_map.get(rid) or {}).get("bands", [])
            written_freq = freq
            if r_bands and not any(lo <= freq <= hi for lo, hi, _ in r_bands):
                lo, hi, _ = r_bands[0]
                written_freq = max(lo, min(hi, freq))
                warnings.append(f"{u.name} radio {rid}: {freq} MHz clamped to band edge {written_freq} MHz.")
            prev_f = u.radio[rid]["channels"].get(1)
            u.set_radio_channel_preset(rid, 1, written_freq)
            channels_written.append({
                "unit": str(u.name), "radio": rid, "channel": 1,
                "frequency_mhz": written_freq, "previous_mhz": prev_f,
            })
        else:
            matched_any = False
            for rid, rtbl in sorted(u.radio.items()):
                info = bands_map.get(int(rid)) or {}
                r_bands = info.get("bands", [])
                ch = int(info.get("connected_channel", 1))
                if ch not in rtbl.get("channels", {}):
                    continue
                if r_bands and any(lo <= freq <= hi and m == mod for lo, hi, m in r_bands):
                    prev_f = rtbl["channels"].get(ch)
                    u.set_radio_channel_preset(int(rid), ch, freq)
                    channels_written.append({
                        "unit": str(u.name), "radio": int(rid), "channel": ch,
                        "frequency_mhz": freq, "previous_mhz": prev_f,
                    })
                    matched_any = True
            if not matched_any and len(u.radio) == 1:
                rid = next(iter(u.radio))
                info = bands_map.get(int(rid)) or {}
                r_bands = info.get("bands", [])
                ch = int(info.get("connected_channel", 1))
                written_freq = freq
                if r_bands and ch in u.radio[rid].get("channels", {}):
                    lo, hi, _ = r_bands[0]
                    if not (lo <= freq <= hi):
                        written_freq = max(lo, min(hi, freq))
                        warnings.append(f"{u.name} radio {rid}: {freq} MHz clamped to band edge {written_freq} MHz.")
                    prev_f = u.radio[rid]["channels"].get(ch)
                    u.set_radio_channel_preset(int(rid), ch, written_freq)
                    channels_written.append({
                        "unit": str(u.name), "radio": int(rid), "channel": ch,
                        "frequency_mhz": written_freq, "previous_mhz": prev_f,
                    })

    wp_tasks_updated = 0
    for pt in getattr(g, "points", []):
        for t in getattr(pt, "tasks", []):
            if isinstance(t, task.SetFrequencyCommand):
                t.params["action"]["params"]["frequency"] = int(round(freq * 1e6))
                t.params["action"]["params"]["modulation"] = g.modulation
                wp_tasks_updated += 1
            else:
                td = t.dict() if hasattr(t, "dict") else {}
                act = (td.get("params") or {}).get("action") or {}
                if act.get("id") == "SetFrequency" and isinstance(getattr(t, "params", None), dict):
                    t.params.setdefault("action", {}).setdefault("params", {})["frequency"] = int(round(freq * 1e6))
                    t.params["action"]["params"]["modulation"] = g.modulation
                    wp_tasks_updated += 1

    return {
        "frequency_mhz": g.frequency,
        "modulation": mod,
        "previous_modulation": prev_mod,
        "radio_choice": "override" if radio_id is not None else "editor",
        "channels_written": channels_written,
        "waypoint_tasks_updated": wp_tasks_updated,
        "warnings": warnings,
    }


@mcp.tool()
def list_radios(mission_id: str, group_name: str) -> list[dict[str, Any]]:
    """Radios and preset channels of the first unit (for client aircraft with settable presets)."""
    m = mission(mission_id)
    _g, us = _units(m, group_name, None)
    u = us[0]
    if u.radio is None:
        u.set_radio_preset() if getattr(u.unit_type, "panel_radio", None) else None
    if not u.radio:
        return []
    return [{"radio": rid, "channels": {str(k): v for k, v in sorted(r["channels"].items())}}
            for rid, r in u.radio.items()]


@mcp.tool()
def num_radio_channels(aircraft_type: str) -> dict[str, int]:
    """Number of preset channels per radio of a type."""
    t = _flying(aircraft_type)
    pr = getattr(t, "panel_radio", None) or {}
    return {str(k): len(v.get("channels", {})) for k, v in pr.items()}


@mcp.tool()
def set_radio_channel_preset(mission_id: str, group_name: str, radio: int, channel: int, frequency_mhz: float,
                             unit_name: str | None = None) -> list[dict]:
    """Set one preset channel (all units of the group or one unit)."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, unit_name)
    for u in us:
        if u.radio is None:
            u.set_radio_preset()
        u.set_radio_channel_preset(radio, channel, frequency_mhz)
    return list_radios(mission_id, group_name)


@mcp.tool()
def set_radio_presets(mission_id: str, group_name: str, presets: dict[str, dict[str, float]],
                      unit_name: str | None = None) -> list[dict]:
    """Set multiple radio presets transactionally: {"1": {"1": 251.0, "2": 252.0}, "2": {"1": 124.0}}.

    All radios, channels, and frequencies are validated before any change is written.
    Includes previous_channels snapshot and warnings when overwriting connected intra-flight channels.
    """
    m = mission(mission_id)
    _g, us = _units(m, group_name, unit_name)
    if not presets:
        return list_radios(mission_id, group_name)

    parsed: list[tuple[int, int, float]] = []
    for rid_raw, chans in presets.items():
        try:
            rid = int(rid_raw)
        except (TypeError, ValueError):
            raise ValueError(f"Invalid radio id {rid_raw!r}.") from None
        if not isinstance(chans, dict):
            raise ValueError(f"Radio {rid} presets must be a dict channel -> frequency_mhz.")
        for ch_raw, f_raw in chans.items():
            try:
                ch = int(ch_raw)
                fval = float(f_raw)
            except (TypeError, ValueError):
                raise ValueError(f"Invalid channel/frequency {ch_raw!r}: {f_raw!r}.") from None
            if fval <= 0:
                raise ValueError(f"Frequency must be > 0 MHz, got {fval} for radio {rid} ch {ch}.")
            parsed.append((rid, ch, fval))

    for u in us:
        pr = u.radio if u.radio is not None else getattr(u.unit_type, "panel_radio", None)
        if not pr:
            raise ValueError(f"{u.name} ({u.type}) has no configurable radio channels.")
        for rid, ch, _ in parsed:
            if rid not in pr:
                raise ValueError(f"{u.name} ({u.type}) has no radio {rid}.")
            if ch not in pr[rid].get("channels", {}):
                raise ValueError(f"{u.name} ({u.type}) radio {rid} has no channel {ch}.")

    prev_snap = {
        int(rid): {str(k): v for k, v in sorted(r["channels"].items())}
        for rid, r in (us[0].radio or getattr(us[0].unit_type, "panel_radio", {}) or {}).items()
    }
    bands_map = aircraft_radio_bands(us[0].unit_type)
    warns: list[str] = []
    for rid, ch, _ in parsed:
        if any(u.skill in (dunit.Skill.Client, dunit.Skill.Player) for u in us):
            conn = (bands_map.get(rid) or {}).get("connected_channel")
            if conn == ch:
                warns.append(f"Radio {rid} ch {ch} is connected to the group frequency and will be overwritten by DCS.")

    touch(mission_id)
    for u in us:
        if u.radio is None:
            u.set_radio_preset()
        for rid, ch, fval in parsed:
            u.set_radio_channel_preset(rid, ch, fval)

    res = list_radios(mission_id, group_name)
    for item in res:
        rid = item["radio"]
        if rid in prev_snap:
            item["previous_channels"] = prev_snap[rid]
        if warns:
            item["warnings"] = warns
    return res


@mcp.tool()
def reset_radio_presets(mission_id: str, group_name: str) -> list[dict]:
    """Reset presets to the type's factory defaults."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, None)
    for u in us:
        u.radio = None
        u.set_radio_preset()
    return list_radios(mission_id, group_name)


@mcp.tool()
def set_default_preset_channel(mission_id: str, group_name: str, frequency_mhz: float) -> dict[str, Any]:
    """Frequency the cockpit is tuned to at start (DCS puts it on the first matching channel)."""
    m = touch(mission_id)
    _g, us = _units(m, group_name, None)
    for u in us:
        u.set_default_preset_channel(frequency_mhz)
    return {"group": group_name, "default_mhz": frequency_mhz}


@mcp.tool()
def set_intra_flight_frequency(mission_id: str, group_name: str, frequency_mhz: float,
                               modulation: str | None = None, radio_id: int | None = None) -> dict[str, Any]:
    """Group frequency (AI flight frequency / group radio). Auto-selects AM/FM when modulation is omitted,
    syncs Client/Player preset channels connected to the group frequency, and updates route SetFrequency tasks."""
    m = mission(mission_id)
    g, _us = _units(m, group_name, None)
    touch(mission_id)
    info = apply_group_frequency(g, frequency_mhz, modulation=modulation, radio_id=radio_id)
    return {"group": group_name, **info}
