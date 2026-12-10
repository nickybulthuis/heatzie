# HeatZIE

[![CI](https://github.com/nickybulthuis/heatzie/actions/workflows/ci.yml/badge.svg)](https://github.com/nickybulthuis/heatzie/actions/workflows/ci.yml)
[![Release](https://github.com/nickybulthuis/heatzie/actions/workflows/release.yml/badge.svg)](https://github.com/nickybulthuis/heatzie/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local dashboard that shows what your heat pump is doing: compressor, priority,
degree minutes, temperatures, hot water, additional (electric) heat and SG Ready.

HeatZIE reads the heat pump over Modbus TCP, stores the values in a local SQLite
database and shows them in a Streamlit UI. It is read-only. The first target is
a **NIBE SMO S40 controller with an S2060-6 air/water heat pump**; other pumps
can be added through register profiles.

> Status: early development. Collector, profiles, simulator and dashboard work
> against the simulator. The NIBE register addresses have **not yet been
> verified** on a real pump (see [Profiles](#profiles)).

## Pages

| Page | Shows |
|---|---|
| Nu | Priority, compressor frequency, supply vs. calculated supply, return, outdoor, hot water, degree minutes, alarms, last 6 hours; a live schematic of outdoor unit, indoor module, three-way valve, heating and boiler with all sensor values |
| Huis | The house in 3D with the heat pump and every sensor on it: a built-in isometric house or your own picture, with frosted-glass labels, light running along the pipes while the pump heats or makes hot water, and the pump's state. Below it, temperature per room against outdoor temperature, humidity with the 40–60 % band, and a summary per room |
| Graadminuten | Degree minutes with the compressor and additional-heat start thresholds, compressor and additional-heat activity |
| Compressor | Every compressor run: starts today, median run and pause, share of runs under 10 minutes (short cycling), runs per day and run length against outdoor temperature, split into heating and hot water; requested against actual frequency; refrigerant circuit temperatures over time |
| Stooklijn | The heating curve as the pump applies it: calculated and actual supply temperature against outdoor temperature, per degree, with the curve settings when the profile has them |
| Aanvoer en retour | Supply minus return (ΔT) while the compressor heats, with the circulation pump speed, for heating and hot water apart and per compressor frequency band |
| Boiler | Hot water temperature against start/stop for the current hot water mode, charges per day, immersion heater use during hot water; a table of every charge (temperature before and after, duration, kWh, ELK, stop reached); standing loss in K per hour told apart from tapping, and when hot water is drawn off |
| Ontdooien | Defrosts of the outdoor unit: per day against outdoor temperature, duration, time to next defrost, and the last 24 hours of supply/return with defrosts shaded. How often the additional heater (ELK) was on during a defrost or in the 15 minutes after it. Exact with a defrost register, otherwise estimated (and labelled so) from supply dropping below return while the compressor runs |
| SG Ready | Current mode and input contacts, timeline, hours per mode per day |
| Energie | kWh per day (from the pump's own power register for now) split into hot water and heating, running time of compressor (heating and hot water) and additional heat, kWh vs. outdoor temperature |
| Registers | Probe results (found / no sensor / not found), raw words, which register serves each role, re-probe button, register export import, CSV export |
| Instellingen | Connection to the heat pump (address, port, unit id, poll interval, profiles) or the simulator, with the live connection status |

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
  `outdoor_temp` or `degree_minutes`, never for an address, so the same UI works
  for any pump whose profile provides that role.
- Optionally the collector also listens to **Zigbee2MQTT** for room
  temperature and humidity sensors (see [Room sensors](#room-sensors-zigbee2mqtt)).
  It only subscribes; nothing is published. Rooms keep being measured when
  the heat pump cannot be reached.
- Raw samples are kept for 7 days and then folded into 5-minute averages,
  which are kept for 2 years. Averages make no sense for states (priority,
  SG Ready mode, additional heat steps), so every change of a state is also
  logged exactly.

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

## Connecting a NIBE S-series pump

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
| `TZ` | `Europe/Amsterdam` | Time zone for days and clock times in the UI. |
| `MQTT_HOST` | – | MQTT broker that Zigbee2MQTT publishes to, for room sensors (or set it in the UI). Empty: no room sensors. |
| `MQTT_PORT` | 1883 | Broker port. |
| `MQTT_USER` / `MQTT_PASSWORD` | – | Broker login, if it asks for one. |
| `MQTT_BASE_TOPIC` | `zigbee2mqtt` | Zigbee2MQTT's `mqtt.base_topic`. |
| `MQTT_MAX_AGE` | 7200 | Seconds after which a sensor's last message counts as missing. |

## Room sensors (Zigbee2MQTT)

Temperature and humidity sensors paired with
[Zigbee2MQTT](https://www.zigbee2mqtt.io/) can be shown per room:

1. On **Instellingen → Huis en kamersensoren**, fill in the MQTT broker (the
   one Zigbee2MQTT publishes to) and save.
2. Under **Indeling van het huis**, make the floors (level 0 is the ground
   floor, 1 the first floor, -1 a basement) and the rooms on them, left to
   right: a name (for example "Slaapkamer Jan"), a kind (woonkamer,
   slaapkamer, badkamer, garage, zolder, ...), the floor, the sensor if it
   has one, and a width relative to the other rooms on that floor. Sensors
   appear in the list as soon as they report (they send a message when a
   value changes, so this can take a few minutes).
3. Save. The house is stored as `house.json` in the data directory and the
   sensors are written to `profiles/user/zigbee2mqtt.yaml`. The main room's
   temperature is also used on the Stooklijn page.

The file is an ordinary profile with MQTT registers (`device` is the friendly
name in Zigbee2MQTT, `key` the field in its JSON message, `room` the room), so it
can also be written by hand; see `profiles/zigbee2mqtt/example_rooms.yaml`. The
simulator uses that example when no room sensors are configured.

### The house view

The **Huis** page draws your house in 3D, in a dark, glassy style: every
floor as a plate with its rooms on it as glass blocks, the floors floating
apart so none hides another, the outdoor unit and hot water cylinder beside
the ground floor. Each room is tinted by its temperature against what suits
its kind (a bedroom may be cooler than the living room; a garage or attic is
not judged) and labelled with temperature and humidity. Supply and return rise
along the side of the house to a manifold on every floor, run from there as
two mains along the front of the floor, and branch up into every heated room
(not a garage or attic). Light runs through them while the pump heats, and
into the cylinder while it makes hot water; a chip shows what the pump is
doing.

Prefer a picture of your own house (a 3D render, cut-away, floor plan or
photo)? Upload it under **Instellingen → Plaat van het huis** (PNG, JPG,
WebP or SVG, at most 10 MB; large pictures are scaled down to 2000 px) and
place on it:

- sensors: any register of the heat pump, or a Zigbee2MQTT sensor
  (temperature and humidity together), at a position in percent of the
  picture's width (X) and height (Y), 0, 0 being the top left;
- pipes as a few points (`X, Y; X, Y; ...`) from the heat pump onwards, each
  of a kind: supply, return or hot water.

A preview with a 10 % grid shows the result while you edit. The picture and
positions are stored in the data directory (`plan.json`, `plan.<ext>`).

## Profiles

```
profiles/drivers/   protocol defaults (modbus_tcp)
profiles/nibe/      smo_s40.yaml, s2060_6.yaml
profiles/zigbee2mqtt/  example_rooms.yaml (room sensors, used by the simulator)
profiles/user/      your own overrides and extra registers (applied last)
```

Each register has an `id`, `name`, `address`, `function` (`input` = FC04,
`holding` = FC03), `type` (`u8`, `s8`, `u16`, `s16`, `u32`, `s32`), `factor`,
`unit`, `group`, an optional `role` and optional `enum` mapping. A room sensor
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

Profiles for more heat pumps and corrections checked on a real installation
are especially welcome. See [CONTRIBUTING.md](CONTRIBUTING.md); start a new
profile from [`docs/profile-template.yaml`](docs/profile-template.yaml).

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
