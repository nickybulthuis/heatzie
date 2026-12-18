"""Instellingen: the connection to the heat pump, and room sensors over MQTT.

Saved to <data dir>/settings.json, which takes precedence over the environment
(.env). The collector notices the change (meta 'settings_saved_at'), reconnects
and probes; this page shows the result. HeatZIE stays read-only towards the pump.
"""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from heatzie.collector.mqtt import base_topics
from heatzie.collector.service import NOT_CONFIGURED
from heatzie.config import Settings, clear_ui_settings, update_ui_settings
from heatzie.layout import HEATING, KINDS, Layout, Place, effective_layout, heating_key, kind_key, save_layout
from heatzie.profiles import ProfileError, available_profiles, load_profiles
from heatzie.profiles.export import write_override
from heatzie.profiles.rooms import (
    HUMIDITY,
    TEMPERATURE,
    RoomSensor,
    current_sensors,
    guess_field,
    rooms_path,
    rooms_yaml,
)
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

SOURCES = {"pump": "Warmtepomp (Modbus TCP)", "sim": "Simulator (zonder pomp)"}


TABS = ("Warmtepomp", "Kamersensoren", "kWh-meter", "Installatie")


def render() -> None:
    st.header("Instellingen")
    intro(
        "Hier vertel je HeatZIE waar de warmtepomp en de optionele meters te vinden zijn, en een paar gegevens over je "
        "installatie. HeatZIE leest alleen: er wordt niets naar de pomp geschreven.",
        "- **Warmtepomp**: het adres van de regelaar en welke profielen (lijsten met registers) bij jouw pomp horen. "
        "Na opslaan verbindt de collector opnieuw en zoekt hij uit welke registers antwoorden.\n"
        "- **Kamersensoren**: optionele temperatuur- en vochtsensoren per kamer via MQTT, voor de pagina Huis.\n"
        "- **kWh-meter**: een optionele HomeWizard-meter die het stroomverbruik echt meet.\n"
        "- **Installatie**: boilerinhoud, vermogen van de bijverwarming, graaddagen en stroomprijs, voor schattingen "
        "en kosten.",
    )
    s = c.settings()
    # Outside the tabs: the connection status refreshes on its own and matters whichever tab is open.
    status()
    # Keyed and tracked, so the open tab survives the rerun after saving a form; every tab is still drawn on each
    # run, so what is typed in a hidden tab is kept.
    pump, sensors, meter, installation = st.tabs(TABS, key="settings_tab", on_change="rerun")
    with pump:
        form(s)
    with sensors:
        st.caption(
            "Optioneel: temperatuur en luchtvochtigheid per kamer via MQTT, bijvoorbeeld uit Zigbee2MQTT, ESPHome, "
            "Tasmota of Shelly. MQTT is een berichtensysteem waarop sensoren hun metingen publiceren bij een "
            "centrale broker. HeatZIE luistert mee op de broker; de sensoren verschijnen op de pagina Huis. Wil je de "
            "waarden van de warmtepomp zelf op de broker, bijvoorbeeld voor Node-RED, zet dan publiceren aan."
        )
        mqtt_form(s)
        sensor_picker(s)
    with meter:
        st.caption(
            "Optioneel: een HomeWizard kWh-meter in de voeding van de warmtepomp meet de elektra echt, in plaats van "
            "het vermogensregister van de pomp. Zet eerst in de HomeWizard Energy-app de lokale API aan voor de "
            "meter. HeatZIE leest alleen."
        )
        meter_form(s)
    with installation:
        st.caption(
            "Gegevens over je installatie die de pomp niet doorgeeft. HeatZIE gebruikt ze alleen voor schattingen "
            "(warmteverlies van de boiler in W, energie van de bijverwarming in kWh), voor graaddagen en voor kosten."
        )
        installation_form(s)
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
        st.warning("Nog geen warmtepomp ingesteld. Vul op het tabblad Warmtepomp het adres in, of kies de simulator.")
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
            help="Kies de simulator om HeatZIE te proberen zonder warmtepomp: die verzint realistische meetwaarden.",
        )
        col = st.columns([3, 1, 1])
        host = col[0].text_input(
            "Adres van de regelaar",
            value=s.nibe_host or "",
            placeholder="bijv. 192.168.1.50",
            help="IP-adres of hostnaam van de regelaar op je netwerk (NIBE: menu 5.2). Niet nodig voor de simulator.",
        )
        port = col[1].number_input(
            "Poort",
            min_value=1,
            max_value=65535,
            value=s.nibe_port or 502,
            step=1,
            help="Modbus TCP gebruikt poort 502; alleen veranderen als je netwerk dat anders doorstuurt.",
        )
        unit = col[2].number_input(
            "Unit-id",
            min_value=1,
            max_value=247,
            value=s.nibe_unit_id or 1,
            step=1,
            help="Het nummer van het apparaat op de Modbus-verbinding (slave-id). Bij NIBE is dat 1.",
        )
        poll = st.slider(
            "Meetinterval (seconden)",
            min_value=10,
            max_value=120,
            value=int(min(max(s.poll_interval, 10), 120)),
            step=5,
            help="Hoe vaak HeatZIE de pomp uitleest. 15-30 seconden is genoeg; vaker vragen kan de regelaar laten "
            "vastlopen.",
        )
        selected = st.multiselect(
            "Profielen (combinatie van regelaar en buitendeel)",
            [ref for ref, _ in profiles],
            default=[p for p in s.profiles if p in names],
            format_func=lambda ref: f"{names.get(ref, ref)}  ({ref})",
            help="Een profiel is de lijst met registers (meetwaarden) van een apparaat. Kies de regelaar en het "
            "buitendeel "
            "die je hebt. In volgorde: latere profielen overschrijven eerdere. Eigen correcties in profiles/user "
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
    st.success("Opgeslagen. De collector verbindt opnieuw; de status bovenaan ververst vanzelf.")


def meter_form(s: Settings) -> None:
    with st.form("meter"):
        host = st.text_input(
            "IP-adres van de kWh-meter",
            value=s.meter_host or "",
            placeholder="bijv. 192.168.1.30 (leeg: geen kWh-meter)",
            help="Te vinden in de HomeWizard Energy-app of in je router. Geef de meter een vast IP-adres.",
        )
        submitted = st.form_submit_button("Opslaan en verbinden", key="meter_save")
    status = c.store().meta().get("meter_status")
    if s.meter_host and isinstance(status, str):
        if status.startswith("error"):
            st.error(f"kWh-meter niet bereikbaar: {status.removeprefix('error: ')}", icon=":material/error:")
        elif status == "ok":
            st.caption("kWh-meter: verbonden.")
    if submitted:
        host = clean_host(host)
        if " " in host or "/" in host:
            st.error("Vul alleen het IP-adres of de hostnaam van de meter in.")
            return
        update_ui_settings(s.data_dir, {"HOMEWIZARD_HOST": host})
        applied()
        st.success("Opgeslagen. De collector leest de meter vanaf de volgende meting.")


def installation_form(s: Settings) -> None:
    with st.form("installation"):
        col = st.columns(4)
        volume = col[0].number_input(
            "Inhoud boiler (liter)",
            min_value=0,
            max_value=2000,
            value=int(s.dhw_volume_l or 0),
            step=10,
            help="0: onbekend. Nodig om afkoeling (K) om te rekenen naar warmte (kWh, W).",
        )
        step_kw = col[1].number_input(
            "Vermogen per ELK-trap (kW)",
            min_value=0.0,
            max_value=20.0,
            value=float(s.aux_step_kw or 0.0),
            step=0.5,
            help="0: onbekend. Het elektrisch vermogen van één trap bijverwarming (ELK), het elektrische element dat "
            "bijspringt als de warmtepomp het alleen niet redt. Staat op het typeplaatje of in de "
            "installatiehandleiding. Daarmee schat HeatZIE de kWh van de bijverwarming.",
        )
        base = col[2].number_input(
            "Basis graaddagen (°C)",
            min_value=10.0,
            max_value=22.0,
            value=float(s.degree_day_base),
            step=0.5,
            help=HELP["degree_days"] + " 18 °C is in Nederland gebruikelijk.",
        )
        tariff = col[3].number_input(
            "Stroomprijs (€ per kWh)",
            min_value=0.0,
            max_value=2.0,
            value=float(s.tariff_eur_kwh or 0.0),
            step=0.01,
            format="%.3f",
            help="0: geen kosten tonen. Je vaste tarief per kWh inclusief belastingen; vaste kosten per maand en de "
            "teruggave van energiebelasting tellen niet mee.",
        )
        submitted = st.form_submit_button("Opslaan", key="installation_save")
    if submitted:
        update_ui_settings(
            s.data_dir,
            {
                "HEATZIE_DHW_VOLUME": str(int(volume)) if volume else "",
                "HEATZIE_AUX_STEP_KW": f"{step_kw:g}" if step_kw else "",
                "HEATZIE_DEGREE_DAY_BASE": f"{base:g}",
                "HEATZIE_TARIFF": f"{tariff:g}" if tariff else "",
            },
        )
        c.settings.clear()  # only the UI uses these: no reconnect needed
        st.success("Opgeslagen.")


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
            help="De broker is de centrale MQTT-server waar je sensoren hun metingen naartoe sturen, bijvoorbeeld "
            "Mosquitto.",
        )
        port = col[1].number_input("Poort", min_value=1, max_value=65535, value=s.mqtt_port, step=1, key="mqtt_port")
        base = col[2].text_input(
            "Basistopics",
            value=s.mqtt_base_topic,
            help="Waaronder je sensoren publiceren, gescheiden door komma's, bijvoorbeeld zigbee2mqtt, esphome, tele. "
            "Leeg: alle topics op de broker.",
        )
        col = st.columns(2)
        user = col[0].text_input("Gebruiker", value=s.mqtt_user or "", help="Leeg als de broker geen login vraagt")
        password = col[1].text_input(
            "Wachtwoord",
            value=s.mqtt_password or "",
            type="password",
            help="Wordt opgeslagen in settings.json in de datamap, niet in git.",
        )
        col = st.columns([3, 2])
        publish = col[0].checkbox(
            "Waarden van de warmtepomp publiceren",
            value=s.mqtt_publish,
            help="Na elke uitlezing één JSON-bericht (retained) met alle waarden op <topic>/state, en online/offline "
            "op <topic>/status. Handig voor Node-RED. Er wordt alleen naar de broker geschreven, nooit naar de pomp.",
        )
        publish_topic = col[1].text_input("Topic", value=s.mqtt_publish_topic, help="Standaard heatzie")
        submitted = st.form_submit_button("Opslaan en verbinden", key="mqtt_save")
    if submitted:
        host = clean_host(host)
        if " " in host or host.count(":") == 1:
            st.error("Vul alleen het IP-adres of de hostnaam van de broker in; de poort heeft een eigen veld.")
            return
        if any(c in publish_topic for c in "#+ "):
            st.error("Het topic mag geen spaties, # of + bevatten.")
            return
        update_ui_settings(
            s.data_dir,
            {
                "MQTT_HOST": host,
                "MQTT_PORT": str(int(port)),
                "MQTT_BASE_TOPIC": ", ".join(base_topics(base)),
                "MQTT_USER": user.strip(),
                "MQTT_PASSWORD": password,
                "MQTT_PUBLISH": "true" if publish else "false",
                "MQTT_PUBLISH_TOPIC": publish_topic.strip().strip("/") or "heatzie",
            },
        )
        applied()
        st.success("Opgeslagen. De collector verbindt met de broker; gevonden sensoren verschijnen hieronder.")


