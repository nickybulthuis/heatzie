"""Nu: what the heat pump is doing right now, plus the last six hours."""

from __future__ import annotations

import base64
import time

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.analysis import thin
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro
from heatzie.ui.schematic import legend_html, schematic_svg
from heatzie.ui.views import energy

ROLES_USED = (
    "priority",
    "compressor_hz",
    "alarm",
    "outdoor_temp",
    "supply_temp",
    "supply_target",
    "return_temp",
    "dhw_top",
    "degree_minutes",
    "aux_heater",
    "sg_ready_state",
    "electric_power",
)


def render() -> None:
    st.header("Nu")
    intro(
        "Wat de warmtepomp op dit moment doet: verwarmen, warm water maken of stilstaan, met de belangrijkste "
        "temperaturen. Kijk hier als je wilt weten of alles normaal loopt; houd de muis op een (?) voor uitleg."
    )
    live()


@st.fragment(run_every=c.refresh_s())
def live() -> None:
    if not c.collector_status():
        return
    data = c.Data.load()

    for role in ("alarm", "alarm_outdoor_unit"):
        value = data.value(role)
        if value:
            st.error(f"{c.ROLES[role]}: {int(value)}. Zie het display van de pomp voor de omschrijving.")

    st.subheader(status_line(data))

    col = st.columns(4)
    supply, target, ret = data.value("supply_temp"), data.value("supply_target"), data.value("return_temp")
    col[0].metric(data.label("outdoor_temp", "Buiten"), data.text("outdoor_temp"), help=HELP["outdoor_temp"])
    col[1].metric(
        data.label("supply_temp", "Aanvoer"),
        data.text("supply_temp"),
        delta=None
        if supply is None or target is None
        else f"{c.nl(supply - target, sign=True)} °C t.o.v. doel {c.nl(target)} °C",
        delta_color="off",
        delta_arrow="off",
        help=HELP["supply_temp"] + " Daaronder het verschil met de berekende aanvoer, het doel volgens de stooklijn.",
    )
    col[2].metric(
        data.label("return_temp", "Retour"),
        data.text("return_temp"),
        delta=None if supply is None or ret is None else f"ΔT {c.nl(supply - ret)} °C",
        delta_color="off",
        delta_arrow="off",
        help=HELP["return_temp"],
    )
    col[3].metric(data.label("dhw_top", "Boiler boven"), data.text("dhw_top"), help=HELP["dhw_top"])

    col = st.columns(4)
    col[0].metric("Graadminuten", data.text("degree_minutes"), help=HELP["degree_minutes"])
    col[1].metric(data.label("compressor_hz", "Compressor"), data.text("compressor_hz"), help=HELP["compressor_hz"])
    aux = data.value("aux_heater")
    col[2].metric(
        "Bijverwarming",
        "–" if aux is None else ("uit" if aux == 0 else f"{int(aux)} trap(pen)"),
        help=HELP["aux_heater"],
    )
    power_role = "meter_power" if data.has("meter_power") else "electric_power"
    label = "Elektrisch vermogen (kWh-meter)" if power_role == "meter_power" else "Elektrisch vermogen"
    cop_text, cop_help = estimated_cop(data)
    col[3].metric(
        label,
        data.text(power_role),
        delta=cop_text,
        delta_color="off",
        delta_arrow="off",
        help=HELP[power_role] + cop_help,
    )

    # As an <img>: st.html strips inline SVG. Drawing and legend share the page width (about 5 : 2) and both
    # grow with it, without a maximum; the legend wraps below the drawing when the page is too narrow for both.
    svg = base64.b64encode(schematic_svg(data).encode()).decode()
    st.html(
        '<div style="display:flex;flex-wrap:wrap;align-items:flex-start;gap:20px 28px">'
        f'<img src="data:image/svg+xml;base64,{svg}" alt="Schema van de installatie" '
        'style="flex:5 1 520px;min-width:0;height:auto">'
        f'<div style="flex:2 1 300px;min-width:0">{legend_html(data)}</div>'
        "</div>"
    )

    since = int(time.time() - 6 * 3600)
    df = thin(data.series(["supply_temp", "supply_target", "return_temp", "outdoor_temp", "compressor_hz"], since))
    if not df.empty:
        fig = chart(df, data)
        if data.has("defrosting"):
            start = df.index[0]
            iv = a.intervals_from_changes(data.changes("defrosting", since), start, df.index[-1])
            c.shade(fig, a.where(iv, lambda v: v >= 1), c.COLORS["defrost"], "ontdooien", opacity=0.25, row=1, col=1)
        c.mark(fig, data.marks(since))
        c.show(fig)
        st.caption(
            "Boven: aanvoer, berekende aanvoer (het doel uit de stooklijn), retour en buiten. Onder: het toerental van "
            "de compressor. Gekleurde vlakken zijn ontdooiingen, stippellijnen wijzigingen of notities."
        )
    c.missing_note(data, *ROLES_USED)


