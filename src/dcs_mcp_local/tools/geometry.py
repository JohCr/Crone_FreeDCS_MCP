"""Geometrie in DCS-Koordinaten der Karte (flache Projektion, Meter). Braucht eine mission_id für die Karte."""

from __future__ import annotations

import math
import random
from typing import Any

from dcs import mapping

from ..core import heading_deg, mcp, mission, point_out, to_point


def _zone_shape(m, zone_name: str):
    z = next((z for z in m.triggers.zones() if z.name == zone_name), None)
    if z is None:
        raise ValueError(f"Zone '{zone_name}' nicht gefunden (list_zones).")
    verts = getattr(z, "verticies", None)
    return z, ([(v.x, v.y) for v in verts] if verts else None)


def _inside(z, poly, p: mapping.Point) -> bool:
    if poly:
        inside, n = False, len(poly)
        for i in range(n):
            (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
            if (y1 > p.y) != (y2 > p.y) and p.x < (x2 - x1) * (p.y - y1) / (y2 - y1) + x1:
                inside = not inside
        return inside
    return z.position.distance_to_point(p) <= z.radius


@mcp.tool()
def distance_between(mission_id: str, a: dict, b: dict) -> dict[str, float]:
    """Distanz zwischen zwei Positionen in m, km und NM."""
    m = mission(mission_id)
    d = to_point(m, a).distance_to_point(to_point(m, b))
    return {"m": round(d, 1), "km": round(d / 1000, 3), "nm": round(d / 1852, 3)}


@mcp.tool()
def heading_between(mission_id: str, a: dict, b: dict) -> dict[str, float]:
    """Kurs von a nach b (Grad, Kartennord der DCS-Projektion) und Gegenkurs."""
    m = mission(mission_id)
    h = heading_deg(to_point(m, a), to_point(m, b))
    return {"heading_deg": round(h, 1), "reciprocal_deg": round((h + 180) % 360, 1)}


@mcp.tool()
def bearing_distance_from(mission_id: str, origin: dict, target: dict) -> dict[str, float]:
    """Peilung und Entfernung von origin zu target (z. B. Bullseye-Angabe)."""
    m = mission(mission_id)
    o, t = to_point(m, origin), to_point(m, target)
    d = o.distance_to_point(t)
    return {"bearing_deg": round(heading_deg(o, t), 1), "km": round(d / 1000, 3), "nm": round(d / 1852, 3)}


@mcp.tool()
def point_from_heading(mission_id: str, origin: dict, heading_deg: float, distance_m: float) -> dict[str, float]:
    """Punkt in Kurs/Entfernung von origin."""
    m = mission(mission_id)
    return point_out(to_point(m, origin).point_from_heading(heading_deg, distance_m))


@mcp.tool()
def midpoint(mission_id: str, a: dict, b: dict) -> dict[str, float]:
    """Mittelpunkt zweier Positionen."""
    return lerp_point(mission_id, a, b, 0.5)


@mcp.tool()
def lerp_point(mission_id: str, a: dict, b: dict, fraction: float) -> dict[str, float]:
    """Punkt bei fraction (0 = a, 1 = b) auf der Strecke a-b."""
    m = mission(mission_id)
    pa, pb = to_point(m, a), to_point(m, b)
    return point_out(mapping.Point(pa.x + (pb.x - pa.x) * fraction, pa.y + (pb.y - pa.y) * fraction, m.terrain))


@mcp.tool()
def random_point_within(mission_id: str, center: dict | None = None, radius_m: float | None = None,
                        zone_name: str | None = None, count: int = 1, seed: int | None = None) -> list[dict]:
    """Zufallspunkte in einem Kreis (center+radius_m) oder in einer Trigger-Zone."""
    m = mission(mission_id)
    rnd = random.Random(seed)
    out = []
    if zone_name:
        z, poly = _zone_shape(m, zone_name)
        if poly:
            xs, ys = [p[0] for p in poly], [p[1] for p in poly]
            while len(out) < count:
                p = mapping.Point(rnd.uniform(min(xs), max(xs)), rnd.uniform(min(ys), max(ys)), m.terrain)
                if _inside(z, poly, p):
                    out.append(point_out(p))
            return out
        c, r = z.position, z.radius
    else:
        if center is None or radius_m is None:
            raise ValueError("center+radius_m oder zone_name angeben.")
        c, r = to_point(m, center), radius_m
    for _ in range(count):
        ang, dist = rnd.uniform(0, 360), r * math.sqrt(rnd.random())
        out.append(point_out(c.point_from_heading(ang, dist)))
    return out


@mcp.tool()
def point_in_zone(mission_id: str, position: dict, zone_name: str) -> dict[str, Any]:
    """Liegt die Position in der Trigger-Zone (Kreis oder Polygon)?"""
    m = mission(mission_id)
    z, poly = _zone_shape(m, zone_name)
    return {"inside": _inside(z, poly, to_point(m, position)), "zone": zone_name}


@mcp.tool()
def points_in_zone(mission_id: str, positions: list[dict], zone_name: str) -> list[bool]:
    """Für viele Positionen: in der Zone ja/nein (gleiche Reihenfolge)."""
    m = mission(mission_id)
    z, poly = _zone_shape(m, zone_name)
    return [_inside(z, poly, to_point(m, p)) for p in positions]


@mcp.tool()
def bearing_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> dict[str, float]:
    """Großkreis-Kurs (°rechtweisend) und Distanz zwischen zwei Breiten/Längen, ohne Session."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    km = 2 * r * math.asin(math.sqrt(a))
    brg = math.degrees(math.atan2(math.sin(dl) * math.cos(p2),
                                  math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)))
    return {"bearing_deg": round((brg + 360) % 360, 1), "km": round(km, 2), "nm": round(km / 1.852, 2)}
