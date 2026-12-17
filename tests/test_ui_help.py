"""Every page opens with a short introduction, and the key terms carry a (?) explanation."""

import pytest

from heatzie.ui.glossary import HELP
from test_ui_pages import VIEWS, run_view

# Pages that say something else first when there is nothing to show (no data yet, or no room sensors).
NEEDS_DATA = {"rooms"}


@pytest.mark.parametrize("view", [v for v in VIEWS if v not in NEEDS_DATA])
def test_every_page_has_an_introduction(view, tmp_path, monkeypatch):
    at = run_view(view, tmp_path, monkeypatch)
    assert at.caption, f"{view} has no introduction"
    assert len(at.caption[0].value) > 60


def test_rooms_page_has_an_introduction(monkeypatch, tmp_path_factory):
    from heatzie.collector.service import backfill_simulation
    from heatzie.config import Settings
    from test_ui_pages import env

    tmp = tmp_path_factory.mktemp("help")
    backfill_simulation(Settings.from_env(env(tmp)), days=1, step_s=600)
    at = run_view("rooms", tmp, monkeypatch)
    assert "kamersensoren" in at.caption[0].value.lower()


def test_now_page_explains_its_figures(tmp_path, monkeypatch):
    at = run_view("now", tmp_path, monkeypatch)
    helped = {m.label: m.help for m in at.metric}
    assert helped["Graadminuten"] == HELP["degree_minutes"]
    assert helped["Bijverwarming"] == HELP["aux_heater"]


def test_glossary_covers_the_beginner_terms():
    for term in ("degree_minutes", "heating_curve", "aux_heater", "sg_ready", "defrost", "lift", "degree_days"):
        assert len(HELP[term]) > 40
