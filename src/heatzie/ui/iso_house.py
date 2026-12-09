"""The built-in picture: an isometric house, used when you have not uploaded one of your own.

A cut-away "dollhouse" in a dark, glassy style: two floors and an attic with
the front walls removed, a hot water cylinder on the ground floor and the
outdoor unit beside the house. Everything is drawn in house coordinates
(x along the back-right wall, y along the back-left wall, z up, in metres
roughly) and projected isometrically, so the spots where sensors go and the
routes of the pipes follow the drawing exactly. Those spots and routes are
given in percent of the picture, like the markers and flows of your own plan.
"""

from __future__ import annotations

import math
from functools import cache

WIDTH, HEIGHT = 1200, 780
COS, SIN = math.cos(math.radians(30)), math.sin(math.radians(30))

# House: footprint 10 x 7, two floors of 3, roof ridge at 8.6 over the middle of y.
LX, LY, FLOOR_H, RIDGE = 10.0, 7.0, 3.0, 8.6
# What has to fit in the picture: the house with its roof, and the outdoor unit beside it.
_EXTENT = [(0, LY, 0), (0, LY / 2, RIDGE), (LX, LY / 2, RIDGE), (LX, LY, -0.3), (14.4, 1.4, 0), (14.4, 3.4, 0)]
_MARGIN_X, _MARGIN_TOP, _MARGIN_BOTTOM = 70, 70, 50


def _fit() -> tuple[float, tuple[float, float]]:
    """Scale and origin so the house and unit fill the picture, leaving room for the status chip at the top."""
    xs = [(x - y) * COS for x, y, _ in _EXTENT]
    ys = [(x + y) * SIN - z for x, y, z in _EXTENT]
    scale = min(
        (WIDTH - 2 * _MARGIN_X) / (max(xs) - min(xs)), (HEIGHT - _MARGIN_TOP - _MARGIN_BOTTOM) / (max(ys) - min(ys))
    )
    ox = (WIDTH - (max(xs) + min(xs)) * scale) / 2
    oy = _MARGIN_TOP + (HEIGHT - _MARGIN_TOP - _MARGIN_BOTTOM - (max(ys) + min(ys)) * scale) / 2
    return scale, (ox, oy)


SCALE, ORIGIN = _fit()

EDGE = "rgba(150,200,255,0.55)"
EDGE_SOFT = "rgba(150,200,255,0.22)"
WALL_L, WALL_R = "#1b2a45", "#16223a"
SLAB_TOP, SLAB_SIDE = "#233556", "#1a2843"
GLASS_TOP, GLASS_SIDE = "rgba(52,84,135,0.42)", "rgba(40,64,105,0.55)"  # upper floors: see the walls through them
GLASS = "rgba(120,180,255,0.07)"


def iso(x: float, y: float, z: float = 0.0) -> tuple[float, float]:
    """House coordinates -> pixels in the picture."""
    ox, oy = ORIGIN
    return ox + (x - y) * COS * SCALE, oy + (x + y) * SIN * SCALE - z * SCALE


def pct(x: float, y: float, z: float = 0.0) -> tuple[float, float]:
    """House coordinates -> percent of the picture, as markers and flows use."""
    px, py = iso(x, y, z)
    return round(px / WIDTH * 100, 1), round(py / HEIGHT * 100, 1)


def _poly(
    points: list[tuple[float, float, float]], fill: str, stroke: str = EDGE, width: float = 1.2, extra: str = ""
) -> str:
    d = " ".join(f"{px:.1f},{py:.1f}" for px, py in (iso(*p) for p in points))
    return (
        f'<polygon points="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-linejoin="round"{extra}/>'
    )


def _line(a: tuple[float, float, float], b: tuple[float, float, float], stroke: str = EDGE, width: float = 1.2) -> str:
    (x1, y1), (x2, y2) = iso(*a), iso(*b)
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{width}"/>'


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, top: str, left: str, right: str) -> str:
    """A solid box seen from the front: its top, its +y face (front left) and its +x face (front right)."""
    return "".join(
        (
            _poly([(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)], left),
            _poly([(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)], right),
            _poly([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], top),
        )
    )


def _window(on_x0: bool, a: float, z: float, w: float = 1.4, h: float = 1.2) -> str:
    """A lit window in a back wall: on the x=0 wall (a along y) or the y=0 wall (a along x)."""
    pts = (
        [(0.02, a, z), (0.02, a + w, z), (0.02, a + w, z + h), (0.02, a, z + h)]
        if on_x0
        else [(a, 0.02, z), (a + w, 0.02, z), (a + w, 0.02, z + h), (a, 0.02, z + h)]
    )
    return _poly(pts, "url(#win)", "rgba(255,214,140,0.8)", 1.2)


