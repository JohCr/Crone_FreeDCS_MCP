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


_NAMED_COLORS: dict[str, tuple[int, int, int, int]] = {
    "red": (255, 0, 0, 255),
    "blue": (0, 100, 255, 255),
    "green": (0, 180, 0, 255),
    "yellow": (255, 255, 0, 255),
    "orange": (255, 140, 0, 255),
    "amber": (255, 170, 0, 255),
    "purple": (160, 32, 240, 255),
    "magenta": (255, 0, 255, 255),
    "cyan": (0, 220, 255, 255),
    "white": (255, 255, 255, 255),
    "black": (0, 0, 0, 255),
    "gray": (128, 128, 128, 255),
    "grey": (128, 128, 128, 255),
    "darkred": (150, 0, 0, 255),
    "darkblue": (0, 50, 160, 255),
    "darkgreen": (0, 100, 0, 255),
    "lightblue": (100, 180, 255, 255),
    "transparent": (0, 0, 0, 0),
}


def _norm_color_key(name: str) -> str:
    return str(name).lower().replace(" ", "").replace("_", "").replace("-", "")


def _rgba(v: list[int] | dict[str, int] | str | None, default: Rgba,
          color_name: str | None = None, fill_alpha: int | None = None) -> Rgba:
    if v is None:
        if color_name is None:
            return default
        k = _norm_color_key(color_name)
        if k not in _NAMED_COLORS:
            raise ValueError(f"Unknown color_name '{color_name}'. Available: {sorted(_NAMED_COLORS)}.")
        r, g, b, a = _NAMED_COLORS[k]
        if fill_alpha is not None and k != "transparent":
            a = fill_alpha
        return Rgba(r, g, b, a)
    if isinstance(v, dict):
        return Rgba(int(v.get("r", 0)), int(v.get("g", 0)), int(v.get("b", 0)), int(v.get("a", 255)))
    if isinstance(v, str):
        s = v.strip()
        h = s.lstrip("#")
        if len(h) in (6, 8) and all(c in "0123456789abcdefABCDEF" for c in h):
            nums = [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
            if len(nums) == 3:
                nums.append(255)
            return Rgba(*nums)
        k = _norm_color_key(s)
        if k in _NAMED_COLORS:
            r, g, b, a = _NAMED_COLORS[k]
            if fill_alpha is not None and k != "transparent":
                a = fill_alpha
            return Rgba(r, g, b, a)
        raise ValueError(f"Invalid color string '{v}'. Use hex '#rrggbbaa' or named color {sorted(_NAMED_COLORS)}.")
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
_COLOR_DOC = (" Colors as [r,g,b,a] 0..255, {r,g,b,a}, '#rrggbbaa', or named color_name/fill_name "
              "(red, blue, green, yellow, orange, amber, purple, magenta, cyan, white, black, gray, transparent). "
              "layer: Red, Blue, Neutral, Common, Author.")


def _doc(fn):
    fn.__doc__ = (fn.__doc__ or "") + _COLOR_DOC
    return mcp.tool()(fn)


@_doc
def add_drawing_line_segment(mission_id: str, start: dict, end: dict, layer: str = "Common",
                             name: str | None = None, color: list[int] | dict[str, int] | str | None = None,
                             thickness: int = 8, line_style: str | None = None,
                             color_name: str | None = None) -> dict[str, Any]:
    """Single line from start to end."""
    m = touch(mission_id)
    p0 = to_point(m, start)
    end_rel = _rel(m, p0, [end])[0]
    d = _layer(m, layer).add_line_segment(p0, end_rel, _rgba(color, _RED, color_name), thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_line_segments(mission_id: str, points: list[dict], layer: str = "Common", name: str | None = None,
                              color: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                              line_style: str | None = None, closed: bool = False,
                              color_name: str | None = None) -> dict[str, Any]:
    """Polyline through all points (closed=True closes it)."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_line_segments(p0, _rel(m, p0, points), _rgba(color, _RED, color_name), thickness,
                                           _style(line_style), closed)
    return _finish(d, name)


@_doc
def add_drawing_line_freeform(mission_id: str, points: list[dict], layer: str = "Common", name: str | None = None,
                              color: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                              line_style: str | None = None, closed: bool = False,
                              color_name: str | None = None) -> dict[str, Any]:
    """Freehand line (many points)."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_line_freeform(p0, _rel(m, p0, points), _rgba(color, _RED, color_name), thickness,
                                           _style(line_style), closed)
    return _finish(d, name)


@_doc
def add_drawing_circle(mission_id: str, center: dict, radius_m: float, layer: str = "Common",
                       name: str | None = None, color: list[int] | dict[str, int] | str | None = None,
                       fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                       line_style: str | None = None, color_name: str | None = None,
                       fill_name: str | None = None) -> dict[str, Any]:
    """Circle."""
    m = touch(mission_id)
    d = _layer(m, layer).add_circle(to_point(m, center), radius_m, _rgba(color, _RED, color_name),
                                    _rgba(fill, _FILL, fill_name, fill_alpha=60), thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_oval(mission_id: str, center: dict, radius1_m: float, radius2_m: float, angle_deg: float = 0,
                     layer: str = "Common", name: str | None = None,
                     color: list[int] | dict[str, int] | str | None = None,
                     fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                     line_style: str | None = None, color_name: str | None = None,
                     fill_name: str | None = None) -> dict[str, Any]:
    """Ellipse with two radii."""
    m = touch(mission_id)
    d = _layer(m, layer).add_oval(to_point(m, center), radius1_m, radius2_m, _rgba(color, _RED, color_name),
                                  _rgba(fill, _FILL, fill_name, fill_alpha=60), thickness, _style(line_style),
                                  angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_rectangle(mission_id: str, center: dict, width_m: float, height_m: float, angle_deg: float = 0,
                          layer: str = "Common", name: str | None = None,
                          color: list[int] | dict[str, int] | str | None = None,
                          fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                          line_style: str | None = None, color_name: str | None = None,
                          fill_name: str | None = None) -> dict[str, Any]:
    """Rectangle."""
    m = touch(mission_id)
    d = _layer(m, layer).add_rectangle(to_point(m, center), width_m, height_m, _rgba(color, _RED, color_name),
                                       _rgba(fill, _FILL, fill_name, fill_alpha=60), thickness,
                                       _style(line_style), angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_freeform_polygon(mission_id: str, points: list[dict], layer: str = "Common",
                                 name: str | None = None,
                                 color: list[int] | dict[str, int] | str | None = None,
                                 fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                                 line_style: str | None = None, color_name: str | None = None,
                                 fill_name: str | None = None) -> dict[str, Any]:
    """Filled polygon."""
    m = touch(mission_id)
    p0 = to_point(m, points[0])
    d = _layer(m, layer).add_freeform_polygon(p0, _rel(m, p0, points), _rgba(color, _RED, color_name),
                                              _rgba(fill, _FILL, fill_name, fill_alpha=60),
                                              thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_arrow(mission_id: str, start: dict, heading_deg: float, length_m: float, layer: str = "Common",
                      name: str | None = None, color: list[int] | dict[str, int] | str | None = None,
                      fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                      line_style: str | None = None, color_name: str | None = None,
                      fill_name: str | None = None) -> dict[str, Any]:
    """Arrow from start in the direction of heading_deg."""
    m = touch(mission_id)
    d = _layer(m, layer).add_arrow(to_point(m, start), heading_deg, length_m, _rgba(color, _RED, color_name),
                                   _rgba(fill, _FILL, fill_name, fill_alpha=60), thickness, _style(line_style))
    return _finish(d, name)


@_doc
def add_drawing_oblong(mission_id: str, start: dict, end: dict, radius_m: float, layer: str = "Common",
                       name: str | None = None, color: list[int] | dict[str, int] | str | None = None,
                       fill: list[int] | dict[str, int] | str | None = None, thickness: int = 8,
                       line_style: str | None = None, color_name: str | None = None,
                       fill_name: str | None = None, resolution: int = 20) -> dict[str, Any]:
    """Oblong (corridor with rounded ends) between start and end."""
    if radius_m <= 0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}.")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or resolution < 3:
        raise ValueError(f"resolution must be an integer >= 3, got {resolution!r}.")
    m = touch(mission_id)
    d = _layer(m, layer).add_oblong(to_point(m, start), to_point(m, end), radius_m, _rgba(color, _RED, color_name),
                                    _rgba(fill, _FILL, fill_name, fill_alpha=60), thickness, _style(line_style),
                                    resolution=resolution)
    return _finish(d, name)


@_doc
def add_drawing_text_box(mission_id: str, position: dict, text: str, layer: str = "Common",
                         name: str | None = None, color: list[int] | dict[str, int] | str | None = None,
                         fill: list[int] | dict[str, int] | str | None = None, font_size: int = 20,
                         border_thickness: int = 2, angle_deg: float = 0,
                         color_name: str | None = None, fill_name: str | None = None,
                         font: str = "DejaVuLGCSansCondensed.ttf") -> dict[str, Any]:
    """Text box."""
    if not text or not str(text).strip():
        raise ValueError("text must be non-empty.")
    if font_size <= 0:
        raise ValueError(f"font_size must be > 0, got {font_size}.")
    if not isinstance(font, str) or not font.strip() or not font.lower().endswith((".ttf", ".otf")):
        raise ValueError(f"font must be a .ttf or .otf font filename, got {font!r}.")
    m = touch(mission_id)
    d = _layer(m, layer).add_text_box(to_point(m, position), text, _rgba(color, _RED, color_name),
                                      _rgba(fill, _FILL, fill_name, fill_alpha=60),
                                      font_size, font.strip(), border_thickness, angle_deg)
    return _finish(d, name)


@_doc
def add_drawing_icon(mission_id: str, position: dict, icon: str, layer: str = "Common", name: str | None = None,
                     scale: float = 1.0, color: list[int] | dict[str, int] | str | None = None,
                     color_name: str | None = None) -> dict[str, Any]:
    """NATO/standard symbol. icon: name from StandardIcon (e.g. 'MechanizedArtillery') or a file path in the ME."""
    m = touch(mission_id)
    ic: Any = next((s for s in StandardIcon if s.name.lower() == icon.lower()), icon)
    d = _layer(m, layer).add_icon(to_point(m, position), ic, scale, _rgba(color, _RED, color_name))
    return _finish(d, name)


@mcp.tool()
def list_drawings(mission_id: str, layer: str | None = None) -> list[dict[str, Any]]:
    """All drawings, optionally of one layer only, with 0-based index within each layer."""
    m = mission(mission_id)
    out = []
    for lay in m.drawings.layers:
        if layer and lay.name.lower() != layer.lower():
            continue
        for idx, d in enumerate(lay.objects):
            out.append({"index": idx, "name": d.name, "layer": lay.name, "type": type(d).__name__,
                        **point_out(d.position)})
    return out


@mcp.tool()
def list_drawing_icons() -> list[str]:
    """Names of the standard icons for add_drawing_icon."""
    return [s.name for s in StandardIcon]


@mcp.tool()
def remove_drawing(mission_id: str, name: str | None = None, layer: str | None = None,
                   drawing_index: int | None = None) -> dict[str, Any]:
    """Remove a drawing by name or by 0-based drawing_index (with layer)."""
    m = mission(mission_id)
    if drawing_index is not None:
        if not layer:
            raise ValueError("layer is required when removing by drawing_index.")
        lay = _layer(m, layer)
        if isinstance(drawing_index, bool) or not isinstance(drawing_index, int) or not (0 <= drawing_index < len(lay.objects)):
            raise ValueError(f"drawing_index {drawing_index} out of range for layer '{lay.name}' "
                             f"(0..{max(0, len(lay.objects) - 1)}).")
        touch(mission_id)
        d = lay.objects[drawing_index]
        lay.remove_drawing(d)
        return {
            "removed": 1,
            "name": d.name,
            "layer": lay.name,
            "index": drawing_index,
            "renumbered": drawing_index < len(lay.objects),
        }
    if name is None:
        raise ValueError("Pass either name or drawing_index (with layer).")
    matches = []
    for lay in m.drawings.layers:
        if layer and lay.name.lower() != layer.lower():
            continue
        for idx, d in enumerate(lay.objects):
            if d.name == name:
                matches.append((lay, d, idx))
    if not matches:
        raise ValueError(f"Drawing '{name}' not found.")
    touch(mission_id)
    renumbered = False
    for lay, d, _idx in matches:
        was_before_end = lay.objects.index(d) < len(lay.objects) - 1
        lay.remove_drawing(d)
        if was_before_end:
            renumbered = True
    return {"removed": len(matches), "renumbered": renumbered}


@mcp.tool()
def clear_layer(mission_id: str, layer: str) -> dict[str, Any]:
    """Delete all drawings of a layer."""
    m = touch(mission_id)
    lay = _layer(m, layer)
    n = len(lay.objects)
    lay.objects.clear()
    return {"layer": lay.name, "removed": n}
