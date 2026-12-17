"""Settings from environment variables (see .env.example) and the settings page.

The connection settings can also be set in the UI. Those are stored as
``<data dir>/settings.json`` and take precedence over the environment, which
then only provides the starting values.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(ValueError):
    pass


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _default_profile_dir() -> Path:
    cwd = Path.cwd() / "profiles"
    if cwd.is_dir():
        return cwd
    # Running from a source checkout: <repo>/src/heatzie/config.py -> <repo>/profiles
    return Path(__file__).resolve().parents[2] / "profiles"


# Environment keys the settings page can change.
UI_KEYS = (
    "NIBE_HOST",
    "NIBE_PORT",
    "NIBE_UNIT_ID",
    "POLL_INTERVAL",
    "HEATZIE_SIMULATE",
    "HEATZIE_PROFILES",
    "MQTT_HOST",
    "MQTT_PORT",
    "MQTT_USER",
    "MQTT_PASSWORD",
    "MQTT_BASE_TOPIC",
    "MQTT_PUBLISH",
    "MQTT_PUBLISH_TOPIC",
    "HEATZIE_DHW_VOLUME",
    "HEATZIE_AUX_STEP_KW",
    "HEATZIE_DEGREE_DAY_BASE",
    "HEATZIE_TARIFF",
    "HOMEWIZARD_HOST",
)
# Of those, the ones that only describe the installation for the UI: saving them needs no reconnect.
INSTALLATION_KEYS = ("HEATZIE_DHW_VOLUME", "HEATZIE_AUX_STEP_KW", "HEATZIE_DEGREE_DAY_BASE", "HEATZIE_TARIFF")
UI_SETTINGS_FILE = "settings.json"


def ui_settings_path(data_dir: Path) -> Path:
    return data_dir / UI_SETTINGS_FILE


def load_ui_settings(data_dir: Path) -> dict[str, str]:
    """Settings saved from the UI; empty when there are none or the file is unreadable."""
    try:
        raw = json.loads(ui_settings_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: str(v) for k, v in raw.items() if k in UI_KEYS and v is not None}


def save_ui_settings(data_dir: Path, values: dict[str, str]) -> None:
    """Write atomically, so the collector never reads half a file."""
    data_dir.mkdir(parents=True, exist_ok=True)
    clean = {k: str(v) for k, v in values.items() if k in UI_KEYS}
    tmp = ui_settings_path(data_dir).with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(ui_settings_path(data_dir))


def update_ui_settings(data_dir: Path, values: dict[str, str]) -> None:
    """Change some settings and keep the others saved from the UI (the page has more than one form)."""
    save_ui_settings(data_dir, {**load_ui_settings(data_dir), **values})


def clear_ui_settings(data_dir: Path) -> None:
    ui_settings_path(data_dir).unlink(missing_ok=True)


@dataclass(frozen=True)
class Settings:
    nibe_host: str | None
    nibe_port: int | None
    nibe_unit_id: int | None
    poll_interval: float
    simulate: bool
    sim_speed: float
    profiles: list[str]
    profile_dir: Path
    data_dir: Path
    raw_retention_days: float
    agg_retention_days: float
    timezone: str = "Europe/Amsterdam"
    sim_history_days: float = 0  # simulator: fill this many days of history on first start
    from_ui: tuple[str, ...] = ()  # keys whose value comes from the settings page
    # Room sensors via MQTT (optional); base topics separated by commas, empty: every topic
    mqtt_host: str | None = None
    mqtt_port: int = 1883
    mqtt_user: str | None = None
    mqtt_password: str | None = None
    mqtt_base_topic: str = "zigbee2mqtt"
    mqtt_max_age_s: float = 7200
    # Publish every poll's values to the same broker, for Node-RED and the like (optional)
    mqtt_publish: bool = False
    mqtt_publish_topic: str = "heatzie"
    # The installation, for estimates in the UI; None when unknown.
    dhw_volume_l: float | None = None  # hot water cylinder content, litres
    aux_step_kw: float | None = None  # electric power of one additional heat (ELK) step, kW
    degree_day_base: float = 18.0  # °C, base for heating degree days
    event_retention_days: float | None = None  # None: as long as the aggregates
    tariff_eur_kwh: float | None = None  # fixed electricity price per kWh, all-in
    # External kWh meter (HomeWizard, local API); None: none
    meter_host: str | None = None

    @property
    def configured(self) -> bool:
        """True when there is something to read from: the simulator or a heat pump address."""
        return self.simulate or bool(self.nibe_host)

    @property
    def tz(self) -> ZoneInfo:
        """Time zone for local days and clock times; Europe/Amsterdam when TZ is unknown."""
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("Europe/Amsterdam")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "heatzie.sqlite"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        data_dir = Path(env.get("HEATZIE_DATA_DIR") or "data")
        ui = load_ui_settings(data_dir)
        env.update(ui)

        def num(key: str, default: float) -> float:
            try:
                return float(env.get(key) or default)
            except ValueError as exc:
                raise ConfigError(f"{key} must be a number, got {env[key]!r}") from exc

        def optional_num(key: str) -> float | None:
            """Unset, empty and 0 mean "unknown"."""
            return num(key, 0) or None if env.get(key) else None

        def optional_int(key: str) -> int | None:
            """Unset, empty and 0 all mean "use the profile's value"."""
            if not env.get(key):
                return None
            return int(num(key, 0)) or None

        settings = cls(
            nibe_host=(env.get("NIBE_HOST") or "").strip() or None,
            nibe_port=optional_int("NIBE_PORT"),
            nibe_unit_id=optional_int("NIBE_UNIT_ID"),
            poll_interval=num("POLL_INTERVAL", 30),
            simulate=_bool(env.get("HEATZIE_SIMULATE")),
            sim_speed=num("HEATZIE_SIM_SPEED", 1),
            profiles=[
                p.strip() for p in (env.get("HEATZIE_PROFILES") or "nibe/smo_s40,nibe/s2060_6").split(",") if p.strip()
            ],
            profile_dir=Path(env["HEATZIE_PROFILE_DIR"]) if env.get("HEATZIE_PROFILE_DIR") else _default_profile_dir(),
            data_dir=data_dir,
            raw_retention_days=num("HEATZIE_RAW_RETENTION_DAYS", 7),
            agg_retention_days=num("HEATZIE_AGG_RETENTION_DAYS", 730),
            timezone=(env.get("TZ") or "Europe/Amsterdam").strip(),
            sim_history_days=num("HEATZIE_SIM_HISTORY_DAYS", 0),
            from_ui=tuple(sorted(ui)),
            mqtt_host=(env.get("MQTT_HOST") or "").strip() or None,
            mqtt_port=int(num("MQTT_PORT", 1883)),
            mqtt_user=(env.get("MQTT_USER") or "").strip() or None,
            mqtt_password=env.get("MQTT_PASSWORD") or None,
            # Unset: Zigbee2MQTT's default. Set but empty: listen to every topic on the broker.
            mqtt_base_topic=(
                "zigbee2mqtt" if env.get("MQTT_BASE_TOPIC") is None else env["MQTT_BASE_TOPIC"].strip().strip("/")
            ),
            mqtt_max_age_s=num("MQTT_MAX_AGE", 7200),
            mqtt_publish=_bool(env.get("MQTT_PUBLISH")),
            mqtt_publish_topic=(env.get("MQTT_PUBLISH_TOPIC") or "").strip().strip("/") or "heatzie",
            dhw_volume_l=optional_num("HEATZIE_DHW_VOLUME"),
            aux_step_kw=optional_num("HEATZIE_AUX_STEP_KW"),
            degree_day_base=num("HEATZIE_DEGREE_DAY_BASE", 18),
            tariff_eur_kwh=optional_num("HEATZIE_TARIFF"),
            event_retention_days=optional_num("HEATZIE_EVENT_RETENTION_DAYS"),
            meter_host=(env.get("HOMEWIZARD_HOST") or "").strip() or None,
        )
        if any(c in settings.mqtt_publish_topic for c in "#+"):
            raise ConfigError("MQTT_PUBLISH_TOPIC may not contain the wildcards # or +")
        if settings.poll_interval < 5:
            raise ConfigError("POLL_INTERVAL below 5 s is too aggressive for a NIBE controller")
        return settings

    def require_source(self) -> None:
        if not self.configured:
            raise ConfigError(
                "No heat pump configured: set NIBE_HOST (or HEATZIE_SIMULATE=true), or use the settings page in the UI."
            )
