"""Your own picture of the house, with sensors placed on it.

A plan is an image (a floor plan, a cut-away drawing, a 3D render, a photo),
a list of markers and a list of flows. Without an image of your own the
built-in isometric house is used (``heatzie.ui.iso_house``).

A marker places one sensor at a position given in percent of the
image's width and height (0, 0 is the top left), so it stays in place at any
screen size. A marker points either at one register of the pump
(``reg:<id>``, one value) or at a Zigbee2MQTT device (``mqtt:<device>``, every
value recorded from it: temperature and humidity together).

A flow is a line through a few points (in percent as well) along which light
runs while the heat pump does what the flow stands for: heating (supply and
return) or hot water.

Stored in the data directory: ``plan.json`` and the image as ``plan.<ext>``.
Raster images are scaled down to at most ``MAX_SIDE`` pixels on upload so the
page stays light.
"""

from __future__ import annotations

import base64
import io
import json
from dataclasses import asdict, dataclass
from pathlib import Path

PLAN_FILE = "plan.json"
IMAGE_STEM = "plan"
MAX_SIDE = 2000  # px; larger raster images are scaled down
MAX_UPLOAD = 10 * 1024 * 1024  # bytes
MAX_SVG = 2 * 1024 * 1024  # bytes; SVG is kept as it is
MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "svg": "image/svg+xml"}


FLOW_KINDS = {"supply": "Aanvoer", "return": "Retour", "hot_water": "Warm water"}


class PlanError(ValueError):
    """An image or marker that cannot be used; the message is Dutch, for the settings page."""


@dataclass(frozen=True)
class Marker:
    target: str  # "reg:<register id>" or "mqtt:<device>"
    x: float  # percent of the image width, from the left
    y: float  # percent of the image height, from the top
    label: str = ""  # empty: the sensor's own name

    @property
    def kind(self) -> str:
        return self.target.split(":", 1)[0]

    @property
    def key(self) -> str:
        return self.target.split(":", 1)[1] if ":" in self.target else ""


@dataclass(frozen=True)
class Flow:
    kind: str  # one of FLOW_KINDS
    points: tuple[tuple[float, float], ...]  # (x, y) in percent, at least two

    def points_text(self) -> str:
        return "; ".join(f"{x:g}, {y:g}" for x, y in self.points)


