# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

- Seizoen → Seizoen tot nu: electricity (or compressor hours) since 1 July
  against degree days since 1 July, this season beside last season, so the
  two compare at the same amount of cold rather than on the same date. For
  the running season also what last season had used by today's date, and an
  estimate for the whole season: this season's energy signature read off at
  last season's weather on the days still to come.
- Overzicht → Per temperatuur: the same kind of day in two periods side by
  side (last 4, 8 or 12 weeks against the weeks before or a year earlier),
  per band of outdoor temperature: kWh per day, estimated COP from the pump's
  energy log, minutes per start, short runs, supply temperature, lift,
  defrosting and additional heat. Shows whether the installation runs
  differently in the same cold, apart from a cold or mild month.
- Verbruik tegen het weer: Overzicht, Seizoen, Wijzigingen and Energie hold
  the days against what their weather would have asked had the installation
  run as in a reference (the 8 weeks before, last year around this time, last
  season, the weeks before a change, the period before). It reads each day off
  the reference's energy signature, so hot water and standby are a fixed part
  instead of being divided by the cold. Energie draws the line of the period
  before beside the current one.
- Huis: every room has a kind (Woonruimte, Slaapkamer, Badkamer, set on
  Instellingen → Kamersensoren) with its own temperature bands, so a bedroom
  is fine cooler and a bathroom warmer than the living room. A legend under
  the house explains the colours per kind in use.
- The collector can publish every poll's values to MQTT (`MQTT_PUBLISH`, or a
  switch on Instellingen → Kamersensoren): one retained JSON message keyed by
  role on `heatzie/state`, and `online`/`offline` on `heatzie/status`.
- SMO S40: the electric power comes from the energy log (input 2305) instead of
  input 2176, which reads 0 W on an SMO S40 + S2060-6 while the compressor
  runs. `compare-export` accepts a register read in W where the export says kW.
- The schematic no longer shows "volgende ontdooiing over –" when the pump
  gives no time to the next defrost; the help for the charge pump explains
  that 1 % is its minimum, not 1 % of the flow.
- Nu shows the estimated COP of the last hour and of today under the electric
  power, when the pump keeps an energy log.
- Energie shows an estimated COP from the pump's own energy log (heat produced
  and electricity used per hour, both estimated by the pump): per day, for the
  period, for heating and hot water apart, and against the outdoor temperature.
  Always labelled as an estimate; the day summaries keep the logged kWh.
- The schematic and Aanvoer en retour show the charge pump (GP12) of the
  outdoor unit when the profile has one, and the schematic shows the
  compressor current under its frequency.
- The NIBE profiles are checked against the register export of a real SMO S40
  with an S2060-6: registers found there are `verified: true`. The outdoor unit
  alarm moved to input 1495; added the pump's own energy log (kWh per hour,
  totals), auxiliary heater hours for heating and hot water, the charge pump
  (GP12) and the compressor current. SG Ready state (1911-1913), current
  sensors BE1-BE3 and a few defrost and degree minute registers are not in
  that export; their notes say so.
- `compare-export` and the import page read an export written by a pump set to
  Dutch (`Titel`, `Deelfactor`, `GRD MIN`, soft hyphens).
- Every room can say how it is heated (underfloor, radiator, convector with
  or without fans) on the Instellingen page; Huis draws it, and the convector fans turn
  while the pump heats the house.
- Huis draws the house like the schematic on Nu: a roof with the mean of the
  whole house, floors stacked under it, front and back split by a wall, every
  room tinted by its temperature, and supply and return coming in from the
  pump, up the risers and along every floor, flowing while the pump heats.
- The menu is grouped: nine items in three sections (Dagelijks, Details,
  Systeem) instead of fifteen. Related pages share an item with a switch at the
  top; old addresses forward to their new place.
- Historie page: a season (1 July to 30 June) against the season before,
  month by month, with its setting changes and notes, and the day summaries
  as a CSV that Dutch Excel opens directly.
- Overzicht compares with the same days a year earlier as well as with the
  period before; Energie can show all days.
- Setting changes are kept forever; how long events are kept can be set
  (`HEATZIE_EVENT_RETENTION_DAYS`).
- HomeWizard kWh meter: set its address on the Instellingen page
  (`HOMEWIZARD_HOST`) and HeatZIE reads its local API at every poll. Energie,
  Overzicht, hot water charges and compressor runs use the measured
  electricity instead of the pump's power register; kWh per day comes from the
  meter's running total. The simulator has a simulated meter.
- Fixed tariff (`HEATZIE_TARIFF`, or on the Instellingen page): costs on
  Energie (per period, per day, hot water), Overzicht (per day), Boiler (per
  charge) and Wijzigingen (per degree day before and after a change).