def _cylinder(cx: float, cy: float, z0: float, z1: float, r: float) -> str:
    (bx, by), (tx, ty) = iso(cx, cy, z0), iso(cx, cy, z1)
    rx, ry = r * SCALE * 1.05, r * SCALE * 0.6
    return (
        f'<path d="M{bx - rx:.1f},{by:.1f} L{tx - rx:.1f},{ty:.1f} A{rx:.1f},{ry:.1f} 0 0 1 {tx + rx:.1f},{ty:.1f} '
        f'L{bx + rx:.1f},{by:.1f} A{rx:.1f},{ry:.1f} 0 0 1 {bx - rx:.1f},{by:.1f}Z" fill="url(#tank)" stroke="{EDGE}" '
        'stroke-width="1.2"/>'
        f'<ellipse cx="{tx:.1f}" cy="{ty:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="#2b4068" stroke="{EDGE}" '
        'stroke-width="1.2"/>'
    )


def _fan(x0: float, x1: float, y: float, z0: float, z1: float) -> str:
    """A fan on a +y face (front left) of the outdoor unit: a circle mapped onto that face."""
    cx, cz, r = (x0 + x1) / 2, (z0 + z1) / 2, min(x1 - x0, z1 - z0) * 0.36
    ox, oy = iso(cx, y, cz)
    m = f"matrix({COS * SCALE:.2f},{SIN * SCALE:.2f},0,{-SCALE:.2f},{ox:.1f},{oy:.1f})"
    blades = "".join(
        f'<ellipse cx="0" cy="{r * 0.5:.3f}" rx="{r * 0.2:.3f}" ry="{r * 0.5:.3f}" fill="rgba(150,200,255,0.45)" '
        f'transform="rotate({a})"/>'
        for a in (0, 120, 240)
    )
    return (
        f'<g transform="{m}"><circle r="{r:.3f}" fill="#0d1626" stroke="{EDGE}" stroke-width="0.03"/>'
        f'<g class="fan">{blades}</g><circle r="{r * 0.12:.3f}" fill="{EDGE}"/></g>'
    )


@cache
def house_svg(running: bool = False) -> str:
    """The picture without values (they are placed on top as markers and flows); the fan turns while running."""
    p: list[str] = [
        "<defs>"
        '<radialGradient id="sky" cx="50%" cy="35%" r="75%"><stop offset="0" stop-color="#1d2b4a"/>'
        '<stop offset="1" stop-color="#070b14"/></radialGradient>'
        '<linearGradient id="win" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#ffe1a1" stop-opacity=".9"/>'
        '<stop offset="1" stop-color="#ff9f43" stop-opacity=".45"/></linearGradient>'
        '<linearGradient id="tank" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3a557f"/>'
        '<stop offset=".5" stop-color="#5d7fb3"/><stop offset="1" stop-color="#2a3f63"/></linearGradient>'
        '<filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="6"/></filter>'
        "</defs>",
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#sky)"/>',
    ]
    # Ground: a large tile with a faint grid.
    p.append(_poly([(-3, -3, 0), (17, -3, 0), (17, 11, 0), (-3, 11, 0)], "#0e1726", EDGE_SOFT, 1))
    for i in range(-2, 17, 2):
        p.append(_line((i, -3, 0), (i, 11, 0), "rgba(150,200,255,0.06)", 1))
    for j in range(-2, 11, 2):
        p.append(_line((-3, j, 0), (17, j, 0), "rgba(150,200,255,0.06)", 1))
    # Soft light under the house.
    gx, gy = iso(LX / 2, LY / 2, 0)
    p.append(
        f'<ellipse cx="{gx:.0f}" cy="{gy:.0f}" rx="{7.5 * SCALE:.0f}" ry="{3.6 * SCALE:.0f}" fill="#3b82f6" '
        'opacity=".18" filter="url(#glow)"/>'
    )
    # Back walls (inside faces) with gable, and windows.
    p.append(_poly([(0, 0, 0), (0, LY, 0), (0, LY, 2 * FLOOR_H), (0, LY / 2, RIDGE), (0, 0, 2 * FLOOR_H)], WALL_L))
    p.append(_poly([(0, 0, 0), (LX, 0, 0), (LX, 0, 2 * FLOOR_H), (0, 0, 2 * FLOOR_H)], WALL_R))
    for a in (1.2, 4.4):
        p.append(_window(True, a, 1.0))
        p.append(_window(True, a, 4.0))
    for a in (1.5, 4.0, 7.4):
        p.append(_window(False, a, 4.0))
    p.append(_window(False, 3.0, 1.0, w=2.2))
    # Back roof plane.
    p.append(_poly([(0, 0, 2 * FLOOR_H), (LX, 0, 2 * FLOOR_H), (LX, LY / 2, RIDGE), (0, LY / 2, RIDGE)], "#121c30"))
    # Ground floor slab and partitions.
    p.append(_box(0, 0, -0.3, LX, LY, 0, SLAB_TOP, SLAB_SIDE, SLAB_SIDE))
    p.append(_poly([(6.2, 0, 0), (6.2, LY * 0.62, 0), (6.2, LY * 0.62, FLOOR_H), (6.2, 0, FLOOR_H)], GLASS, EDGE_SOFT))
    # Hot water cylinder in the utility corner of the ground floor.
    p.append(_cylinder(8.6, 1.3, 0.0, 2.4, 0.75))
    # First floor slab, partition, attic floor.
    p.append(_box(0, 0, FLOOR_H - 0.25, LX, LY, FLOOR_H, GLASS_TOP, GLASS_SIDE, GLASS_SIDE))
    p.append(
        _poly(
            [(5.0, 0, FLOOR_H), (5.0, LY * 0.62, FLOOR_H), (5.0, LY * 0.62, 2 * FLOOR_H), (5.0, 0, 2 * FLOOR_H)],
            GLASS,
            EDGE_SOFT,
        )
    )
    p.append(_box(0, 0, 2 * FLOOR_H - 0.2, LX, LY, 2 * FLOOR_H, GLASS_TOP, GLASS_SIDE, GLASS_SIDE))
    # The cut-away front: glass outlines of the missing walls and front roof plane.
    for a, b in (
        ((0, LY, 2 * FLOOR_H), (LX, LY, 2 * FLOOR_H)),
        ((LX, 0, 2 * FLOOR_H), (LX, LY, 2 * FLOOR_H)),
        ((LX, 0, 0), (LX, 0, 2 * FLOOR_H)),
        ((0, LY, 0), (0, LY, 2 * FLOOR_H)),
        ((LX, LY, -0.3), (LX, LY, 2 * FLOOR_H)),
        ((0, LY / 2, RIDGE), (LX, LY / 2, RIDGE)),
        ((LX, LY / 2, RIDGE), (LX, LY, 2 * FLOOR_H)),
        ((LX, LY / 2, RIDGE), (LX, 0, 2 * FLOOR_H)),
        ((0, LY / 2, RIDGE), (0, LY, 2 * FLOOR_H)),
    ):
        p.append(_line(a, b, EDGE, 1.4))
    p.append(
        _poly([(0, LY, 2 * FLOOR_H), (LX, LY, 2 * FLOOR_H), (LX, LY / 2, RIDGE), (0, LY / 2, RIDGE)], GLASS, "none")
    )
    # Outdoor unit beside the house, on a small plinth.
    p.append(_box(11.6, 1.4, 0, 14.4, 3.4, 0.15, "#1a2740", "#141f33", "#111a2b"))
    p.append(_box(11.8, 1.6, 0.15, 14.2, 3.0, 1.95, "#2a3d61", "#22324f", "#1b2840"))
    p.append(_fan(12.1, 13.9, 3.0, 0.3, 1.8))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" class="{"" if running else "still"}" '
        f'font-family="Source Sans Pro, Helvetica, Arial, sans-serif">'
        "<style>.fan{animation:isospin 1.2s linear infinite;transform-box:fill-box;transform-origin:center}"
        ".still .fan{animation:none}@keyframes isospin{to{transform:rotate(360deg)}}</style>" + "".join(p) + "</svg>"
    )