def sensor_picker(s: Settings) -> None:
    """MQTT devices (topics) the collector has seen: give each a room and choose the fields to record."""
    meta = c.store().meta()
    devices = meta.get("rooms_devices") if isinstance(meta.get("rooms_devices"), dict) else {}
    if meta.get("rooms_status"):
        st.caption(f"Broker: {meta['rooms_status']}")
    seen_devices = {name: info for name, info in (devices or {}).items() if isinstance(info, dict) and info.get("keys")}
    current = {x.device: x for x in current_sensors(c.profile())}
    layout = effective_layout(s.data_dir, s.simulate)

    def guesses(name: str) -> tuple[str | None, str | None]:
        keys = list((seen_devices.get(name) or {}).get("keys") or [])
        return guess_field(keys, TEMPERATURE, name), guess_field(keys, HUMIDITY, name)

    likely = [n for n in seen_devices if n not in current and any(guesses(n))]
    others = [n for n in seen_devices if n not in current and n not in likely]
    if not current and not likely and not others:
        if s.mqtt_host or s.simulate:
            st.info(
                "Nog geen sensoren gezien. Sensoren melden zich pas als een waarde verandert; dat kan een paar "
                "minuten duren."
            )
        return
    show_all = bool(others) and st.toggle(
        f"Ook de {len(others)} andere topics tonen",
        help="Topics zonder veld dat op een temperatuur of luchtvochtigheid lijkt; kies het veld dan zelf.",
    )
    order = [*current, *likely, *(others if show_all else [])]
    default_names = unique_names(order, {d: x.room for d, x in current.items()})
    rows = []
    fields: set[str] = set()
    for name in order:
        keys = list((seen_devices.get(name) or {}).get("keys") or [])
        chosen = current.get(name)
        temp, hum = (chosen.temperature, chosen.humidity) if chosen else guesses(name)
        fields |= {*keys, *(k for k in (temp, hum) if k)}
        seen = (seen_devices.get(name) or {}).get("seen")
        room = default_names[name]
        rows.append(
            {
                "Bijhouden": chosen is not None,
                "Apparaat": name,
                "Naam": room,
                "Verdieping": layout.place(room).floor,
                "Groep": layout.place(room).group,
                "Soort": KINDS.get(layout.place(room).kind or ""),
                "Verwarming": HEATING.get(layout.place(room).heating or ""),
                "Temperatuur": temp,
                "Luchtvochtigheid": hum,
                "Velden": ", ".join(keys),
                "Laatst gezien": pd.Timestamp(seen, unit="s", tz="UTC").tz_convert(c.tz()).strftime("%d-%m %H:%M")
                if isinstance(seen, (int, float))
                else "",
            }
        )
    st.caption(
        "Vink aan wat je wilt bijhouden, geef elke sensor een naam (bijvoorbeeld de kamer waar hij hangt) en kies "
        "welk veld de temperatuur en welk de luchtvochtigheid is; HeatZIE vult een voorstel in. De eerste "
        "sensor met een temperatuur geldt als hoofdkamer (die staat ook op de pagina Stooklijn). Met een verdieping "
        "en een groep per kamer laat de pagina Huis zien welk deel van het huis kouder of warmer is; met het type "
        "verwarming tekent Huis per kamer vloerverwarming, een radiator of een convector. De soort kamer bepaalt bij "
        "welke temperatuur Huis een kamer koel, goed of warm kleurt: een slaapkamer mag koeler zijn dan de "
        "woonkamer, een badkamer warmer. Zonder soort telt een kamer als woonruimte."
    )
    floors, groups = layout_lists(layout)
    place_columns = {
        "Verdieping": st.column_config.SelectboxColumn("Verdieping", options=floors),
        "Groep": st.column_config.SelectboxColumn("Groep", options=groups),
        "Soort": st.column_config.SelectboxColumn("Soort", options=list(KINDS.values())),
        "Verwarming": st.column_config.SelectboxColumn("Verwarming", options=list(HEATING.values())),
    }
    field_options = sorted(fields)
    edited = c.editor(
        pd.DataFrame(rows),
        help=SENSOR_HELP,
        hide_index=True,
        width="stretch",
        disabled=["Apparaat", "Velden", "Laatst gezien"],
        column_config={
            "Bijhouden": st.column_config.CheckboxColumn("Bijhouden"),
            "Apparaat": st.column_config.TextColumn("Apparaat"),
            "Temperatuur": st.column_config.SelectboxColumn("Temperatuur", options=field_options),
            "Luchtvochtigheid": st.column_config.SelectboxColumn("Luchtvochtigheid", options=field_options),
            **place_columns,
        },
        key="room_sensors",
    )
    st.caption("Kamers zonder sensor, zodat het overzicht van het huis compleet is (optioneel):")
    extra_rows = [
        {
            "Kamer": n,
            "Verdieping": layout.place(n).floor,
            "Groep": layout.place(n).group,
            "Soort": KINDS.get(layout.place(n).kind or ""),
            "Verwarming": HEATING.get(layout.place(n).heating or ""),
        }
        for n in layout.extra
    ]
    extra = c.editor(
        pd.DataFrame(extra_rows, columns=["Kamer", "Verdieping", "Groep", "Soort", "Verwarming"]),
        help={"Kamer": "De naam van een kamer zonder sensor. Voeg onderaan een regel toe voor een nieuwe kamer."},
        hide_index=True,
        width="stretch",
        num_rows="dynamic",
        column_config={"Kamer": st.column_config.TextColumn("Kamer"), **place_columns},
        key="rooms_without_sensor",
    )
    if st.button("Kamersensoren opslaan", type="primary"):
        if dups := duplicate_names(edited):
            st.error(
                "Elke sensor die je bijhoudt heeft een eigen naam nodig: verdieping, groep en metingen horen bij de "
                f"naam. Dubbel: {', '.join(dups)}. Niets opgeslagen."
            )
            return
        save_layout(s.data_dir, edited_layout(edited, extra, floors, groups))
        save_sensors(s, edited_sensors(edited))