def parse_points(text: str) -> tuple[tuple[float, float], ...]:
    """'10, 80; 30 80; 30,40' -> ((10, 80), (30, 80), (30, 40)). Raises PlanError on anything else."""
    points = []
    for part in str(text or "").replace("\n", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        numbers = part.replace(",", " ").split()
        if len(numbers) != 2:
            raise PlanError(f"'{part}' is geen punt: schrijf X, Y (bijv. 20, 75).")
        try:
            x, y = float(numbers[0]), float(numbers[1])
        except ValueError as exc:
            raise PlanError(f"'{part}' is geen punt: schrijf X, Y (bijv. 20, 75).") from exc
        points.append((x, y))
    return tuple(points)


@dataclass(frozen=True)
class Plan:
    image: str | None = None  # file name in the data directory; None: the built-in house
    markers: tuple[Marker, ...] = ()
    flows: tuple[Flow, ...] = ()
    size: tuple[int, int] | None = None  # the image's width and height in px, for drawing flows on it

    def problems(self) -> list[str]:
        errors = []
        for i, f in enumerate(self.flows, 1):
            if f.kind not in FLOW_KINDS:
                errors.append(f"Stroom {i}: onbekende soort '{f.kind}'.")
            if len(f.points) < 2:
                errors.append(f"Stroom {i}: geef minstens twee punten.")
            if any(not (0 <= x <= 100 and 0 <= y <= 100) for x, y in f.points):
                errors.append(f"Stroom {i}: een punt ligt buiten de plaat (X en Y tussen 0 en 100).")
        for m in self.markers:
            if m.kind not in ("reg", "mqtt") or not m.key:
                errors.append(f"Onbekende sensor '{m.target}'.")
            if not (0 <= m.x <= 100 and 0 <= m.y <= 100):
                errors.append(f"De positie van '{m.label or m.key}' ligt buiten de plaat (X en Y tussen 0 en 100).")
        targets = [m.target for m in self.markers]
        for dup in sorted({t for t in targets if targets.count(t) > 1}):
            errors.append(f"De sensor '{dup.split(':', 1)[-1]}' staat er meer dan eens op.")
        return errors

    @property
    def configured(self) -> bool:
        """True once markers or flows were saved; until then the built-in house places sensors itself."""
        return bool(self.markers or self.flows)

    def to_json(self) -> str:
        data = {
            "image": self.image,
            "size": list(self.size) if self.size else None,
            "markers": [asdict(m) for m in self.markers],
            "flows": [{"kind": f.kind, "points": [list(p) for p in f.points]} for f in self.flows],
        }
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Plan:
        data = json.loads(text)
        markers = tuple(
            Marker(str(m["target"]), float(m["x"]), float(m["y"]), str(m.get("label") or ""))
            for m in data.get("markers") or []
        )
        flows = tuple(
            Flow(str(f["kind"]), tuple((float(x), float(y)) for x, y in f.get("points") or []))
            for f in data.get("flows") or []
        )
        image = data.get("image")
        size = data.get("size")
        return cls(
            str(image) if image else None,
            markers,
            flows,
            (int(size[0]), int(size[1])) if isinstance(size, list) and len(size) == 2 else None,
        )


def plan_path(data_dir: Path) -> Path:
    return data_dir / PLAN_FILE


def load_plan(data_dir: Path) -> Plan:
    """The saved plan; an empty one when there is none or it cannot be read."""
    try:
        return Plan.from_json(plan_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return Plan()


def _write(path: Path, data: bytes) -> None:
    """Atomically, so the UI never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def save_plan(data_dir: Path, plan: Plan) -> None:
    _write(plan_path(data_dir), plan.to_json().encode())


def save_markers(data_dir: Path, markers: tuple[Marker, ...], flows: tuple[Flow, ...] = ()) -> Plan:
    old = load_plan(data_dir)
    plan = Plan(old.image, markers, flows, old.size)
    problems = plan.problems()
    if problems:
        raise PlanError("\n".join(problems))
    save_plan(data_dir, plan)
    return plan


def svg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from an SVG's viewBox (or width/height attributes), if it has them."""
    import re

    head = data[:8192].decode("utf-8", "ignore")
    tag = re.search(r"<svg\b[^>]*>", head, re.IGNORECASE | re.DOTALL)
    if not tag:
        return None
    box = re.search(r'viewBox\s*=\s*["\']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', tag.group(0))
    if box:
        return max(1, round(float(box.group(1)))), max(1, round(float(box.group(2))))
    w = re.search(r'\bwidth\s*=\s*["\']([\d.]+)', tag.group(0))
    h = re.search(r'\bheight\s*=\s*["\']([\d.]+)', tag.group(0))
    return (max(1, round(float(w.group(1)))), max(1, round(float(h.group(1))))) if w and h else None


def image_size(ext: str, data: bytes) -> tuple[int, int] | None:
    if ext == "svg":
        return svg_size(data)
    from PIL import Image, UnidentifiedImageError

    try:
        return Image.open(io.BytesIO(data)).size
    except (UnidentifiedImageError, OSError):
        return None


def prepare_image(name: str, data: bytes) -> tuple[str, bytes]:
    """Check an uploaded image and scale a raster image down; returns (extension, bytes)."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in MIME:
        raise PlanError("Gebruik een PNG-, JPG-, WebP- of SVG-afbeelding.")
    if len(data) > MAX_UPLOAD:
        raise PlanError(f"De afbeelding is groter dan {MAX_UPLOAD // (1024 * 1024)} MB.")
    if ext == "svg":
        if len(data) > MAX_SVG:
            raise PlanError(f"Een SVG mag hoogstens {MAX_SVG // (1024 * 1024)} MB zijn.")
        if b"<svg" not in data[:4096].lower() and b"<svg" not in data.lower():
            raise PlanError("Dit is geen SVG-afbeelding.")
        return "svg", data
    from PIL import Image, UnidentifiedImageError  # Pillow comes with Streamlit

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise PlanError("Deze afbeelding kan niet gelezen worden.") from exc
    if max(img.size) <= MAX_SIDE:
        return ("jpg" if ext == "jpeg" else ext), data
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    if ext in ("jpg", "jpeg"):
        img.convert("RGB").save(out, "JPEG", quality=88)
        return "jpg", out.getvalue()
    img.save(out, "WEBP" if ext == "webp" else "PNG")
    return ext, out.getvalue()


def save_image(data_dir: Path, name: str, data: bytes) -> Plan:
    """Store an uploaded image as the plan's picture (the markers stay)."""
    ext, prepared = prepare_image(name, data)
    old = load_plan(data_dir)
    file = f"{IMAGE_STEM}.{ext}"
    _write(data_dir / file, prepared)
    if old.image and old.image != file:
        (data_dir / old.image).unlink(missing_ok=True)
    plan = Plan(file, old.markers, old.flows, image_size(ext, prepared))
    save_plan(data_dir, plan)
    return plan


def remove_image(data_dir: Path) -> Plan:
    old = load_plan(data_dir)
    if old.image:
        (data_dir / old.image).unlink(missing_ok=True)
    plan = Plan(None, old.markers, old.flows)
    save_plan(data_dir, plan)
    return plan


def image_uri(data_dir: Path, plan: Plan) -> str | None:
    """The plan's picture as a data: URI, or None when there is none (or it went missing)."""
    if not plan.image or "/" in plan.image or "\\" in plan.image:
        return None
    path = data_dir / plan.image
    try:
        data = path.read_bytes()
    except OSError:
        return None
    mime = MIME.get(path.suffix.lstrip(".").lower(), "application/octet-stream")
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"