# Where the built-in picture puts sensors by default, in percent of the picture.
SPOTS: dict[str, tuple[float, float]] = {
    "outdoor_temp": (88.0, 20.0),  # in the sky, top right
    "compressor_hz": pct(15.6, 1.0, 2.2),
    "supply_temp": pct(11.2, 0.4, 2.6),
    "return_temp": pct(10.8, 4.6, 0.1),
    "dhw_top": pct(8.6, 1.3, 1.3),
}
# Room sensors, in the order they are filled: living room, the two rooms upstairs, kitchen, attic.
ROOM_SLOTS: list[tuple[float, float]] = [
    pct(2.8, 4.6, 1.0),
    pct(2.4, 3.6, 4.1),
    pct(7.4, 3.6, 4.1),
    pct(8.2, 5.4, 1.0),
    pct(5.0, 3.5, 6.9),
]


def _route(points: list[tuple[float, float, float]]) -> tuple[tuple[float, float], ...]:
    return tuple(pct(*p) for p in points)


# Pipes from the outdoor unit: supply into the house, along the ground floor and up to the first floor;
# return back along a parallel route; hot water into the cylinder.
FLOWS: dict[str, tuple[tuple[float, float], ...]] = {
    "supply": _route(
        [
            (11.8, 2.1, 0.9),
            (10.0, 2.1, 0.9),
            (10.0, 2.1, 0.12),
            (0.6, 2.1, 0.12),
            (0.6, 2.1, FLOOR_H + 0.12),
            (9.4, 2.1, FLOOR_H + 0.12),
        ]
    ),
    "return": _route(
        [
            (9.4, 2.9, FLOOR_H + 0.12),
            (1.2, 2.9, FLOOR_H + 0.12),
            (1.2, 2.9, 0.12),
            (10.0, 2.9, 0.12),
            (10.0, 2.9, 0.6),
            (11.8, 2.9, 0.6),
        ]
    ),
    "hot_water": _route([(11.8, 1.7, 1.3), (10.0, 1.7, 1.3), (9.4, 1.5, 1.2), (8.6, 1.3, 1.2)]),
}