SENSOR_HELP = {
    "Bijhouden": "Aanvinken om de metingen van deze sensor op te slaan en op de pagina Huis te tonen.",
    "Apparaat": "Het MQTT-topic van de sensor, na het basistopic. Zo herken je welke sensor het is.",
    "Naam": "Hoe de sensor in HeatZIE heet, bijvoorbeeld de kamer waar hij hangt. Elke naam maar één keer.",
    "Temperatuur": "Het veld in het bericht van de sensor met de temperatuur. Leeg: geen temperatuur bijhouden.",
    "Luchtvochtigheid": "Het veld in het bericht van de sensor met de luchtvochtigheid. Leeg: niet bijhouden.",
    "Velden": "Alle velden die de sensor stuurt, zodat je ziet waaruit je kunt kiezen.",
    "Laatst gezien": "Wanneer de sensor voor het laatst iets stuurde.",
}


def unique_names(devices: list[str], chosen: dict[str, str]) -> dict[str, str]:
    """A name per device: the saved one, else the topic's last part, else (when that is taken) the whole topic."""
    out = {d: chosen[d] for d in devices if d in chosen}
    taken = {n.casefold() for n in out.values()}
    short = [d.rsplit("/", 1)[-1] for d in devices]
    for device, name in zip(devices, short, strict=True):
        if device in out:
            continue
        if name.casefold() in taken or short.count(name) > 1:
            name = device
        base, i = name, 2
        while name.casefold() in taken:
            name, i = f"{base} {i}", i + 1
        out[device] = name
        taken.add(name.casefold())
    return out


