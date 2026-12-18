"""Terrain: elevation, surface type, line of sight, profiles, viewshed, clear spots.

The data source is a grid that DCS produces itself: build_terrain_export_miz builds a mission that
samples land.getHeight / land.getSurfaceType on a grid and writes it to Saved Games;
import_terrain_export turns that into an .npz tile. Without a tile only is_water works, using a
coarse public land mask (global-land-mask, ~1 km).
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
        self.sc = z["scenery"].astype(np.uint16) if "scenery" in z.files else None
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

    def scenery(self, x: float, y: float) -> int | None:
        if self.sc is None:
            return None
        i = int(round((x - self.x0) / self.step))
        j = int(round((y - self.y0) / self.step))
        return int(self.sc[min(max(i, 0), self.nx - 1), min(max(j, 0), self.ny - 1)])

    def scenery_in_footprint(self, x: float, y: float, footprint_m: float = 0.0) -> int | None:
        if self.sc is None:
            return None
        i0 = min(max(int(round((x - self.x0) / self.step)), 0), self.nx - 1)
        j0 = min(max(int(round((y - self.y0) / self.step)), 0), self.ny - 1)
        if footprint_m <= 0 or footprint_m < self.step / 2:
            return int(self.sc[i0, j0])
        rad_cells = int(math.ceil(footprint_m / self.step))
        total = 0
        for i in range(max(0, i0 - rad_cells), min(self.nx, i0 + rad_cells + 1)):
            for j in range(max(0, j0 - rad_cells), min(self.ny, j0 + rad_cells + 1)):
                cx, cy = self.x0 + i * self.step, self.y0 + j * self.step
                if math.hypot(cx - x, cy - y) <= footprint_m:
                    total += int(self.sc[i, j])
        return total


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
                "reason": f"No terrain tile for {theater} at this location (build_terrain_export_miz)."}
    code = t.surface(p.x, p.y)
    return {"available": True, "elevation_m": round(t.height(p.x, p.y), 1), "surface_type": SURFACE.get(code, code),
            "surface_code": code, "is_water": code in (2, 3), "source": t.path.name}


def _theater_of(mission_id: str | None, theater: str | None):
    if mission_id:
        m = mission(mission_id)
        return m, m.terrain.__class__.__name__
    if not theater:
        raise ValueError("Give mission_id or theater.")
    cls = terrain_class(theater)
    return cls(), cls.__name__


def _pt(obj, pos):
    return to_point(obj, pos)


def _terrain_ref(obj):
    return obj.terrain if isinstance(obj, dcs.Mission) else obj


@mcp.tool()
def sample_terrain(position: dict, theater: str | None = None, mission_id: str | None = None) -> dict[str, Any]:
    """Elevation (m, bilinear) and surface type (LAND, SHALLOW_WATER, WATER, ROAD, RUNWAY) at a point."""
    obj, th = _theater_of(mission_id, theater)
    p = _pt(obj, position)
    return {**point_out(p), **sample(th, p)}


@mcp.tool()
def sample_terrain_batch(positions: list[dict], theater: str | None = None,
                         mission_id: str | None = None) -> list[dict[str, Any]]:
    """sample_terrain for many points."""
    obj, th = _theater_of(mission_id, theater)
    return [{**point_out(p), **sample(th, p)} for p in (_pt(obj, x) for x in positions)]


@mcp.tool()
def is_water(position: dict, theater: str | None = None, mission_id: str | None = None) -> dict[str, Any]:
    """Is the point on water? Uses the DCS tile, otherwise a coarse land mask."""
    obj, th = _theater_of(mission_id, theater)
    p = _pt(obj, position)
    s = sample(th, p)
    return {"is_water": s["is_water"], "source": s["source"]}


@mcp.tool()
def is_water_batch(positions: list[dict], theater: str | None = None, mission_id: str | None = None) -> list[bool]:
    """is_water for many points."""
    obj, th = _theater_of(mission_id, theater)
    return [sample(th, _pt(obj, x))["is_water"] for x in positions]


def _need_tile(th: str, p: mapping.Point) -> Tile:
    t = _tile_at(th, p.x, p.y)
    if t is None:
        raise ValueError(f"No terrain tile for {th} at {point_out(p)}. Run build_terrain_export_miz "
                         f"in DCS first, then import_terrain_export.")
    return t


def _line(a: mapping.Point, b: mapping.Point, step: float):
    d = a.distance_to_point(b)
    n = max(int(d // step), 1)
    for i in range(n + 1):
        f = i / n
        yield f * d, mapping.Point(a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f, a._terrain)


@mcp.tool()
def terrain_profile(mission_id: str | None = None, start: dict | None = None, end: dict | None = None,
                    step_m: float = 200, theater: str | None = None) -> dict[str, Any]:
    """Elevation profile along a line (max. 2000 samples). Accepts mission_id or theater."""
    if start is None or end is None:
        raise ValueError("Give start and end.")
    obj, th = _theater_of(mission_id, theater)
    a, b = _pt(obj, start), _pt(obj, end)
    step = max(step_m, a.distance_to_point(b) / 2000)
    t = _need_tile(th, a)
    prof = [{"distance_m": round(d), "elevation_m": round(t.height(p.x, p.y), 1),
             "surface": SURFACE.get(t.surface(p.x, p.y))} for d, p in _line(a, b, step)]
    hs = [x["elevation_m"] for x in prof]
    return {"min_m": min(hs), "max_m": max(hs), "points": prof}


@mcp.tool()
def terrain_stats(mission_id: str | None = None, center: dict | None = None, radius_m: float = 2000,
                  step_m: float = 100, theater: str | None = None) -> dict[str, Any]:
    """Statistics within a circle: elevation min/max/mean/std/relief, slope, share of water/road."""
    if center is None:
        raise ValueError("Give center.")
    obj, th = _theater_of(mission_id, theater)
    c = _pt(obj, center)
    t = _need_tile(th, c)
    tref = _terrain_ref(obj)
    hs, surf = [], {}
    best_hi: tuple[float, float, float] | None = None
    best_lo: tuple[float, float, float] | None = None
    r = int(radius_m // step_m)
    for i in range(-r, r + 1):
        for j in range(-r, r + 1):
            if i * i + j * j > r * r:
                continue
            x, y = c.x + i * step_m, c.y + j * step_m
            if not t.contains(x, y):
                continue
            h_val = t.height(x, y)
            hs.append(h_val)
            if best_hi is None or h_val > best_hi[2]:
                best_hi = (x, y, h_val)
            if best_lo is None or h_val < best_lo[2]:
                best_lo = (x, y, h_val)
            k = SURFACE.get(t.surface(x, y), "?")
            surf[k] = surf.get(k, 0) + 1
    if not hs:
        raise ValueError("Circle lies outside the tile.")
    n = sum(surf.values())
    gx = (t.height(c.x + step_m, c.y) - t.height(c.x - step_m, c.y)) / (2 * step_m)
    gy = (t.height(c.x, c.y + step_m) - t.height(c.x, c.y - step_m)) / (2 * step_m)
    lo_m, hi_m = min(hs), max(hs)
    water_n = surf.get("WATER", 0) + surf.get("SHALLOW_WATER", 0)
    return {
        "elevation": {
            "min": round(lo_m, 1),
            "max": round(hi_m, 1),
            "mean": round(sum(hs) / len(hs), 1),
            "std": round(float(np.std(hs)), 1),
        },
        "relief_m": round(hi_m - lo_m, 1),
        "highest_point": {**point_out(mapping.Point(best_hi[0], best_hi[1], tref)), "elevation_m": round(best_hi[2], 1)} if best_hi else None,
        "lowest_point": {**point_out(mapping.Point(best_lo[0], best_lo[1], tref)), "elevation_m": round(best_lo[2], 1)} if best_lo else None,
        "slope_at_center_deg": round(math.degrees(math.atan(math.hypot(gx, gy))), 1),
        "surface_share": {k: round(v / n, 3) for k, v in surf.items()},
        "water_fraction": round(water_n / n, 3),
        "samples": n,
    }


def _los(t: Tile, a: mapping.Point, ha: float, b: mapping.Point, hb: float, step: float, k_factor: float = 4 / 3):
    d = a.distance_to_point(b)
    blocked = None
    for dist, p in _line(a, b, step):
        if dist <= 0 or dist >= d:
            continue
        f = dist / d
        ray = ha + (hb - ha) * f - (dist * (d - dist)) / (2 * 6371000 * k_factor)
        g = t.height(p.x, p.y)
        if g > ray:
            blocked = {"distance_m": round(dist), "terrain_m": round(g, 1), "ray_m": round(ray, 1), **point_out(p)}
            break
    return blocked


@mcp.tool()
def check_los(mission_id: str | None = None, a: dict | None = None, b: dict | None = None,
              a_height_agl_m: float = 2, b_height_agl_m: float = 2, b_altitude_msl_m: float | None = None,
              step_m: float = 50, a_height_ref: str = "agl", b_height_ref: str = "agl",
              k_factor: float = 4 / 3, theater: str | None = None) -> dict[str, Any]:
    """Line of sight between two points over bare terrain (earth curvature with k_factor, default 4/3).

    a_height_ref / b_height_ref: 'agl' (above ground) or 'msl' (sea level). b_altitude_msl_m overrides b.
    Accepts mission_id or theater.
    """
    if a is None or b is None:
        raise ValueError("Give points a and b.")
    if a_height_ref.lower() not in ("agl", "msl") or b_height_ref.lower() not in ("agl", "msl"):
        raise ValueError("a_height_ref and b_height_ref must be 'agl' or 'msl'.")
    if k_factor <= 0:
        raise ValueError("k_factor must be > 0.")
    obj, th = _theater_of(mission_id, theater)
    pa, pb = _pt(obj, a), _pt(obj, b)
    t = _need_tile(th, pa)
    ga, gb = t.height(pa.x, pa.y), t.height(pb.x, pb.y)
    ha = max(a_height_agl_m, ga) if a_height_ref.lower() == "msl" else ga + a_height_agl_m
    if b_altitude_msl_m is not None:
        hb = b_altitude_msl_m
    elif b_height_ref.lower() == "msl":
        hb = max(b_height_agl_m, gb)
    else:
        hb = gb + b_height_agl_m
    blocked = _los(t, pa, ha, pb, hb, step_m, k_factor=k_factor)
    return {"visible": blocked is None, "distance_m": round(pa.distance_to_point(pb)), "a_msl_m": round(ha, 1),
            "b_msl_m": round(hb, 1), "k_factor": k_factor, "blocked_at": blocked,
            "note": "terrain only, no trees/buildings"}


@mcp.tool()
def viewshed(mission_id: str | None = None, observer: dict | None = None, radius_m: float = 20000,
             observer_agl_m: float = 10, target_agl_m: float = 0, rays: int = 72, step_m: float = 200,
             observer_height_ref: str = "agl", target_height_ref: str = "agl", k_factor: float = 4 / 3,
             theater: str | None = None) -> dict[str, Any]:
    """Viewshed: across rays azimuths, where targets at target_agl_m (AGL or MSL) are visible vs masked.

    Supports observer_height_ref / target_height_ref ('agl' or 'msl'), k_factor, and mission_id or theater.
    """
    if observer is None:
        raise ValueError("Give observer position.")
    if observer_height_ref.lower() not in ("agl", "msl") or target_height_ref.lower() not in ("agl", "msl"):
        raise ValueError("observer_height_ref and target_height_ref must be 'agl' or 'msl'.")
    if k_factor <= 0:
        raise ValueError("k_factor must be > 0.")
    if not (1 <= rays <= 360):
        raise ValueError("rays must be 1..360.")
    obj, th = _theater_of(mission_id, theater)
    o = _pt(obj, observer)
    t = _need_tile(th, o)
    go = t.height(o.x, o.y)
    ho = max(observer_agl_m, go) if observer_height_ref.lower() == "msl" else go + observer_agl_m
    tgt_msl = target_height_ref.lower() == "msl"
    out = []
    for k in range(rays):
        hdg = k * 360 / rays
        max_vis = 0.0
        max_angle = -1e9
        dist = step_m
        segments: list[dict[str, int]] = []
        seg_start: float | None = None
        last_d = 0.0
        while dist <= radius_m:
            p = o.point_from_heading(hdg, dist)
            if not t.contains(p.x, p.y):
                break
            last_d = dist
            g = t.height(p.x, p.y)
            curv = dist * dist / (2 * 6371000 * k_factor)
            tgt_abs = max(target_agl_m, g) if tgt_msl else (g + target_agl_m)
            tgt_angle = (tgt_abs - curv - ho) / dist
            vis_here = tgt_angle >= max_angle
            if vis_here:
                max_vis = dist
                if seg_start is None:
                    seg_start = dist
            else:
                if seg_start is not None:
                    segments.append({"from_m": round(seg_start), "to_m": round(dist - step_m)})
                    seg_start = None
            max_angle = max(max_angle, (g - curv - ho) / dist)
            dist += step_m
        if seg_start is not None:
            segments.append({"from_m": round(seg_start), "to_m": round(last_d)})
        out.append({
            "heading_deg": round(hdg, 1),
            "visible_to_m": round(max_vis),
            "visible_segments": segments,
            "masked": len(segments) == 0 or max_vis < last_d,
        })
    vis = [r["visible_to_m"] for r in out]
    return {"observer_msl_m": round(ho, 1), "k_factor": k_factor,
            "mean_visible_m": round(sum(vis) / len(vis)), "min_visible_m": min(vis), "rays": out}


def _spiral(c: mapping.Point, max_r: float, step: float):
    yield c
    r = step
    while r <= max_r:
        n = max(8, int(2 * math.pi * r / step))
        for k in range(n):
            yield c.point_from_heading(k * 360 / n, r)
        r += step


@mcp.tool()
def find_land_near(mission_id: str | None = None, position: dict | None = None, max_radius_m: float = 5000,
                   theater: str | None = None) -> dict[str, Any]:
    """Nearest land point (no water) to position. Accepts mission_id or theater."""
    if position is None:
        raise ValueError("Give position.")
    obj, th = _theater_of(mission_id, theater)
    c = _pt(obj, position)
    last_src = None
    for p in _spiral(c, max_radius_m, 100):
        s = sample(th, p)
        last_src = s["source"]
        if not s["is_water"]:
            return {"found": True, **point_out(p), "distance_m": round(c.distance_to_point(p), 1),
                    "source": s["source"]}
    return {"found": False, "source": last_src}


@mcp.tool()
def find_road_near(mission_id: str | None = None, position: dict | None = None, max_radius_m: float = 3000,
                   theater: str | None = None) -> dict[str, Any]:
    """Nearest road point (surface type ROAD from the tile). Accepts mission_id or theater."""
    if position is None:
        raise ValueError("Give position.")
    obj, th = _theater_of(mission_id, theater)
    c = _pt(obj, position)
    t = _need_tile(th, c)
    road_cells = 0
    ri = int(max_radius_m // t.step) + 1
    i0 = int(round((c.x - t.x0) / t.step))
    j0 = int(round((c.y - t.y0) / t.step))
    for i in range(max(0, i0 - ri), min(t.nx, i0 + ri + 1)):
        for j in range(max(0, j0 - ri), min(t.ny, j0 + ri + 1)):
            if t.s[i, j] == 4 and math.hypot((t.x0 + i * t.step) - c.x, (t.y0 + j * t.step) - c.y) <= max_radius_m:
                road_cells += 1
    for p in _spiral(c, max_radius_m, t.step / 2):
        if t.contains(p.x, p.y) and t.surface(p.x, p.y) == 4:
            return {"found": True, **point_out(p), "distance_m": round(c.distance_to_point(p)),
                    "road_cells_within_radius": road_cells}
    return {"found": False, "road_cells_within_radius": road_cells}


_LEVEL_LIMITS = {"clear": 0, "light": 4, "heavy": 10**9}


def _scenery_level(cnt: int) -> str:
    return "clear" if cnt == 0 else ("light" if cnt <= 4 else "heavy")


@mcp.tool()
def find_clear_spot(mission_id: str | None = None, position: dict | None = None, max_radius_m: float = 3000,
                    max_slope_deg: float = 8, min_distance_to_units_m: float = 50,
                    theater: str | None = None, max_level: str = "clear",
                    footprint_m: float = 0.0) -> dict[str, Any]:
    """Nearest flat land point without water/road/runway, with distance to units and optional scenery clearance.

    max_level (when scenery data is in the tile): 'clear' (0 structures), 'light' (<=4), or 'heavy' (any).
    Accepts mission_id or theater.
    """
    if position is None:
        raise ValueError("Give position.")
    lvl = max_level.lower()
    if lvl not in _LEVEL_LIMITS:
        raise ValueError(f"max_level must be 'clear', 'light', or 'heavy', got {max_level!r}.")
    limit = _LEVEL_LIMITS[lvl]
    from ..core import iter_groups
    obj, th = _theater_of(mission_id, theater)
    c = _pt(obj, position)
    t = _need_tile(th, c)
    occupied = [u.position for *_r, g in iter_groups(obj) for u in g.units] if isinstance(obj, dcs.Mission) else []
    for p in _spiral(c, max_radius_m, 50):
        if not t.contains(p.x, p.y) or t.surface(p.x, p.y) != 1:
            continue
        gx = (t.height(p.x + 25, p.y) - t.height(p.x - 25, p.y)) / 50
        gy = (t.height(p.x, p.y + 25) - t.height(p.x, p.y - 25)) / 50
        if math.degrees(math.atan(math.hypot(gx, gy))) > max_slope_deg:
            continue
        if occupied and any(p.distance_to_point(o) < min_distance_to_units_m for o in occupied):
            continue
        sc_cnt = t.scenery_in_footprint(p.x, p.y, footprint_m)
        if sc_cnt is not None and sc_cnt > limit:
            continue
        res: dict[str, Any] = {
            "available": True, "found": True, **point_out(p),
            "elevation_m": round(t.height(p.x, p.y), 1),
            "distance_m": round(c.distance_to_point(p), 1),
        }
        if sc_cnt is not None:
            res["structure_count"] = sc_cnt
            res["level"] = _scenery_level(sc_cnt)
        return res
    return {"available": True, "found": False}


@mcp.tool()
def scenery_obstruction(mission_id: str | None = None, position: dict | None = None,
                        theater: str | None = None, footprint_m: float = 0.0) -> dict[str, Any]:
    """Structures (buildings/bridges/towers) at a point from exported scenery data, if available.

    Run build_terrain_export_miz(include_scenery=True) + import_terrain_export to include scenery structure counts.
    Alternative: clear_scene_objects_in_zone clears trees/buildings at mission start.
    """
    if position is None:
        raise ValueError("Give position.")
    obj, th = _theater_of(mission_id, theater)
    p = _pt(obj, position)
    t = _tile_at(th, p.x, p.y)
    if t is None or t.sc is None:
        return {"available": False, "theater": th,
                "reason": "No scenery data in terrain tiles for this location (run build_terrain_export_miz with "
                          "include_scenery=True and import_terrain_export, or clear_scene_objects_in_zone)."}
    cnt = t.scenery_in_footprint(p.x, p.y, footprint_m) or 0
    return {"available": True, "theater": th, "structure_count": cnt, "obstructed": cnt > 0,
            "level": _scenery_level(cnt), **point_out(p)}


# --------------------------------------------------------------------------- #
# Export from DCS and import
# --------------------------------------------------------------------------- #
_EXPORT_LUA = r"""
local THEATER, NAME, X0, Y0, STEP, NX, NY, ROWS, SCENERY = "%(theater)s", "%(name)s", %(x0)f, %(y0)f, %(step)f, %(nx)d, %(ny)d, %(rows)d, %(scenery)s
if not io or not lfs then
  trigger.action.outText("dcs-mcp-local: io/lfs missing. In Scripts\\MissionScripting.lua comment out sanitizeModule('io') and sanitizeModule('lfs'), then re-enable them afterwards.", 120)
  return
