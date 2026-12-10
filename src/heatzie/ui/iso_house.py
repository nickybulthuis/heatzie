"""The drawn house: your floors and rooms in 3D, exploded so every floor stays in view.

Each floor is a plate with its rooms on it as glass blocks in a row, as wide
as you made them on the settings page and tinted by the room's temperature.
The floors float apart, top floor under a glass roof, so lower rooms are never
hidden behind the floor above. The outdoor unit stands beside the ground
floor with the hot water cylinder between it and the house; supply and return
rise along the side of the house and run along the front of every floor.

Drawn in an oblique projection: x to the right, depth (y) going back and to
the right, z up, in house units. The picture is fitted to a fixed width and
grows in height with the number of floors. Where labels go and where the
pipes run is returned in percent of the picture, like markers and flows of an
own picture, so the same overlay draws both.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass, field

WIDTH = 1200
LX, LY = 14.0, 4.0  # floor plate: width and depth
PLATE, ROOM_H, GAP = 0.35, 2.0, 1.7  # plate thickness, room height, space between a room's top and the next plate
PITCH = PLATE + ROOM_H + GAP
ROOF_H = 1.6
DEPTH = 0.5  # depth is drawn at this fraction of its length ...
ANGLE = math.radians(35)  # ... at this angle
DX, DY = DEPTH * math.cos(ANGLE), DEPTH * math.sin(ANGLE)
ROOMS_X = LX - 1.1  # rooms take the plate up to here; the manifold stands in the strip to the right
MANIFOLD_X0, MANIFOLD_X1 = LX - 0.85, LX - 0.3
UNIT_X = LX + 2.4  # outdoor unit: from here 2.4 to the right
TANK_X = LX + 1.15  # hot water cylinder (its centre)
RISER_S, RISER_R = LX + 0.35, LX + 0.6  # supply and return rising along the side of the house
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 40, 74, 40

EDGE = "rgba(150,200,255,0.55)"
EDGE_SOFT = "rgba(150,200,255,0.2)"
PLATE_TOP, PLATE_FRONT, PLATE_SIDE = "#1c2b47", "#16233b", "#111c30"


@dataclass(frozen=True)
class RoomBox:
    name: str
    width: float = 1.0
    color: str = "#868e96"  # tint by temperature
    has_sensor: bool = True
    heated: bool = True  # gets its own loop from the floor's manifold (not a garage or attic)


@dataclass(frozen=True)
class FloorBox:
    name: str
    level: int
    rooms: tuple[RoomBox, ...] = ()


@dataclass
class Drawing:
    svg: str
    size: tuple[int, int]
    # (floor index, room index, x %, y %, width %): where a room's label goes, and how wide the room is drawn
    rooms: list[tuple[int, int, float, float, float]] = field(default_factory=list)
    spots: dict[str, tuple[float, float]] = field(default_factory=dict)  # role -> (x %, y %)
    flows: list[tuple[str, tuple[tuple[float, float], ...]]] = field(default_factory=list)  # (kind, points in %)


class _Projection:
    """House units -> pixels, fitted so everything given fits the width; the height follows."""

    def __init__(self, points: list[tuple[float, float, float]]) -> None:
        xs = [x + y * DX for x, y, _ in points]
        ys = [-(z + y * DY) for x, y, z in points]
        self.scale = (WIDTH - 2 * MARGIN_X) / (max(xs) - min(xs))
        self.ox = MARGIN_X - min(xs) * self.scale
        self.oy = MARGIN_TOP - min(ys) * self.scale
        self.height = round(MARGIN_TOP + (max(ys) - min(ys)) * self.scale + MARGIN_BOTTOM)

    def __call__(self, x: float, y: float, z: float) -> tuple[float, float]:
        return self.ox + (x + y * DX) * self.scale, self.oy - (z + y * DY) * self.scale

    def pct(self, x: float, y: float, z: float) -> tuple[float, float]:
        px, py = self(x, y, z)
        return round(px / WIDTH * 100, 2), round(py / self.height * 100, 2)


def _poly(
    pr: _Projection,
    pts: list[tuple[float, float, float]],
    fill: str,
    stroke: str = EDGE,
    width: float = 1.1,
    extra: str = "",
) -> str:
    d = " ".join(f"{px:.1f},{py:.1f}" for px, py in (pr(*p) for p in pts))
    return (
        f'<polygon points="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-linejoin="round"{extra}/>'
    )


def _line(
    pr: _Projection,
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    stroke: str,
    width: float,
    extra: str = "",
) -> str:
    (x1, y1), (x2, y2) = pr(*a), pr(*b)
    return (
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{width}"'
        f' stroke-linecap="round"{extra}/>'
    )


def _box(
    pr: _Projection,
    x0: float,
    y0: float,
    z0: float,
    x1: float,
    y1: float,
    z1: float,
    top: str,
    front: str,
    side: str,
    stroke: str = EDGE,
) -> str:
    """A solid box: its front (y0), its right side (x1) and its top."""
    return "".join(
        (
            _poly(pr, [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)], side, stroke),
            _poly(pr, [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], top, stroke),
            _poly(pr, [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], front, stroke),
        )
    )


def _room(pr: _Projection, x0: float, x1: float, z: float, room: RoomBox) -> str:
    """An open glass block: lit floor, faint back and side walls, a tinted glass front and a glowing top edge."""
    c = room.color
    top = z + ROOM_H
    return "".join(
        (
            _poly(pr, [(x0, 0, z), (x1, 0, z), (x1, LY, z), (x0, LY, z)], c, "none", extra=' fill-opacity="0.42"'),
            _poly(
                pr, [(x0, LY, z), (x1, LY, z), (x1, LY, top), (x0, LY, top)], c, EDGE_SOFT, extra=' fill-opacity="0.10"'
            ),
            _poly(
                pr, [(x0, 0, z), (x0, LY, z), (x0, LY, top), (x0, 0, top)], c, EDGE_SOFT, extra=' fill-opacity="0.08"'
            ),
            _poly(
                pr, [(x1, 0, z), (x1, LY, z), (x1, LY, top), (x1, 0, top)], c, EDGE_SOFT, extra=' fill-opacity="0.14"'
            ),
            _poly(
                pr,
                [(x0, 0, top), (x1, 0, top), (x1, LY, top), (x0, LY, top)],
                "none",
                c,
                extra=' stroke-opacity="0.55"',
            ),
            _poly(
                pr,
                [(x0, 0, z), (x1, 0, z), (x1, 0, top), (x0, 0, top)],
                c,
                c,
                extra=' fill-opacity="0.13" stroke-opacity="0.75"',
            ),
            _line(pr, (x0, 0, top), (x1, 0, top), c, 5, ' stroke-opacity="0.45" filter="url(#soft)"'),
            _line(pr, (x0, 0, top), (x1, 0, top), c, 1.8),
        )
    )


def _manifold(pr: _Projection, z: float) -> str:
    """The floor's heating manifold: a small cabinet with a red (supply) and a blue (return) bar."""
    return (
        _box(pr, MANIFOLD_X0, 0.3, z, MANIFOLD_X1, LY - 0.3, z + 0.8, "#2a3d61", "#22324f", "#1b2840")
        + _line(pr, (MANIFOLD_X0 - 0.02, 0.4, z + 0.5), (MANIFOLD_X0 - 0.02, LY - 0.4, z + 0.5), "#ff6b6b", 2.5)
        + _line(pr, (MANIFOLD_X0 - 0.02, 0.4, z + 0.3), (MANIFOLD_X0 - 0.02, LY - 0.4, z + 0.3), "#4dabf7", 2.5)
    )


