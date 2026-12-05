"""Gelände: Höhe, Oberflächentyp, Sichtlinie, Profile, Viewshed, freie Plätze.

Datenquelle ist ein Raster, das DCS selbst erzeugt: build_terrain_export_miz baut eine Mission, die
land.getHeight / land.getSurfaceType auf einem Gitter abtastet und in Saved Games schreibt;
import_terrain_export macht daraus eine .npz-Kachel. Ohne Kachel gibt es nur is_water über eine
grobe öffentliche Landmaske (global-land-mask, ~1 km).
"""

from __future__ import annotations

import functools
import math
from pathlib import Path
from typing import Any

import numpy as np

import dcs
from dcs import mapping

from .. import paths
from ..core import mcp, mission, point_out, terrain_class, to_point

SURFACE = {1: "LAND", 2: "SHALLOW_WATER", 3: "WATER", 4: "ROAD", 5: "RUNWAY"}


def _tile_dir() -> Path:
    d = paths.data_dir() / "terrain"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _export_dir() -> Path:
    return paths.saved_games_dir() / "dcs-mcp-local" / "terrain-export"


class Tile:
    def __init__(self, path: Path):
        z = np.load(path)
        self.path = path
        self.x0, self.y0, self.step = float(z["x0"]), float(z["y0"]), float(z["step"])
        self.h = z["height"].astype(np.float32)
        self.s = z["surface"]
        self.nx, self.ny = self.h.shape

    def contains(self, x: float, y: float) -> bool:
        return (self.x0 <= x <= self.x0 + (self.nx - 1) * self.step and
                self.y0 <= y <= self.y0 + (self.ny - 1) * self.step)

    def height(self, x: float, y: float) -> float:
        fx, fy = (x - self.x0) / self.step, (y - self.y0) / self.step
        i, j = int(min(max(math.floor(fx), 0), self.nx - 2)), int(min(max(math.floor(fy), 0), self.ny - 2))
        tx, ty = fx - i, fy - j
        h = self.h
        return float(h[i, j] * (1 - tx) * (1 - ty) + h[i + 1, j] * tx * (1 - ty) +
                     h[i, j + 1] * (1 - tx) * ty + h[i + 1, j + 1] * tx * ty)

    def surface(self, x: float, y: float) -> int:
        i = int(round((x - self.x0) / self.step))
        j = int(round((y - self.y0) / self.step))
        return int(self.s[min(max(i, 0), self.nx - 1), min(max(j, 0), self.ny - 1)])


@functools.lru_cache(maxsize=None)
def _tiles(theater: str) -> tuple[Tile, ...]:
    return tuple(Tile(p) for p in sorted(_tile_dir().glob(f"{theater}*.npz")))


def _tile_at(theater: str, x: float, y: float) -> Tile | None:
    return next((t for t in _tiles(theater) if t.contains(x, y)), None)


def _land_mask_water(p: mapping.Point) -> bool:
    from global_land_mask import globe
    ll = p.latlng()
    return not bool(globe.is_land(ll.lat, ll.lng))


def sample(theater: str, p: mapping.Point) -> dict[str, Any]:
    t = _tile_at(theater, p.x, p.y)
    if t is None:
        return {"available": False, "is_water": _land_mask_water(p), "source": "global_land_mask (grob)",
                "reason": f"Keine Geländekachel für {theater} an dieser Stelle (build_terrain_export_miz)."}
    code = t.surface(p.x, p.y)
    return {"available": True, "elevation_m": round(t.height(p.x, p.y), 1), "surface_type": SURFACE.get(code, code),
            "surface_code": code, "is_water": code in (2, 3), "source": t.path.name}


def _theater_of(mission_id: str | None, theater: str | None):
    if mission_id:
        m = mission(mission_id)
        return m, m.terrain.__class__.__name__
    if not theater:
        raise ValueError("mission_id oder theater angeben.")
    cls = terrain_class(theater)
    return cls(), cls.__name__


def _pt(obj, pos):
    return to_point(obj, pos)