def duplicate_names(edited: pd.DataFrame) -> list[str]:
    """Names used by more than one ticked sensor (ignoring case): they would share their place and values."""
    seen: dict[str, list[str]] = {}
    for s in edited_sensors(edited):
        seen.setdefault(s.room.casefold(), []).append(s.room)
    return [names[0] for names in seen.values() if len(names) > 1]


def edited_sensors(edited: pd.DataFrame) -> list[RoomSensor]:
    """The ticked rows of the sensor table with at least one field chosen."""
    out = []
    for r in edited.to_dict("records"):
        temp, hum = _text(r.get("Temperatuur")), _text(r.get("Luchtvochtigheid"))
        if r.get("Bijhouden") and (temp or hum):
            out.append(RoomSensor(str(r["Apparaat"]), _text(r.get("Naam")) or str(r["Apparaat"]), temp, hum))
    return out


def _text(value: object) -> str | None:
    return None if value is None or pd.isna(value) or not str(value).strip() else str(value).strip()


def layout_lists(layout: Layout) -> tuple[list[str], list[str]]:
    """Two small editable lists side by side: the floors (top to bottom) and the groups (the grid's columns)."""
    left, right = st.columns(2)
    with left:
        floors = c.editor(
            pd.DataFrame({"Verdieping": list(layout.floors)}),
            help={
                "Verdieping": "De verdiepingen van je huis, de bovenste eerst, bijvoorbeeld zolder, eerste "
                "verdieping, begane grond. Voeg onderaan een regel toe of verwijder er een."
            },
            hide_index=True,
            width="stretch",
            num_rows="dynamic",
            column_config={"Verdieping": st.column_config.TextColumn("Verdiepingen, van boven naar beneden")},
            key="layout_floors",
        )
    with right:
        groups = c.editor(
            pd.DataFrame({"Groep": list(layout.groups)}),
            hide_index=True,
            width="stretch",
            num_rows="dynamic",
            column_config={
                "Groep": st.column_config.TextColumn(
                    "Groepen, van links naar rechts",
                    help="Bijvoorbeeld voorzijde en achterzijde, noord en zuid, of een vleugel van het huis",
                )
            },
            key="layout_groups",
        )
    return names(floors["Verdieping"]), names(groups["Groep"])