end
local base = lfs.writedir() .. "dcs-mcp-local"
lfs.mkdir(base); lfs.mkdir(base .. "\\terrain-export")
local f = io.open(base .. "\\terrain-export\\" .. NAME .. ".txt", "w")
f:write(string.format("%%s %%f %%f %%f %%d %%d\n", THEATER, X0, Y0, STEP, NX, NY))
local function count_scenery(x, y, h)
  if not SCENERY or not world or not world.searchObjects then return nil end
  local cnt = 0
  local ok = pcall(function()
    local vol = {id = world.VolumeType.SPHERE, params = {point = {x = x, y = h, z = y}, radius = STEP * 0.71}}
    world.searchObjects(Object.Category.SCENERY, vol, function()
      cnt = cnt + 1
      return true
    end)
  end)
  if not ok then return nil end
  if cnt > 255 then cnt = 255 end
  return cnt
end
local row = 0
local function work(_, t)
  for _ = 1, ROWS do
    if row >= NX then
      f:close()
      trigger.action.outText("dcs-mcp-local: terrain export finished (" .. NAME .. "). End the mission.", 120)
      return nil
    end
    local x = X0 + row * STEP
    local parts = {}
    for c = 0, NY - 1 do
      local p = {x = x, y = Y0 + c * STEP}
      local h = math.floor(land.getHeight(p) + 0.5)
      local st = land.getSurfaceType(p)
      local sc = count_scenery(x, Y0 + c * STEP, h)
      if sc ~= nil then
        parts[#parts + 1] = h .. "," .. st .. "," .. sc
      else
        parts[#parts + 1] = h .. "," .. st
      end
    end
    f:write(table.concat(parts, " "), "\n")
    row = row + 1
  end
  if row %% (ROWS * 20) == 0 then
    trigger.action.outText(string.format("dcs-mcp-local: terrain export %%d%%%%", math.floor(row * 100 / NX)), 5, true)
  end
  return t + 0.02
end
timer.scheduleFunction(work, nil, timer.getTime() + 2)
"""


@mcp.tool()
def build_terrain_export_miz(theater: str, center: dict | None = None, radius_km: float = 100,
                             step_m: float = 200, name: str | None = None,
                             include_scenery: bool = True) -> dict[str, Any]:
    """Build a mission that samples elevation, surface type and (optionally) scenery structure counts in DCS.

    Steps: 1) In DCS\\Scripts\\MissionScripting.lua temporarily comment out the lines sanitizeModule('io') and
    sanitizeModule('lfs'). 2) Start the generated mission in DCS and let it run
    until 'terrain export finished' appears. 3) Re-enable the lines (security!).
    4) Call import_terrain_export.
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
                            "nx": nx, "ny": ny, "rows": max(1, 200000 // ny),
                            "scenery": "true" if include_scenery else "false"}
    from .. import compat
    compat.install()
    trig = dcs.triggers.TriggerStart(comment="dcs-mcp-local terrain export")
    trig.add_action(dcs.action.DoScript(script))
    m.triggerrules.triggers.append(trig)
    usa = m.country("USA")
    from ..core import unit_type
    m.static_group(usa, "Marker", unit_type("static", "FARP Tent"),
                   mapping.Point(x0 + nx * step_m / 2, y0 + ny * step_m / 2, m.terrain))
    out = paths.missions_dir() / f"dcs-mcp-local terrain export {name}.miz"
    out.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out))
    return {"mission": str(out), "samples": nx * ny, "grid": [nx, ny], "step_m": step_m,
            "include_scenery": include_scenery,
            "export_file": str(_export_dir() / f"{name}.txt"),
            "next": "Edit MissionScripting.lua, run the mission in DCS, then import_terrain_export."}