@mcp.tool()
def sample_terrain(position: dict, theater: str | None = None, mission_id: str | None = None) -> dict[str, Any]:
    """Höhe (m, bilinear) und Oberflächentyp (LAND, SHALLOW_WATER, WATER, ROAD, RUNWAY) an einem Punkt."""
    obj, th = _theater_of(mission_id, theater)
    p = _pt(obj, position)
    return {**point_out(p), **sample(th, p)}


@mcp.tool()
def sample_terrain_batch(positions: list[dict], theater: str | None = None,
                         mission_id: str | None = None) -> list[dict[str, Any]]:
    """sample_terrain für viele Punkte."""
    obj, th = _theater_of(mission_id, theater)
    return [{**point_out(p), **sample(th, p)} for p in (_pt(obj, x) for x in positions)]


@mcp.tool()
def is_water(position: dict, theater: str | None = None, mission_id: str | None = None) -> dict[str, Any]:
    """Liegt der Punkt auf Wasser? Nutzt die DCS-Kachel, sonst eine grobe Landmaske."""
    obj, th = _theater_of(mission_id, theater)
    p = _pt(obj, position)
    s = sample(th, p)
    return {"is_water": s["is_water"], "source": s["source"]}


@mcp.tool()
def is_water_batch(positions: list[dict], theater: str | None = None, mission_id: str | None = None) -> list[bool]:
    """is_water für viele Punkte."""
    obj, th = _theater_of(mission_id, theater)
    return [sample(th, _pt(obj, x))["is_water"] for x in positions]


def _need_tile(th: str, p: mapping.Point) -> Tile:
    t = _tile_at(th, p.x, p.y)
    if t is None:
        raise ValueError(f"Keine Geländekachel für {th} an {point_out(p)}. Erst build_terrain_export_miz "
                         f"in DCS laufen lassen, dann import_terrain_export.")
    return t


