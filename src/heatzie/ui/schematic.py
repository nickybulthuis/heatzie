"""Schematic view of the installation with live values (SVG process diagram).

Outdoor unit: the refrigerant circuit (compressor -> condenser -> expansion
valve -> evaporator) with the condenser heating the water. Indoor: additional
heater, three-way valve, heating system, boiler and circulation pump. Flow is
animated along active pipes; inactive branches fade. During a defrost the
refrigerant circuit runs in reverse. Only roles are used, so the drawing works
for any pump that supplies them; missing values show "–".
"""

from __future__ import annotations

from html import escape
from typing import Protocol

PRIO_HW, PRIO_HEAT = 20, 30

# Defrost is violet so it never looks like the blue return; the whole UI uses this colour for defrosting.
SUPPLY, RETURN, REFRIG, DEFROST = "#e03131", "#1c7ed6", "#2f9e44", "#9c36b5"
IDLE, INK, MUTED, LINE = "#dee2e6", "#212529", "#868e96", "#adb5bd"
SANS = "Source Sans Pro, Helvetica, Arial, sans-serif"
MONO = "JetBrains Mono, Menlo, Consolas, monospace"


class Source(Protocol):
    def has(self, *roles: str) -> bool: ...
    def value(self, role: str) -> float | None: ...
    def text(self, role: str, unit: bool = True) -> str: ...
    def code(self, role: str) -> str | None: ...
    def sensor(self, role: str, code: str) -> tuple[str, str] | None: ...


def pump_role(data: Source) -> str:
    """The pump that moves water through the heat pump: its charge pump (GP12 on a NIBE split) when the profile
    has one, else the circulation pump of the controller."""
    return "charge_pump_speed" if data.has("charge_pump_speed") else "pump_speed"


def _t(
    x: float,
    y: float,
    text: str,
    size: float = 12,
    color: str = INK,
    weight: str = "normal",
    anchor: str = "middle",
    family: str = SANS,
    spacing: float = 0,
) -> str:
    ls = f' letter-spacing="{spacing}"' if spacing else ""
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" '
        f'text-anchor="{anchor}" font-family="{family}"{ls}>{escape(text)}</text>'
    )


def _ann(data: Source, role: str, x: float, y: float, name: str, anchor: str = "middle") -> str:
    """Annotation: sensor code and name in grey, the value below it in mono."""
    present = data.has(role)
    code = (data.code(role) or "").rsplit("-", 1)[-1]  # EB101-BT14 -> BT14; the frame names the unit
    head = f"{code} {name}".strip()
    value = data.text(role) if present else "–"
    return _t(x, y, head, 11, MUTED, anchor=anchor) + _t(
        x, y + 16, value, 13.5, INK if present else MUTED, "bold", anchor, MONO
    )


def _ann_at(data: Source, role: str, code: str, x: float, y: float, name: str) -> str:
    """Annotation for one sensor by its code, for a role several sensors at different places share."""
    found = data.sensor(role, code)
    value = found[1] if found else "–"
    return _t(x, y, f"{code} {name}", 11, MUTED) + _t(
        x, y + 16, value, 13.5, INK if found else MUTED, "bold", "middle", MONO
    )


def _pipe(d: str, color: str, active: bool, width: float = 4, reverse: bool = False) -> str:
    if not active:
        return (
            f'<path d="{d}" fill="none" stroke="{IDLE}" stroke-width="{width}" stroke-linecap="round" '
            f'stroke-linejoin="round"/>'
        )
    cls = "flow rev" if reverse else "flow"
    return (
        f'<path d="{d}" fill="none" stroke="{color}" stroke-opacity="0.25" stroke-width="{width}" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" '
        f'stroke-linejoin="round" class="{cls}"/>'
    )


def _dot(x: float, y: float, color: str) -> str:
    return f'<circle cx="{x}" cy="{y}" r="4.5" fill="{color}" stroke="#fff" stroke-width="1.5"/>'


