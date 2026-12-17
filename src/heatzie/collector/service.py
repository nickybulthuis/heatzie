"""The collector loop: probe once, then poll the registers that answered.

Runs separately from Streamlit (which only renders) and writes to the database.
One driver instance, reads strictly one after another.

The UI asks for actions through the meta table: a new probe, a profile reload,
or new connection settings (``settings_saved_at``). Without a configured source
the collector waits for settings instead of exiting.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import threading
import time

import pandas as pd

from heatzie import analysis, daily
from heatzie import events as ev
from heatzie.collector.drivers.base import Driver, DriverError
from heatzie.collector.drivers.modbus_tcp import ModbusTcpDriver
from heatzie.collector.drivers.simulator import SimulatedMeter, SimulatedRooms, SimulatorDriver
from heatzie.collector.meter import METER_PROFILE, HomeWizardMeter, Sources
from heatzie.collector.mqtt import MqttSource, RoomSource
from heatzie.collector.probe import ERROR, FOUND, MISSING, NOT_FOUND, probe, read_register
from heatzie.collector.publish import MqttPublisher
from heatzie.config import Settings
from heatzie.db.store import Store
from heatzie.profiles.model import MergedProfile, Register, load_profiles

log = logging.getLogger(__name__)

DOWNSAMPLE_EVERY_S = 3600

# Registers without an enum whose value is still a state, not a measurement.
STATE_ROLES = frozenset({"aux_heater"})


def is_state(reg: Register) -> bool:
    """A register whose every change is logged exactly: a state (priority, SG Ready) or a setting."""
    return reg.enum is not None or reg.role in STATE_ROLES or reg.is_setting


SETTINGS_EVERY_S = 600  # settings hardly change: read them every ten minutes, not every poll


REPROBE_AFTER_FAILED_POLLS = 10
EXAMPLE_ROOMS = "zigbee2mqtt/example_rooms"  # room sensors for the simulator when none are configured
NOT_CONFIGURED = "not configured"
SUMMARY_EVERY_S = 300  # how often the log gets a line with the main values
# Roles in that line, in this order; whatever the profile does not have is left out.
SUMMARY_ROLES = (
    "priority",
    "compressor_hz",
    "degree_minutes",
    "outdoor_temp",
    "supply_temp",
    "supply_target",
    "return_temp",
    "dhw_top",
    "sg_ready_state",
    "aux_heater",
    "alarm",
)


def show(reg: Register, value: float | None) -> str:
    """A value for the log: the enum label, or the number with its unit; '-' when missing."""
    if value is None:
        return "-"
    if reg.enum is not None:
        return reg.enum.get(int(value), f"onbekend ({value:g})")
    return f"{value:g}{' ' + reg.unit if reg.unit else ''}"


def describe(settings: Settings, driver: Driver | None, rooms: RoomSource | None) -> str:
    """Where the collector reads from, for the log; never the password."""
    if driver is None:
        pump = NOT_CONFIGURED
    elif settings.simulate:
        pump = "simulator"
    else:
        pump = f"modbus {settings.nibe_host}"
    if rooms is None:
        room_text = "none"
    elif settings.mqtt_host and not settings.simulate:
        room_text = f"mqtt {settings.mqtt_host}:{settings.mqtt_port}"
    else:
        room_text = getattr(rooms, "name", "?")
    published = (
        f"; publishing to mqtt {settings.mqtt_publish_topic}/#" if settings.mqtt_publish and settings.mqtt_host else ""
    )
    return f"heat pump: {pump}; room sensors: {room_text}{published}"


def load_profile(settings: Settings) -> MergedProfile:
    """The selected profiles plus user overrides; the kWh meter's registers when one is set; the simulator adds
    example room sensors if there are none, and a simulated kWh meter."""
    profiles = list(settings.profiles)
    if (settings.meter_host or settings.simulate) and METER_PROFILE not in profiles:
        profiles.append(METER_PROFILE)
    profile = load_profiles(profiles, settings.profile_dir)
    has_rooms = any(r.role == "room_temp" for r in profile.registers)
    if settings.simulate and not has_rooms and EXAMPLE_ROOMS not in profiles:
        profile = load_profiles([*profiles, EXAMPLE_ROOMS], settings.profile_dir)
    return profile


def make_rooms(settings: Settings, driver: Driver | None) -> RoomSource | None:
    """The sources next to the heat pump: room sensors and the kWh meter, behind one interface."""
    if settings.simulate and isinstance(driver, SimulatorDriver):
        return Sources(SimulatedRooms(driver), SimulatedMeter(driver))
    rooms = _make_room_sensors(settings)
    meter = HomeWizardMeter(settings.meter_host) if settings.meter_host else None
    if meter is None:
        return rooms
    return Sources(rooms, meter)


def _make_room_sensors(settings: Settings) -> RoomSource | None:
    if settings.mqtt_host:
        return MqttSource(
            settings.mqtt_host,
            settings.mqtt_port,
            settings.mqtt_user,
            settings.mqtt_password,
            settings.mqtt_base_topic,
            settings.mqtt_max_age_s,
            skip=(settings.mqtt_publish_topic,),
        )
    return None


def make_publisher(settings: Settings) -> MqttPublisher | None:
    """Publishing every poll to the broker, when switched on and a broker is set."""
    if settings.mqtt_publish and settings.mqtt_host:
        return MqttPublisher(
            settings.mqtt_host,
            settings.mqtt_port,
            settings.mqtt_user,
            settings.mqtt_password,
            settings.mqtt_publish_topic,
        )
    return None


def make_driver(settings: Settings, profile: MergedProfile) -> Driver:
    if settings.simulate:
        return SimulatorDriver(profile, speed=settings.sim_speed)
    settings.require_source()
    options = profile.driver_options
    if settings.nibe_port:
        options = options.model_copy(update={"port": settings.nibe_port})
    if settings.nibe_unit_id:
        options = options.model_copy(update={"unit_id": settings.nibe_unit_id})
    return ModbusTcpDriver(settings.nibe_host, options)  # type: ignore[arg-type]


def _newer(meta: dict[str, object], key: str, since: float) -> bool:
    """Whether the UI set meta ``key`` to a timestamp after ``since``."""
    value = meta.get(key)
    return isinstance(value, (int, float)) and value > since


class Collector:
    def __init__(
        self,
        settings: Settings,
        profile: MergedProfile,
        store: Store,
        driver: Driver | None,
        env: dict[str, str] | None = None,
        rooms: RoomSource | None = None,
        publisher: MqttPublisher | None = None,
    ):
        self.settings = settings
        self.profile = profile
        self.store = store
        self.driver = driver
        self.rooms = rooms
        self.publisher = publisher
        self._env = env  # where new settings are read from; None = os.environ
        self.active: list[Register] = []
        self._stop = threading.Event()
        self._last_downsample = 0.0
        self._failed_polls = 0
        self._last_summary = 0.0
        self._last_state: dict[str, float | None] = store.last_changes()
        self._last_probe = 0.0
        self._last_settings_poll = 0.0  # 0: read the settings in the next poll
        self._last_reload = 0.0  # without a heat pump a reload is not followed by a probe
        saved = store.meta().get("settings_saved_at")
        self._settings_applied = saved if isinstance(saved, (int, float)) else 0.0

    def _require_driver(self) -> Driver:
        if self.driver is None:
            raise RuntimeError("no driver: nothing configured to read from")
        return self.driver

    def run_probe(self) -> None:
        rows = probe(self._require_driver(), self.profile, self.rooms)
        self.store.save_probe(rows)
        # Keep "missing" (sensor not connected) and transient errors in the poll list;
        # only registers the device rejects are dropped.
        keep = {r.id for r in rows if r.status in (FOUND, MISSING, ERROR)}
        self.active = [r for r in self.profile.registers if r.id in keep]
        found = sum(r.status == FOUND for r in rows)
        by_status = {s: [r for r in rows if r.status == s] for s in (FOUND, MISSING, NOT_FOUND, ERROR)}
        log.info(
            "probe: %d of %d registers found, %d without sensor, %d not on this device, %d errors",
            found,
            len(rows),
            len(by_status[MISSING]),
            len(by_status[NOT_FOUND]),
            len(by_status[ERROR]),
        )
        if by_status[NOT_FOUND]:
            log.info("probe: not on this device: %s", ", ".join(r.id for r in by_status[NOT_FOUND]))
        if by_status[MISSING]:
            log.info("probe: answered without a value (no sensor): %s", ", ".join(r.id for r in by_status[MISSING]))
        if by_status[ERROR]:
            first = by_status[ERROR][0]
            log.warning(
                "probe: %d registers gave an error, for example %s: %s",
                len(by_status[ERROR]),
                first.id,
                first.error,
            )
        for r in rows:
            log.debug(
                "probe: %-8s %-32s %s %s", r.status, r.id, "-" if r.value is None else f"{r.value:g}", r.error or ""
            )
        self._last_probe = time.time()
        self._last_settings_poll = 0.0
        self.store.set_meta(probe_at=int(self._last_probe), probe_found=found, probe_total=len(rows))

    def reload_requested(self) -> bool:
        """The UI saved a user profile and set meta 'profile_reload_requested' to a timestamp."""
        return _newer(self.store.meta(), "profile_reload_requested", max(self._last_probe, self._last_reload))

    def probe_requested(self) -> bool:
        """The UI asks for a new probe by setting meta 'probe_requested' to a timestamp.

        A profile reload request also asks for a probe, of the reloaded profile."""
        meta = self.store.meta()
        return _newer(meta, "probe_requested", self._last_probe) or _newer(
            meta, "profile_reload_requested", self._last_probe
        )

    def settings_changed(self) -> bool:
        return _newer(self.store.meta(), "settings_saved_at", self._settings_applied)

    def pending(self) -> bool:
        """Something the UI asked for, so a wait should end early. Called every second while waiting.

        A locked database counts as nothing pending: the next tick asks again."""
        try:
            meta = self.store.meta()
        except sqlite3.Error:
            return False
        return (
            _newer(meta, "settings_saved_at", self._settings_applied)
            or _newer(meta, "probe_requested", self._last_probe)
            or _newer(meta, "profile_reload_requested", max(self._last_probe, self._last_reload))
        )

    def apply_settings(self) -> None:
        """Re-read settings (the UI saved new ones) and reconnect with them."""
        meta = self.store.meta()
        saved = meta.get("settings_saved_at")
        self._settings_applied = saved if isinstance(saved, (int, float)) else time.time()
        try:
            settings = Settings.from_env(self._env)
            profile = load_profile(settings)
        except Exception as exc:  # keep the old connection; the UI shows the error
            log.exception("new settings not applied: %s", exc)
            self.store.set_meta(settings_error=str(exc))
            return
        if self.driver is not None:
            self.driver.close()
        if self.rooms is not None:
            self.rooms.close()
        if self.publisher is not None:
            self.publisher.close()
        self.settings, self.profile = settings, profile
        self.driver = make_driver(settings, profile) if settings.configured else None
        self.rooms = make_rooms(settings, self.driver)
        if self.rooms is not None:
            self.rooms.connect()
        self.publisher = make_publisher(settings)
        if self.publisher is not None:
            self.publisher.connect()
        self.active = []
        self._failed_polls = 0
        self.store.set_meta(
            settings_error=None,
            profile_error=None,
            source=self.driver.name if self.driver else None,
            profiles=profile.profile_ids,
            poll_interval=settings.poll_interval,
            status=NOT_CONFIGURED if self.driver is None else "connecting",
        )
        log.info("settings applied: %s", describe(settings, self.driver, self.rooms))

    def _pause(self, seconds: float) -> None:
        """Wait, but wake up early when stopped or when the UI asks for something."""
        end = time.monotonic() + seconds
        while not self._stop.is_set():
            left = end - time.monotonic()
            if left <= 0 or self.pending():
                return
            self._stop.wait(min(1.0, left))

    def reload_profile(self) -> None:
        self._last_reload = time.time()
        try:
            profile = load_profile(self.settings)
        except Exception as exc:  # keep running on the old profile; the UI shows the error
            log.exception("profile reload failed: %s", exc)
            self.store.set_meta(profile_error=str(exc))
            return
        self.profile = profile
        if self.driver is not None and hasattr(self.driver, "set_profile"):
            self.driver.set_profile(profile)
        self.store.set_meta(profile_error=None, profiles=profile.profile_ids)
        log.info("profiles reloaded: %d registers", len(profile.registers))

    def poll_once(self, ts: int | None = None) -> int:
        ts = int(time.time()) if ts is None else ts
        started = time.monotonic()
        values: list[tuple[str, float | None]] = []
        errors = 0
        read_settings = ts - self._last_settings_poll >= SETTINGS_EVERY_S
        if read_settings:
            self._last_settings_poll = ts
        for reg in self.active:
            if reg.is_setting and not read_settings:
                continue
            try:
                _, decoded = read_register(self.driver, self.profile, reg, self.rooms)
                if reg.is_mqtt and decoded.value is None:
                    continue  # no recent message: store nothing, so the last real value stays the latest
                values.append((reg.id, decoded.value))
            except DriverError as exc:
                errors += 1
                log.debug("read %s failed: %s", reg.id, exc)
        if values:
            self.store.insert_samples(ts, values)
            states = {r.id for r in self.active if is_state(r)}
            changed = [(rid, v) for rid, v in values if rid in states and self._last_state.get(rid, object()) != v]
            if changed:
                self.store.insert_changes(ts, changed)
                by_id = {r.id: r for r in self.active}
                for rid, value in changed:
                    if rid not in self._last_state:
                        continue  # the first value seen is no change; the summary line shows it
                    before = self._last_state[rid]
                    log.info(
                        "%s: %s %s -> %s",
                        "setting" if by_id[rid].is_setting else "change",
                        by_id[rid].name,
                        show(by_id[rid], before),
                        show(by_id[rid], value),
                    )
                self._last_state.update(changed)
        self._rooms_meta()
        ok = bool(values) or not self.active
        log.debug(
            "poll: %d values, %d errors of %d registers in %.1f s",
            len(values),
            errors,
            len(self.active),
            time.monotonic() - started,
        )
        if ok and self._failed_polls:
            log.info("poll: the heat pump answers again, after %d failed polls", self._failed_polls)
        elif not ok and not self._failed_polls:
            log.warning("poll: no values from the heat pump (%d errors); retrying", errors)
        if ok and errors:
            log.debug("poll: %d of %d registers failed", errors, len(self.active))
        self._failed_polls = 0 if ok else self._failed_polls + 1
        if ok and values:
            self._summary(dict(values), ts)
            self._publish(dict(values), ts)
        self.store.set_meta(
            last_poll=ts,
            last_poll_values=len(values),
            last_poll_errors=errors,
            source=self.driver.name if self.driver else None,
            status="ok" if ok else "no data",
        )
        return len(values)

    def _role_ids(self) -> dict[str, str]:
        """Register id per role: the first polled register that has it."""
        ids: dict[str, str] = {}
        for reg in self.active:
            if reg.role and reg.role not in ids:
                ids[reg.role] = reg.id
        return ids

    def record_events(self) -> int:
        """Detect events in the raw samples and store the finished ones, before averaging wipes them out."""
        first = self.store.oldest_raw()
        if first is None:
            return 0
        ids = self._role_ids()
        gap = analysis.max_gap_s(self.settings.poll_interval)
        saved = 0
        for kind, roles in ev.ROLES.items():
            if roles[0] not in ids and not (kind == ev.DHW_CHARGE and "priority" in ids):
                continue
            wanted = {ids[r]: r for r in roles if r in ids}
            rows = self.store.series(list(wanted), first)
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["ts", "id", "value"]).pivot_table(
                index="ts", columns="id", values="value", aggfunc="mean"
            )
            df = df.rename(columns=wanted)
            df.index = pd.to_datetime(df.index, unit="s", utc=True)
            start, end = df.index[0], df.index[-1]
            states = {}
            for role in ev.STATES[kind]:
                if role in ids:
                    changes = self.store.changes([ids[role]], first)
                    idx = pd.to_datetime([c[0] for c in changes], unit="s", utc=True)
                    states[role] = pd.Series([c[2] for c in changes], index=idx, dtype=float)
            found = ev.finished(ev.detect(kind, df, states, start, end, gap), start, end, gap)
            saved += self.store.save_events(kind, ev.to_rows(found))
        return saved

    def _frame(
        self, roles: tuple[str, ...], state_roles: tuple[str, ...], since: int, until: int
    ) -> tuple[pd.DataFrame, dict[str, pd.Series]]:
        """Samples per role (local-time index) and the change log per state role, between ``since`` and ``until``."""
        ids = self._role_ids()
        tz = self.settings.tz
        wanted = {ids[r]: r for r in roles if r in ids}
        rows = self.store.series(list(wanted), since, until) if wanted else []
        if rows:
            df = pd.DataFrame(rows, columns=["ts", "id", "value"]).pivot_table(
                index="ts", columns="id", values="value", aggfunc="mean"
            )
            df = df.rename(columns=wanted)
            df.index = pd.to_datetime(df.index, unit="s", utc=True).tz_convert(tz)
        else:
            df = pd.DataFrame(index=pd.DatetimeIndex([], tz=tz))
        states = {}
        for role in state_roles:
            if role in ids:
                changes = self.store.changes([ids[role]], since, until)
                idx = pd.to_datetime([c[0] for c in changes], unit="s", utc=True).tz_convert(tz)
                states[role] = pd.Series([c[2] for c in changes], index=idx, dtype=float)
        return df.sort_index(), states

    def record_daily(self, now: float | None = None) -> int:
        """Summarise every finished day not summarised yet (all of them after a new ``daily.VERSION``).

        A day whose raw samples are still there is (re)written; an older one only gets the keys it lacks, so
        exact values are never replaced by ones from 5-minute averages."""
        first = self.store.oldest()
        if first is None or not self._role_ids():
            return 0
        tz = self.settings.tz
        now = time.time() if now is None else now
        today = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(tz).normalize()
        day = pd.Timestamp(first, unit="s", tz="UTC").tz_convert(tz).normalize()
        meta = self.store.meta()
        done = meta.get("daily_until") if meta.get("daily_version") == daily.VERSION else None
        if isinstance(done, str):
            day = max(day, pd.Timestamp(done).tz_localize(tz))
        oldest_raw = self.store.oldest_raw()
        raw_from = pd.Timestamp(oldest_raw if oldest_raw is not None else now, unit="s", tz="UTC")
        gap = analysis.max_gap_s(self.settings.poll_interval)
        saved = 0
        while day < today:
            end = min(today, day + pd.DateOffset(days=14))
            df, states = self._frame(daily.SAMPLED, daily.STATES, int(day.timestamp()), int(end.timestamp()))
            days = daily.summarize(df, states, day, end, gap)
            exact = days.index >= raw_from
            saved += self.store.save_daily(daily.to_rows(days[exact]), overwrite=True)
            saved += self.store.save_daily(daily.to_rows(days[~exact]), overwrite=False)
            day = end
        self.store.set_meta(daily_until=f"{today:%Y-%m-%d}", daily_version=daily.VERSION)
        if saved:
            log.info("daily: summarised up to %s", f"{today - pd.Timedelta(hours=12):%Y-%m-%d}")
        return saved

    def _summary(self, values: dict[str, float | None], ts: float) -> None:
        """Every SUMMARY_EVERY_S, one log line with the main values, so the log shows what the pump is doing."""
        if ts - self._last_summary < SUMMARY_EVERY_S:
            return
        self._last_summary = ts
        by_role = {}
        for reg in self.active:
            if reg.role in SUMMARY_ROLES and reg.role not in by_role and reg.id in values:
                by_role[reg.role] = reg
        parts = [f"{r} {show(by_role[r], values[by_role[r].id])}" for r in SUMMARY_ROLES if r in by_role]
        rooms = [
            f"{reg.room or reg.device} {show(reg, values.get(reg.id))}"
            for reg in self.active
            if reg.role == "room_temp" and reg.id in values
        ]
        log.info("now: %s", ", ".join(parts) or "no main values in this profile")
        if rooms:
            log.info("rooms: %s", ", ".join(rooms))

    def _publish(self, values: dict[str, float | None], ts: int) -> None:
        """Put this poll on the MQTT bus; a broker problem never stops the poll."""
        if self.publisher is None:
            return
        try:
            self.publisher.publish(self.active, values, ts)
        except Exception as exc:
            log.warning("mqtt publish failed: %s", exc)

    def _rooms_meta(self) -> None:
        """Tell the UI which MQTT devices were seen, so sensors can be picked on the settings page."""
        if self.rooms is not None:
            meter = self.rooms.meter_status() if isinstance(self.rooms, Sources) else None
            self.store.set_meta(
                rooms_status=self.rooms.status(), rooms_devices=self.rooms.devices(), meter_status=meter
            )

    def poll_rooms(self, ts: int | None = None) -> int:
        """Read only the room sensors: used while the heat pump cannot be read, so rooms keep being measured.

        The devices seen are reported even when none is picked yet, or the settings page could never offer them."""
        if self.rooms is None:
            return 0
        if not self.profile.mqtt_registers:
            self._rooms_meta()
            return 0
        ts = int(time.time()) if ts is None else ts
        values = []
        for reg in self.profile.mqtt_registers:
            _, decoded = read_register(None, self.profile, reg, self.rooms)
            if decoded.value is not None:  # no recent message: store nothing (see poll_once)
                values.append((reg.id, decoded.value))
        if values:
            self.store.insert_samples(ts, values)
        log.debug("rooms: %d of %d sensor values", len(values), len(self.profile.mqtt_registers))
        self._rooms_meta()
        return len(values)

    def housekeeping(self, now: float) -> None:
        if now - self._last_downsample >= DOWNSAMPLE_EVERY_S:
            self.record_events()
            self.record_daily(now)
            folded, pruned = self.store.downsample(
                int(now),
                self.settings.raw_retention_days,
                self.settings.agg_retention_days,
                self.settings.event_retention_days,
                keep_changes=tuple(r.id for r in self.profile.registers if r.is_setting),
            )
            self._last_downsample = now
            if folded or pruned:
                log.info("downsampled %d raw samples, pruned %d aggregates", folded, pruned)

    def run(self) -> None:
        log.info(
            "collector started: %s; profiles %s (%d registers, %d room sensors); poll every %g s",
            describe(self.settings, self.driver, self.rooms),
            " + ".join(self.profile.profile_ids),
            len(self.profile.registers),
            len(self.profile.mqtt_registers),
            self.settings.poll_interval,
        )
        if self.rooms is not None:
            self.rooms.connect()
        if self.publisher is not None:
            self.publisher.connect()
        self.store.set_meta(
            source=self.driver.name if self.driver else None,
            profiles=self.profile.profile_ids,
            poll_interval=self.settings.poll_interval,
            started_at=int(time.time()),
            settings_error=None,
        )
        backoff = 5.0
        while not self._stop.is_set():
            try:
                if self.settings_changed():
                    self.apply_settings()
                    backoff = 5.0
                if self.driver is None:
                    if self.store.meta().get("status") != NOT_CONFIGURED:
                        log.info("no heat pump set: waiting for NIBE_HOST or the Instellingen page")
                    self.store.set_meta(status=NOT_CONFIGURED)
                    if self.reload_requested():  # room sensors saved on the settings page
                        self.reload_profile()
                    if self.probe_requested():  # nothing to probe without a heat pump
                        self._last_probe = time.time()
                    self.poll_rooms()
                    self.housekeeping(time.time())
                    self._pause(self.settings.poll_interval)
                    continue
                if self.reload_requested():
                    self.reload_profile()
                if not self.active or self._failed_polls >= REPROBE_AFTER_FAILED_POLLS or self.probe_requested():
                    self.driver.connect()
                    self.run_probe()
                    self._failed_polls = 0
                started = time.monotonic()
                self.poll_once()
                self.housekeeping(time.time())
                backoff = 5.0
                self._pause(max(0.0, self.settings.poll_interval - (time.monotonic() - started)))
            except Exception as exc:  # a bug or a locked database must not stop collecting either
                if isinstance(exc, DriverError):
                    log.warning("%s; retrying in %.0f s", exc, backoff)
                else:
                    log.exception("collector error; retrying in %.0f s", backoff)
                self._recover(exc, backoff)
                backoff = min(backoff * 2, 300.0)
        if self.driver is not None:
            self.driver.close()
        if self.rooms is not None:
            self.rooms.close()
        if self.publisher is not None:
            self.publisher.close()
        log.info("collector stopped")

    def _recover(self, exc: Exception, backoff: float) -> None:
        """Report the error, drop the connection and wait before the next attempt."""
        with contextlib.suppress(sqlite3.Error):  # the database may be the problem
            self.store.set_meta(status=f"error: {exc}")
        with contextlib.suppress(Exception):  # the heat pump is unreachable: the rooms are still measured
            self.poll_rooms()
        if self.driver is not None:
            self.driver.close()
        self._pause(backoff)

    def stop(self) -> None:
        self._stop.set()


def backfill_simulation(settings: Settings, days: float, step_s: float = 60.0, end: float | None = None) -> int:
    """Fill the database with ``days`` of simulated history ending now (or at ``end``), for trying out the UI."""
    profile = load_profile(settings)
    store = Store(settings.db_path)
    end = time.time() if end is None else end
    clock_t = [end - days * 86400]
    driver = SimulatorDriver(profile, clock=lambda: clock_t[0])
    collector = Collector(
        settings, profile, store, driver, rooms=Sources(SimulatedRooms(driver), SimulatedMeter(driver))
    )
    # Days of history in seconds: a summary every five simulated minutes would flood the log.
    level = log.level
    log.setLevel(logging.WARNING)
    try:
        collector.run_probe()
        polls = 0
        while clock_t[0] < end:
            collector.poll_once(ts=int(clock_t[0]))
            clock_t[0] += step_s
            polls += 1
    finally:
        log.setLevel(level)
    log.info("simulated history: %d polls over %g days", polls, days)
    collector.record_events()
    collector.record_daily(end)
    store.downsample(int(end), settings.raw_retention_days, settings.agg_retention_days)
    return polls


def build(settings: Settings) -> Collector:
    profile = load_profile(settings)
    store = Store(settings.db_path)
    driver = make_driver(settings, profile) if settings.configured else None
    return Collector(
        settings, profile, store, driver, rooms=make_rooms(settings, driver), publisher=make_publisher(settings)
    )