def _line(a: mapping.Point, b: mapping.Point, step: float):
    d = a.distance_to_point(b)
    n = max(int(d // step), 1)
    for i in range(n + 1):
        f = i / n
        yield f * d, mapping.Point(a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f, a._terrain)


@mcp.tool()
def terrain_profile(mission_id: str, start: dict, end: dict, step_m: float = 200) -> dict[str, Any]:
    """Höhenprofil entlang einer Linie (max. 2000 Stützpunkte)."""
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    a, b = to_point(m, start), to_point(m, end)
    step = max(step_m, a.distance_to_point(b) / 2000)
    t = _need_tile(th, a)
    prof = [{"distance_m": round(d), "elevation_m": round(t.height(p.x, p.y), 1),
             "surface": SURFACE.get(t.surface(p.x, p.y))} for d, p in _line(a, b, step)]
    hs = [x["elevation_m"] for x in prof]
    return {"min_m": min(hs), "max_m": max(hs), "points": prof}


@mcp.tool()
def terrain_stats(mission_id: str, center: dict, radius_m: float = 2000, step_m: float = 100) -> dict[str, Any]:
    """Statistik in einem Kreis: Höhe min/max/mittel, Hangneigung, Anteil Wasser/Straße."""
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    c = to_point(m, center)
    t = _need_tile(th, c)
    hs, surf = [], {}
    r = int(radius_m // step_m)
    for i in range(-r, r + 1):
        for j in range(-r, r + 1):
            if i * i + j * j > r * r:
                continue
            x, y = c.x + i * step_m, c.y + j * step_m
            if not t.contains(x, y):
                continue
            hs.append(t.height(x, y))
            k = SURFACE.get(t.surface(x, y), "?")
            surf[k] = surf.get(k, 0) + 1
    if not hs:
        raise ValueError("Kreis liegt außerhalb der Kachel.")
    n = sum(surf.values())
    gx = (t.height(c.x + step_m, c.y) - t.height(c.x - step_m, c.y)) / (2 * step_m)
    gy = (t.height(c.x, c.y + step_m) - t.height(c.x, c.y - step_m)) / (2 * step_m)
    return {"elevation": {"min": round(min(hs), 1), "max": round(max(hs), 1), "mean": round(sum(hs) / len(hs), 1)},
            "slope_at_center_deg": round(math.degrees(math.atan(math.hypot(gx, gy))), 1),
            "surface_share": {k: round(v / n, 3) for k, v in surf.items()}, "samples": n}


def _los(t: Tile, a: mapping.Point, ha: float, b: mapping.Point, hb: float, step: float):
    d = a.distance_to_point(b)
    blocked = None
    for dist, p in _line(a, b, step):
        if dist <= 0 or dist >= d:
            continue
        f = dist / d
        ray = ha + (hb - ha) * f - (dist * (d - dist)) / (2 * 6371000 * 4 / 3)  # Erdkrümmung, k=4/3
        g = t.height(p.x, p.y)
        if g > ray:
            blocked = {"distance_m": round(dist), "terrain_m": round(g, 1), "ray_m": round(ray, 1), **point_out(p)}
            break
    return blocked


@mcp.tool()
def check_los(mission_id: str, a: dict, b: dict, a_height_agl_m: float = 2, b_height_agl_m: float = 2,
              b_altitude_msl_m: float | None = None, step_m: float = 50) -> dict[str, Any]:
    """Sichtlinie zwischen zwei Punkten über blankem Gelände (Bäume/Gebäude nicht enthalten).

    b_altitude_msl_m setzt die Höhe von b absolut (z. B. ein Flugzeug)."""
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    pa, pb = to_point(m, a), to_point(m, b)
    t = _need_tile(th, pa)
    ha = t.height(pa.x, pa.y) + a_height_agl_m
    hb = b_altitude_msl_m if b_altitude_msl_m is not None else t.height(pb.x, pb.y) + b_height_agl_m
    blocked = _los(t, pa, ha, pb, hb, step_m)
    return {"visible": blocked is None, "distance_m": round(pa.distance_to_point(pb)), "a_msl_m": round(ha, 1),
            "b_msl_m": round(hb, 1), "blocked_at": blocked, "note": "nur Gelände, keine Bäume/Gebäude"}


@mcp.tool()
def viewshed(mission_id: str, observer: dict, radius_m: float = 20000, observer_agl_m: float = 10,
             target_agl_m: float = 0, rays: int = 72, step_m: float = 200) -> dict[str, Any]:
    """Sichtbarkeitsfeld: in rays Richtungen, wie weit Ziele in target_agl_m Höhe sichtbar sind.

    Für Radar gegen Tiefflieger target_agl_m z. B. 50.
    """
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    o = to_point(m, observer)
    t = _need_tile(th, o)
    ho = t.height(o.x, o.y) + observer_agl_m
    out = []
    for k in range(rays):
        hdg = k * 360 / rays
        max_vis = 0.0
        max_angle = -1e9
        dist = step_m
        while dist <= radius_m:
            p = o.point_from_heading(hdg, dist)
            if not t.contains(p.x, p.y):
                break
            g = t.height(p.x, p.y)
            curv = dist * dist / (2 * 6371000 * 4 / 3)
            tgt_angle = (g + target_agl_m - curv - ho) / dist
            if tgt_angle >= max_angle:
                max_vis = dist
            max_angle = max(max_angle, (g - curv - ho) / dist)
            dist += step_m
        out.append({"heading_deg": round(hdg, 1), "visible_to_m": round(max_vis)})
    vis = [r["visible_to_m"] for r in out]
    return {"observer_msl_m": round(ho, 1), "mean_visible_m": round(sum(vis) / len(vis)),
            "min_visible_m": min(vis), "rays": out}


def _spiral(c: mapping.Point, max_r: float, step: float):
    yield c
    r = step
    while r <= max_r:
        n = max(8, int(2 * math.pi * r / step))
        for k in range(n):
            yield c.point_from_heading(k * 360 / n, r)
        r += step


@mcp.tool()
def find_land_near(mission_id: str, position: dict, max_radius_m: float = 5000) -> dict[str, Any]:
    """Nächster Landpunkt (kein Wasser) zu position."""
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    for p in _spiral(to_point(m, position), max_radius_m, 100):
        if not sample(th, p)["is_water"]:
            return {"found": True, **point_out(p)}
    return {"found": False}


@mcp.tool()
def find_road_near(mission_id: str, position: dict, max_radius_m: float = 3000) -> dict[str, Any]:
    """Nächster Straßenpunkt (Oberflächentyp ROAD aus der Kachel)."""
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    c = to_point(m, position)
    t = _need_tile(th, c)
    for p in _spiral(c, max_radius_m, t.step / 2):
        if t.contains(p.x, p.y) and t.surface(p.x, p.y) == 4:
            return {"found": True, **point_out(p), "distance_m": round(c.distance_to_point(p))}
    return {"found": False}


@mcp.tool()
def find_clear_spot(mission_id: str, position: dict, max_radius_m: float = 3000, max_slope_deg: float = 8,
                    min_distance_to_units_m: float = 50) -> dict[str, Any]:
    """Nächster ebener Landpunkt ohne Wasser/Straße/Piste und mit Abstand zu vorhandenen Einheiten."""
    from ..core import iter_groups
    m = mission(mission_id)
    th = m.terrain.__class__.__name__
    c = to_point(m, position)
    t = _need_tile(th, c)
    occupied = [u.position for *_r, g in iter_groups(m) for u in g.units]
    for p in _spiral(c, max_radius_m, 50):
        if not t.contains(p.x, p.y) or t.surface(p.x, p.y) != 1:
            continue
        gx = (t.height(p.x + 25, p.y) - t.height(p.x - 25, p.y)) / 50
        gy = (t.height(p.x, p.y + 25) - t.height(p.x, p.y - 25)) / 50
        if math.degrees(math.atan(math.hypot(gx, gy))) > max_slope_deg:
            continue
        if any(p.distance_to_point(o) < min_distance_to_units_m for o in occupied):
            continue
        return {"found": True, **point_out(p), "elevation_m": round(t.height(p.x, p.y), 1)}
    return {"found": False}


@mcp.tool()
def scenery_obstruction(mission_id: str, position: dict) -> dict[str, Any]:
    """Bäume/Gebäude an einem Punkt. Gibt es lokal nicht: DCS-Szenendaten sind verschlüsselt.

    Ersatz: clear_scene_objects_in_zone räumt eine Zone beim Missionsstart frei."""
    return {"available": False, "reason": "Keine Szenendaten (Bäume/Gebäude) verfügbar; nur blankes Gelände."}


# --------------------------------------------------------------------------- #
# Export aus DCS und Import
# --------------------------------------------------------------------------- #
_EXPORT_LUA = r"""
local THEATER, NAME, X0, Y0, STEP, NX, NY, ROWS = "%(theater)s", "%(name)s", %(x0)f, %(y0)f, %(step)f, %(nx)d, %(ny)d, %(rows)d
if not io or not lfs then
  trigger.action.outText("dcs-mcp-local: io/lfs fehlen. In Scripts\\MissionScripting.lua sanitizeModule('io') und sanitizeModule('lfs') auskommentieren, danach wieder aktivieren.", 120)
  return
end
local base = lfs.writedir() .. "dcs-mcp-local"
lfs.mkdir(base); lfs.mkdir(base .. "\\terrain-export")
local f = io.open(base .. "\\terrain-export\\" .. NAME .. ".txt", "w")
f:write(string.format("%%s %%f %%f %%f %%d %%d\n", THEATER, X0, Y0, STEP, NX, NY))
local row = 0
local function work(_, t)
  for _ = 1, ROWS do
    if row >= NX then
      f:close()
      trigger.action.outText("dcs-mcp-local: Gelände-Export fertig (" .. NAME .. "). Mission beenden.", 120)
      return nil
    end
    local x = X0 + row * STEP
    local parts = {}
    for c = 0, NY - 1 do
      local p = {x = x, y = Y0 + c * STEP}
      parts[#parts + 1] = math.floor(land.getHeight(p) + 0.5) .. "," .. land.getSurfaceType(p)
    end
    f:write(table.concat(parts, " "), "\n")
    row = row + 1
  end
  if row %% (ROWS * 20) == 0 then
    trigger.action.outText(string.format("dcs-mcp-local: Gelände-Export %%d%%%%", math.floor(row * 100 / NX)), 5, true)
  end
  return t + 0.02
end
timer.scheduleFunction(work, nil, timer.getTime() + 2)
"""


@mcp.tool()
def build_terrain_export_miz(theater: str, center: dict | None = None, radius_km: float = 100,
                             step_m: float = 200, name: str | None = None) -> dict[str, Any]:
    """Mission bauen, die in DCS das Gelände um center (oder die ganze Karte) abtastet und exportiert.

    Ablauf: 1) In DCS\\Scripts\\MissionScripting.lua die Zeilen sanitizeModule('io') und
    sanitizeModule('lfs') vorübergehend auskommentieren. 2) Die erzeugte Mission in DCS starten und
    laufen lassen, bis 'Export fertig' erscheint. 3) Zeilen wieder aktivieren (Sicherheit!).
    4) import_terrain_export aufrufen.
    """
    cls = terrain_class(theater)
    m = dcs.Mission(cls())
    if center:
        c = to_point(m, center)
        x0, y0 = c.x - radius_km * 1000, c.y - radius_km * 1000
        nx = ny = int(2 * radius_km * 1000 / step_m) + 1
    else:
        b = m.terrain.bounds
        x0, y0 = min(b.top, b.bottom), min(b.left, b.right)
        nx = int(abs(b.top - b.bottom) / step_m) + 1
        ny = int(abs(b.right - b.left) / step_m) + 1
    name = name or f"{cls.__name__}_{int(x0)}_{int(y0)}_{int(step_m)}"
    script = _EXPORT_LUA % {"theater": cls.__name__, "name": name, "x0": x0, "y0": y0, "step": step_m,
                            "nx": nx, "ny": ny, "rows": max(1, 200000 // ny)}
    trig = dcs.triggers.TriggerStart(comment="dcs-mcp-local terrain export")
    trig.add_action(dcs.action.DoScript(m.string(script)))
    m.triggerrules.triggers.append(trig)
    usa = m.country("USA")
    from ..core import unit_type
    m.static_group(usa, "Marker", unit_type("static", "FARP Tent"),
                   mapping.Point(x0 + nx * step_m / 2, y0 + ny * step_m / 2, m.terrain))
    out = paths.missions_dir() / f"dcs-mcp-local terrain export {name}.miz"
    out.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out))
    return {"mission": str(out), "samples": nx * ny, "grid": [nx, ny], "step_m": step_m,
            "export_file": str(_export_dir() / f"{name}.txt"),
            "next": "MissionScripting.lua anpassen, Mission in DCS laufen lassen, danach import_terrain_export."}


@mcp.tool()
def import_terrain_export(name: str | None = None) -> dict[str, Any]:
    """Exportierte Rasterdateien aus Saved Games\\DCS\\dcs-mcp-local\\terrain-export in Kacheln umwandeln."""
    files = sorted(_export_dir().glob(f"{name or '*'}.txt"))
    if not files:
        raise ValueError(f"Keine Exportdateien in {_export_dir()}.")
    done = []
    for f in files:
        with f.open(encoding="utf-8") as fh:
            theater, x0, y0, step, nx, ny = fh.readline().split()
            nx, ny = int(nx), int(ny)
            h = np.zeros((nx, ny), dtype=np.int16)
            s = np.zeros((nx, ny), dtype=np.uint8)
            rows = 0
            for i, line in enumerate(fh):
                vals = [v.split(",") for v in line.split()]
                h[i] = [int(a) for a, _ in vals]
                s[i] = [int(b) for _, b in vals]
                rows += 1
        if rows < nx:
            raise ValueError(f"{f.name}: nur {rows}/{nx} Zeilen – Export war noch nicht fertig.")
        target = _tile_dir() / f"{f.stem}.npz"
        np.savez_compressed(target, x0=float(x0), y0=float(y0), step=float(step), height=h, surface=s)
        done.append({"tile": str(target), "theater": theater, "grid": [nx, ny]})
    _tiles.cache_clear()
    return {"imported": done}


@mcp.tool()
def list_terrain_tiles() -> list[dict[str, Any]]:
    """Vorhandene Geländekacheln."""
    out = []
    for p in sorted(_tile_dir().glob("*.npz")):
        t = Tile(p)
        out.append({"file": p.name, "x0": t.x0, "y0": t.y0, "step_m": t.step, "grid": [t.nx, t.ny],
                    "size_km": [round((t.nx - 1) * t.step / 1000, 1), round((t.ny - 1) * t.step / 1000, 1)]})
    return out