@mcp.tool()
def import_terrain_export(name: str | None = None) -> dict[str, Any]:
    """Convert exported grid files from Saved Games\\DCS\\dcs-mcp-local\\terrain-export into tiles."""
    files = sorted(_export_dir().glob(f"{name or '*'}.txt"))
    if not files:
        raise ValueError(f"No export files in {_export_dir()}.")
    done = []
    for f in files:
        with f.open(encoding="utf-8") as fh:
            theater, x0, y0, step, nx, ny = fh.readline().split()
            nx, ny = int(nx), int(ny)
            h = np.zeros((nx, ny), dtype=np.int16)
            s = np.zeros((nx, ny), dtype=np.uint8)
            sc: np.ndarray | None = None
            rows = 0
            for i, line in enumerate(fh):
                vals = [v.split(",") for v in line.split()]
                h[i] = [int(v[0]) for v in vals]
                s[i] = [int(v[1]) for v in vals]
                if vals and len(vals[0]) >= 3:
                    if sc is None:
                        sc = np.zeros((nx, ny), dtype=np.uint8)
                    sc[i] = [min(255, max(0, int(v[2]))) for v in vals]
                rows += 1
        if rows < nx:
            raise ValueError(f"{f.name}: only {rows}/{nx} rows – the export was not finished yet.")
        target = _tile_dir() / f"{f.stem}.npz"
        arrays = {"x0": float(x0), "y0": float(y0), "step": float(step), "height": h, "surface": s}
        if sc is not None:
            arrays["scenery"] = sc
        np.savez_compressed(target, **arrays)
        done.append({"tile": str(target), "theater": theater, "grid": [nx, ny], "has_scenery": sc is not None})
    _tiles.cache_clear()
    return {"imported": done}


