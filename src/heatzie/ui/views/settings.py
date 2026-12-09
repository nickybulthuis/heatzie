"""Instellingen: the connection to the heat pump.

Saved to <data dir>/settings.json, which takes precedence over the environment
(.env). The collector notices the change (meta 'settings_saved_at'), reconnects
and probes; this page shows the result. HeatZIE stays read-only towards the pump.
"""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from heatzie.collector.service import NOT_CONFIGURED
from heatzie.config import Settings, clear_ui_settings, save_ui_settings
from heatzie.profiles import ProfileError, available_profiles, load_profiles
from heatzie.ui import common as c

SOURCES = {"pump": "Warmtepomp (Modbus TCP)", "sim": "Simulator (zonder pomp)"}


def render() -> None:
    st.header("Instellingen")
    st.caption(
        "De verbinding met de warmtepomp. HeatZIE leest alleen: er wordt niets naar de pomp geschreven. "
        "Na opslaan verbindt de collector opnieuw en zoekt hij uit welke registers antwoorden."
    )
    s = c.settings()
    status()
    form(s)
    origin(s)


@st.fragment(run_every=2)
def status() -> None:
    meta = c.store().meta()
    saved = st.session_state.get("settings_saved_at")
    probe_at = meta.get("probe_at")
    state = str(meta.get("status") or "")
    if meta.get("settings_error"):
        st.error(f"De nieuwe instellingen zijn niet toegepast: {meta['settings_error']}")
    elif saved and (not isinstance(probe_at, (int, float)) or probe_at < saved) and state != NOT_CONFIGURED:
        if state.startswith("error"):
            connection_error(state)
        else:
            st.info("Verbinden en registers zoeken…", icon=":material/sync:")
    elif state == NOT_CONFIGURED:
        st.warning("Nog geen warmtepomp ingesteld. Vul hieronder het adres in, of kies de simulator.")
    elif state.startswith("error"):
        connection_error(state)
    elif isinstance(probe_at, (int, float)):
        source = "de simulator" if meta.get("source") == "simulator" else "de warmtepomp"
        when = pd.Timestamp(probe_at, unit="s", tz="UTC").tz_convert(c.tz()).strftime("%d-%m %H:%M")
        st.success(
            f"Verbonden met {source}: {meta.get('probe_found', 0)} van {meta.get('probe_total', 0)} registers "
            f"antwoorden (gezocht {when}).",
            icon=":material/check_circle:",
        )
    else:
        st.info("Wachten op de collector…")


def connection_error(state: str) -> None:
    st.error(f"Geen verbinding: {state.removeprefix('error: ')}", icon=":material/error:")
    st.markdown(
        "- Staat Modbus TCP/IP aan op de regelaar? (NIBE S-serie: menu 7.5.9)\n"
        "- Is toegang beperkt tot één IP-adres? Dan moet dat het adres van deze computer zijn (ook menu 7.5.9).\n"
        "- Klopt het IP-adres (NIBE: menu 5.2) en is poort 502 bereikbaar vanaf deze computer?\n"
        "- De collector blijft het opnieuw proberen; je hoeft niets te herstarten."
    )


def form(s: Settings) -> None:
    profiles = available_profiles(s.profile_dir)
    names = dict(profiles)
    with st.form("connection"):
        source = st.radio(
            "Bron",
            list(SOURCES),
            format_func=SOURCES.get,
            index=1 if s.simulate else 0,
            horizontal=True,
        )
        col = st.columns([3, 1, 1])
        host = col[0].text_input(
            "Adres van de regelaar",
            value=s.nibe_host or "",
            placeholder="bijv. 192.168.1.50",
            help="IP-adres of hostnaam van de regelaar op je netwerk (NIBE: menu 5.2). Niet nodig voor de simulator.",
        )
        port = col[1].number_input("Poort", min_value=1, max_value=65535, value=s.nibe_port or 502, step=1)
        unit = col[2].number_input(
            "Unit-id", min_value=1, max_value=247, value=s.nibe_unit_id or 1, step=1, help="Slave-id; NIBE: 1"
        )
        poll = st.slider(
            "Meetinterval (seconden)",
            min_value=10,
            max_value=120,
            value=int(min(max(s.poll_interval, 10), 120)),
            step=5,
            help="NIBE raadt 15-30 seconden aan. Vaker vragen kan de regelaar laten vastlopen.",
        )
        selected = st.multiselect(
            "Profielen (combinatie van regelaar en buitendeel)",
            [ref for ref, _ in profiles],
            default=[p for p in s.profiles if p in names],
            format_func=lambda ref: f"{names.get(ref, ref)}  ({ref})",
            help="In volgorde: latere profielen overschrijven eerdere. Eigen correcties in profiles/user "
            "worden altijd als laatste toegepast.",
        )
        submitted = st.form_submit_button("Opslaan en verbinden", type="primary")
    if submitted:
        save(s, source == "sim", host, int(port), int(unit), poll, selected)


def clean_host(host: str) -> str:
    """Accept what people paste: strip spaces, a scheme and a trailing slash or port-less path."""
    host = host.strip()
    for prefix in ("http://", "https://", "modbus://", "tcp://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix) :]
    return host.split("/")[0].strip()


def save(s: Settings, simulate: bool, host: str, port: int, unit: int, poll: int, profiles: list[str]) -> None:
    host = clean_host(host)
    if not simulate and not host:
        st.error("Vul het adres van de regelaar in, of kies de simulator.")
        return
    if " " in host or (":" in host and host.count(":") == 1):
        st.error("Vul alleen het IP-adres of de hostnaam in; de poort heeft een eigen veld.")
        return
    if not profiles:
        st.error("Kies minstens één profiel.")
        return
    try:
        load_profiles(profiles, s.profile_dir)
    except ProfileError as exc:
        st.error(f"Deze profielen passen niet samen: {exc}")
        return
    save_ui_settings(
        s.data_dir,
        {
            "NIBE_HOST": host,
            "NIBE_PORT": str(port),
            "NIBE_UNIT_ID": str(unit),
            "POLL_INTERVAL": str(poll),
            "HEATZIE_SIMULATE": "true" if simulate else "false",
            "HEATZIE_PROFILES": ",".join(profiles),
        },
    )
    applied()
    st.success("Opgeslagen. De collector verbindt opnieuw; de status hierboven ververst vanzelf.")


def applied() -> None:
    """Tell the collector, and drop the UI's cached settings and profile."""
    now = time.time()
    c.store().set_meta(settings_saved_at=now)
    st.session_state["settings_saved_at"] = now
    c.settings.clear()
    c.profile.clear()


def origin(s: Settings) -> None:
    with st.expander("Waar komen deze instellingen vandaan?"):
        st.markdown(
            "Wat je hier opslaat staat in `settings.json` in de datamap en gaat vóór de waarden uit de omgeving "
            "(`.env` of `docker-compose.yml`). Tijdzone, datamap en bewaartermijnen stel je alleen via de omgeving in."
        )
        if not s.from_ui:
            st.caption("Nu worden alleen waarden uit de omgeving gebruikt.")
            return
        st.caption("Opgeslagen via deze pagina: " + ", ".join(f"`{k}`" for k in s.from_ui))
        if st.button("Terug naar de waarden uit de omgeving"):
            clear_ui_settings(s.data_dir)
            applied()
            st.rerun()
