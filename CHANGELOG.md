# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

- Huis page draws your own house in 3D: floors and rooms (with their kind,
  width and sensor) arranged on the Instellingen page, exploded so every floor
  stays in view, each room tinted by its temperature; replaces the fixed
  built-in house.

- Events: the collector stores every compressor run, hot water charge and
  estimated defrost with a summary, so they outlive the week of raw samples.
- Compressor page: run length, pauses and short cycling; requested against
  actual frequency; refrigerant circuit trends.
- Aanvoer en retour page: ΔT with the circulation pump speed.
- Boiler: a table of every charge, and standing loss told apart from tapping.
- Energie: kWh and compressor runtime split into heating and hot water.
- Room sensors from Zigbee2MQTT: temperature and humidity per room, set up on
  the Instellingen page (`MQTT_*` settings), and a Kamers page (now Huis) with a drawing
  of the house, its rooms and the heat pump. The simulator simulates three
  rooms.
- Huis page (replaces Kamers): the house in 3D with the heat pump and its
  sensors, frosted-glass labels, light running along the pipes while the pump
  heats or makes hot water, and the pump's state. A built-in isometric house
  places the sensors by itself; or upload your own picture and place any heat
  pump register or Zigbee2MQTT sensor and the pipes on it, with a live
  preview, on the Instellingen page.

## [0.1.0] - 2026-12-09

First public version.

- Collector over Modbus TCP with auto-probe, a single connection and back-off;
  SQLite storage with 5-minute aggregates and an exact log of state changes.
- YAML profiles with roles; NIBE SMO S40 and S2060-6 (EB101) profiles, not yet
  verified on a real installation.
- Built-in simulator, also for filling history (`simulate-history`).
- Pages: Nu (with a live schematic), Graadminuten, Stooklijn, Boiler,
  Ontdooien, SG Ready, Energie, Registers and Instellingen.
- Import of the pump's USB register export to correct and extend profiles.
- Connection settings in the UI, applied without a restart.
- Docker image for amd64 and arm64.
- Ontdooien: additional heat (ELK) during and just after defrosts: count,
  minutes, per day and in the 24-hour chart; the schematic marks the ELK
  when it runs during a defrost.
- Releases from the GitHub UI (tag vX.Y.Z) publish the image as `latest`
  and `X.Y.Z`; the version is shown in the app and by `heatzie --version`.
- `HEATZIE_SIM_HISTORY_DAYS` and a one-line `docker run` demo.

[Unreleased]: https://github.com/nickybulthuis/heatzie/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/nickybulthuis/heatzie/releases/tag/v0.1.0
