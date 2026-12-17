"""Known roles. The UI asks for a role, never for an address.

Each role maps to a Dutch label for the UI. Several registers may share a role
(for example two possible supply sensors); the first one that answers wins.
"""

ROLES: dict[str, str] = {
    # Temperatures
    "outdoor_temp": "Buitentemperatuur",
    "outdoor_temp_avg": "Buitentemperatuur (gemiddeld)",
    "supply_temp": "Aanvoertemperatuur",
    "supply_target": "Berekende aanvoertemperatuur",
    "return_temp": "Retourtemperatuur",
    "dhw_top": "Boiler boven",
    "dhw_charge": "Boiler laadtemperatuur",
    "room_temp": "Kamertemperatuur",
    "room_humidity": "Luchtvochtigheid kamer",
    # Heating curve settings (climate system 1)
    "heating_curve": "Stooklijn",
    "heating_offset": "Stooklijnverschuiving",
    "supply_min": "Minimale aanvoertemperatuur",
    "supply_max": "Maximale aanvoertemperatuur",
    "auto_heating_start": "Automodus: verwarmen onder",
    "auto_aux_stop": "Automodus: bijverwarming onder",
    "own_curve_p1": "Eigen stooklijn bij -30 °C",
    "own_curve_p2": "Eigen stooklijn bij -20 °C",
    "own_curve_p3": "Eigen stooklijn bij -10 °C",
    "own_curve_p4": "Eigen stooklijn bij 0 °C",
    "own_curve_p5": "Eigen stooklijn bij 10 °C",
    "own_curve_p6": "Eigen stooklijn bij 20 °C",
    "own_curve_p7": "Eigen stooklijn bij 30 °C",
    # Degree minutes
    "degree_minutes": "Graadminuten",
    "dm_start_compressor": "Graadminuten start compressor",
    "dm_diff_start_aux": "Graadminuten verschil start bijverwarming",
    # Hot water settings
    "dhw_mode": "Warmwaterstand",
    "dhw_start_low": "Start warm water (zuinig)",
    "dhw_start_normal": "Start warm water (normaal)",
    "dhw_start_high": "Start warm water (luxe)",
    "dhw_stop_low": "Stop warm water (zuinig)",
    "dhw_stop_normal": "Stop warm water (normaal)",
    "dhw_stop_high": "Stop warm water (luxe)",
    "dhw_periodic": "Periodiek verhogen warm water",
    "dhw_periodic_interval": "Interval periodiek verhogen",
    "dhw_periodic_stop": "Stoptemperatuur periodiek verhogen",
    # Status
    "priority": "Prioriteit",
    "dhw_valve": "Wisselklep warm water",
    "alarm": "Alarm",
    "alarm_outdoor_unit": "Alarm buitendeel",
    # Compressor
    "compressor_hz": "Compressorfrequentie",
    "compressor_hz_requested": "Gevraagde compressorfrequentie",
    "compressor_starts": "Compressorstarts",
    "compressor_hours": "Bedrijfsuren compressor",
    "compressor_hours_dhw": "Bedrijfsuren compressor warm water",
    "pump_speed": "Toerental circulatiepomp",
    "charge_pump_speed": "Toerental laadpomp",
    "compressor_current": "Stroom compressor",
    # Defrosting (outdoor unit)
    "defrosting": "Ontdooien",
    "time_to_defrost": "Tijd tot ontdooien",
    # Additional heat (ELK)
    "aux_heater": "Bijverwarming actieve trappen",
    "aux_blocked": "Bijverwarming geblokkeerd",
    "external_blocking": "Externe blokkering",
    "aux_step_blocking": "Blokkering stapgestuurde bijverwarming",
    "dhw_more": "Meer warm water",
    "aux_hours": "Bedrijfsuren bijverwarming",
    # SG Ready
    "sg_ready_state": "SG Ready-stand",
    "sg_ready_input_a": "SG Ready ingang A",
    "sg_ready_input_b": "SG Ready ingang B",
    # Electricity
    "electric_power": "Elektrisch vermogen",
    "current_l1": "Stroom L1",
    "current_l2": "Stroom L2",
    "current_l3": "Stroom L3",
    "meter_power": "Vermogen (kWh-meter)",
    "meter_energy": "Elektra totaal (kWh-meter)",
    # The pump's own energy log: energy in the last hour, estimated by the pump (no heat meter)
    "heat_produced_total": "Warmte totaal (schatting pomp)",
    "electricity_used_total": "Elektra totaal (schatting pomp)",
    "heat_produced_heating": "Geproduceerde warmte verwarming (laatste uur)",
    "heat_produced_dhw": "Geproduceerde warmte warm water (laatste uur)",
    "energy_used_heating": "Gebruikte elektra verwarming (laatste uur)",
    "energy_used_dhw": "Gebruikte elektra warm water (laatste uur)",
    "aux_energy_heating": "Elektra bijverwarming verwarming (laatste uur)",
    "aux_energy_dhw": "Elektra bijverwarming warm water (laatste uur)",
    # Outdoor unit internals
    "outdoor_unit_outdoor_temp": "Buitentemperatuur buitendeel",
    "outdoor_unit_return_temp": "Retour buitendeel",
    "condenser_temp": "Condensor",
    "discharge_temp": "Persgas",
    "liquid_line_temp": "Vloeistofleiding",
    "suction_gas_temp": "Zuiggas",
    "evaporator_temp": "Verdamper",
    "condenser_pressure": "Hogedruk (condensor)",
    "low_pressure": "Lagedruk (verdamper)",
    "compressor_time_to_start": "Compressor start over",
    "controller_version": "Softwareversie regelaar",
    "outdoor_unit_version": "Softwareversie buitendeel",
}

# Roles that are settings of the pump, not measurements: they change only when someone changes them. The collector
# reads them less often and logs every change exactly, so the UI can show when a setting changed and what followed.
# A register without one of these roles can be marked a setting in its profile with ``setting: true``.
SETTING_ROLES: frozenset[str] = frozenset(
    {
        "controller_version",
        "outdoor_unit_version",
        "heating_curve",
        "heating_offset",
        "supply_min",
        "supply_max",
        "auto_heating_start",
        "auto_aux_stop",
        "own_curve_p1",
        "own_curve_p2",
        "own_curve_p3",
        "own_curve_p4",
        "own_curve_p5",
        "own_curve_p6",
        "own_curve_p7",
        "dm_start_compressor",
        "dm_diff_start_aux",
        "dhw_mode",
        "dhw_start_low",
        "dhw_start_normal",
        "dhw_start_high",
        "dhw_stop_low",
        "dhw_stop_normal",
        "dhw_stop_high",
        "dhw_periodic",
        "dhw_periodic_interval",
        "dhw_periodic_stop",
    }
)
