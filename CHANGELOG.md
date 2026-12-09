# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

## [0.1.0]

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
