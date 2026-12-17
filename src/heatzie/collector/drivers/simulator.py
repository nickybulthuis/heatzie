"""Simulated heat pump, so the collector and UI can be tested without a pump.

The simulator answers reads at the profile's addresses, based on each
register's ``role``. Registers without a role the simulator knows raise an
"illegal address" error, just like a real pump that lacks the register, so the
probe and the register page have something to show.

The model is deliberately simple but behaves like a NIBE system:
- outdoor temperature follows a daily curve on top of a slow multi-day swing,
- degree minutes fall while the supply is below the calculated supply and
  rise while it is above; the compressor starts at the start threshold and
  stops when degree minutes reach 0,
- the compressor modulates with the deficit and outdoor temperature,
- additional heat steps in when degree minutes drop past start + difference,
- the boiler cools and has two draw-offs a day; it is charged with priority
  when the charge sensor drops below the start temperature; above about
  52 °C the compressor gives up and the immersion heater finishes the charge
  (in practice only in the low-price window, when the stop temperature is raised),
- ice builds up on the evaporator around freezing; a defrost then runs for
  four to six minutes, taking heat from the heating water; the degree minutes
  it costs can bring in the additional heat,
- SG Ready follows a fixed daily schedule (low price at midday, blocked
  in the evening peak).
"""

from __future__ import annotations

import math
import os
import random
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from heatzie.collector.decode import encode
from heatzie.collector.drivers.base import DriverError
from heatzie.profiles.model import Function, MergedProfile, Register
from heatzie.refrigerant import saturation_pressure

STEP_S = 10.0  # integration step in simulated seconds

# Roles the simulated installation does not have (no current sensors fitted),
# so the probe shows some registers as "not found".
ABSENT_ROLES = frozenset({"current_l1", "current_l2", "current_l3"})

PRIO_OFF, PRIO_HW, PRIO_HEAT = 10, 20, 30
COMPRESSOR_DHW_MAX = 53.0  # boiler top temperature the compressor alone can reach
SG_NORMAL, SG_BLOCK, SG_LOW_PRICE, SG_OVERCAPACITY = 10, 20, 30, 40


def _default_tz() -> tzinfo:
    """Daily schedule in the same time zone as the UI (TZ, default Europe/Amsterdam)."""
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Amsterdam")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Europe/Amsterdam")


@dataclass
class SimState:
    sim_time: float  # simulated epoch seconds
    outdoor: float = 5.0
    supply: float = 30.0
    ret: float = 27.0
    degree_minutes: float = -30.0
    compressor_hz: float = 0.0
    requested_hz: float = 0.0  # what the controller asks; the compressor ramps towards it
    priority: int = PRIO_OFF
    aux_steps: int = 0
    dhw_top: float = 49.0
    dhw_charge: float = 47.0
    sg_state: int = SG_NORMAL
    compressor_starts: int = 1234
    compressor_seconds: float = 3_500 * 3600.0
    compressor_dhw_seconds: float = 900 * 3600.0
    aux_seconds: float = 42 * 3600.0
    heating_curve: int = 6
    heating_offset: int = 0
    supply_min: float = 20.0
    supply_max: float = 50.0
    dm_start: int = -60
    dm_diff_aux: int = 400
    dhw_mode: int = 1
    ice: float = 0.0  # 0..1, ice on the evaporator; 1 triggers a defrost
    defrosting: bool = False
    defrost_left: float = 0.0  # seconds
    dhw_start: dict[int, float] = field(default_factory=lambda: {0: 42.0, 1: 46.0, 2: 49.0})
    meter_wh: float = 1_850_000.0  # the external kWh meter's running total
    # The pump's energy log in Wh: this hour so far, and the hour before (what the registers show).
    log_hour: int = -1
    log_now: dict[str, float] = field(default_factory=dict)
    log_last: dict[str, float] = field(default_factory=dict)
    produced_total_wh: float = 95_500.0  # the pump's own running totals since installation
    used_total_wh: float = 12_600.0
    periodic_stop: float = 55.0  # periodic increase (legionella), once a week at night
    periodic_interval_days: int = 7
    periodic_active: bool = False
    periodic_done_day: int = -1
    dhw_stop: dict[int, float] = field(default_factory=lambda: {0: 48.0, 1: 50.0, 2: 53.0})

    tz: tzinfo = field(default_factory=lambda: _default_tz())

    @property
    def hour(self) -> float:
        lt = datetime.fromtimestamp(self.sim_time, self.tz)
        return lt.hour + lt.minute / 60 + lt.second / 3600

    @property
    def supply_target(self) -> float:
        # Simple heating curve: 20 °C supply at 20 °C outside, steeper below and with a higher curve number;
        # the offset shifts the whole line (about 1.5 K supply per step).
        target = 20.0 + (20.0 - self.outdoor) * self.heating_curve * 0.15 + self.heating_offset * 1.5
        return max(self.supply_min, min(self.supply_max, target))

    @property
    def electric_power_w(self) -> float:
        return 15 + self.compressor_power_w + self.aux_steps * 3000

    @property
    def compressor_power_w(self) -> float:
        return 0.0 if self.compressor_hz <= 0 else 150 + self.compressor_hz / 90 * 1800

    @property
    def cop(self) -> float:
        """Heat out per electricity in: lower with more lift between outdoor air and supply."""
        return max(1.8, min(6.0, 6.5 - 0.085 * (self.supply - self.outdoor)))

    @property
    def meter_power_w(self) -> float:
        """What a kWh meter in the supply measures: a little more than the pump reports (controls, pumps)."""
        return self.electric_power_w * 1.04 + 12

    @property
    def sg_inputs(self) -> tuple[int, int]:
        # Contacts as in NIBE menu 7.4: normal A/B open, block A closed,
        # low price B closed, overcapacity both closed.
        return {
            SG_NORMAL: (0, 0),
            SG_BLOCK: (1, 0),
            SG_LOW_PRICE: (0, 1),
            SG_OVERCAPACITY: (1, 1),
        }[self.sg_state]