@mcp.tool()
def list_terrain_tiles() -> list[dict[str, Any]]:
    """Available terrain tiles."""
    out = []
    for p in sorted(_tile_dir().glob("*.npz")):
        t = Tile(p)
        out.append({"file": p.name, "x0": t.x0, "y0": t.y0, "step_m": t.step, "grid": [t.nx, t.ny],
                    "size_km": [round((t.nx - 1) * t.step / 1000, 1), round((t.ny - 1) * t.step / 1000, 1)],
                    "has_scenery": t.sc is not None})
    return out


_HGT_RE = None


@mcp.tool()
def import_srtm_hgt(
    theater: str,
    hgt_paths: list[str] | str,
    center: dict | None = None,
    radius_km: float = 50.0,
    step_m: float = 100.0,
    name: str | None = None,
) -> dict[str, Any]:
    """Import offline NASA SRTM .hgt (1" SRTM1 or 3" SRTM3) tiles into the local terrain cache.

    No DCS export required. Uses pyproj (via the theater's DCS projection) for heights and
    global-land-mask (~1 km resolution) for land/water surface classification.
    hgt_paths may be one .hgt file, a folder containing .hgt files, or a list of .hgt paths.
    """
    import os
    import re
    from global_land_mask import globe

    if step_m <= 0:
        raise ValueError("step_m must be > 0.")
    if center is not None and radius_km <= 0:
        raise ValueError("radius_km must be > 0.")

    raw_paths = [hgt_paths] if isinstance(hgt_paths, str) else list(hgt_paths)
    if not raw_paths:
        raise ValueError("Give at least one .hgt file or directory.")

    resolved_files: list[Path] = []
    for rp in raw_paths:
        p = Path(os.path.abspath(os.path.expandvars(os.path.expanduser(rp))))
        if p.is_dir():
            hits = sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".hgt")
            if not hits:
                raise ValueError(f"No .hgt files found in '{p}'.")
            resolved_files.extend(hits)
        elif p.is_file():
            resolved_files.append(p)
        else:
            raise ValueError(f"Path '{p}' does not exist.")

    pat = re.compile(r"^([NS])(\d{2})([EW])(\d{3})\.hgt$", re.IGNORECASE)
    tiles_meta: list[tuple[int, int, int, np.ndarray]] = []
    for p in resolved_files:
        m_name = pat.match(p.name)
        if not m_name:
            raise ValueError(f"Unexpected SRTM filename '{p.name}'; expected e.g. 'N42E042.hgt' or 'S51W058.hgt'.")
        ns, lat_s, ew, lon_s = m_name.groups()
        lat0 = int(lat_s) * (1 if ns.upper() == "N" else -1)
        lon0 = int(lon_s) * (1 if ew.upper() == "E" else -1)
        size = p.stat().st_size
        if size == 1201 * 1201 * 2:
            n_dim = 1201
        elif size == 3601 * 3601 * 2:
            n_dim = 3601
        else:
            raise ValueError(f"'{p.name}' has byte size {size}; expected SRTM3 (1201x1201) or SRTM1 (3601x3601).")
        arr = np.fromfile(p, dtype=">i2").reshape((n_dim, n_dim))
        tiles_meta.append((lat0, lon0, n_dim, arr))

    cls = terrain_class(theater)
    t_obj = cls()
    if center is not None:
        c = to_point(t_obj, center)
        x0 = c.x - radius_km * 1000.0
        y0 = c.y - radius_km * 1000.0
        nx = ny = int(2.0 * radius_km * 1000.0 / step_m) + 1
    else:
        sample_lats: list[float] = []
        sample_lons: list[float] = []
        for lat0, lon0, _n, _arr in tiles_meta:
            for dlat in (0.0, 0.5, 1.0):
                for dlon in (0.0, 0.5, 1.0):
                    sample_lats.append(lat0 + dlat)
                    sample_lons.append(lon0 + dlon)
        cx, cy = t_obj._ll_to_point_transformer.transform(np.array(sample_lats), np.array(sample_lons))
        x0 = float(np.min(cx))
        y0 = float(np.min(cy))
        nx = int(math.floor((float(np.max(cx)) - x0) / step_m)) + 1
        ny = int(math.floor((float(np.max(cy)) - y0) / step_m)) + 1

    if nx <= 1 or ny <= 1:
        raise ValueError(f"Grid too small ({nx}x{ny}); check radius_km and step_m.")
    if nx * ny > 25_000_000:
        raise ValueError(f"Grid {nx}x{ny} ({nx * ny} samples) exceeds 25M limit; increase step_m or set a smaller radius_km.")

    xs = x0 + np.arange(nx, dtype=np.float64) * float(step_m)
    ys = y0 + np.arange(ny, dtype=np.float64) * float(step_m)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    lats, lons = t_obj._point_to_ll_transformer.transform(X, Y)
    lons_norm = ((lons + 180.0) % 360.0) - 180.0
    land = globe.is_land(lats, lons_norm)
    surface = np.where(land, np.uint8(1), np.uint8(3))

    height = np.zeros((nx, ny), dtype=np.int16)
    covered = np.zeros((nx, ny), dtype=bool)
    for lat0, lon0, n_dim, arr in tiles_meta:
        in_tile = (~covered) & (lats >= lat0) & (lats <= lat0 + 1.0) & (lons >= lon0) & (lons <= lon0 + 1.0)
        if not np.any(in_tile):
            continue
        sub_lats = lats[in_tile]
        sub_lons = lons[in_tile]
        r_f = (lat0 + 1.0 - sub_lats) * (n_dim - 1)
        c_f = (sub_lons - lon0) * (n_dim - 1)
        r0 = np.clip(np.floor(r_f).astype(np.intp), 0, n_dim - 2)
        c0 = np.clip(np.floor(c_f).astype(np.intp), 0, n_dim - 2)
        dr = np.clip(r_f - r0, 0.0, 1.0)
        dc = np.clip(c_f - c0, 0.0, 1.0)

        h00 = arr[r0, c0].astype(np.float64)
        h10 = arr[r0 + 1, c0].astype(np.float64)
        h01 = arr[r0, c0 + 1].astype(np.float64)
        h11 = arr[r0 + 1, c0 + 1].astype(np.float64)
        w00 = (1.0 - dr) * (1.0 - dc)
        w10 = dr * (1.0 - dc)
        w01 = (1.0 - dr) * dc
        w11 = dr * dc

        wsum = (
            np.where(h00 != -32768, w00, 0.0)
            + np.where(h10 != -32768, w10, 0.0)
            + np.where(h01 != -32768, w01, 0.0)
            + np.where(h11 != -32768, w11, 0.0)
        )
        hsum = (
            np.where(h00 != -32768, w00 * h00, 0.0)
            + np.where(h10 != -32768, w10 * h10, 0.0)
            + np.where(h01 != -32768, w01 * h01, 0.0)
            + np.where(h11 != -32768, w11 * h11, 0.0)
        )
        valid = wsum > 0.0
        vals = np.zeros_like(wsum, dtype=np.int16)
        vals[valid] = np.round(hsum[valid] / wsum[valid]).astype(np.int16)

        h_out = np.zeros_like(vals)
        h_out[valid] = vals[valid]
        height[in_tile] = np.where(valid, h_out, height[in_tile])
        cov_sub = covered[in_tile]
        cov_sub[valid] = True
        covered[in_tile] = cov_sub

    tile_name = name or f"{cls.__name__}_srtm_{int(x0)}_{int(y0)}_{int(step_m)}"
    if not tile_name.startswith(cls.__name__):
        tile_name = f"{cls.__name__}_{tile_name}"
    target = _tile_dir() / f"{tile_name}.npz"
    np.savez_compressed(target, x0=float(x0), y0=float(y0), step=float(step_m), height=height, surface=surface)
    _tiles.cache_clear()
    return {
        "tile": str(target),
        "theater": cls.__name__,
        "grid": [nx, ny],
        "step_m": float(step_m),
        "hgt_files": len(tiles_meta),
        "coverage_pct": round(100.0 * float(covered.mean()), 1),
        "min_m": int(height.min()),
        "max_m": int(height.max()),
    }