def _cylinder(pr: _Projection, cx: float, cy: float, z0: float, z1: float, r: float) -> str:
    (bx, by), (tx, ty) = pr(cx, cy, z0), pr(cx, cy, z1)
    rx, ry = r * pr.scale, r * pr.scale * 0.42
    return (
        f'<path d="M{bx - rx:.1f},{by:.1f} L{tx - rx:.1f},{ty:.1f} A{rx:.1f},{ry:.1f} 0 0 1 {tx + rx:.1f},{ty:.1f} '
        f'L{bx + rx:.1f},{by:.1f} A{rx:.1f},{ry:.1f} 0 0 1 {bx - rx:.1f},{by:.1f}Z" fill="url(#tank)" stroke="{EDGE}" '
        'stroke-width="1.1"/>'
        f'<ellipse cx="{tx:.1f}" cy="{ty:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="#2b4068" stroke="{EDGE}" '
        'stroke-width="1.1"/>'
    )


def _fan(pr: _Projection, x0: float, x1: float, z0: float, z1: float) -> str:
    cx, cy = pr((x0 + x1) / 2, 0, (z0 + z1) / 2)
    r = min(x1 - x0, z1 - z0) * 0.36 * pr.scale
    blades = "".join(
        f'<ellipse cx="0" cy="{r * 0.5:.1f}" rx="{r * 0.2:.1f}" ry="{r * 0.5:.1f}" fill="rgba(150,200,255,0.45)" '
        f'transform="rotate({a})"/>'
        for a in (0, 120, 240)
    )
    return (
        f'<g transform="translate({cx:.1f},{cy:.1f})"><circle r="{r:.1f}" fill="#0d1626" stroke="{EDGE}"/>'
        f'<g class="fan">{blades}</g><circle r="{r * 0.12:.1f}" fill="{EDGE}"/></g>'
    )