def schematic_svg(data: Source) -> str:
    hz = data.value("compressor_hz") or 0.0
    running = hz > 0
    prio = data.value("priority")
    defrosting = bool(data.value("defrosting"))
    aux = data.value("aux_heater") or 0
    aux_on = aux > 0
    water_pump = pump_role(data)  # the pump on the return to the outdoor unit
    pump = data.value(water_pump)
    pump_on = running or aux_on or (pump is not None and pump > 0)
    # The three-way valve (QN10 on a NIBE) sends the water to the boiler or the heating. Read its position when
    # the pump reports it (assumed: 0 = heating, its rest position; anything else = hot water); otherwise derive
    # it from the priority. Without hot water it rests towards the heating, so a running pump moves the water
    # through the heating loop even when the priority is "off" (circulation, not heating).
    valve = data.value("dhw_valve")
    valve_hw = prio == PRIO_HW if valve is None else valve > 0
    flowing = pump_on or prio in (PRIO_HW, PRIO_HEAT)
    to_hw = valve_hw and flowing
    to_heat = not valve_hw and flowing
    heating = not valve_hw and (prio == PRIO_HEAT or (pump_on and prio is None))
    water = pump_on or to_hw or to_heat
    refrig = DEFROST if defrosting else REFRIG

    p: list[str] = [
        "<defs>"
        '<linearGradient id="cond" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#ffc9c9"/><stop offset="1" stop-color="#a5d8ff"/></linearGradient>'
        '<linearGradient id="evap" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#e7f5ff"/><stop offset="1" stop-color="#d0ebff"/></linearGradient>'
        '<linearGradient id="tank" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#ffe3e3"/><stop offset="1" stop-color="#e7f5ff"/></linearGradient>'
        "</defs>"
        "<style>"
        ".flow{stroke-dasharray:9 9;animation:hzflow 1s linear infinite}"
        ".rev{animation-direction:reverse}"
        "@keyframes hzflow{to{stroke-dashoffset:-18}}"
        ".fan{transform-origin:62px 220px;animation:hzspin 1.4s linear infinite}"
        "@keyframes hzspin{to{transform:rotate(360deg)}}"
        "</style>",
    ]

    # Frames.
    p.append(
        f'<rect x="12" y="38" width="446" height="392" rx="14" fill="none" stroke="{LINE}" stroke-dasharray="5 5"/>'
    )
    unit = (data.code("compressor_hz") or "").split("-")[0]
    p.append(_t(235, 26, f"BUITENDEEL{' · ' + unit if unit else ''}", 11, MUTED, spacing=2))
    p.append(
        f'<rect x="478" y="38" width="510" height="392" rx="14" fill="none" stroke="{LINE}" stroke-dasharray="5 5"/>'
    )
    p.append(_t(733, 26, "BINNEN", 11, MUTED, spacing=2))

    # --- Refrigerant circuit -------------------------------------------------
    p.append(_pipe("M274 110 H355", refrig, running, 3, defrosting))  # hot gas
    p.append(_pipe("M355 330 H145", refrig, running, 3, defrosting))  # liquid
    p.append(_pipe("M145 110 H226", refrig, running, 3, defrosting))  # suction

    # Fan and evaporator.
    p.append(f'<circle cx="62" cy="220" r="38" fill="#fff" stroke="{LINE}" stroke-width="2"/>')
    blades = "".join(
        f'<path d="M62 220 C 52 205, 56 188, 62 184 C 68 188, 72 205, 62 220 Z" fill="#495057" '
        f'transform="rotate({a} 62 220)"/>'
        for a in (0, 120, 240)
    )
    spin = running and not defrosting
    p.append(f'<g class="fan"{"" if spin else ' style="animation:none"'}>{blades}</g>')
    p.append('<circle cx="62" cy="220" r="5" fill="#fff" stroke="#495057" stroke-width="2"/>')
    p.append(_ann(data, "outdoor_unit_outdoor_temp", 62, 285, "buiten"))
    p.append(f'<rect x="115" y="85" width="30" height="270" rx="6" fill="url(#evap)" stroke="{LINE}"/>')
    for y in range(100, 350, 14):
        p.append(f'<line x1="119" y1="{y}" x2="141" y2="{y}" stroke="#a5d8ff" stroke-width="1"/>')
    p.append(_t(130, 74, "Verdamper", 12.5, INK, "bold"))
    p.append(_ann(data, "evaporator_temp", 130, 376, "verdamper"))

    # Compressor.
    cc = refrig if running else LINE
    p.append(f'<circle cx="250" cy="110" r="24" fill="#fff" stroke="{cc}" stroke-width="3"/>')
    p.append(f'<path d="M232 96 L268 103 M232 124 L268 117" stroke="{cc}" stroke-width="2.5" stroke-linecap="round"/>')
    p.append(_t(250, 74, "Compressor", 12.5, INK, "bold"))
    hz_text = f"{hz:.0f} Hz" if data.has("compressor_hz") else "–"
    p.append(_t(250, 155, hz_text, 15, INK if running else MUTED, "bold", family=MONO))
    if data.has("compressor_current"):
        p.append(_t(250, 172, data.text("compressor_current"), 11.5, INK if running else MUTED, family=MONO))
    p.append(_ann(data, "suction_gas_temp", 186, 128, "zuiggas"))
    p.append(_ann(data, "discharge_temp", 314, 128, "persgas"))

    # Expansion valve on the liquid line.
    p.append(
        f'<path d="M238 320 L262 340 L262 320 L238 340 Z" fill="#fff" stroke="{cc}" stroke-width="2.5" '
        f'stroke-linejoin="round"/>'
    )
    p.append(_t(250, 312, "expansieventiel", 10, MUTED))
    p.append(_ann(data, "liquid_line_temp", 305, 350, "vloeistof"))

    # Condenser: refrigerant on the left, water on the right.
    p.append(f'<rect x="355" y="85" width="30" height="270" rx="6" fill="url(#cond)" stroke="{LINE}"/>')
    p.append(_t(370, 74, "Condensor", 12.5, INK, "bold"))
    # Connection dots after the evaporator and condenser, so they sit on top of them.
    for x, y in ((145, 110), (145, 330), (355, 110), (355, 330)):
        p.append(_dot(x, y, refrig if running else IDLE))

    if defrosting:
        p.append(f'<rect x="135" y="394" width="200" height="26" rx="13" fill="{DEFROST}"/>')
        p.append(_t(235, 411, "ONTDOOIEN · kringloop omgekeerd", 11.5, "#fff", "bold"))
    elif data.value("time_to_defrost") is not None:  # not "over –" when the register gives nothing
        p.append(_t(235, 412, f"volgende ontdooiing over {data.text('time_to_defrost')}", 10.5, MUTED))

    # --- Water side ----------------------------------------------------------
    p.append(_pipe("M385 110 H686", SUPPLY, water))  # supply to the valve
    p.append(_pipe("M500 390 H470 V330 H385", RETURN, water))  # return into the condenser
    p.append(_dot(385, 110, SUPPLY if water else IDLE))
    p.append(_dot(385, 330, RETURN if water else IDLE))
    p.append(_ann(data, "condenser_temp", 425, 84, "uit"))
    p.append(_ann(data, "outdoor_unit_return_temp", 425, 304, "in"))

    # Additional heater (ELK) on the supply.
    ac = SUPPLY if aux_on else LINE
    p.append(
        f'<rect x="514" y="85" width="60" height="50" rx="8" fill="{"#fff5f5" if aux_on else "#fff"}" '
        f'stroke="{ac}" stroke-width="2"/>'
    )
    p.append(
        f'<path d="M522 110 l5 -12 l8 24 l8 -24 l8 24 l8 -24 l5 12" fill="none" stroke="{ac}" stroke-width="2" '
        f'stroke-linejoin="round"/>'
    )
    p.append(_t(544, 74, "Bijverwarming", 12.5, INK, "bold"))
    aux_text = (
        "–" if not data.has("aux_heater") else ("uit" if not aux_on else f"{int(aux)} trap{'pen' if aux > 1 else ''}")
    )
    p.append(_t(544, 152, aux_text, 12, SUPPLY if aux_on else MUTED, "bold", family=MONO))
    if aux_on and defrosting:
        # The ELK keeps the house warm while the defrost takes heat from the water.
        p.append(_t(544, 168, "tijdens ontdooien", 10.5, DEFROST, "bold"))
    # Supply sensors: BT63 right after the additional heater, BT25 after the three-way valve towards the
    # heating. Both provide supply_temp; a pump with neither code gets its supply sensor after the heater.
    if data.sensor("supply_temp", "BT63") or data.sensor("supply_temp", "BT25"):
        p.append(_ann_at(data, "supply_temp", "BT63", 628, 74, "na ELK"))
        p.append(_ann_at(data, "supply_temp", "BT25", 760, 74, "aanvoer"))
    else:
        p.append(_ann(data, "supply_temp", 628, 74, "aanvoer"))

    # Heating system.
    p.append(_pipe("M714 110 H800", SUPPLY, to_heat))
    # Supply in on the left, return out on the right side, then down along the frame to the return line.
    p.append(_pipe("M950 165 H968 V390 H700", RETURN, to_heat))
    p.append(f'<g opacity="{"1" if to_heat or prio is None else "0.45"}">')
    p.append(f'<rect x="800" y="85" width="150" height="98" rx="8" fill="#fff" stroke="{LINE}" stroke-width="2"/>')
    for i in range(9):
        x = 812 + i * 15
        p.append(
            f'<rect x="{x}" y="95" width="9" height="78" rx="4" fill="{"#ffc9c9" if heating else "#f1f3f5"}" '
            f'stroke="{"#ff8787" if heating else LINE}"/>'
        )
    p.append(_t(875, 74, "Verwarming", 12.5, INK, "bold"))
    p.append("</g>")
    p.append(_dot(800, 110, SUPPLY if to_heat else IDLE))
    p.append(_dot(950, 165, RETURN if to_heat else IDLE))
    p.append(_ann(data, "outdoor_temp", 820, 212, "buiten"))
    p.append(_ann(data, "supply_target", 903, 212, "berekend"))
    p.append(_ann(data, "room_temp", 820, 256, "kamer"))
    p.append(_ann(data, "degree_minutes", 903, 256, "graadmin."))

    # Boiler with coil.
    p.append(_pipe("M700 124 V205", SUPPLY, to_hw))
    p.append(_pipe("M700 345 V390", RETURN, to_hw))
    p.append(f'<g opacity="{"1" if to_hw or prio is None else "0.45"}">')
    p.append(
        f'<rect x="652" y="180" width="96" height="175" rx="34" fill="url(#tank)" stroke="{LINE}" stroke-width="2"/>'
    )
    coil = "M700 205 " + " ".join(f"L{682 if i % 2 == 0 else 718} {214 + i * 14}" for i in range(9)) + " L700 345"
    p.append(
        f'<path d="{coil}" fill="none" stroke="{SUPPLY if to_hw else LINE}" stroke-width="2.5" '
        f'stroke-linejoin="round"/>'
    )
    p.append("</g>")
    p.append(_dot(700, 180, SUPPLY if to_hw else IDLE))
    p.append(_dot(700, 355, RETURN if to_hw else IDLE))
    p.append(_t(640, 200, "Boiler", 12.5, INK, "bold", "end"))
    p.append(_ann(data, "dhw_top", 640, 225, "boven", "end"))
    p.append(_ann(data, "dhw_charge", 640, 270, "laad", "end"))
    p.append(_ann(data, "dhw_mode", 640, 315, "stand", "end"))

    # Three-way valve: left in, right to heating, down to the boiler. Drawn after its pipes, so they end at it.
    def port(path: str, on: bool) -> str:
        fill = INK if on else "#fff"
        return f'<path d="{path}" fill="{fill}" stroke="{INK}" stroke-width="1.8" stroke-linejoin="round"/>'

    p.append(port("M700 110 L686 102 L686 118 Z", water))
    p.append(port("M700 110 L714 102 L714 118 Z", to_heat))
    p.append(port("M700 110 L692 124 L708 124 Z", to_hw))
    p.append(_t(700, 92, "3-wegklep", 10.5, MUTED))
    # The valve's code under it, right of the pipe to the boiler: above it there is no room between BT63 and BT25.
    valve_code = (data.code("dhw_valve") or "").rsplit("-", 1)[-1] if data.has("dhw_valve") else ""
    if valve_code:
        p.append(_t(710, 142, valve_code, 10.5, MUTED, anchor="start"))

    # Return to the outdoor unit with the circulation pump.
    p.append(_pipe("M700 390 H500", RETURN, water))
    p.append(_dot(700, 390, RETURN if water else IDLE))
    pc = RETURN if pump_on else LINE
    p.append(f'<circle cx="600" cy="390" r="15" fill="#fff" stroke="{pc}" stroke-width="2.5"/>')
    p.append(
        f'<path d="M608 381 L590 390 L608 399" fill="none" stroke="{pc}" stroke-width="2.5" stroke-linejoin="round"/>'
    )
    pump_code = (data.code(water_pump) or "").rsplit("-", 1)[-1]
    pump_text = data.text(water_pump) if data.has(water_pump) else ("aan" if pump_on else "uit")
    p.append(_t(600, 422, f"{pump_code or 'pomp'} {pump_text}", 11.5, INK if pump_on else MUTED, "bold", family=MONO))
    # Return from the heating, before the boiler return joins it (BT71 on a NIBE SMO).
    p.append(_ann(data, "return_temp", 835, 360, "retour"))

    # Status line.
    status = [("Prioriteit", "priority"), ("SG Ready", "sg_ready_state"), ("Elektrisch", "electric_power")]
    parts = [f"{name}: {data.text(role)}" for name, role in status if data.has(role)]
    if parts:
        p.append(_t(500, 458, "   ·   ".join(parts), 12, MUTED))

    body = "".join(p)
    return (
        f'<svg viewBox="0 0 1000 470" xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="Schema van de installatie">{body}</svg>'
    )


