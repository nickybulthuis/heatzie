import io

import pandas as pd
import pytest
from PIL import Image

from heatzie.plan import (
    MAX_SIDE,
    Marker,
    Plan,
    PlanError,
    image_uri,
    load_plan,
    prepare_image,
    remove_image,
    save_image,
    save_markers,
)


def png(w: int, h: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(out, "PNG")
    return out.getvalue()


def test_markers_are_checked():
    assert Plan(None, (Marker("reg:a", 10, 20), Marker("mqtt:b", 0, 100))).problems() == []
    assert any("buiten de plaat" in p for p in Plan(None, (Marker("reg:a", 101, 5),)).problems())
    assert any("meer dan eens" in p for p in Plan(None, (Marker("reg:a", 1, 1), Marker("reg:a", 2, 2))).problems())
    assert any("Onbekende" in p for p in Plan(None, (Marker("x", 1, 1),)).problems())


def test_image_and_markers_are_saved_apart(tmp_path):
    assert load_plan(tmp_path) == Plan()
    plan = save_image(tmp_path, "huis.png", png(40, 20))
    assert plan.image == "plan.png" and (tmp_path / "plan.png").exists()
    save_markers(tmp_path, (Marker("mqtt:Woonkamer", 30, 60, "Woonkamer"),))
    # A new picture keeps the markers and replaces the old file.
    plan = save_image(tmp_path, "huis.svg", b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 2"/>')
    assert plan.image == "plan.svg" and not (tmp_path / "plan.png").exists()
    assert load_plan(tmp_path).markers == (Marker("mqtt:Woonkamer", 30, 60, "Woonkamer"),)
    assert image_uri(tmp_path, plan).startswith("data:image/svg+xml;base64,")
    with pytest.raises(PlanError):
        save_markers(tmp_path, (Marker("reg:a", 150, 0),))
    plan = remove_image(tmp_path)
    assert plan.image is None and image_uri(tmp_path, plan) is None and len(plan.markers) == 1


def test_large_images_are_scaled_down_and_bad_ones_refused():
    ext, data = prepare_image("Huis.PNG", png(MAX_SIDE * 2, MAX_SIDE))
    assert ext == "png" and Image.open(io.BytesIO(data)).size == (MAX_SIDE, MAX_SIDE // 2)
    small = png(10, 10)
    assert prepare_image("a.png", small) == ("png", small)
    for name, data in (("a.gif", small), ("a.png", b"not an image"), ("a.svg", b"<html></html>")):
        with pytest.raises(PlanError):
            prepare_image(name, data)


def test_image_name_cannot_point_outside_the_data_dir(tmp_path):
    (tmp_path.parent / "secret.png").write_bytes(b"x")
    assert image_uri(tmp_path, Plan("../secret.png")) is None


def test_edited_marker_table():
    from heatzie.ui.views.settings import edited_markers

    table = pd.DataFrame(
        [
            {"Sensor": "Woonkamer", "X (%)": 12.345, "Y (%)": None, "Label": None},
            {"Sensor": "Buiten (BT1)", "X (%)": 90, "Y (%)": 5, "Label": " Buiten "},
            {"Sensor": None, "X (%)": 1, "Y (%)": 1, "Label": ""},
        ]
    )
    assert edited_markers(table, {"Woonkamer": "mqtt:Woonkamer", "Buiten (BT1)": "reg:bt1"}) == (
        Marker("mqtt:Woonkamer", 12.35, 50.0, ""),
        Marker("reg:bt1", 90.0, 5.0, "Buiten"),
    )