def draw(floors: list[FloorBox], running: bool = False) -> Drawing:
    """Floors in any order (they are stacked by level); at least one floor is drawn, empty if need be."""
    floors = sorted(floors, key=lambda f: f.level) or [FloorBox("", 0)]
    ground = next((i for i, f in enumerate(floors) if f.level >= 0), 0)
    base = [(i - ground) * PITCH for i in range(len(floors))]  # z of each plate's underside
    zg = base[ground] + PLATE  # ground floor level, where the outdoor unit stands
    top = base[-1] + PLATE + ROOM_H

    extent = [
        (-0.4, -0.3, base[0]),
        (-0.4, LY + 0.3, top + ROOF_H),
        (UNIT_X + 2.4 + 2.4, 0, zg - 0.3),  # room for the compressor label right of the unit
        (UNIT_X + 2.4, 3.0, zg + 6.4),  # the pump values stacked above the unit
    ]
    pr = _Projection(extent)
    height = pr.height
    out = Drawing("", (WIDTH, height))

    p: list[str] = [
        "<defs>"
        '<radialGradient id="sky" cx="45%" cy="30%" r="80%"><stop offset="0" stop-color="#1d2b4a"/>'
        '<stop offset="1" stop-color="#070b14"/></radialGradient>'
        '<linearGradient id="tank" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#3a557f"/>'
        '<stop offset=".5" stop-color="#5d7fb3"/><stop offset="1" stop-color="#2a3f63"/></linearGradient>'
        '<filter id="soft" x="-5%" y="-50%" width="110%" height="200%"><feGaussianBlur stdDeviation="3"/></filter>'
        '<filter id="glow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="18"/></filter>'
        "</defs>",
        f'<rect width="{WIDTH}" height="{height}" fill="url(#sky)"/>',
    ]
    # Ground: a faint grid at ground level, and light under the house.
    gx0, gx1 = -3.0, UNIT_X + 5
    for j in (0.0, 1.5, 3.0, 4.5, 6.0):
        p.append(_line(pr, (gx0, j, zg - PLATE), (gx1, j, zg - PLATE), "rgba(150,200,255,0.07)", 1))
    for i in range(-2, int(gx1) + 1, 2):
        p.append(_line(pr, (i, 0, zg - PLATE), (i, 6, zg - PLATE), "rgba(150,200,255,0.07)", 1))
    cx, cy = pr(LX / 2, LY / 2, zg)
    p.append(
        f'<ellipse cx="{cx:.0f}" cy="{cy:.0f}" rx="{LX * 0.55 * pr.scale:.0f}" ry="{1.6 * pr.scale:.0f}" '
        'fill="#3b82f6" opacity=".22" filter="url(#glow)"/>'
    )

    # Pipes behind the floors are drawn by the overlay; the riser's faint track is part of the picture.
    for x in (RISER_S, RISER_R):
        p.append(_line(pr, (x, 0.3, base[0] + PLATE), (x, 0.3, base[-1] + PLATE + 0.5), EDGE_SOFT, 3))

    loops: dict[int, list[tuple[float, float, RoomBox]]] = {}
    for i, floor in enumerate(floors):
        z0 = base[i]
        z = z0 + PLATE
        p.append(_box(pr, -0.4, -0.3, z0, LX + 0.4, LY + 0.3, z, PLATE_TOP, PLATE_FRONT, PLATE_SIDE))
        if floor.name:
            nx, ny = pr(-0.2, -0.3, z0 - 0.42)  # just below the plate, clear of the mains along its edge
            p.append(
                f'<text x="{nx:.1f}" y="{ny + 5:.1f}" font-size="15" font-weight="600" '
                f'fill="rgba(190,215,255,0.8)" letter-spacing="1.5">{html.escape(floor.name.upper())}</text>'
            )
        total = sum(max(r.width, 0.1) for r in floor.rooms) or 1.0
        x = 0.0
        spans = []
        for j, room in enumerate(floor.rooms):
            w = ROOMS_X * max(room.width, 0.1) / total
            x0, x1 = x + 0.08, x + w - 0.08
            p.append(_room(pr, x0, x1, z, room))
            width_pct = round((x1 - x0) * pr.scale / WIDTH * 100, 2)
            out.rooms.append((i, j, *pr.pct((x0 + x1) / 2, LY / 2, z + ROOM_H * 0.45), width_pct))
            spans.append((x0, x1, room))
            x += w
        if floor.rooms:
            p.append(_manifold(pr, z))
        loops[i] = spans

    # Glass roof over the top floor: a front slope and the gable on the right.
    zt = top
    p.append(
        _poly(
            pr,
            [(-0.4, -0.3, zt), (LX + 0.4, -0.3, zt), (LX + 0.4, LY / 2, zt + ROOF_H), (-0.4, LY / 2, zt + ROOF_H)],
            "rgba(120,180,255,0.07)",
            EDGE,
        )
    )
    p.append(
        _poly(
            pr,
            [(LX + 0.4, -0.3, zt), (LX + 0.4, LY + 0.3, zt), (LX + 0.4, LY / 2, zt + ROOF_H)],
            "rgba(120,180,255,0.05)",
            EDGE,
        )
    )

    # Hot water cylinder and outdoor unit beside the ground floor.
    p.append(_cylinder(pr, TANK_X, 2.6, zg, zg + 2.0, 0.55))
    ux0, ux1 = UNIT_X, UNIT_X + 2.4
    p.append(_box(pr, ux0 - 0.2, 0.6, zg - PLATE, ux1 + 0.2, 3.2, zg, "#1a2740", "#141f33", "#111a2b"))
    p.append(_box(pr, ux0, 0.8, zg, ux1, 2.8, zg + 1.8, "#2a3d61", "#22324f", "#1b2840"))
    p.append(_fan(pr, ux0, ux1, zg + 0.15, zg + 1.65))

    # Where pump values go.
    # Where pump values go: a column above the outdoor unit, the compressor beside it, the boiler on its cylinder.
    out.spots = {
        "outdoor_temp": pr.pct(ux0 + 1.2, 1.8, zg + 5.6),
        "supply_temp": pr.pct(ux0 + 1.2, 1.8, zg + 4.2),
        "return_temp": pr.pct(ux0 + 1.2, 1.8, zg + 2.8),
        "compressor_hz": pr.pct(ux1 + 1.4, 0, zg + 0.7),
        "dhw_top": pr.pct(TANK_X, 2.6, zg + 2.6),
    }
    # Pipes: from the unit to the riser at ground level; up (and down, for a basement) the riser; along every floor.
    hz = zg + 0.18
    out.flows.append(
        ("supply", tuple(pr.pct(*q) for q in [(ux0, 0.9, zg + 0.9), (RISER_S, 0.9, zg + 0.9), (RISER_S, 0.3, hz)]))
    )
    out.flows.append(
        (
            "return",
            tuple(pr.pct(*q) for q in [(RISER_R, 0.3, hz + 0.25), (RISER_R, 1.4, zg + 0.6), (ux0, 1.4, zg + 0.6)]),
        )
    )
    # Up (and down, for a basement) the riser, to the manifold on every floor. From the manifold supply and return
    # run as two mains along the front of the floor plate; every heated room gets a short branch rising into it from
    # below, so each room's own connection is easy to see.
    floor_z = [b + PLATE for b in base]  # top of each plate
    if len(floors) > 1:
        out.flows.append(("supply", (pr.pct(RISER_S, 0.3, hz), pr.pct(RISER_S, 0.3, base[-1] + PLATE * 0.7))))
        out.flows.append(("return", (pr.pct(RISER_R, 0.3, base[-1] + PLATE * 0.3), pr.pct(RISER_R, 0.3, hz + 0.25))))
        if ground > 0:  # a basement: the riser also goes down
            out.flows.append(("supply", (pr.pct(RISER_S, 0.3, hz), pr.pct(RISER_S, 0.3, base[0] + PLATE * 0.7))))
            out.flows.append(("return", (pr.pct(RISER_R, 0.3, base[0] + PLATE * 0.3), pr.pct(RISER_R, 0.3, hz + 0.25))))
    front = -0.34  # just in front of the plate's front face
    for i, fz in enumerate(floor_z):
        spans = loops.get(i, [])
        if not spans:
            continue
        zs, zr = base[i] + PLATE * 0.7, base[i] + PLATE * 0.3  # supply above return in the plate's edge
        heated = [(x0 + x1) / 2 for x0, x1, room in spans if room.heated]
        far = min(heated, default=MANIFOLD_X0) - 0.15
        out.flows.append(
            ("supply", tuple(pr.pct(*q) for q in [(RISER_S, 0.3, zs), (MANIFOLD_X0, front, zs), (far, front, zs)]))
        )
        out.flows.append(
            (
                "return",
                tuple(pr.pct(*q) for q in [(far + 0.3, front, zr), (MANIFOLD_X0, front, zr), (RISER_R, 0.3, zr)]),
            )
        )
        for cx in heated:
            out.flows.append(("supply", (pr.pct(cx - 0.15, front, zs), pr.pct(cx - 0.15, 0.05, fz + 0.75))))
            out.flows.append(("return", (pr.pct(cx + 0.15, 0.05, fz + 0.75), pr.pct(cx + 0.15, front, zr))))
    out.flows.append(("hot_water", (pr.pct(ux0, 2.2, zg + 1.2), pr.pct(TANK_X + 0.55, 2.2, zg + 1.2))))

    out.svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" class="{"" if running else "still"}" '
        'font-family="Source Sans Pro, Helvetica, Arial, sans-serif">'
        "<style>.fan{animation:hzspin 1.2s linear infinite}.still .fan{animation:none}"
        "@keyframes hzspin{to{transform:rotate(360deg)}}</style>" + "".join(p) + "</svg>"
    )
    return out
