"""Page definitions, separate from app.py so pages can link to each other."""

from __future__ import annotations

import streamlit as st

from heatzie.ui.views import (
    changes,
    compressor,
    defrost,
    degree_minutes,
    energy,
    flow,
    heating_curve,
    history,
    hot_water,
    now,
    overview,
    registers,
    rooms,
    settings,
    sg_ready,
)

NOW = st.Page(now.render, title="Nu", icon=":material/speed:", default=True)
SETTINGS = st.Page(settings.render, title="Instellingen", icon=":material/settings:", url_path="instellingen")

CURVE = st.Page(heating_curve.render, title="Stooklijn", icon=":material/show_chart:", url_path="stooklijn")
CHANGES = st.Page(changes.render, title="Wijzigingen", icon=":material/history:", url_path="wijzigingen")
HOUSE = st.Page(rooms.render, title="Huis", icon=":material/home:", url_path="huis")

PAGES = [
    NOW,
    st.Page(overview.render, title="Overzicht", icon=":material/insights:", url_path="overzicht"),
    HOUSE,
    st.Page(degree_minutes.render, title="Graadminuten", icon=":material/thermostat:", url_path="graadminuten"),
    st.Page(compressor.render, title="Compressor", icon=":material/cycle:", url_path="compressor"),
    CURVE,
    st.Page(flow.render, title="Aanvoer en retour", icon=":material/swap_vert:", url_path="aanvoer-retour"),
    st.Page(hot_water.render, title="Boiler", icon=":material/water_drop:", url_path="boiler"),
    st.Page(defrost.render, title="Ontdooien", icon=":material/ac_unit:", url_path="ontdooien"),
    st.Page(sg_ready.render, title="SG Ready", icon=":material/electric_meter:", url_path="sg-ready"),
    st.Page(energy.render, title="Energie", icon=":material/bolt:", url_path="energie"),
    CHANGES,
    st.Page(history.render, title="Historie", icon=":material/calendar_month:", url_path="historie"),
    st.Page(registers.render, title="Registers", icon=":material/list_alt:", url_path="registers"),
    SETTINGS,
]


BY_PATH = {p.url_path: p for p in PAGES}


def pages(has_rooms: bool) -> list:
    """The pages in the menu: Huis only with room sensors, it is an optional addition to the heat pump."""
    return [p for p in PAGES if has_rooms or p is not HOUSE]
