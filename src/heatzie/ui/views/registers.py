"""Registers / diagnose: probe results, raw values, role coverage and CSV export."""

from __future__ import annotations

import re
import time
from datetime import datetime

import pandas as pd
import streamlit as st

from heatzie.profiles.roles import ROLES
from heatzie.ui import common as c
from heatzie.ui.glossary import intro
from heatzie.ui.views import export_import

STATUS_HELP = {
    "found": "Registers die antwoorden met een geldige waarde. Alleen deze verschijnen op de andere pagina's.",
    "missing": "Het register bestaat, maar de pomp meldt dat er geen voeler op is aangesloten (bijvoorbeeld een "
    "accessoire dat je niet hebt).",
    "not_found": "De pomp kent dit adres niet. Normaal voor registers van andere modellen of accessoires in het "
    "profiel.",
    "error": "Lezen mislukte, bijvoorbeeld door een time-out. De collector probeert het opnieuw.",
}
STATUS_NL = {"found": "gevonden", "missing": "geen sensor", "not_found": "niet gevonden", "error": "fout"}

REGISTER_HELP = {
    "Waarde": "De laatst gelezen waarde, omgerekend met de factor en met eenheid.",
    "Status": "Uitkomst van de probe bij het opstarten: gevonden (antwoordt), geen sensor (de pomp antwoordt, maar "
    "er hangt niets aan), niet gevonden (de pomp kent het register niet) of fout.",
    "Ruw": "Het getal zoals de pomp het stuurt, vóór het delen door de factor.",
    "Geverifieerd": "Ja: het adres is gecontroleerd tegen een registerexport van een pomp. Nee: nog onzeker.",
    "Tijd": "Wanneer de waarde voor het laatst gelezen is.",
    "Fout": "De foutmelding van de laatste poging, als het lezen mislukte.",
    "Opmerking": "Bijvoorbeeld: een temperatuur of druk die al een dag precies 0 is. De pomp antwoordt dan wel, maar "
    "waarschijnlijk zit er geen sensor op.",
}
# A temperature or pressure that reads exactly 0 for a day is no measurement: the pump answers, but has no sensor.
SENSOR_UNITS = {"°C", "bar"}
ZERO_WINDOW_S = 86400
ZERO_MIN_SAMPLES = 10


def always_zero(store, registers, now: float) -> set[str]:
    """Ids of sensor registers whose every sample of the last day is exactly 0 (and there are enough of them)."""
    ids = [r.id for r in registers if r.unit in SENSOR_UNITS and not r.is_setting]
    seen: dict[str, list[float]] = {}
    # Averaged per 10 minutes in the database: a day of 30 s samples would be thousands of rows per sensor.
    for _, rid, value in store.series(ids, int(now - ZERO_WINDOW_S), int(now) + 1, step=600):
        if value is not None:
            seen.setdefault(rid, []).append(value)
    return {rid for rid, values in seen.items() if len(values) >= ZERO_MIN_SAMPLES and not any(values)}


ROLE_HELP = {
    "Rol": "De naam van de rol zoals pagina's erom vragen.",
    "Omschrijving": "Wat de rol betekent.",
    "Code": "De sensorcode op de pomp en in handleidingen, zoals BT1 of BT25, als het register er een heeft.",
    "Register": "Het register dat de pagina's voor deze rol gebruiken: het eerste kandidaat-register dat antwoordt.",
    "Status": "Beschikbaar, niet gevonden (wel in het profiel, maar de pomp antwoordt niet) of niet in profiel.",
    "Kandidaten": "Alle registers in de profielen met deze rol, in volgorde van voorkeur.",
}


def render() -> None:
    st.header("Registers")
    intro(
        "Voor als je wilt weten waar de cijfers vandaan komen. Een register is een genummerd geheugenvakje in de "
        "regelaar dat HeatZIE via Modbus uitleest; hier zie je welke registers antwoorden en met welke waarde.",
        "Bij het opstarten probeert HeatZIE alle registers uit de gekozen profielen (de probe) en gebruikt alleen wat "
        "antwoordt. Een rol is wat een register betekent, zoals buitentemperatuur; de pagina's vragen om een rol, niet "
        "om een adres, zodat ze voor elke pomp werken. Welke registers jouw pomp heeft, staat in de registerexport "
        "die je van de pomp op een USB-stick kunt zetten; die kun je hier inlezen om het profiel te controleren.",
    )
    data = c.Data.load()
    meta = c.store().meta()

    counts = pd.Series([r.status for r in data.probe.values()]).value_counts()
    col = st.columns(5)
    for i, status in enumerate(("found", "missing", "not_found", "error")):
        col[i].metric(STATUS_NL[status].capitalize(), int(counts.get(status, 0)), help=STATUS_HELP[status])
    probe_at = meta.get("probe_at")
    requested = meta.get("probe_requested")
    with col[4]:
        if isinstance(probe_at, (int, float)):
            st.caption(f"Probe: {datetime.fromtimestamp(probe_at, c.tz()):%d-%m %H:%M}")
        if isinstance(requested, (int, float)) and (not isinstance(probe_at, (int, float)) or requested > probe_at):
            st.caption("Nieuwe probe aangevraagd…")
        elif st.button("Opnieuw proben", help="De collector leest bij de volgende ronde alle registers opnieuw"):
            c.store().set_meta(probe_requested=time.time())
            st.rerun()

    if meta.get("profile_error"):
        st.error(f"Profiel herladen mislukt: {meta['profile_error']}")
    st.caption(
        f"Profielen: {' + '.join(data.profile.profile_ids)} · "
        f"{sum(not r.verified for r in data.profile.registers)} van {len(data.profile.registers)} registers "
        "nog niet geverifieerd tegen een registerexport."
    )

    tab_regs, tab_roles, tab_import, tab_export = st.tabs(["Registers", "Rollen", "Registerexport pomp", "CSV-export"])
    with tab_regs:
        register_table()
    with tab_roles:
        roles_table(data)
    with tab_import:
        export_import.render()
    with tab_export:
        export(data)