def estimated_cop(data: c.Data) -> tuple[str | None, str]:
    """Line under the power ('COP-schatting 2,8 · dag 2,4') and its help, when the pump keeps an energy log."""
    hour = energy.last_hour(data)
    if hour is None:
        return None, ""
    hour_cop = energy.cop(*hour, energy.MIN_HOUR_KWH)
    day = energy.today_cop(data)
    parts = [f"COP-schatting {'–' if hour_cop is None else c.nl(hour_cop, 1)}"]
    if day is not None:
        parts.append(f"dag {c.nl(day, 1)}")
    help_text = (
        "\n\n**Geschatte COP**: " + HELP["estimated_cop"] + " Het eerste getal is het laatste hele uur (leeg als de "
        f"pomp toen minder dan {c.nl(energy.MIN_HOUR_KWH, 1)} kWh gebruikte), het tweede (dag) vandaag tot nu."
    )
    return " · ".join(parts), help_text


def status_line(data: c.Data) -> str:
    parts = []
    priority = data.reg("priority")
    if priority is not None and data.value("priority") is not None:
        parts.append(c.fmt(data.value("priority"), priority))
    hz = data.value("compressor_hz")
    if hz is not None:
        parts.append(f"compressor {hz:.0f} Hz" if hz > 0 else "compressor uit")
    if data.value("defrosting"):
        parts.append("ontdooien")
    aux = data.value("aux_heater")
    if aux:
        parts.append("bijverwarming aan")
    sg = data.value("sg_ready_state")
    if sg is not None:
        parts.append(f"SG Ready: {data.text('sg_ready_state')}")
    if data.value("external_blocking"):
        parts.append("extern geblokkeerd")
    if data.value("aux_blocked") or data.value("aux_step_blocking"):
        parts.append("bijverwarming geblokkeerd")
    if data.value("dhw_more"):
        parts.append("meer warm water")
    return " · ".join(parts) or "Status onbekend"


def chart(df, data: c.Data) -> go.Figure:
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.72, 0.28], vertical_spacing=0.04)
    lines = [
        ("supply_temp", "Aanvoer", c.COLORS["supply"], None),
        ("supply_target", "Berekende aanvoer", c.COLORS["target"], "dash"),
        ("return_temp", "Retour", c.COLORS["return"], None),
        ("outdoor_temp", "Buiten", c.COLORS["outdoor"], None),
    ]
    for role, name, color, dash in lines:
        if role in df:
            fig.add_trace(
                go.Scatter(
                    x=df.index, y=df[role], name=data.label(role, name), line=dict(color=color, dash=dash, width=2)
                ),
                1,
                1,
            )
    if "compressor_hz" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["compressor_hz"],
                name="Compressor (Hz)",
                line=dict(color=c.COLORS["hz"], shape="hv"),
                fill="tozeroy",
            ),
            2,
            1,
        )
    fig.update_yaxes(title_text="°C", row=1, col=1)
    fig.update_yaxes(title_text="Hz", row=2, col=1, rangemode="tozero")
    return c.layout(fig, height=460, title="Laatste 6 uur")
