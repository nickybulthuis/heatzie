"""Instellingen: the connection to the heat pump, and room sensors from Zigbee2MQTT.

Saved to <data dir>/settings.json, which takes precedence over the environment
(.env). The collector notices the change (meta 'settings_saved_at'), reconnects
and probes; this page shows the result. HeatZIE stays read-only towards the pump.
"""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from heatzie.collector.service import NOT_CONFIGURED
from heatzie.config import Settings, clear_ui_settings, update_ui_settings
from heatzie.plan import (
    FLOW_KINDS,
    Flow,
    Marker,
    Plan,
    PlanError,
    load_plan,
    parse_points,
    remove_image,
    save_image,
    save_markers,
)
from heatzie.profiles import ProfileError, available_profiles, load_profiles
from heatzie.profiles.export import write_override
from heatzie.profiles.rooms import HUMIDITY, TEMPERATURE, RoomSensor, current_sensors, rooms_path, rooms_yaml
from heatzie.ui import common as c
from heatzie.ui.plan import effective, house_html, targets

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
    st.divider()
    st.subheader("Kamersensoren (Zigbee2MQTT)")
    st.caption(
        "Optioneel: temperatuur en luchtvochtigheid per kamer uit Zigbee2MQTT. HeatZIE luistert alleen mee op de "
        "broker en stuurt niets. De sensoren verschijnen op de pagina Huis."
    )
    mqtt_form(s)
    sensor_picker(s)
    st.divider()
    st.subheader("Plaat van het huis")
    st.caption(
        "De pagina Huis toont een plaat van het huis met de sensoren erop. Zonder eigen afbeelding is dat een "
        "ingebouwd 3D-huis waarop HeatZIE de sensoren zelf neerzet. Een eigen afbeelding kan ook: een 3D-render, "
        "doorsnede, plattegrond of foto. Zet elke sensor neer met een positie in procenten van de breedte (X) en "
        "hoogte (Y), 0, 0 is linksboven; dat kan een sensor van de warmtepomp zijn of een Zigbee2MQTT-sensor."
    )
    plan_editor(s)
    st.divider()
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
    update_ui_settings(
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


def mqtt_form(s: Settings) -> None:
    with st.form("mqtt"):
        col = st.columns([3, 1, 2])
        host = col[0].text_input(
            "Adres van de MQTT-broker",
            value=s.mqtt_host or "",
            placeholder="bijv. 192.168.1.20 (leeg: geen kamersensoren)",
            help="De broker waar Zigbee2MQTT naartoe publiceert, bijvoorbeeld Mosquitto.",
        )
        port = col[1].number_input("Poort", min_value=1, max_value=65535, value=s.mqtt_port, step=1, key="mqtt_port")
        base = col[2].text_input(
            "Basistopic", value=s.mqtt_base_topic, help="mqtt.base_topic in Zigbee2MQTT; standaard zigbee2mqtt"
        )
        col = st.columns(2)
        user = col[0].text_input("Gebruiker", value=s.mqtt_user or "", help="Leeg als de broker geen login vraagt")
        password = col[1].text_input(
            "Wachtwoord",
            value=s.mqtt_password or "",
            type="password",
            help="Wordt opgeslagen in settings.json in de datamap, niet in git.",
        )
        submitted = st.form_submit_button("Opslaan en verbinden", key="mqtt_save")
    if submitted:
        host = clean_host(host)
        if " " in host or host.count(":") == 1:
            st.error("Vul alleen het IP-adres of de hostnaam van de broker in; de poort heeft een eigen veld.")
            return
        update_ui_settings(
            s.data_dir,
            {
                "MQTT_HOST": host,
                "MQTT_PORT": str(int(port)),
                "MQTT_BASE_TOPIC": base.strip().strip("/") or "zigbee2mqtt",
                "MQTT_USER": user.strip(),
                "MQTT_PASSWORD": password,
            },
        )
        applied()
        st.success("Opgeslagen. De collector verbindt met de broker; gevonden sensoren verschijnen hieronder.")


def sensor_picker(s: Settings) -> None:
    """Zigbee2MQTT devices the collector has seen: give each a room and choose what to record."""
    meta = c.store().meta()
    devices = meta.get("rooms_devices") if isinstance(meta.get("rooms_devices"), dict) else {}
    if meta.get("rooms_status"):
        st.caption(f"Broker: {meta['rooms_status']}")
    useful = {
        name: info
        for name, info in (devices or {}).items()
        if isinstance(info, dict) and {TEMPERATURE, HUMIDITY} & set(info.get("keys") or [])
    }
    current = {x.device: x for x in current_sensors(c.profile())}
    if not useful and not current:
        if s.mqtt_host or s.simulate:
            st.info(
                "Nog geen sensoren met temperatuur of luchtvochtigheid gezien. Sensoren melden zich pas als een "
                "waarde verandert; dat kan een paar minuten duren."
            )
        return
    order = [*current, *(n for n in useful if n not in current)]
    rows = []
    for name in order:
        keys = set((useful.get(name) or {}).get("keys") or [TEMPERATURE, HUMIDITY])
        chosen = current.get(name)
        seen = (useful.get(name) or {}).get("seen")
        rows.append(
            {
                "Apparaat": name,
                "Naam": chosen.room if chosen else name,
                "Temperatuur": chosen.temperature if chosen else False,
                "Luchtvochtigheid": chosen.humidity if chosen else False,
                "Velden": ", ".join(sorted(k for k in keys if k in (TEMPERATURE, HUMIDITY))),
                "Laatst gezien": pd.Timestamp(seen, unit="s", tz="UTC").tz_convert(c.tz()).strftime("%d-%m %H:%M")
                if isinstance(seen, (int, float))
                else "",
            }
        )
    st.caption(
        "Vink aan wat je wilt bijhouden en geef elke sensor een naam, bijvoorbeeld de kamer waar hij hangt. De eerste "
        "sensor met een temperatuur geldt als hoofdkamer (die staat ook op de pagina Stooklijn)."
    )
    edited = st.data_editor(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        disabled=["Apparaat", "Velden", "Laatst gezien"],
        key="room_sensors",
    )
    if st.button("Kamersensoren opslaan", type="primary"):
        sensors = [
            RoomSensor(
                r["Apparaat"], str(r["Naam"] or r["Apparaat"]), bool(r["Temperatuur"]), bool(r["Luchtvochtigheid"])
            )
            for r in edited.to_dict("records")
            if r["Temperatuur"] or r["Luchtvochtigheid"]
        ]
        save_sensors(s, sensors)


def save_sensors(s: Settings, sensors: list[RoomSensor]) -> None:
    target = rooms_path(s.profile_dir)
    try:
        if sensors:
            write_override(target, rooms_yaml(sensors), s.profiles, s.profile_dir)
        else:
            target.unlink(missing_ok=True)
    except (OSError, ProfileError) as exc:
        st.error(f"Opslaan mislukt: {exc}")
        return
    c.profile.clear()
    c.store().set_meta(profile_reload_requested=time.time())
    st.success(
        f"{len(sensors)} sensoren opgeslagen in profiles/user/{target.name}. De collector laadt het profiel opnieuw."
        if sensors
        else "Geen kamersensoren meer: het bestand is verwijderd."
    )


def plan_editor(s: Settings) -> None:
    plan = load_plan(s.data_dir)
    upload = st.file_uploader(
        "Eigen afbeelding", type=["png", "jpg", "jpeg", "webp", "svg"], key="plan_upload", help="Hoogstens 10 MB"
    )
    if upload is not None and st.button("Deze afbeelding gebruiken", type="primary"):
        try:
            plan = save_image(s.data_dir, upload.name, upload.getvalue())
            st.success("Afbeelding opgeslagen. Zet de sensoren nu op hun plek.")
        except (PlanError, OSError) as exc:
            st.error(f"Niet opgeslagen: {exc}")
    if plan.image and upload is None and st.button("Terug naar het ingebouwde huis"):
        plan = remove_image(s.data_dir)
        st.success("Eigen afbeelding verwijderd; de posities blijven bewaard.")
    if (
        plan.image is None
        and plan.configured
        and st.button("Standaardposities herstellen", help="Laat HeatZIE de sensoren en leidingen weer zelf neerzetten")
    ):
        plan = save_markers(s.data_dir, (), ())
        st.success("Standaardposities hersteld.")

    data = c.Data.load()
    shown = effective(plan, data)
    options = targets(data)
    for m in shown.markers:  # a sensor that is no longer in the profile stays visible, so it can be removed
        options.setdefault(m.target, f"{m.key} (niet meer gevonden)")
    by_label = {label: target for target, label in options.items()}
    st.markdown("**Sensoren**")
    edited = st.data_editor(
        pd.DataFrame(
            [{"Sensor": options[m.target], "X (%)": m.x, "Y (%)": m.y, "Label": m.label} for m in shown.markers],
            columns=["Sensor", "X (%)", "Y (%)", "Label"],
        ),
        hide_index=True,
        num_rows="dynamic",
        width="stretch",
        key=f"plan_markers_{plan.image}_{plan.configured}",
        column_config={
            "Sensor": st.column_config.SelectboxColumn(options=list(options.values()), required=True),
            "X (%)": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, step=0.5, default=50.0),
            "Y (%)": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, step=0.5, default=50.0),
            "Label": st.column_config.TextColumn(help="Leeg: de naam van de sensor"),
        },
    )
    st.markdown("**Leidingen**")
    st.caption(
        "Een leiding is een lijn door een paar punten (X, Y; X, Y; ...), van de warmtepomp af. Er loopt licht langs "
        "zolang de pomp doet waar de leiding voor staat: aanvoer en retour bij verwarmen, warm water bij het laden "
        "van de boiler."
    )
    kinds = {label: kind for kind, label in FLOW_KINDS.items()}
    edited_flow_table = st.data_editor(
        pd.DataFrame(
            [{"Soort": FLOW_KINDS.get(f.kind, f.kind), "Punten": f.points_text()} for f in shown.flows],
            columns=["Soort", "Punten"],
        ),
        hide_index=True,
        num_rows="dynamic",
        width="stretch",
        key=f"plan_flows_{plan.image}_{plan.configured}",
        column_config={
            "Soort": st.column_config.SelectboxColumn(options=list(kinds), required=True, default="Aanvoer"),
            "Punten": st.column_config.TextColumn(width="large", help="Bijv. 80, 60; 70, 60; 70, 40"),
        },
    )
    markers = edited_markers(edited, by_label)
    try:
        flows = edited_flows(edited_flow_table, kinds)
    except PlanError as exc:
        st.error(str(exc))
        flows = shown.flows
    grid = st.toggle("Raster tonen", value=True, help="Lijnen om de 10 %, om een positie te vinden")
    max_age = max(s.mqtt_max_age_s, 3 * s.poll_interval)
    preview = house_html(Plan(plan.image, markers, flows, plan.size), data, s.data_dir, max_age, grid=grid)
    if preview is not None:
        st.html(preview)
    if st.button("Posities opslaan", type="primary"):
        try:
            save_markers(s.data_dir, markers, flows)
            st.success(f"{len(markers)} sensoren en {len(flows)} leidingen op de plaat opgeslagen.")
        except (PlanError, OSError) as exc:
            st.error("Niet opgeslagen:\n\n" + "\n".join(f"- {line}" for line in str(exc).splitlines()))


def edited_flows(edited: pd.DataFrame, kinds: dict[str, str]) -> tuple[Flow, ...]:
    """The rows of the pipe table that have a kind and points; raises PlanError on points it cannot read."""
    flows = []
    for r in edited.to_dict("records"):
        text = r.get("Punten")
        if r.get("Soort") not in kinds or text is None or (isinstance(text, float) and pd.isna(text)):
            continue
        points = parse_points(str(text))
        if points:
            flows.append(Flow(kinds[r["Soort"]], points))
    return tuple(flows)


def edited_markers(edited: pd.DataFrame, by_label: dict[str, str]) -> tuple[Marker, ...]:
    """The rows of the marker table that name a sensor; a missing position is put in the middle."""

    def number(v: object) -> float:
        return 50.0 if v is None or pd.isna(v) else round(float(v), 2)

    return tuple(
        Marker(
            by_label[r["Sensor"]],
            number(r["X (%)"]),
            number(r["Y (%)"]),
            str(r["Label"] or "").strip() if not (isinstance(r["Label"], float) and pd.isna(r["Label"])) else "",
        )
        for r in edited.to_dict("records")
        if r["Sensor"] in by_label
    )
