# HeatZIE

[![CI](https://github.com/nickybulthuis/heatzie/actions/workflows/ci.yml/badge.svg)](https://github.com/nickybulthuis/heatzie/actions/workflows/ci.yml)
[![Release](https://github.com/nickybulthuis/heatzie/actions/workflows/release.yml/badge.svg)](https://github.com/nickybulthuis/heatzie/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local dashboard that shows what your heat pump is doing: compressor, priority,
degree minutes, temperatures, hot water, additional (electric) heat and SG Ready.

HeatZIE reads the heat pump over Modbus TCP, stores the values in a local SQLite
database and shows them in a Streamlit UI. It is read-only.

## Supported hardware

HeatZIE is built for one combination: a **NIBE SMO S40 controller with a NIBE
S2060 air/water heat pump** (developed on an S2060-6). That is the only setup
it is tested on and the only one it aims to support. Other pumps or
controllers are out of scope: the register profiles could in principle
describe them, but pages are free to assume an S40 with an S2060, and requests
for other models will not be taken up.

Within that combination registers can still differ per firmware and
accessories, which is what the profiles and the register export import are
for (see [Profiles](#profiles)).

> Status: early development. Collector, profiles, simulator and dashboard work
> against the simulator. The NIBE register addresses have **not yet been
> verified** on a real pump (see [Profiles](#profiles)).

## Pages

The menu has nine items in three sections. Related pages share an item and are
switched at the top of the page: **Overzicht** (Overzicht and Historie),
**Verwarming** (Stooklijn, Graadminuten, Aanvoer en retour), **Warmtepomp**
(Compressor, Ontdooien), **Energie** (Energie, SG Ready) and **Instellingen**
(Instellingen, Registers). The chosen view is in the address
(`/verwarming?weergave=graadminuten`), and the old addresses such as
`/stooklijn` still work.

| Page | Shows |
|---|---|
| Nu | Priority, compressor frequency, supply vs. calculated supply, return, outdoor, hot water, degree minutes, alarms, last 6 hours; a live schematic of outdoor unit, indoor module, three-way valve, heating and boiler with all sensor values |
| Overzicht | The main efficiency indicators of the last week or month against the period before or the same days a year earlier, per degree day so weather counts less: kWh for heating, compressor hours, lift (supply minus outdoor while heating), hot water and additional heat shares, short runs, starts per running hour, defrost time, cost per day; and week by week. Indicators, not a COP |
| Huis | Outdoor, supply and return at the top; the house drawn like the schematic on Nu: your floors stacked under a roof, your groups such as front and back side by side, every room tinted by its temperature with its trend and humidity and its heat emitter (underfloor, radiator, or convector with or without fans, set per room), and the heating coming in from the pump and flowing through every floor while the pump heats the house; the mean per floor beside it, per group under it and of the whole house in the gable, the outdoor temperature next to it. Below it, temperature per floor with supply and return, temperature and humidity per room, and a summary per room (needs room sensors) |
| Graadminuten | Degree minutes with the compressor and additional-heat start thresholds, compressor and additional-heat activity; hours past each threshold per day and how the values spread |
| Compressor | Every compressor run: starts today, median run and pause, share of runs under 10 minutes (short cycling), runs per day and run length against outdoor temperature, split into heating and hot water; requested against actual frequency; refrigerant circuit temperatures over time |
| Stooklijn | The heating curve as the pump applies it: calculated and actual supply temperature against outdoor temperature, per degree, with the curve settings when the profile has them |
| Aanvoer en retour | Supply minus return (ΔT) while the compressor heats, with the circulation pump speed, for heating and hot water apart and per compressor frequency band |
| Boiler | Hot water temperature against start/stop for the current hot water mode, charges per day, immersion heater use during hot water; a table of every charge (temperature before and after, duration, kWh, ELK, stop reached); standing loss in K per hour (and W, and kWh per day, with the cylinder content set) told apart from tapping, and when hot water is drawn off; charges for the periodic increase (legionella) marked |
| Ontdooien | Defrosts of the outdoor unit: per day against outdoor temperature, duration, time to next defrost, and the last 24 hours of supply/return with defrosts shaded. How often the additional heater (ELK) was on during a defrost or in the 15 minutes after it. Exact with a defrost register, otherwise estimated (and labelled so) from supply dropping below return while the compressor runs |
| SG Ready | Current mode and input contacts, timeline, hours per mode per day |
| Energie | kWh per day (from a HomeWizard kWh meter, else the pump's own power register) split into hot water and heating, cost with a tariff set, running time of compressor (heating and hot water) and additional heat, kWh vs. outdoor temperature with an energy signature line; days with gaps in the data drawn faint |
| Wijzigingen | Every change of a pump setting (curve, offset, hot water, degree minute thresholds), each setting over time, the days before a change against the days after it per degree day, and a logbook for your own notes. Changes and notes are also marked in the charts of the other pages |
| Registers | Probe results (found / no sensor / not found), raw words, which register serves each role, re-probe button, register export import, CSV export |
| Historie | A season (1 July to 30 June) at a glance against the season before: electricity, degree days, kWh per degree day, compressor hours, additional heat, hot water share, starts, defrosts, lift, cost; month by month; the setting changes and notes of the season; the day summaries as CSV |
| Instellingen | Connection to the heat pump (address, port, unit id, poll interval, profiles) or the simulator, with the live connection status; room sensors; the kWh meter; the installation (cylinder content, power per ELK step, degree day base, electricity price) |

Pages only show what the pump provides: anything missing is listed at the
bottom of the page instead of breaking it. Labels carry the sensor code of the
register behind them (BT1, BT6, BT25, ...), the names used on the pump and in
forums.

## How it works

```
collector (pymodbus)          ──> SQLite (./data) ──> Streamlit UI
          (paho-mqtt, optional) ┘
```

- The **collector** runs on its own (Streamlit only renders and stops when nobody
  is looking). At startup it probes every register in the profile and then polls
  only the registers that answered, by default every 30 seconds, with a single
  connection.
- **Profiles** (YAML) describe the registers. The UI asks for a *role* such as
  `outdoor_temp` or `degree_minutes`, never for an address, so a register that
  sits elsewhere or is missing on your firmware is fixed in a profile, not in
  the code.
- Optionally the collector also listens to an **MQTT** broker for room
  temperature and humidity sensors, such as Zigbee2MQTT, ESPHome or Tasmota
  (see [Room sensors](#room-sensors-mqtt)).
  It only subscribes; nothing is published. Rooms keep being measured when
  the heat pump cannot be reached.
- Raw samples are kept for 7 days and then folded into 5-minute averages,
  which are kept for 2 years. Averages make no sense for states (priority,
  SG Ready mode, additional heat steps), so every change of a state is also
  logged exactly; the log of setting changes is kept forever. A summary per day
  (kWh, running time, starts, temperatures, how much was measured) is kept
  forever too, so seasons stay comparable.

## Try it in one command

No heat pump needed: this starts HeatZIE with the built-in simulator and a
week of simulated history, so every page has something to show.

```bash
docker run --rm -p 8501:8501 -e HEATZIE_SIMULATE=true -e HEATZIE_SIM_HISTORY_DAYS=7 ghcr.io/nickybulthuis/heatzie:latest
```

Open http://localhost:8501 after about half a minute (filling the history
comes first). Nothing is kept: stop it with Ctrl+C and it is gone.

## Quick start

With Docker (images for amd64 and arm64, so a Raspberry Pi 4/5 works too):

```bash
mkdir heatzie && cd heatzie
curl -O https://raw.githubusercontent.com/nickybulthuis/heatzie/main/docker-compose.yml
docker compose up -d
```

Open http://localhost:8501 and go to **Instellingen**: enter the address of the
controller, or pick the simulator to look around without a heat pump. The
collector connects straight away and shows how many registers answer; no
restart needed. Data is stored in `./data`.

Without Docker (requires [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/nickybulthuis/heatzie.git && cd heatzie
uv sync
uv run heatzie run
```

To see graphs straight away when trying out the simulator, fill the database
with a few days of simulated history first:

```bash
HEATZIE_SIMULATE=true uv run heatzie simulate-history --days 7
```

## Connecting the SMO S40

1. On the controller, enable Modbus TCP/IP in menu **7.5.9** (you can restrict
   access to one IP address there: use the address of the machine running
   HeatZIE). Network settings are in menu **5.2**; give the controller a fixed
   IP address.
2. In HeatZIE, open **Instellingen**, enter the controller's address and save.
   The status at the top tells you whether it connected and how many registers
   answered.
3. Compare the profile with your pump's own register export
   (see [below](#importing-your-pumps-register-export)).

## Configuration

The connection can be set on the **Instellingen** page; what you save there is
stored in `settings.json` in the data directory and takes precedence over the
environment. Everything can also be set with environment variables, for
example in a `.env` file next to `docker-compose.yml` (see `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `NIBE_HOST` | – | IP address of the controller (or set it in the UI). |
| `NIBE_PORT` / `NIBE_UNIT_ID` | 502 / 1 | Modbus TCP port and unit id. |
| `POLL_INTERVAL` | 30 | Seconds between polls (minimum 5; 15–30 recommended). |
| `HEATZIE_SIMULATE` | false | Use the built-in simulator. |
| `HEATZIE_SIM_SPEED` | 1 | Simulator time multiplier. |
| `HEATZIE_SIM_HISTORY_DAYS` | 0 | Simulator only: fill this many days of history into a new, empty database at startup. |
| `HEATZIE_PROFILES` | `nibe/smo_s40,nibe/s2060_6` | Profiles to combine, in order. |
| `HEATZIE_DATA_DIR` | `data` (`/data` in Docker) | Where the database and `settings.json` live. |
| `HEATZIE_RAW_RETENTION_DAYS` | 7 | Days of raw samples to keep. |
| `HEATZIE_AGG_RETENTION_DAYS` | 730 | Days of 5-minute averages to keep. |
| `HEATZIE_EVENT_RETENTION_DAYS` | = aggregates | Days of compressor runs, hot water charges and defrosts to keep. Day summaries and setting changes are kept forever. |
| `TZ` | `Europe/Amsterdam` | Time zone for days and clock times in the UI. |
| `MQTT_HOST` | – | MQTT broker your room sensors publish to (or set it in the UI). Empty: no room sensors. |
| `MQTT_PORT` | 1883 | Broker port. |
| `MQTT_USER` / `MQTT_PASSWORD` | – | Broker login, if it asks for one. |
| `MQTT_BASE_TOPIC` | `zigbee2mqtt` | Base topics the sensors publish under, separated by commas. Set but empty: every topic on the broker. |
| `MQTT_MAX_AGE` | 7200 | Seconds after which a sensor's last message counts as missing. |
| `MQTT_PUBLISH` | `false` | Publish every poll's values to the broker (or switch it on in the UI); see [Publishing to MQTT](#publishing-to-mqtt). |
| `MQTT_PUBLISH_TOPIC` | `heatzie` | Topic to publish under. |
| `HEATZIE_DHW_VOLUME` | – | Hot water cylinder content in litres, to turn standing loss into W (or set it in the UI). |
| `HEATZIE_AUX_STEP_KW` | – | Electric power of one additional heat (ELK) step in kW, to estimate its kWh (or set it in the UI). |
| `HEATZIE_DEGREE_DAY_BASE` | 18 | Base temperature (°C) for heating degree days. |
| `HOMEWIZARD_HOST` | – | IP address of a HomeWizard kWh meter in the heat pump's supply (or set it in the UI). Empty: no meter. |
| `HEATZIE_TARIFF` | – | Fixed electricity price in € per kWh, all-in, to show costs (or set it in the UI). |
| `HEATZIE_LOG_LEVEL` | `info` | `debug`, `info`, `warning` or `error`; see below. |

### Logs

`docker compose logs -f heatzie` shows what the collector is doing. At `info`
it logs connecting to the heat pump and the broker, the probe result (which
registers answer, which are not on your device), every change of a state
(priority, SG Ready, defrost, ...), every new MQTT device and a sensor that
falls silent or comes back, and every five minutes one line with the main
values and the room temperatures. At `debug` it adds every Modbus read, every
MQTT message (and why one is ignored) and every poll. Passwords are never
logged.

## Room sensors (MQTT)

Temperature and humidity sensors that publish to an MQTT broker can be shown
per room: [Zigbee2MQTT](https://www.zigbee2mqtt.io/), ESPHome, Tasmota,
Shelly or anything else. For sensors HeatZIE only listens; publishing its own
values is a separate switch (see [Publishing to MQTT](#publishing-to-mqtt)).

1. On **Instellingen → Kamersensoren**, fill in the MQTT broker and the base
   topics your sensors publish under, separated by commas (for example
   `zigbee2mqtt, esphome, tele`; the default is `zigbee2mqtt`; leave it empty
   to hear every topic on the broker), and save.
2. Sensors appear in the table below as soon as they report (they send a
   message when a value changes, so this can take a few minutes). Each topic
   under a base topic is a device, named by the rest of the topic. Tick the
   ones to record, give each a name (for example the room it is in), check
   which field holds the temperature and which the humidity (HeatZIE fills in
   a guess), choose its floor and group, and save. Topics without a field that
   looks like a temperature or humidity are behind a switch. The floors (top
   to bottom) and the groups (for example front and back, or north and south)
   are two lists above the table that you fill in yourself. Rooms without a
   sensor can be added in the table below it, so the house looks complete.
3. The choice is written to `profiles/user/zigbee2mqtt.yaml`, and the
   **Huis** page shows the rooms. The first room with a temperature is the
   main room; its temperature is also used on the Stooklijn page. Floors and
   groups are stored in the data directory (`layout.json`).

Messages are read like this:

| Source | Topic | Message | Field |
|---|---|---|---|
| Zigbee2MQTT | `zigbee2mqtt/Woonkamer` | `{"temperature": 20.8, "humidity": 54}` | `temperature`, `humidity` |
| ESPHome | `esphome/sensor/hal_temp/state` | `20.5` | `value` |
| Tasmota | `tele/kamer/SENSOR` | `{"AM2301": {"Temperature": 20.5}}` | `AM2301.Temperature` |

A temperature and a humidity on separate topics (as ESPHome sends them) are two
sensors with the same room name. Zigbee2MQTT's own `bridge/` topics, Home
Assistant discovery topics and `/set`, `/get` and `/availability` topics are
skipped.

The file is an ordinary profile with MQTT registers (`device` is the topic after
the base topic, `key` the field, `room` the room), so it can also be written by
hand; see `profiles/zigbee2mqtt/example_rooms.yaml`. The simulator uses that
example when no room sensors are configured.

## Publishing to MQTT

With **Waarden van de warmtepomp publiceren** ticked on **Instellingen →
Kamersensoren** (or `MQTT_PUBLISH=true`), the collector puts every poll on the
same broker, for Node-RED or anything else that speaks MQTT. It writes to the
broker only, never to the heat pump.

- `heatzie/state`: one retained JSON message per poll. Values are keyed by
  role (the same names the UI uses), or by register id when a register has no
  role or shares it with another. States also get their label as `<key>_text`.
  Settings are read every ten minutes and keep their last value in between; a
  register without a value is `null`. Room sensors from MQTT are left out,
  they are on the broker already; the kWh meter is included.

  ```json
  {"ts": 1765960000, "outdoor_temp": 3.2, "degree_minutes": -120,
   "compressor_hz": 42, "priority": 30, "priority_text": "Verwarming", ...}
  ```

- `heatzie/status`: `online` while the collector is connected, `offline`
  when it stops or disappears (retained, the latter through the last will).

The topic is set with `MQTT_PUBLISH_TOPIC`. The room sensor listener skips it,
so HeatZIE never hears its own messages as a sensor, also with an empty base
topic.

## kWh meter (HomeWizard)

The pump's own power register is an estimate. For measured electricity, put a
HomeWizard kWh meter (single or three phase) in the supply of the heat pump,
switch on its local API in the HomeWizard Energy app, and enter its IP address
on the **Instellingen** page (or `HOMEWIZARD_HOST`). The collector reads
`http://<meter>/api/v1/data` at every poll, also while the pump cannot be
reached, and stores the power and the running total. Energie, Overzicht, the
hot water charges and compressor runs then use the meter: kWh per day from the
meter's own total, so nothing is lost between polls. The registers come from
`profiles/homewizard/kwh_meter.yaml`.

## Profiles

```
profiles/drivers/   protocol defaults (modbus_tcp)
profiles/nibe/      smo_s40.yaml, s2060_6.yaml
profiles/zigbee2mqtt/  example_rooms.yaml (room sensors, used by the simulator)
profiles/user/      your own overrides and extra registers (applied last)
```

Each register has an `id`, `name`, `address`, `function` (`input` = FC04,
`holding` = FC03), `type` (`u8`, `s8`, `u16`, `s16`, `u32`, `s32`), `factor`,
`unit`, `group`, an optional `role` and optional `enum` mapping. Settings of the
pump (heating curve, offset, hot water start and stop, degree minute thresholds)
are read every ten minutes instead of every poll and every change is logged;
a register is a setting when its role is one (`SETTING_ROLES` in
`src/heatzie/profiles/roles.py`) or when it has `setting: true`. A room sensor
has `device`, `key` and `room` instead of `address`, `function` and `type`. Profiles
listed later override earlier ones field by field, matched by `id`.

Registers differ per combination of pump, accessories and firmware. **The
register export from your own pump (USB) is the source of truth.** The shipped
NIBE profiles are based on the SMO S40 register list published by the
[nibe](https://github.com/yozik04/nibe) project and are all marked
`verified: false` until checked on a real installation. Compare them with your
export and put corrections in `profiles/user/` (see the README there).

### Importing your pump's register export

Export the register list to a USB stick on the pump (set the pump's language
to English first, so titles can be matched), then either:

- open **Registers → Registerexport pomp** in the UI and upload the file, or
- run `heatzie compare-export <file>` (add `--write` to save the result).

HeatZIE compares every profile register with the export. Registers are matched
on address, type and factor, and on the sensor code in the title (BT1, BT6,
EB101-BT3, GP1, ...). A sensor found at another address is proposed as a
correction. You tick what to take over, and optionally add extra registers
from the export, optionally with a role (for example `heating_curve` for the
curve setting, so the Stooklijn page shows it). The result is saved as `profiles/user/register_export.yaml`,
with `verified: true` on everything taken over, and the collector reloads the
profile and probes again. In Docker, `profiles/user` is mounted writable for
this.

Things to check first on a real pump:

- the word order of 32-bit registers (`word_order` in
  `profiles/drivers/modbus_tcp.yaml`): degree minutes and compressor starts
  look wildly wrong if it is reversed;
- the degree minutes register (S-series: holding 11, 32 bit; older controllers
  use 43005);
- the compressor frequency register for your outdoor unit.

## Commands

```
heatzie check-profiles   validate the selected profiles
heatzie probe            read every register once and print the result
heatzie collect          run only the collector
heatzie ui               run only the UI
heatzie run              collector + UI (what the container runs)
heatzie compare-export   compare the pump's register export with the profiles
heatzie simulate-history fill an empty database with simulated history
heatzie --version        show the version
```

The version is also shown at the bottom of the sidebar in the app.

## Development and contributing

```bash
uv sync
uv run pre-commit install
uv run pytest
```

Corrections to the SMO S40 / S2060 profiles checked on a real installation are
especially welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). Profiles for other
heat pumps are out of scope (see [Supported hardware](#supported-hardware)).

## Notes

- Read-only by design. Writing over Modbus to a NIBE is unreliable and is not
  supported.
- HeatZIE is not a COP tool. A COP page will only appear once there is a heat
  source (a heat meter or a profile role), and estimates will always be
  labelled as such.
- HeatZIE has no login. Keep it on your local network; see
  [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). NIBE is a trademark of NIBE AB; HeatZIE is not affiliated with
or endorsed by NIBE.