# What each sensor in the drawing is, in plain Dutch, in drawing order. A code picks one sensor of a role
# several sensors share; None means whichever register provides the role.
SENSORS: list[tuple[str, str | None, str]] = [
    ("outdoor_unit_outdoor_temp", None, "Buitenlucht bij het buitendeel"),
    ("evaporator_temp", None, "Verdamper: hier neemt het koudemiddel warmte op uit de buitenlucht"),
    ("suction_gas_temp", None, "Zuiggas: koudemiddel op weg naar de compressor"),
    ("discharge_temp", None, "Persgas: heet koudemiddel direct na de compressor"),
    ("liquid_line_temp", None, "Vloeistofleiding: koudemiddel na de condensor"),
    ("condenser_temp", None, "Water uit de condensor (warmtepomp-aanvoer)"),
    ("outdoor_unit_return_temp", None, "Retourwater het buitendeel in"),
    ("supply_temp", "BT63", "Aanvoer na de bijverwarming, vóór de 3-wegklep"),
    ("supply_temp", "BT25", "Aanvoer naar de verwarming, na de 3-wegklep"),
    ("return_temp", None, "Retour uit de verwarming, vóór de boilerretour"),
    ("dhw_top", None, "Boiler boven: het warme water dat je tapt"),
    ("dhw_charge", None, "Boiler laadvoeler: bepaalt start en stop van warm water"),
    ("dhw_valve", None, "3-wegklep: stuurt het water naar de verwarming of de boiler"),
    ("outdoor_temp", None, "Buitenvoeler aan de gevel, stuurt de stooklijn"),
    ("supply_target", None, "Aanvoertemperatuur die de regelaar wil (stooklijn)"),
    ("room_temp", None, "Kamertemperatuur"),
    ("charge_pump_speed", None, "Laadpomp: pompt het water door het buitendeel, toerental in %"),
    ("pump_speed", None, "Circulatiepomp, toerental in %"),
]

