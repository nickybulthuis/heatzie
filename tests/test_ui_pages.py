"""Smoke test: every page renders without an exception on simulated data, and on an empty database."""

import re
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from heatzie.collector.service import backfill_simulation
from heatzie.config import Settings

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
VIEWS = [
    "now",
    "overview",
    "bands",
    "degree_minutes",
    "compressor",
    "flow",
    "heating_curve",
    "hot_water",
    "defrost",
    "sg_ready",
    "energy",
    "changes",
    "history",
    "registers",
    "rooms",
    "settings",
]


def env(tmp: Path) -> dict[str, str]:
    return {
        "HEATZIE_SIMULATE": "true",
        "HEATZIE_DATA_DIR": str(tmp),
        "HEATZIE_PROFILE_DIR": str(PROFILE_DIR),
        "TZ": "Europe/Amsterdam",
    }


@pytest.fixture(scope="module")
def filled(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("ui")
    backfill_simulation(Settings.from_env(env(tmp)), days=3, step_s=120)
    return tmp


def run_view(view: str, data_dir: Path, monkeypatch) -> AppTest:
    for key, value in env(data_dir).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()  # settings/store are cached per process
    st.cache_data.clear()
    at = AppTest.from_string(f"from heatzie.ui.views import {view}\n{view}.render()\n", default_timeout=30)
    at.run()
    return at


@pytest.mark.parametrize("view", VIEWS)
def test_page_renders_with_history(view, filled, monkeypatch):
    at = run_view(view, filled, monkeypatch)
    assert not at.exception, at.exception


@pytest.mark.parametrize("view", VIEWS)
def test_page_renders_without_data(view, tmp_path, monkeypatch):
    at = run_view(view, tmp_path, monkeypatch)
    assert not at.exception, at.exception


def test_now_page_shows_values(filled, monkeypatch):
    at = run_view("now", filled, monkeypatch)
    labels = {m.label for m in at.metric}
    # Labels carry the sensor code used on the pump and in forums.
    assert {
        "Buiten (BT1)",
        "Aanvoer (BT25)",
        "Retour (BT71)",
        "Boiler boven (BT7)",
        "Graadminuten",
        "Compressor (EB101)",
    } <= labels
    assert all(m.value != "–" for m in at.metric if m.label in {"Buiten (BT1)", "Graadminuten"})
    # The simulated pump keeps an energy log, so Nu shows the estimated COP of the last hour and of today.
    power = next(m for m in at.metric if m.label.startswith("Elektrisch vermogen"))
    assert re.fullmatch(r"COP-schatting \d+,\d · dag \d+,\d", power.delta or ""), power.delta


def test_registers_page_import_tab(filled, monkeypatch):
    export = filled / "register_export.txt"
    export.write_text(
        "Title\tRegister type\tRegister\tDivision factor\tUnit\tSize of variable\tMin value\tMax value\tDefault value\n"
        "Current outdoor temperature (BT1)\tMODBUS_INPUT_REGISTER\t1\t10\t°C\ts16\t0\t0\t0\n"
        "Hot water charging (BT6)\tMODBUS_INPUT_REGISTER\t9\t10\t°C\ts16\t0\t0\t0\n"
        "Pump speed (GP12)\tMODBUS_INPUT_REGISTER\t3000\t1\t%\tu8\t0\t0\t0\n",
        encoding="utf-8",
    )
    try:
        at = run_view("registers", filled, monkeypatch)
        assert not at.exception, at.exception
        assert any("2 registers" not in t.value and "3 registers" in t.value for t in at.caption)
    finally:
        export.unlink()


def test_not_configured_points_to_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("HEATZIE_SIMULATE", "false")
    monkeypatch.delenv("NIBE_HOST", raising=False)
    for key, value in env(tmp_path).items():
        if key != "HEATZIE_SIMULATE":
            monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    at = AppTest.from_string("from heatzie.ui.views import now\nnow.render()\n", default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    assert any("nog geen warmtepomp" in w.value.lower() for w in at.warning)


def test_settings_page_saves_and_notifies_collector(tmp_path, monkeypatch):
    import json

    from heatzie.db.store import Store

    at = run_view("settings", tmp_path, monkeypatch)
    at.radio[0].set_value("pump")
    at.text_input[0].set_value("http://192.0.2.10/")  # documentation address; scheme and slash are stripped
    at.slider[0].set_value(20)
    at.button[0].click()
    at.run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["NIBE_HOST"] == "192.0.2.10"
    assert saved["HEATZIE_SIMULATE"] == "false"
    assert saved["POLL_INTERVAL"] == "20"
    assert saved["HEATZIE_PROFILES"] == "nibe/smo_s40,nibe/s2060_6"
    assert Store(tmp_path / "heatzie.sqlite").meta().get("settings_saved_at")


def test_settings_page_requires_address_for_pump(tmp_path, monkeypatch):
    at = run_view("settings", tmp_path, monkeypatch)
    at.radio[0].set_value("pump")
    at.text_input[0].set_value("")
    at.button[0].click()
    at.run()
    assert at.error and not (tmp_path / "settings.json").exists()


def test_compressor_page_shows_runs(filled, monkeypatch):
    at = run_view("compressor", filled, monkeypatch)
    metrics = {m.label: m.value for m in at.metric}
    # The simulated weather decides how many runs there are today; there are always some in three days.
    assert "Starts vandaag" in metrics
    # With pressures and a refrigerant the real superheat replaces the suction-minus-evaporator indication.
    assert {"Oververhitting", "Condensor − aanvoer", "Hoogste persgas"} <= set(metrics)
    assert "Zuiggas − verdamper" not in metrics
    assert metrics["Mediaan run"].endswith("min")


def test_flow_page_shows_delta_t(filled, monkeypatch):
    at = run_view("flow", filled, monkeypatch)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["ΔT nu"].endswith(" K")
    assert "Mediaan ΔT verwarming" in metrics or "Mediaan ΔT warm water" in metrics
    # The simulated split has the condenser sensors: the ΔT is taken over the heat pump, not the heating.
    assert any("ΔT over de warmtepomp zelf" in cap.value for cap in at.caption)


def test_hot_water_page_lists_charges(filled, monkeypatch):
    at = run_view("hot_water", filled, monkeypatch)
    assert {"Ladingen", "Afkoeling: stilstand en tappen"} <= {h.value for h in at.subheader}
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Stilstandsverlies"].endswith("K/uur")
    table = at.dataframe[0].value
    assert len(table) > 0
    # A charge at the edge of the simulated history can lack readings; the page shows those cells empty. The oldest
    # charge (last row, newest first) may have begun before the history did, and the newest may still be running
    # when the history ends (the history ends at the time the tests run): neither need show a rise, so skip both.
    measured = table.iloc[1:-1].dropna(subset=["Laad voor (°C)", "Laad na (°C)"])
    assert len(measured) > 0
    assert (measured["Laad na (°C)"] > measured["Laad voor (°C)"]).all()


def test_energy_splits_heating_and_hot_water(filled, monkeypatch):
    from heatzie.ui import common as c
    from heatzie.ui.views import energy

    for key, value in env(filled).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    daily = energy.per_day.__wrapped__(c.Data.load(), 0)
    assert (daily[energy.KWH_DHW] > 0).any()
    assert (daily[energy.KWH_HEAT] + daily[energy.KWH_DHW]).round(6).equals(daily["kWh"].round(6))
    assert (daily[energy.HOURS_DHW] <= daily["Compressor (uur)"] + 1e-9).all()


def test_settings_page_offers_seen_room_sensors(filled, monkeypatch):
    at = run_view("settings", filled, monkeypatch)
    assert [t.label for t in at.tabs] == ["Warmtepomp", "Kamersensoren", "kWh-meter", "Installatie"]
    # The simulator's rooms are listed (saving is not clicked here: it would write into profiles/user).
    assert any(b.label == "Kamersensoren opslaan" for b in at.button)


def test_rooms_page_shows_a_card_per_room_and_their_history(filled, monkeypatch):
    at = run_view("rooms", filled, monkeypatch)
    import base64
    import re

    html = "".join(h.proto.body for h in at.get("html"))
    assert "Aanvoer" in html and "Retour" in html  # the strip with what the pump delivers
    drawing = re.search(r'src="data:image/svg\+xml;base64,([^"]+)" alt="Het huis"', html)
    svg = base64.b64decode(drawing.group(1)).decode()
    for room in ("Woonkamer", "Slaapkamer", "Badkamer", "Keuken"):
        assert room in svg
    assert "°C" in svg and "💧" in svg
    assert "Begane grond" in svg and "VOORZIJDE" in svg  # the simulator's example layout
    assert "HELE HUIS" in svg and "gem." in svg  # the means
    summary = at.dataframe[0].value
    assert list(summary["Kamer"]) == ["Woonkamer", "Slaapkamer", "Badkamer"]
    assert summary["Gem. (°C)"].between(15, 25).all()


def test_house_page_only_with_room_sensors():
    from heatzie.ui.pages import PAGES, menu

    def shown(has_rooms):
        return [p for items in menu(has_rooms).values() for p in items]

    assert PAGES["huis"] in shown(True) and PAGES["huis"] not in shown(False)
    assert len(shown(False)) == len(PAGES) - 1


def test_menu_groups_every_view_once_and_keeps_old_addresses():
    from heatzie.ui import pages as menu_pages
    from heatzie.ui.pages import FORWARDS, PAGES, pages

    modules = [v.render.__module__.rsplit(".", 1)[1] for _, v in menu_pages.VIEWS.values()]
    assert sorted(modules) == sorted(VIEWS)
    paths = [p.url_path for p in pages(True)]
    assert len(paths) == len(set(paths))
    old = {
        "stooklijn",
        "graadminuten",
        "aanvoer-retour",
        "compressor",
        "ontdooien",
        "sg-ready",
        "per-temperatuur",
        "historie",
        "registers",
    }
    assert set(FORWARDS) == old and len(PAGES) == 9


def test_start_page_answers_on_its_own_name_too():
    from heatzie.ui.pages import HOME, PAGES, pages

    assert PAGES["nu"].url_path == "nu"  # not the default page: Streamlit would serve that only at "/"
    assert HOME.url_path == "" and HOME in pages(False)


def test_group_shows_the_view_from_the_url(filled, monkeypatch):
    for key, value in env(filled).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    st.cache_data.clear()
    at = AppTest.from_string(
        "from heatzie.ui.pages import PAGES, _render_group, GROUPS\n"
        "group = next(g for gs in GROUPS.values() for g in gs if g.slug == 'verwarming')\n"
        "_render_group(group)()\n",
        default_timeout=30,
    )
    at.query_params["weergave"] = "graadminuten"
    at.run()
    assert not at.exception
    assert [h.value for h in at.header] == ["Graadminuten"]
    at.query_params["weergave"] = "onbekend"
    at.run()
    assert [h.value for h in at.header] == ["Graadminuten"]  # the last choice stays


def test_setting_changes_and_notes_become_marks(filled, monkeypatch, tmp_path):
    import shutil

    from heatzie.ui import common as c

    data_dir = tmp_path / "copy"
    shutil.copytree(filled, data_dir)
    for key, value in env(data_dir).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    data = c.Data.load()
    store = data.store
    last = max(ts for ts, _, _ in store.changes(["heating_curve_s1"], 0))
    store.insert_changes(last + 60, [("heating_curve_s1", 7.0)])
    store.add_note(last + 120, "filter schoongemaakt")

    changes = data.setting_changes(0, ("heating_curve",))
    assert changes["text"].tolist()[-1] == "Stooklijn 6 → 7"
    assert data.setting_changes(0, ("dhw_mode",)).empty
    marks = data.marks(0, ("heating_curve",))
    assert marks["kind"].tolist()[-2:] == ["setting", "note"]

    at = run_view("changes", data_dir, monkeypatch)
    assert not at.exception, at.exception
    assert any("Stooklijn" in str(df.value) for df in at.dataframe)


def test_chart_tooltips_show_whole_trace_names():
    import plotly.graph_objects as go

    from heatzie.ui import common as c

    fig = c.layout(go.Figure(go.Scatter(x=[1], y=[1], name="Vloeistofleiding (EB101-BT15)")))
    assert fig.layout.hoverlabel.namelength == -1


def test_logbook_keeps_the_chosen_time_and_edits_a_note(monkeypatch, tmp_path):
    import datetime as dt

    from heatzie.db.store import Store

    at = run_view("changes", tmp_path, monkeypatch)
    at.date_input(key="note_day").set_value(dt.date(2026, 12, 1))
    at.time_input(key="note_time").set_value(dt.time(7, 42))
    at.text_input(key="note_text").set_value("filter schoongemaakt")
    at.button(key="FormSubmitter:note-Toevoegen").click().run()
    assert not at.exception, at.exception
    store = Store(tmp_path / "heatzie.sqlite")
    note_id, ts, text = store.notes()[0]
    assert text == "filter schoongemaakt"
    assert dt.datetime.fromtimestamp(ts, dt.UTC).strftime("%H:%M") == "06:42"  # 07:42 in Amsterdam

    at.button(key=f"note_edit_{note_id}").click().run()
    at.time_input(key=f"note_time_{note_id}").set_value(dt.time(9, 5))
    at.text_input(key=f"note_text_{note_id}").set_value("filter vervangen")
    at.button(key=f"FormSubmitter:note_form_{note_id}-Opslaan").click().run()
    assert not at.exception, at.exception
    _, ts, text = store.notes()[0]
    assert text == "filter vervangen"
    assert dt.datetime.fromtimestamp(ts, dt.UTC).strftime("%H:%M") == "08:05"


def test_estimated_cop_needs_enough_electricity():
    import pandas as pd

    from heatzie.ui.views.energy import MIN_COP_KWH, cop

    assert cop(9.0, 3.0) == 3.0
    assert cop(1.0, MIN_COP_KWH / 2) is None
    per_day = cop(pd.Series([9.0, 1.0]), pd.Series([3.0, 0.1]))
    assert per_day.iloc[0] == 3.0 and pd.isna(per_day.iloc[1])


def test_last_hour_adds_aux_and_needs_the_whole_log():
    from heatzie.ui.views.energy import last_hour

    class Fake:
        def __init__(self, values):
            self.values = values

        def has(self, *roles):
            return all(r in self.values for r in roles)

        def value(self, role):
            return self.values.get(role)

    log = {
        "heat_produced_heating": 3.0,
        "heat_produced_dhw": 0.0,
        "energy_used_heating": 0.8,
        "energy_used_dhw": 0.0,
        "aux_energy_heating": 0.2,
    }
    assert last_hour(Fake(log)) == (3.0, 1.0)
    assert last_hour(Fake({k: v for k, v in log.items() if k != "energy_used_dhw"})) is None
    assert last_hour(Fake({**log, "heat_produced_dhw": None})) is None


def test_run_lengths_split_long_runs_and_sum_hours():
    import pandas as pd

    from heatzie.ui.views.compressor import LENGTH_NAMES, length_bins

    runs = pd.DataFrame({"minutes": [25.0, 150.0, 1300.0, 1500.0, 7.0], "purpose": ["verwarming"] * 4 + ["warm water"]})
    bins = length_bins(runs)
    heat = bins[bins["purpose"] == "verwarming"].set_index("class")
    assert list(heat.index) == LENGTH_NAMES  # every class, also the empty ones
    assert heat.loc["20–30", "runs"] == 1 and heat.loc["2–4 uur", "runs"] == 1
    assert heat.loc["8–24 uur", "runs"] == 1 and heat.loc["> 1 dag", "runs"] == 1
    assert heat.loc["> 1 dag", "hours"] == 25
    assert heat["runs"].sum() == 4 and "onbekend" not in set(bins["purpose"])
    assert bins[bins["purpose"] == "warm water"].set_index("class").loc["5–10", "runs"] == 1


def test_status_line_names_blockings_and_more_hot_water():
    from heatzie.ui.views.now import status_line

    class Data:
        def __init__(self, **values):
            self.values = values

        def value(self, role):
            return self.values.get(role)

        def reg(self, role):
            return None

    line = status_line(Data(compressor_hz=0.0, external_blocking=1.0, aux_step_blocking=1.0, dhw_more=1.0))
    assert line == "compressor uit · extern geblokkeerd · bijverwarming geblokkeerd · meer warm water"
    assert "geblokkeerd" not in status_line(Data(compressor_hz=30.0, external_blocking=0.0, aux_blocked=0.0))


def test_sg_ready_page_lists_blockings(filled, monkeypatch):
    at = run_view("sg_ready", filled, monkeypatch)
    assert not at.exception
    assert "Blokkeringen" in {h.value for h in at.subheader}
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Pomp geblokkeerd"] in ("ja", "nee")


class _Values:
    def __init__(self, **values):
        self.values = values

    def value(self, role):
        return self.values.get(role)


def test_own_curve_only_when_it_is_the_curve_in_use():
    from heatzie.ui.views.heating_curve import auto_mode_text, own_curve

    points = {f"own_curve_p{n}": v for n, v in zip(range(1, 8), (45, 40, 35, 32, 26, 15, 15), strict=True)}
    own = own_curve(_Values(heating_curve=0, **points))
    assert own is not None and own[-30] == 45 and own[0] == 32 and own[30] == 15
    assert own_curve(_Values(heating_curve=4, **points)) is None  # a NIBE curve is in use, not the own one
    assert auto_mode_text(_Values(auto_heating_start=17.0, auto_aux_stop=5.0)) == (
        "Automodus: de pomp verwarmt pas onder 17 °C buiten en de bijverwarming mag alleen onder 5 °C bijspringen."
    )
    assert auto_mode_text(_Values()) is None


def test_heating_curve_page_shows_auto_mode_limits(filled, monkeypatch):
    import json

    at = run_view("heating_curve", filled, monkeypatch)
    assert not at.exception
    assert any(cap.value.startswith("Automodus:") for cap in at.caption)
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any("verwarmen onder 17" in (a.get("text") or "") for a in spec["layout"].get("annotations", []))


def test_compressor_page_shows_pressures_and_lifetime(filled, monkeypatch):
    at = run_view("compressor", filled, monkeypatch)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Oververhitting"].endswith(" K") and metrics["Onderkoeling"].endswith(" K")
    assert "Draaiuren totaal" in metrics and "Starts totaal" in metrics
    assert any("Koudemiddel R290" in cap.value for cap in at.caption)
    import json

    charts = [json.loads(ch.proto.spec) for ch in at.get("plotly_chart")]
    pressures = next(ch for ch in charts if "Drukken" in str(ch["layout"].get("title", "")))
    assert len(pressures["data"]) >= 2 and all(len(t["x"]) > 10 for t in pressures["data"][:2])


def test_sensor_that_stays_zero_is_flagged(tmp_path):
    from heatzie.db.store import Store
    from heatzie.profiles.model import Register
    from heatzie.ui.views.registers import always_zero

    store = Store(tmp_path / "z.sqlite")
    now = 1_800_000_000
    for i in range(30):
        ts = now - 3600 * 12 + i * 600
        store.insert_samples(
            ts, [("bt29", 0.0), ("bt3", 22.5 if i else 0.0), ("starts", 0.0), ("bt99", 0.0 if i < 3 else None)]
        )

    def reg(rid, unit):
        return Register(id=rid, name=rid, address=1, function="input", type="s16", unit=unit, group="g")

    regs = [reg("bt29", "°C"), reg("bt3", "°C"), reg("starts", ""), reg("bt99", "°C")]
    # bt3 was 0 once but not always; a counter may well be 0; bt99 has too few samples to judge.
    assert always_zero(store, regs, now) == {"bt29"}


def test_next_periodic_increase():
    import pandas as pd

    from heatzie.ui.views.hot_water import next_periodic_text

    last = pd.Timestamp("2026-12-14 02:00")
    assert next_periodic_text(last, 7.0) == " De volgende is rond 21-12 (elke 7 dagen)."
    assert next_periodic_text(last, None) == ""


def test_outdoor_average_and_total_aux_hours_are_shown(filled, monkeypatch):
    at = run_view("heating_curve", filled, monkeypatch)
    assert not at.exception
    outdoor = next(m for m in at.metric if m.label.startswith("Buiten"))
    assert "gemiddeld" in outdoor.proto.delta
    at = run_view("energy", filled, monkeypatch)
    aux = next(m for m in at.metric if m.label == "Bijverwarming vandaag")
    assert aux.proto.delta.startswith("totaal ")


def test_energy_page_shows_cop_since_installation(filled, monkeypatch):
    at = run_view("energy", filled, monkeypatch)
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert float(metrics["Geschatte COP, sinds installatie"].replace(",", ".")) > 1
    assert metrics["Warmte totaal (schatting pomp)"].endswith(" kWh")
    assert any("Tot. productie" in cap.value for cap in at.caption)


def test_firmware_update_shows_as_a_change(filled, tmp_path, monkeypatch):
    import shutil

    from heatzie.ui import common as c

    data_dir = tmp_path / "copy"
    shutil.copytree(filled, data_dir)
    for key, value in env(data_dir).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    data = c.Data.load()
    last = max(ts for ts, _, _ in data.store.changes(["eb100_version"], 0))
    data.store.insert_changes(last + 60, [("eb100_version", 1041.0)])
    changes = data.setting_changes(0, ("controller_version",))
    assert changes["text"].tolist() == ["Softwareversie regelaar 1039 → 1041"]


def test_degree_minutes_at_compressor_starts():
    import pandas as pd

    from heatzie.ui.views.degree_minutes import compressor_starts, observed_start

    idx = pd.date_range("2026-12-17", periods=8, freq="min")
    df = pd.DataFrame(
        {"compressor_hz": [30, 0, 0, 25, 30, 0, 28, 0], "degree_minutes": [-10, -40, -58, -65, -50, -45, -62, -20]},
        index=idx,
    )
    starts = compressor_starts(df)
    assert starts.tolist() == [-65, -62]  # running at the first sample is no start
    assert observed_start(starts) == -63.5
    assert observed_start(starts.iloc[:1]) is None


def test_degree_minutes_page_marks_compressor_starts(filled, monkeypatch):
    import json

    at = run_view("degree_minutes", filled, monkeypatch)
    assert not at.exception
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any(t.get("name") == "Compressorstart" for t in spec["data"])
