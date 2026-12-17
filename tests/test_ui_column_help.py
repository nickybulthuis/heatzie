"""Every column of every table explains itself: hovering over the title shows what the column means."""

import json

import pytest

from heatzie.ui import common as c
from test_ui_pages import VIEWS, filled, run_view  # noqa: F401  (filled is a fixture)


def unexplained(at) -> list[str]:
    missing = []
    for table in at.dataframe:
        config = json.loads(table.proto.columns or "{}")
        for col in table.value.columns:
            if not (config.get(str(col)) or {}).get("help"):
                missing.append(str(col))
    return missing


@pytest.mark.parametrize("view", VIEWS)
def test_every_column_has_a_tooltip(view, filled, monkeypatch):  # noqa: F811
    at = run_view(view, filled, monkeypatch)
    assert not at.exception, at.exception
    assert not unexplained(at), f"{view}: no tooltip for {unexplained(at)}"


def test_column_help_keeps_an_existing_config():
    config = c.column_help(
        ["Rol", "Eigen", "Onbekend"],
        help={"Eigen": "eigen uitleg"},
        config={"Rol": {"label": "Rol", "width": "small"}},
    )
    assert config["Rol"]["width"] == "small"
    assert config["Rol"]["help"] == c.COLUMN_HELP["Rol"]
    assert config["Eigen"]["help"] == "eigen uitleg"
    assert "Onbekend" not in config


def test_a_table_text_wins_over_the_shared_one():
    assert c.column_help(["Rol"], help={"Rol": "anders"})["Rol"]["help"] == "anders"


@pytest.fixture
def changed(filled, tmp_path, monkeypatch):  # noqa: F811
    """A copy of the simulated data with a changed setting and a note, so the change tables appear."""
    import shutil

    import streamlit as st

    from test_ui_pages import env

    data_dir = tmp_path / "copy"
    shutil.copytree(filled, data_dir)
    for key, value in env(data_dir).items():
        monkeypatch.setenv(key, value)
    st.cache_resource.clear()
    store = c.Data.load().store
    last = max(ts for ts, _, _ in store.changes(["heating_curve_s1"], 0))
    store.insert_changes(last + 60, [("heating_curve_s1", 7.0)])
    store.add_note(last + 120, "filter schoongemaakt")
    return data_dir


@pytest.mark.parametrize("view", ["changes", "history"])
def test_change_tables_have_tooltips(view, changed, monkeypatch):
    at = run_view(view, changed, monkeypatch)
    assert not at.exception, at.exception
    assert at.dataframe
    assert not unexplained(at), unexplained(at)


def test_register_export_tables_have_tooltips(filled, monkeypatch):  # noqa: F811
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
        assert len(at.dataframe) >= 4  # registers, roles, and the export comparison and extra registers
        assert not unexplained(at), unexplained(at)
    finally:
        export.unlink()


def test_pages_build_tables_through_the_helper():
    """New tables go through ``c.table``/``c.editor``, so they get their tooltips (and this test sees them)."""
    from pathlib import Path

    views = Path(c.__file__).parent / "views"
    direct = [
        f"{p.name}:{n}"
        for p in sorted(views.glob("*.py"))
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if any(f"st.{name}(" in line for name in ("dataframe", "data_editor", "table"))
    ]
    assert not direct, direct
