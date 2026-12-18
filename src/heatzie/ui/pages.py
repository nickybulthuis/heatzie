"""The menu: pages grouped by topic, separate from app.py so pages can link to each other.

A menu item is a group of one or more views. A group with several views shows a switch at the top; the chosen view
is in the URL (``?weergave=stooklijn``), so links and bookmarks land on it. Each view keeps its own slug: the old
address of a view that is now part of a group (``/stooklijn``) still works and forwards to its group.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import streamlit as st

from heatzie.ui.views import (
    bands,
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

PARAM = "weergave"


@dataclass(frozen=True)
class View:
    slug: str  # also its old address
    title: str
    render: Callable[[], None]


@dataclass(frozen=True)
class Group:
    slug: str
    title: str
    icon: str
    views: tuple[View, ...]


GROUPS: dict[str, tuple[Group, ...]] = {
    "Dagelijks": (
        Group("nu", "Nu", ":material/speed:", (View("nu", "Nu", now.render),)),
        Group(
            "overzicht",
            "Overzicht",
            ":material/insights:",
            (
                View("overzicht", "Recent", overview.render),
                View("per-temperatuur", "Per temperatuur", bands.render),
                View("historie", "Seizoen", history.render),
            ),
        ),
        Group("huis", "Huis", ":material/home:", (View("huis", "Huis", rooms.render),)),
    ),
    "Details": (
        Group(
            "verwarming",
            "Verwarming",
            ":material/thermostat:",
            (
                View("stooklijn", "Stooklijn", heating_curve.render),
                View("graadminuten", "Graadminuten", degree_minutes.render),
                View("aanvoer-retour", "Aanvoer en retour", flow.render),
            ),
        ),
        Group(
            "warmtepomp",
            "Warmtepomp",
            ":material/cycle:",
            (View("compressor", "Compressor", compressor.render), View("ontdooien", "Ontdooien", defrost.render)),
        ),
        Group("boiler", "Boiler", ":material/water_drop:", (View("boiler", "Boiler", hot_water.render),)),
        Group(
            "energie",
            "Energie",
            ":material/bolt:",
            (View("energie", "Energie", energy.render), View("sg-ready", "SG Ready", sg_ready.render)),
        ),
        Group(
            "wijzigingen", "Wijzigingen", ":material/history:", (View("wijzigingen", "Wijzigingen", changes.render),)
        ),
    ),
    "Systeem": (
        Group(
            "instellingen",
            "Instellingen",
            ":material/settings:",
            (View("instellingen", "Verbinding", settings.render), View("registers", "Registers", registers.render)),
        ),
    ),
}

ALL_GROUPS = [g for groups in GROUPS.values() for g in groups]
VIEWS: dict[str, tuple[Group, View]] = {v.slug: (g, v) for g in ALL_GROUPS for v in g.views}


def _render_group(group: Group) -> Callable[[], None]:
    def render() -> None:
        if len(group.views) == 1:
            group.views[0].render()
            return
        slugs = [v.slug for v in group.views]
        titles = {v.slug: v.title for v in group.views}
        key = f"{PARAM}_{group.slug}"
        asked = st.query_params.get(PARAM)
        if asked in slugs:
            st.session_state[key] = asked  # a link or bookmark wins over the last choice
        elif st.session_state.get(key) not in slugs:
            st.session_state[key] = slugs[0]

        def chosen() -> None:
            if st.session_state[key] is None:  # clicking the chosen option again deselects it: keep it
                st.session_state[key] = st.query_params.get(PARAM, slugs[0])
            st.query_params[PARAM] = st.session_state[key]

        st.segmented_control(
            "Weergave", slugs, format_func=titles.get, key=key, on_change=chosen, label_visibility="collapsed"
        )
        st.query_params[PARAM] = st.session_state[key]
        VIEWS[st.session_state[key]][1].render()

    render.__name__ = f"group_{group.slug}"
    return render


def _forward(group: Group, view: View) -> Callable[[], None]:
    def render() -> None:
        st.switch_page(PAGES[group.slug], query_params={PARAM: view.slug})

    render.__name__ = f"forward_{view.slug.replace('-', '_')}"
    return render


START = "nu"
PAGES: dict[str, st.Page] = {
    g.slug: st.Page(_render_group(g), title=g.title, icon=g.icon, url_path=g.slug) for g in ALL_GROUPS
}
# Old addresses of views that now live inside a group with another slug: they forward to the group.
FORWARDS: dict[str, st.Page] = {
    v.slug: st.Page(_forward(g, v), title=v.title, url_path=v.slug)
    for g in ALL_GROUPS
    for v in g.views
    if v.slug != g.slug
}


def _to_start() -> None:
    st.switch_page(PAGES[START])


# Streamlit serves the default page at "/" and leaves its own path unanswered (/nu gave "page not found"). So Nu is an
# ordinary page at /nu, and "/" is a page of its own that only forwards there.
HOME = st.Page(_to_start, title="Nu", url_path="start", default=True)


def menu(has_rooms: bool) -> dict[str, list[st.Page]]:
    """The menu per section: Huis only with room sensors, it is an optional addition to the heat pump."""
    return {
        section: [PAGES[g.slug] for g in groups if has_rooms or g.slug != "huis"] for section, groups in GROUPS.items()
    }


def pages(has_rooms: bool) -> list[st.Page]:
    """Every page Streamlit has to know: the menu plus the forwarding old addresses and "/"."""
    return [p for section in menu(has_rooms).values() for p in section] + list(FORWARDS.values()) + [HOME]


def link(slug: str, label: str, icon: str | None = None) -> None:
    """A link to a view, wherever it lives in the menu."""
    group, view = VIEWS[slug]
    params = {PARAM: view.slug} if len(group.views) > 1 else None
    st.page_link(PAGES[group.slug], label=label, icon=icon, query_params=params)
