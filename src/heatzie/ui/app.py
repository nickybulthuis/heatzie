"""Streamlit entry point. Only renders: the collector writes the database separately."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from heatzie import version
from heatzie.ui.pages import PAGES

ASSETS = Path(__file__).parent / "assets"

st.set_page_config(
    page_title="HeatZIE", page_icon=str(ASSETS / "icon.svg"), layout="wide", initial_sidebar_state="expanded"
)
st.logo(str(ASSETS / "logo.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))

page = st.navigation(PAGES, position="sidebar")
st.sidebar.caption(f"HeatZIE {version()}")
page.run()
