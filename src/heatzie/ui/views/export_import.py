"""Registers page tab: import the pump's own register export and turn it into a user profile."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from heatzie.profiles.export import (
    CONFIRMED,
    DIFFERENT,
    MISSING,
    MOVED,
    UNCERTAIN,
    Comparison,
    ExportError,
    ExportRow,
    compare,
    override_yaml,
    parse_export,
    write_override,
)
from heatzie.profiles.model import ProfileError, load_profiles
from heatzie.profiles.roles import ROLES
from heatzie.ui import common as c

OVERRIDE_NAME = "register_export.yaml"
STATUS_ORDER = [MOVED, DIFFERENT, UNCERTAIN, MISSING, CONFIRMED]
STATUS_HELP = {
    CONFIRMED: "adres, type en factor kloppen met de export",
    DIFFERENT: "adres klopt, type of factor wijkt af",
    MOVED: "dezelfde sensor staat in de export op een ander adres",
    UNCERTAIN: "adres bestaat, maar of het dezelfde grootheid is moet je zelf beoordelen",
    MISSING: "niet in de export gevonden: deze pomp heeft het register waarschijnlijk niet",
}

COMPARE_HELP = {
    "Overnemen": "Aanvinken om de correctie of bevestiging uit de export in je eigen profiel op te slaan.",
    "Status": "; ".join(f"{k}: {v}" for k, v in STATUS_HELP.items()) + ".",
    "Export": "Het register in de export van je pomp: titel, functie, adres, grootte en deler (factor).",
    "Wijziging": "Wat er in het profiel verandert als je overneemt.",
}
EXTRA_HELP = {
    "Toevoegen": "Aanvinken om dit register aan je eigen profiel toe te voegen; HeatZIE gaat het dan ook lezen.",
    "Rol": "Optioneel: wat dit register betekent voor de pagina's. Met een rol gebruikt een pagina het meteen.",
    "Titel": "De naam van het register in de export van je pomp.",
    "Factor": "De deler: de ruwe waarde gedeeld door de factor geeft de echte waarde, bijv. 10 voor tienden van "
    "een graad.",
    "Eenheid": "De eenheid van de waarde, zoals °C of Hz.",
    "Min": "De kleinste waarde die het register volgens de export kan hebben.",
    "Max": "De grootste waarde die het register volgens de export kan hebben.",
}


def export_path() -> Path:
    return c.settings().data_dir / "register_export.txt"


def override_path() -> Path:
    return c.settings().profile_dir / "user" / OVERRIDE_NAME


def render() -> None:
    st.markdown(
        "Exporteer de registerlijst van je eigen pomp naar een USB-stick (zet de taal van de pomp op Engels, "
        "dan zijn de titels het best te vergelijken) en laad het bestand hier. HeatZIE vergelijkt het met het "
        "profiel en maakt correcties in `profiles/user/`. Die export is de bron van waarheid."
    )
    upload = st.file_uploader("Registerexport", type=["txt", "csv", "tsv"], label_visibility="collapsed")
    if upload is not None:
        data = upload.getvalue()
        try:
            parse_export(data)
        except ExportError as exc:
            st.error(f"Dit lijkt geen NIBE-registerexport: {exc}")
            return
        export_path().parent.mkdir(parents=True, exist_ok=True)
        if not export_path().exists() or export_path().read_bytes() != data:
            export_path().write_bytes(data)

    if not export_path().exists():
        st.info("Nog geen registerexport geladen.")
        return
    rows = parse_export(export_path().read_bytes())
    loaded = time.strftime("%d-%m-%Y %H:%M", time.localtime(export_path().stat().st_mtime))
    st.caption(f"Export van {loaded}: {len(rows)} registers.")

    profile = load_profiles(c.settings().profiles, c.settings().profile_dir, include_user=False)
    comparisons = compare(profile, rows)
    counts = pd.Series([x.status for x in comparisons]).value_counts()
    cols = st.columns(len(STATUS_ORDER))
    for col, status in zip(cols, STATUS_ORDER, strict=True):
        col.metric(status.capitalize(), int(counts.get(status, 0)), help=STATUS_HELP[status])

    st.subheader("Profiel tegen export")
    st.caption("Vink aan wat je wilt overnemen. Overgenomen registers krijgen `verified: true`.")
    chosen = comparison_editor(comparisons)

    st.subheader("Extra registers")
    targets = {(x.suggestion.function, x.suggestion.address) for x in comparisons if x.suggestion is not None}
    extra, roles = extra_registers(profile, rows, targets)

    st.subheader("Opslaan")
    save(chosen, extra, roles)


def describe(reg_or_row) -> str:
    if isinstance(reg_or_row, ExportRow):
        r = reg_or_row
        return f"{r.function.value} {r.address} · {r.size or '?'} · /{r.factor:g}"
    return f"{reg_or_row.function.value} {reg_or_row.address} · {reg_or_row.type.value} · /{reg_or_row.factor:g}"


def comparison_editor(comparisons: list[Comparison]) -> list[Comparison]:
    missing = [x for x in comparisons if x.suggestion is None]
    ordered = sorted(
        (x for x in comparisons if x.suggestion is not None),
        key=lambda x: (STATUS_ORDER.index(x.status), x.register.id),
    )
    if missing:
        with st.expander(f"{len(missing)} profielregisters niet in de export"):
            st.caption(
                "Deze pomp heeft ze waarschijnlijk niet (of onder een titel zonder sensorcode). "
                "Zoek ze eventueel op bij Extra registers."
            )
            c.table(
                pd.DataFrame(
                    [
                        {
                            "Id": x.register.id,
                            "Naam": x.register.name,
                            "Profiel": describe(x.register),
                            "Toelichting": "; ".join(x.reasons),
                        }
                        for x in missing
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
    if not ordered:
        st.info("Geen enkel profielregister komt overeen met de export.")
        return []
    table = pd.DataFrame(
        [
            {
                "Overnemen": x.proposed,
                "Status": x.status,
                "Id": x.register.id,
                "Naam": x.register.name,
                "Profiel": describe(x.register),
                "Export": "" if x.suggestion is None else f"{x.suggestion.title} — {describe(x.suggestion)}",
                "Wijziging": ", ".join(f"{k}: {v}" for k, v in x.changes.items()) or ("—" if x.suggestion else ""),
                "Toelichting": "; ".join(x.reasons),
            }
            for x in ordered
        ]
    )
    edited = c.editor(
        table,
        help=COMPARE_HELP,
        hide_index=True,
        width="stretch",
        height=min(38 + 35 * len(table), 560),
        disabled=[col for col in table.columns if col != "Overnemen"],
        column_config={
            "Overnemen": st.column_config.CheckboxColumn(width="small"),
            "Export": st.column_config.TextColumn(width="large"),
            "Toelichting": st.column_config.TextColumn(width="large"),
        },
        key="export_compare",
    )
    return [x for x, take in zip(ordered, edited["Overnemen"], strict=True) if take and x.suggestion is not None]


def previously_added() -> dict[tuple[str, int], str]:
    """Extra registers in an earlier saved override, (function, address) -> role ('' for none)."""
    try:
        data = yaml.safe_load(override_path().read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {
        (e.get("function"), e.get("address")): e.get("role") or ""
        for e in data.get("registers") or []
        if e.get("group") == "export"
    }


def extra_registers(profile, rows: list[ExportRow], targets: set) -> tuple[list[ExportRow], dict[tuple[str, int], str]]:
    """Export rows the profile does not use yet (also not as a suggested new address), with chosen roles."""
    used = {(r.function, a) for r in profile.registers for a in r.span} | targets
    free = [r for r in rows if (r.function, r.address) not in used]
    n = len(free)
    st.caption(
        f"{n} {'register staat' if n == 1 else 'registers staan'} in de export maar niet in het profiel. "
        "Vink aan wat je wilt toevoegen en kies eventueel een rol, dan gebruiken de pagina's het "
        "(bijvoorbeeld de stooklijn-instelling op de Stooklijn-pagina)."
    )
    if "export_extra_ticked" not in st.session_state:
        st.session_state["export_extra_ticked"] = previously_added()
    ticked: dict[tuple[str, int], str] = st.session_state["export_extra_ticked"]

    query = st.text_input(
        "Zoek in export",
        key="export_filter",
        label_visibility="collapsed",
        placeholder="Zoek in de export, bijv. BT25, curve, offset, pump",
    )
    patterns = [re.compile(re.escape(t) + r"(?!\d)") for t in query.lower().split()]
    shown = [r for r in free if all(p.search(f"{r.title} {r.address}".lower()) for p in patterns)]
    if not shown:
        st.info("Geen registers gevonden.")
    else:
        table = pd.DataFrame(
            [
                {
                    "Toevoegen": (r.function.value, r.address) in ticked,
                    "Rol": ticked.get((r.function.value, r.address), ""),
                    "Titel": r.title,
                    "Functie": r.function.value,
                    "Adres": r.address,
                    "Type": r.size or "?",
                    "Factor": r.factor,
                    "Eenheid": r.unit,
                    "Min": r.min,
                    "Max": r.max,
                }
                for r in shown
            ]
        )
        edited = c.editor(
            table,
            help=EXTRA_HELP,
            hide_index=True,
            width="stretch",
            height=min(38 + 35 * len(table), 400),
            key=f"export_extra_{query}",
            disabled=[col for col in table.columns if col not in ("Toevoegen", "Rol")],
            column_config={
                "Toevoegen": st.column_config.CheckboxColumn(width="small"),
                "Rol": st.column_config.SelectboxColumn(options=["", *ROLES], width="medium"),
            },
        )
        for r, take, role in zip(shown, edited["Toevoegen"], edited["Rol"], strict=True):
            key = (r.function.value, r.address)
            if take or role:
                ticked[key] = role or ""
            else:
                ticked.pop(key, None)
    picked = [r for r in free if (r.function.value, r.address) in ticked]
    if picked:
        st.caption(
            "Toe te voegen: "
            + ", ".join(
                f"{r.title} ({r.address})"
                + (f" als {ticked[(r.function.value, r.address)]}" if ticked[(r.function.value, r.address)] else "")
                for r in picked
            )
        )
    return picked, {k: v for k, v in ticked.items() if v}


def save(chosen: list[Comparison], extra: list[ExportRow], roles: dict[tuple[str, int], str]) -> None:
    if not chosen and not extra:
        st.caption("Niets geselecteerd.")
        return
    text = override_yaml(chosen, extra, roles=roles)
    st.caption(
        f"{len(chosen)} correcties en bevestigingen, {len(extra)} extra registers. "
        f"Opslaan vervangt een eerder bestand profiles/user/{OVERRIDE_NAME}."
    )
    with st.expander("Voorbeeld van het bestand"):
        st.code(text, language="yaml")
    left, right = st.columns(2)
    left.download_button("Download als YAML", text.encode(), file_name=OVERRIDE_NAME, mime="application/x-yaml")
    target = override_path()
    if right.button(f"Opslaan in profiles/user/{OVERRIDE_NAME}", type="primary"):
        try:
            write_override(target, text, c.settings().profiles, c.settings().profile_dir)
        except (OSError, ProfileError) as exc:
            st.error(f"Opslaan mislukt: {exc}")
            return
        c.profile.clear()
        c.store().set_meta(profile_reload_requested=time.time())
        st.success("Opgeslagen. De collector laadt het profiel opnieuw en doet een nieuwe probe.")