- Running totals (starts, hours, kWh) per day add up the steps between
  samples, so a counter that is reset does not hide the day.
- Overzicht page: the main efficiency indicators of the last week or month
  against the period before: kWh for heating per degree day, compressor hours
  per degree day, lift (supply minus outdoor while heating), share of hot
  water, share of additional heat (estimated in kWh when the power per step
  is set), short runs, starts per running hour and defrost time; and per
  week kWh per degree day with the lift. Indicators, not a COP.
- Energie: an energy signature line through the heating days, with how much
  more each degree colder costs and what is left at the heating limit.
- Graadminuten: hours past the compressor and additional heat thresholds per
  day, and how the degree minutes spread.
- Boiler: standing loss in W and heat lost and tapped in kWh, once the
  cylinder content is set; charges for the periodic increase (legionella)
  are recognised, not counting charges raised by SG Ready.
- Instellingen: an Installatie section for the cylinder content, the power
  per additional heat step and the degree day base
  (`HEATZIE_DHW_VOLUME`, `HEATZIE_AUX_STEP_KW`, `HEATZIE_DEGREE_DAY_BASE`).
- Day summaries also hold additional heat step-hours, compressor runs and
  short runs, defrost time and the supply while heating.
- Wijzigingen page: every change of a pump setting with when, what it was
  and what it became, each changed setting as a line over time, and a
  comparison of the days before a change with the days after it (kWh and
  compressor hours per degree day, starts, minutes per start, additional heat,
  supply), with a warning when the weather differed a lot. A logbook for your
  own notes ("filter cleaned").
- Setting changes and notes are marked in the charts on Nu, Graadminuten,
  Boiler and Energie; Stooklijn says when the curve changed in the period.
- Settings of the pump (heating curve, offset, minimum and maximum supply,
  hot water start and stop, periodic increase, degree minute thresholds) are
  read every ten minutes instead of every poll, and every change is logged.
  The SMO S40 profile has the heating curve, offset, minimum and maximum
  supply and the periodic hot water settings (not yet verified).
- Day summaries: after every day the collector stores kWh, running time,
  starts, hot water charges, defrosts, outdoor, supply and return and how much
  of the day was measured. They are kept without an end date, so a year or a
  season loads fast. The Energie page reads them; days with gaps in the data
  are drawn faint and left out of totals and comparisons.
- Huis page is optional: it is in the menu only when room sensors are set up,
  so HeatZIE works with the heat pump alone. It now answers a heat pump
  question: does the heating curve suit the house? Per heating day the mean
  indoor temperature against the mean outdoor temperature, with a trend line
  and a verdict (curve too flat, too steep, shift too high or too low, or
  fine) against a wanted temperature, and per room how far it cools when it
  freezes (a hint for balancing). The pump strip and the supply and return
  axis show only while the pump delivers data. Each side (front, back) is
  framed as a column, and the means are labelled.
- Logging: the collector tells what it does, for the heat pump and the room
  sensors: connections, the probe result, state changes, new and silent MQTT
  devices, and every five minutes the main values. `HEATZIE_LOG_LEVEL=debug`
  adds every Modbus read and MQTT message.
- Events: the collector stores every compressor run, hot water charge and
  estimated defrost with a summary, so they outlive the week of raw samples.
- Compressor page: run length, pauses and short cycling; requested against
  actual frequency; refrigerant circuit trends.
- Aanvoer en retour page: ΔT with the circulation pump speed.
- Boiler: a table of every charge, and standing loss told apart from tapping.
- Energie: kWh and compressor runtime split into heating and hot water.
- Room sensors over MQTT: temperature and humidity per room from Zigbee2MQTT,
  ESPHome, Tasmota, Shelly or any other source, set up on the Instellingen
  page (`MQTT_*` settings). Several base topics, or none to hear every topic;
  JSON messages (nested ones flattened to `a.b`) and bare numbers; you pick
  which field is the temperature and which the humidity, with a guess filled
  in. You list your own floors (top to
  bottom) and groups (front and back, north and south, a wing, ...), and give
  every room one of each; rooms without a sensor can be added too. The Huis
  page shows outdoor, supply and return at the top, then the house as a grid
  (floors as rows, groups as columns) with a card per room, tinted by
  temperature, with its trend over the last hour and humidity on a small bar
  with the 40–60 % band, all cards the same size; the mean per floor, per
  group and of the whole house in labelled boxes beside and below the rooms;
  the mean temperature
  per floor over time with supply and return; and the history and a summary
  per room. The simulator simulates three rooms in an example layout.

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