LEGEND = [
    (SUPPLY, "solid", "Aanvoer (warm water)"),
    (RETURN, "solid", "Retour"),
    (REFRIG, "solid", "Koudemiddel"),
    (DEFROST, "solid", "Ontdooien"),
    (IDLE, "solid", "Niet actief"),
]


def legend_html(data: Source) -> str:
    """Colour legend and the list of sensors in the drawing, as HTML for next to the image."""

    def swatch(color: str) -> str:
        return (
            f'<span style="display:inline-block;width:26px;height:0;border-top:4px dashed {color};'
            f'vertical-align:middle;margin-right:8px"></span>'
        )

    rows = "".join(f'<div style="margin:3px 0;break-inside:avoid">{swatch(c)}{escape(t)}</div>' for c, _, t in LEGEND)
    sensors = []
    drawn_pump = pump_role(data)
    for role, short, text in SENSORS:
        if role in ("charge_pump_speed", "pump_speed") and role != drawn_pump:
            continue  # only the pump in the drawing
        if short is not None:
            found = data.sensor(role, short)
            code = found[0] if found else None
        else:
            code = data.code(role) if data.has(role) else None
        if not code:
            continue
        sensors.append(
            '<div style="margin:5px 0;line-height:1.25;break-inside:avoid">'
            f'<span style="font-family:{MONO};font-weight:600;'
            f'color:{INK}">{escape(code)}</span><br><span style="color:{MUTED}">{escape(text)}</span></div>'
        )
    sensor_block = (
        '<div style="margin-top:14px;font-weight:600;color:' + INK + '">Sensoren</div>' + "".join(sensors)
        if sensors
        else ""
    )
    # Two columns when there is room (CSS columns fall back to one on a narrow screen). The text grows a little
    # on wide screens, with the drawing beside it, from 12.5 px up to 15 px.
    return (
        f'<div style="font-family:{SANS};font-size:clamp(12.5px, 0.8vw, 15px);color:{INK};'
        'columns:2 185px;column-gap:20px">'
        f'<div style="font-weight:600;margin-bottom:4px">Legenda</div>{rows}{sensor_block}</div>'
    )
