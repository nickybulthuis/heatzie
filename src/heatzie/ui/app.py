"""Streamlit entry point. Only renders: the collector writes the database separately."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from heatzie import version
from heatzie.ui import common as c
from heatzie.ui.pages import menu, pages

ASSETS = Path(__file__).parent / "assets"

st.set_page_config(
    page_title="HeatZIE", page_icon=str(ASSETS / "icon.svg"), layout="wide", initial_sidebar_state="expanded"
)
st.logo(str(ASSETS / "logo.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))

has_rooms = any(r.role == "room_temp" for r in c.profile().registers)
# Streamlit's own menu cannot leave the forwarding old addresses out, so the menu is drawn here.
page = st.navigation(pages(has_rooms), position="hidden")
with st.sidebar:
    for section, items in menu(has_rooms).items():
        st.caption(section)
        for item in items:
            st.page_link(item, width="stretch")
    st.caption(f"HeatZIE {version()}")
page.run()