class Simulation:
    def __init__(self, start: float, speed: float = 1.0, seed: int | None = 1):
        self.state = SimState(sim_time=start)
        self.speed = speed
        self._rng = random.Random(seed)
        self._last_draw_day: dict[str, int] = {}
        # Start with ice already on the evaporator, so a freshly started simulator
        # shows a defrost within minutes in cold weather instead of after an hour.
        self.state.ice = self._rng.uniform(0.85, 0.95)

    def advance_to(self, sim_time: float) -> None:
        while self.state.sim_time + STEP_S <= sim_time:
            self.step(STEP_S)

    def step(self, dt: float) -> None:
        s = self.state
        s.sim_time += dt
        hour = s.hour

        # Outdoor: coldest around 05:00, warmest around 15:00, a little noise.
        # Weather changes from day to day too: a slow swing of about ±6 °C over nine days.
        days = s.sim_time / 86400
        s.outdoor = (
            4.0
            + 6.0 * math.sin(2 * math.pi * days / 9)
            + 4.5 * math.sin(2 * math.pi * (hour - 9) / 24)
            + self._rng.gauss(0, 0.05)
        )

        # Someone tries a lower curve offset now and then: -1 in every other block of five days, so the history
        # has setting changes to show.
        s.heating_offset = -1 if int(days // 5) % 2 else 0

        # SG Ready schedule.
        if 12 <= hour < 15:
            s.sg_state = SG_LOW_PRICE
        elif 17.5 <= hour < 19:
            s.sg_state = SG_BLOCK
        else:
            s.sg_state = SG_NORMAL

        self._draw_off(hour)
        s.dhw_top -= 0.4 / 3600 * dt  # standing loss
        s.dhw_charge = s.dhw_top - 2.0

        start = s.dhw_start[s.dhw_mode if s.dhw_mode in s.dhw_start else 1]
        stop = s.dhw_stop[s.dhw_mode if s.dhw_mode in s.dhw_stop else 1]
        if s.sg_state == SG_LOW_PRICE:
            stop += 5  # use cheap power to heat the boiler a bit further
        # Periodic increase: once every interval, at 03:00, the boiler is heated to the periodic stop temperature.
        day_n = int(days)
        if day_n % s.periodic_interval_days == 0 and 3 <= hour < 4 and s.periodic_done_day != day_n:
            s.periodic_active, s.periodic_done_day = True, day_n
        if s.periodic_active:
            start, stop = s.periodic_stop, s.periodic_stop
            if s.dhw_charge >= stop:
                s.periodic_active = False

        blocked = s.sg_state == SG_BLOCK
        running = s.compressor_hz > 0

        # A defrost runs to completion; the pump keeps its priority meanwhile.
        if s.defrosting:
            s.defrost_left -= dt
            if s.defrost_left <= 0:
                s.defrosting, s.ice = False, 0.0

        # Priority decision.
        if s.defrosting:
            pass
        elif s.priority == PRIO_HW:
            if s.dhw_charge >= stop or blocked:
                s.priority = PRIO_OFF
        elif (s.dhw_charge < start or (s.sg_state == SG_LOW_PRICE and s.dhw_charge < stop - 4)) and not blocked:
            s.priority = PRIO_HW
        elif s.priority == PRIO_HEAT:
            if s.degree_minutes >= 0 or blocked:
                s.priority = PRIO_OFF
        elif s.degree_minutes <= s.dm_start and not blocked:
            s.priority = PRIO_HEAT

        # Compressor frequency.
        if s.priority == PRIO_HW:
            target_hz = 70.0
        elif s.priority == PRIO_HEAT:
            target_hz = 20 + max(0.0, -s.degree_minutes) / 8 + max(0.0, 8 - s.outdoor) * 2.5
            target_hz = max(20.0, min(90.0, target_hz))
        else:
            target_hz = 0.0
        if s.defrosting:
            target_hz = 60.0
        s.requested_hz = target_hz
        if target_hz == 0:
            s.compressor_hz = 0.0
        else:
            if not running:
                s.compressor_starts += 1
                s.compressor_hz = 20.0
            s.compressor_hz += max(-1.0, min(1.0, target_hz - s.compressor_hz)) * dt / 10
        if s.compressor_hz > 0:
            s.compressor_seconds += dt
            if s.priority == PRIO_HW:
                s.compressor_dhw_seconds += dt

        # Ice builds up on the evaporator while the compressor runs, fastest around
        # +1..+2 °C (humid air), slower when it is colder and drier, not at all above +7 °C.
        rate = self.ice_rate()
        if s.compressor_hz > 0 and not s.defrosting:
            s.ice += rate * s.compressor_hz / 60 * dt
            if s.ice >= 1.0:
                s.defrosting = True
                s.defrost_left = 240 + self._rng.uniform(0, 150)

        # Additional heat: only while heating, when DM pass start + difference.
        aux_threshold = s.dm_start - s.dm_diff_aux
        if s.priority == PRIO_HEAT and s.degree_minutes <= aux_threshold and not blocked:
            steps = 1 + int((aux_threshold - s.degree_minutes) // 100)
            s.aux_steps = min(3, steps)
        elif s.priority == PRIO_HW and s.dhw_top >= COMPRESSOR_DHW_MAX - 1 and not blocked:
            s.aux_steps = 1  # the compressor cannot get the boiler any hotter: the immersion heater finishes
        else:
            s.aux_steps = 0
        if s.aux_steps:
            s.aux_seconds += dt
        s.meter_wh += s.meter_power_w * dt / 3600
        self._log_energy(dt)

        # Supply temperature moves towards an equilibrium.
        target = s.supply_target
        if s.defrosting:
            # Reverse cycle: heat is taken from the heating water, so the supply drops well below the return.
            # Degree minutes keep counting, so a defrost on top of an existing deficit can push them past
            # the additional-heat threshold: the ELK then steps in during or just after the defrost.
            eq = max(16.0, target - 15.0)
            delta_t = -3.0
        elif s.priority == PRIO_HEAT:
            capacity = 6.0 + 0.3 * s.outdoor  # less output when it is colder
            eq = target - 3.0 + s.compressor_hz / 90 * capacity + s.aux_steps * 3.0
            delta_t = 2.0 + 4.0 * s.compressor_hz / 90
        elif s.priority == PRIO_HW:
            eq = s.dhw_top + 5.0
            delta_t = 5.0
            compressor_rate = 0.3 * s.compressor_hz / 70 * max(0.0, (COMPRESSOR_DHW_MAX - s.dhw_top) / 4)
            s.dhw_top += (compressor_rate + 0.15 * s.aux_steps) / 60 * dt
        else:
            eq = 22.0 + (target - 22.0) * 0.4
            delta_t = 1.0
        s.supply += (eq - s.supply) * (1 - math.exp(-dt / 300))
        s.ret = s.supply - delta_t

        # Degree minutes: integral of (supply - calculated supply) per minute,
        # paused while making hot water.
        if s.priority != PRIO_HW:
            supply_for_dm = s.supply if s.priority == PRIO_HEAT else min(s.supply, target)
            s.degree_minutes += (supply_for_dm - target) * dt / 60
        s.degree_minutes = max(-3000.0, min(100.0, s.degree_minutes))

    def _log_energy(self, dt: float) -> None:
        """The pump's energy log: per hour, heat produced and electricity used, for heating and hot water."""
        s = self.state
        hour = int(s.sim_time // 3600)
        if hour != s.log_hour:
            s.log_last, s.log_now, s.log_hour = s.log_now, {}, hour
        use = "dhw" if s.priority == PRIO_HW else "heating"
        wh = s.compressor_power_w * dt / 3600
        aux = s.aux_steps * 3000 * dt / 3600
        # Produced counts the heat of the compressor and of the additional heater (one to one); a defrost takes
        # heat back from the water, so the compressor delivers none then.
        produced = (0.0 if s.defrosting else wh * s.cop) + aux
        s.produced_total_wh += produced
        s.used_total_wh += wh + aux
        for key, value in ((f"used_{use}", wh), (f"produced_{use}", produced), (f"aux_{use}", aux)):
            s.log_now[key] = s.log_now.get(key, 0.0) + value

    def ice_rate(self) -> float:
        """Ice per second at 60 Hz; about 45 minutes of running between defrosts at the worst temperature."""
        t = self.state.outdoor
        if t >= 7.0:
            return 0.0
        severity = max(0.25, 1.0 - abs(t - 1.5) / 6.0)
        return severity / (45 * 60)

    def minutes_to_defrost(self) -> float:
        s = self.state
        if s.defrosting:
            return 0.0
        rate = self.ice_rate() * max(s.compressor_hz, 20.0) / 60
        return min(600.0, (1.0 - s.ice) / rate / 60) if rate > 0 else 600.0

    def _draw_off(self, hour: float) -> None:
        """Showers in the morning and evening drop the boiler temperature."""
        day = int(self.state.sim_time // 86400)
        for name, start, drop in (("morning", 7.0, 9.0), ("evening", 20.0, 6.0)):
            if start <= hour < start + 0.25 and self._last_draw_day.get(name) != day:
                self._last_draw_day[name] = day
                self.state.dhw_top -= drop

    def value_for(self, role: str) -> float | None:
        s = self.state
        a, b = s.sg_inputs
        values: dict[str, Callable[[], float]] = {
            "outdoor_temp": lambda: s.outdoor,
            "outdoor_temp_avg": lambda: 4.0,
            "supply_temp": lambda: s.supply,
            "supply_target": lambda: s.supply_target,
            "return_temp": lambda: s.ret,
            "dhw_top": lambda: s.dhw_top,
            "dhw_charge": lambda: s.dhw_charge,
            "degree_minutes": lambda: s.degree_minutes,
            "heating_curve": lambda: s.heating_curve,
            "heating_offset": lambda: s.heating_offset,
            "supply_min": lambda: s.supply_min,
            "supply_max": lambda: s.supply_max,
            "auto_heating_start": lambda: 17.0,
            "auto_aux_stop": lambda: 5.0,
            "own_curve_p1": lambda: 45.0,
            "own_curve_p2": lambda: 40.0,
            "own_curve_p3": lambda: 35.0,
            "own_curve_p4": lambda: 32.0,
            "own_curve_p5": lambda: 26.0,
            "own_curve_p6": lambda: 15.0,
            "own_curve_p7": lambda: 15.0,
            "dm_start_compressor": lambda: s.dm_start,
            "dm_diff_start_aux": lambda: s.dm_diff_aux,
            "dhw_mode": lambda: s.dhw_mode,
            "dhw_start_low": lambda: s.dhw_start[0],
            "dhw_start_normal": lambda: s.dhw_start[1],
            "dhw_start_high": lambda: s.dhw_start[2],
            "dhw_stop_low": lambda: s.dhw_stop[0],
            "dhw_stop_normal": lambda: s.dhw_stop[1],
            "dhw_stop_high": lambda: s.dhw_stop[2],
            "dhw_periodic": lambda: 1,
            "dhw_periodic_interval": lambda: s.periodic_interval_days,
            "dhw_periodic_stop": lambda: s.periodic_stop,
            "priority": lambda: s.priority,
            "dhw_valve": lambda: 1 if s.priority == PRIO_HW else 0,
            "alarm": lambda: 0,
            "alarm_outdoor_unit": lambda: 0,
            "compressor_hz": lambda: s.compressor_hz,
            "compressor_hz_requested": lambda: round(s.requested_hz),
            "compressor_starts": lambda: s.compressor_starts,
            "compressor_hours": lambda: int(s.compressor_seconds // 3600),
            "compressor_hours_dhw": lambda: int(s.compressor_dhw_seconds // 3600),
            "pump_speed": lambda: 0 if s.priority == PRIO_OFF else 40 + s.compressor_hz / 2,
            "aux_heater": lambda: s.aux_steps,
            "aux_blocked": lambda: 1 if s.sg_state == SG_BLOCK else 0,
            "external_blocking": lambda: 1 if s.sg_state == SG_BLOCK else 0,
            "aux_step_blocking": lambda: 1 if s.sg_state == SG_BLOCK else 0,
            "dhw_more": lambda: 0,
            "aux_hours": lambda: s.aux_seconds / 3600,
            "sg_ready_state": lambda: s.sg_state,
            "sg_ready_input_a": lambda: a,
            "sg_ready_input_b": lambda: b,
            "electric_power": lambda: s.electric_power_w,
            "current_l1": lambda: s.electric_power_w / 3 / 230,
            "current_l2": lambda: s.electric_power_w / 3 / 230,
            "current_l3": lambda: s.electric_power_w / 3 / 230,
            "outdoor_unit_outdoor_temp": lambda: s.outdoor + 0.3,
            "outdoor_unit_return_temp": lambda: s.ret - 0.2,
            "condenser_temp": lambda: s.supply + 1.0,
            "discharge_temp": lambda: s.supply + 20 + s.compressor_hz / 3 if s.compressor_hz else s.outdoor + 5,
            "liquid_line_temp": lambda: s.ret + 1.0,
            "suction_gas_temp": lambda: s.outdoor - (6 if s.compressor_hz else 0),
            "defrosting": lambda: 1 if s.defrosting else 0,
            "time_to_defrost": lambda: round(self.minutes_to_defrost()),
            "evaporator_temp": lambda: s.outdoor - (8 if s.compressor_hz else 0),
            # R290 overpressure at a condensing 2 K above the supply and evaporating 10 K below the outdoor air.
            "condenser_pressure": lambda: saturation_pressure("R290", s.supply + (2 if s.compressor_hz else 0), True),
            "low_pressure": lambda: saturation_pressure("R290", s.outdoor - (10 if s.compressor_hz else 0), True),
            "compressor_time_to_start": lambda: 0,
            "heat_produced_total": lambda: s.produced_total_wh / 1000,
            "electricity_used_total": lambda: s.used_total_wh / 1000,
            "controller_version": lambda: 1039,
            "outdoor_unit_version": lambda: 1400,
            "charge_pump_speed": lambda: 0 if s.priority == PRIO_OFF else 45 + s.compressor_hz / 2,
            "compressor_current": lambda: s.compressor_power_w / 230,  # the S2060-6 has one phase
            **{
                role: (lambda key=key: s.log_last.get(key, 0.0) / 1000)
                for role, key in (
                    ("heat_produced_heating", "produced_heating"),
                    ("heat_produced_dhw", "produced_dhw"),
                    ("energy_used_heating", "used_heating"),
                    ("energy_used_dhw", "used_dhw"),
                    ("aux_energy_heating", "aux_heating"),
                    ("aux_energy_dhw", "aux_dhw"),
                )
            },
        }
        fn = values.get(role)
        return None if fn is None else float(fn())


class SimulatorDriver:
    """Driver with the same interface as ModbusTcpDriver, backed by Simulation."""

    name = "simulator"

    def __init__(
        self,
        profile: MergedProfile,
        speed: float = 1.0,
        clock: Callable[[], float] = time.time,
        seed: int | None = 1,
    ):
        self.profile = profile
        self.speed = speed
        self._clock = clock
        self._real_start = clock()
        # Start an hour earlier so values are not all at their defaults on the first read.
        self.sim = Simulation(start=self._real_start - 3600, speed=speed, seed=seed)
        self.sim.advance_to(self._real_start)
        self.set_profile(profile)

    def set_profile(self, profile: MergedProfile) -> None:
        self.profile = profile
        self._by_address: dict[tuple[Function, int], Register] = {
            (r.function, r.address): r
            for r in profile.modbus_registers  # type: ignore[misc]
        }

    def connect(self) -> None:
        pass

    def close(self) -> None:
        pass

    def sim_time(self) -> float:
        return self._real_start + (self._clock() - self._real_start) * self.speed

    def read(self, function: Function, address: int, count: int) -> list[int]:
        self.sim.advance_to(self.sim_time())
        reg = self._by_address.get((function, address))
        if reg is None or reg.type.words != count:
            raise DriverError(f"{function.value} {address}: illegal address (simulated)", permanent=True)
        value = self.sim.value_for(reg.role) if reg.role and reg.role not in ABSENT_ROLES else None
        if value is None:
            raise DriverError(f"{function.value} {address}: illegal address (simulated)", permanent=True)
        return encode(reg, value, self.profile.driver_options.word_order)


class SimulatedRooms:
    """Room sensors for the simulator, in the shape of the MQTT source.

    Answers every MQTT register in the profile from the simulated house: rooms
    follow the supply temperature a little and the time of day, bedrooms are
    cooler, and a bathroom gets warm and humid after the morning and evening
    showers. Indoor air is drier when it is cold outside."""

    name = "simulator"
    FIELDS = ("battery", "humidity", "linkquality", "temperature")

    def __init__(self, driver: SimulatorDriver):
        self.driver = driver

    def connect(self) -> None:
        pass

    def close(self) -> None:
        pass

    def status(self) -> str:
        return "simulator"

    def devices(self) -> dict[str, dict[str, object]]:
        now = int(self.driver.sim_time())
        names = sorted({r.device for r in self.driver.profile.mqtt_registers if r.device and not r.is_meter})
        return {name: {"keys": list(self.FIELDS), "seen": now} for name in names}

    def value(self, reg: Register) -> float | None:
        if not reg.device or not reg.key:
            return None
        sim = self.driver.sim
        sim.advance_to(self.driver.sim_time())
        s = sim.state
        room = (reg.room or reg.device).lower()
        offset = (zlib.crc32(room.encode()) % 100) / 100 - 0.5  # each room a little different, always the same
        if "slaap" in room or "bed" in room:
            offset -= 2.0
        hour = s.hour
        shower = 0.0
        if "bad" in room or "bath" in room:
            for start in (7.0, 20.0):
                since = (hour - start) % 24
                if since < 1.5:
                    shower = max(shower, math.exp(-since / 0.4))
        temp = (
            20.3
            + offset
            + 0.5 * math.sin(2 * math.pi * (hour - 10) / 24)
            + 0.03 * (s.supply - s.supply_target)  # rooms react slowly to the heating water
            + 1.5 * shower
        )
        humidity = max(30.0, min(75.0, 52.0 + 4 * offset - 0.7 * max(0.0, 10.0 - s.outdoor) + 30 * shower))
        values = {"temperature": round(temp, 2), "humidity": round(humidity, 1), "battery": 87.0, "linkquality": 120.0}
        raw = values.get(reg.key)
        return None if raw is None else raw / reg.factor


class SimulatedMeter:
    """A HomeWizard kWh meter in the supply of the simulated pump (``meter.HomeWizardMeter`` shape)."""

    name = "simulator"

    def __init__(self, driver: SimulatorDriver):
        self.driver = driver

    def value(self, key: str) -> float | None:
        sim = self.driver.sim
        sim.advance_to(self.driver.sim_time())
        if key == "active_power_w":
            return round(sim.state.meter_power_w, 1)
        if key == "total_power_import_kwh":
            return round(sim.state.meter_wh / 1000, 3)
        return None

    def status(self) -> str:
        return "simulator"

    def close(self) -> None:
        pass