@st.fragment(run_every=c.refresh_s())
def register_table() -> None:
    data = c.Data.load()
    query = st.text_input(
        "Filter",
        key="register_filter",
        label_visibility="collapsed",
        placeholder="Zoek op naam, id, rol, groep of adres, bijv. BT6",
    )
    # "bt6" should find BT6 but not BT63: a term ending in a digit may not be followed by another digit.
    patterns = [re.compile(re.escape(t) + r"(?!\d)") for t in query.lower().split()]
    zero = always_zero(c.store(), data.profile.registers, time.time())
    rows = []
    for reg in data.profile.registers:
        haystack = " ".join([reg.name, reg.id, reg.role or "", reg.group, reg.where, reg.room or ""]).lower()
        if not all(p.search(haystack) for p in patterns):
            continue
        ts, value = data.latest_values.get(reg.id, (None, None))
        probe = data.probe.get(reg.id)
        rows.append(
            {
                "Naam": reg.name,
                "Id": reg.id,
                "Rol": reg.role or "",
                "Waarde": c.fmt(value, reg) if ts else "",
                "Status": STATUS_NL.get(probe.status, probe.status) if probe else "",
                "Functie": ("http" if reg.is_meter else "mqtt") if reg.is_mqtt else reg.function.value,  # type: ignore[union-attr]
                "Adres": f"{reg.device} · {reg.key}" if reg.is_mqtt else str(reg.address),
                "Type": "json" if reg.is_mqtt else reg.type.value,  # type: ignore[union-attr]
                "Ruw": "" if probe is None or probe.raw is None else str(probe.raw),
                "Geverifieerd": "ja" if reg.verified else "nee",
                "Tijd": datetime.fromtimestamp(ts, c.tz()).strftime("%H:%M:%S") if ts else "",
                "Fout": (probe.error or "") if probe else "",
                "Opmerking": "altijd 0: waarschijnlijk geen sensor" if reg.id in zero else "",
            }
        )
    if patterns:
        st.caption(f"{len(rows)} van {len(data.profile.registers)} registers")
    if rows:
        c.table(
            pd.DataFrame(rows),
            help=REGISTER_HELP,
            hide_index=True,
            width="stretch",
            height=min(38 + 35 * len(rows), 700),
        )
    else:
        st.info("Geen registers gevonden voor dit filter.")


def roles_table(data: c.Data) -> None:
    st.caption("Pagina's vragen om een rol, niet om een adres. Per rol telt het eerste register dat antwoordt.")
    rows = []
    for role, label in ROLES.items():
        candidates = data.profile.by_role(role)
        used = data.reg(role)
        rows.append(
            {
                "Rol": role,
                "Omschrijving": label,
                "Code": data.code(role) or "",
                "Register": used.id if used else "",
                "Status": "beschikbaar" if used else ("niet gevonden" if candidates else "niet in profiel"),
                "Kandidaten": ", ".join(r.id for r in candidates),
            }
        )
    c.table(pd.DataFrame(rows), help=ROLE_HELP, hide_index=True, width="stretch", height=600)


def export(data: c.Data) -> None:
    probe_rows = [
        {
            "id": r.id,
            "name": r.name,
            "role": r.role,
            "function": r.function,
            "address": r.address,
            "type": r.type,
            "unit": r.unit,
            "status": r.status,
            "raw": r.raw,
            "value": r.value,
            "error": r.error,
        }
        for r in data.probe.values()
    ]
    st.download_button(
        "Proberesultaten (CSV)",
        pd.DataFrame(probe_rows).to_csv(index=False).encode(),
        file_name="heatzie-probe.csv",
        mime="text/csv",
    )

    st.divider()
    period = st.segmented_control("Metingen", ["24 uur", "7 dagen", "30 dagen"], default="24 uur", key="export_period")
    if st.button("CSV met metingen maken"):
        since = int(time.time() - c.PERIODS[period or "24 uur"])
        rows = c.store().series([r.id for r in data.profile.registers], since)
        df = pd.DataFrame(rows, columns=["ts", "id", "value"])
        df.insert(
            0,
            "time",
            pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert(c.tz()).dt.strftime("%Y-%m-%d %H:%M:%S"),
        )
        st.session_state["export_csv"] = (period, df.to_csv(index=False).encode(), len(df))
    if "export_csv" in st.session_state:
        period, payload, n = st.session_state["export_csv"]
        st.download_button(
            f"Download {n} metingen ({period})", payload, file_name="heatzie-samples.csv", mime="text/csv"
        )
        st.caption("Lang geleden metingen zijn 5-minutengemiddelden.")