def names(column: pd.Series) -> list[str]:
    """The filled-in names of an edited list, in order and without duplicates."""
    return list(dict.fromkeys(t for t in (_text(v) for v in column) if t))


def _place(row: dict) -> Place:
    return Place(
        _text(row.get("Verdieping")),
        _text(row.get("Groep")),
        heating_key(row.get("Verwarming")),
        kind_key(row.get("Soort")),
    )


def edited_layout(
    sensors: pd.DataFrame, extra: pd.DataFrame, floors: list[str] | None = None, groups: list[str] | None = None
) -> Layout:
    """Floor, group, heating and kind per room from the sensor table (sensors that record something) and the extra
    rooms, with the lists of floors and groups."""
    places: dict[str, Place] = {}
    for r in sensors.to_dict("records"):
        if r.get("Bijhouden") and (_text(r.get("Temperatuur")) or _text(r.get("Luchtvochtigheid"))):
            name = _text(r.get("Naam")) or str(r["Apparaat"])
            places[name] = _place(r)
    extra_names = []
    for r in extra.to_dict("records"):
        name = _text(r.get("Kamer"))
        if name and name not in places:
            places[name] = _place(r)
            extra_names.append(name)
    base = Layout()
    return Layout(
        places,
        tuple(extra_names),
        tuple(floors) if floors is not None else base.floors,
        tuple(groups) if groups is not None else base.groups,
    )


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
