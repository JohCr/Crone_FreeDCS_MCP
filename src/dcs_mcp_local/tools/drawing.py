"""F10 map drawings (drawing layers Red, Blue, Neutral, Common, Author)."""

from __future__ import annotations

from typing import Any

from dcs import mapping
from dcs.drawing.drawing import LineStyle, Rgba
from dcs.drawing.icon import StandardIcon

from ..core import mcp, mission, point_out, to_point, touch

_LAYERS = ("Red", "Blue", "Neutral", "Common", "Author")


def _layer(m, name: str):
    key = next((n for n in _LAYERS if n.lower() == name.lower()), None)
    layer = m.drawings.get_layer_by_name(key or name)
    if layer is None:
        raise ValueError(f"Unknown layer '{name}': {_LAYERS}")
    return layer


def _rgba(v: list[int] | str | None, default: Rgba) -> Rgba:
    if v is None:
        return default
    if isinstance(v, str):
        h = v.lstrip("#")
        nums = [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
        if len(nums) == 3:
            nums.append(255)
        return Rgba(*nums)
    vals = list(v) + [255] * (4 - len(v))
    return Rgba(*[int(x) for x in vals[:4]])


def _style(name: str | None) -> LineStyle:
    if not name:
        return LineStyle.Solid
    for s in LineStyle:
        if s.name.lower() == name.lower() or s.value.lower() == name.lower():
            return s
    raise ValueError(f"line_style: {[s.name for s in LineStyle]}")


def _rel(m, origin: mapping.Point, pts: list[dict]) -> list[mapping.Point]:
    out = []
    for p in pts:
        q = to_point(m, p)
        out.append(mapping.Point(q.x - origin.x, q.y - origin.y, m.terrain))
    return out


def _finish(d, name: str | None, visible: bool = True) -> dict[str, Any]:
    if name:
        d.name = name
    d.visible = visible
    return {"name": d.name, "layer": d.layer_name, "type": type(d).__name__, **point_out(d.position)}


_RED, _FILL = Rgba(255, 0, 0, 255), Rgba(255, 0, 0, 60)
_COLOR_DOC = " Colors as [r,g,b,a] 0..255 or '#rrggbbaa'. layer: Red, Blue, Neutral, Common, Author."


def _doc(fn):
    fn.__doc__ = (fn.__doc__ or "") + _COLOR_DOC
    return mcp.tool()(fn)


@_doc
def add_drawing_line_segment(mission_id: str, start: dict, end: dict, layer: str = "Common",
                             name: str | None = None, color: list[int] | str | None = None,
                             thickness: int = 8, line_style: str | None = None) -> dict[str, Any]:
    """Single line from start to end."""
    m = touch(mission_id)
    p0 = to_point(m, start)
    end_rel = _rel(m, p0, [end])[0]
    d = _layer(m, layer).add_line_segment(p0, end_rel, _rgba(color, _RED), thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_line_segments(mission_id: str, points: list[dict], layer: str = "Common", name: str | None = None,
                              color: list[int] | str | None = None, thickness: int = 8,
                              line_style: str | None = None, closed: bool = False) -> dict[str, Any]:
    """Polyline through all points (closed=True closes it)."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_line_segments(p0, _rel(m, p0, points), _rgba(color, _RED), thickness,
                                           _style(line_style), closed)
    return _finish(d, name)


@_doc
def add_drawing_line_freeform(mission_id: str, points: list[dict], layer: str = "Common", name: str | None = None,
                              color: list[int] | str | None = None, thickness: int = 8,
                              line_style: str | None = None, closed: bool = False) -> dict[str, Any]:
    """Freehand line (many points)."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_line_freeform(p0, _rel(m, p0, points), _rgba(color, _RED), thickness,
                                           _style(line_style), closed)
    return _finish(d, name)


@_doc
def add_drawing_circle(mission_id: str, center: dict, radius_m: float, layer: str = "Common",
                       name: str | None = None, color: list[int] | str | None = None,
                       fill: list[int] | str | None = None, thickness: int = 8,
                       line_style: str | None = None) -> dict[str, Any]:
    """Circle."""
    m = touch(mission_id)
    d = _layer(m, layer).add_circle(to_point(m, center), radius_m, _rgba(color, _RED), _rgba(fill, _FILL),
                                    thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_oval(mission_id: str, center: dict, radius1_m: float, radius2_m: float, angle_deg: float = 0,
                     layer: str = "Common", name: str | None = None, color: list[int] | str | None = None,
                     fill: list[int] | str | None = None, thickness: int = 8,
                     line_style: str | None = None) -> dict[str, Any]:
    """Ellipse with two radii."""
    m = touch(mission_id)
    d = _layer(m, layer).add_oval(to_point(m, center), radius1_m, radius2_m, _rgba(color, _RED), _rgba(fill, _FILL),
                                  thickness, _style(line_style), angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_rectangle(mission_id: str, center: dict, width_m: float, height_m: float, angle_deg: float = 0,
                          layer: str = "Common", name: str | None = None, color: list[int] | str | None = None,
                          fill: list[int] | str | None = None, thickness: int = 8,
                          line_style: str | None = None) -> dict[str, Any]:
    """Rectangle."""
    m = touch(mission_id)
    d = _layer(m, layer).add_rectangle(to_point(m, center), width_m, height_m, _rgba(color, _RED),
                                       _rgba(fill, _FILL), thickness, _style(line_style), angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_freeform_polygon(mission_id: str, points: list[dict], layer: str = "Common",
                                 name: str | None = None, color: list[int] | str | None = None,
                                 fill: list[int] | str | None = None, thickness: int = 8,
                                 line_style: str | None = None) -> dict[str, Any]:
    """Filled polygon."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_freeform_polygon(p0, _rel(m, p0, points), _rgba(color, _RED), _rgba(fill, _FILL),
                                              thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_arrow(mission_id: str, start: dict, heading_deg: float, length_m: float, layer: str = "Common",
                      name: str | None = None, color: list[int] | str | None = None,
                      fill: list[int] | str | None = None, thickness: int = 8,
                      line_style: str | None = None) -> dict[str, Any]:
    """Arrow from start in the direction of heading_deg."""
    m = touch(mission_id)
    d = _layer(m, layer).add_arrow(to_point(m, start), heading_deg, length_m, _rgba(color, _RED), _rgba(fill, _FILL),
                                   thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_oblong(mission_id: str, start: dict, end: dict, radius_m: float, layer: str = "Common",
                       name: str | None = None, color: list[int] | str | None = None,
                       fill: list[int] | str | None = None, thickness: int = 8,
                       line_style: str | None = None) -> dict[str, Any]:
    """Oblong (corridor with rounded ends) between start and end."""
    m = touch(mission_id)
    d = _layer(m, layer).add_oblong(to_point(m, start), to_point(m, end), radius_m, _rgba(color, _RED),
                                    _rgba(fill, _FILL), thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_text_box(mission_id: str, position: dict, text: str, layer: str = "Common",
                         name: str | None = None, color: list[int] | str | None = None,
                         fill: list[int] | str | None = None, font_size: int = 20,
                         border_thickness: int = 2, angle_deg: float = 0) -> dict[str, Any]:
    """Text box."""
    m = touch(mission_id)
    d = _layer(m, layer).add_text_box(to_point(m, position), text, _rgba(color, _RED), _rgba(fill, _FILL),
                                      font_size, "DejaVuLGCSansCondensed.ttf", border_thickness, angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_icon(mission_id: str, position: dict, icon: str, layer: str = "Common", name: str | None = None,
                     scale: float = 1.0, color: list[int] | str | None = None) -> dict[str, Any]:
    """NATO/standard symbol. icon: name from StandardIcon (e.g. 'MechanizedArtillery') or a file path in the ME."""
    m = touch(mission_id)
    ic: Any = next((s for s in StandardIcon if s.name.lower() == icon.lower()), icon)
    d = _layer(m, layer).add_icon(to_point(m, position), ic, scale, _rgba(color, _RED))
    return _finish(d, name)


@mcp.tool()
def list_drawings(mission_id: str, layer: str | None = None) -> list[dict[str, Any]]:
    """All drawings, optionally of one layer only. Also lists the available standard icons in the icons field."""
    m = mission(mission_id)
    out = []
    for lay in m.drawings.layers:
        if layer and lay.name.lower() != layer.lower():
            continue
        for d in lay.objects:
            out.append({"name": d.name, "layer": lay.name, "type": type(d).__name__, **point_out(d.position)})
    return out


@mcp.tool()
def list_drawing_icons() -> list[str]:
    """Names of the standard icons for add_drawing_icon."""
    return [s.name for s in StandardIcon]


@mcp.tool()
def remove_drawing(mission_id: str, name: str, layer: str | None = None) -> dict[str, Any]:
    """Remove a drawing by name."""
    m = touch(mission_id)
    removed = 0
    for lay in m.drawings.layers:
        if layer and lay.name.lower() != layer.lower():
            continue
        for d in [d for d in lay.objects if d.name == name]:
            lay.remove_drawing(d)
            removed += 1
    if not removed:
        raise ValueError(f"Drawing '{name}' not found.")
    return {"removed": removed}


@mcp.tool()
def clear_layer(mission_id: str, layer: str) -> dict[str, Any]:
    """Delete all drawings of a layer."""
    m = touch(mission_id)
    lay = _layer(m, layer)
    n = len(lay.objects)
    lay.objects.clear()
    return {"layer": lay.name, "removed": n}
