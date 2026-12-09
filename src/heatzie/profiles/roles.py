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
    # Status
    "priority": "Prioriteit",
    "alarm": "Alarm",
    "alarm_outdoor_unit": "Alarm buitendeel",
    # Compressor
    "compressor_hz": "Compressorfrequentie",
    "compressor_hz_requested": "Gevraagde compressorfrequentie",
    "compressor_starts": "Compressorstarts",
    "compressor_hours": "Bedrijfsuren compressor",
    "compressor_hours_dhw": "Bedrijfsuren compressor warm water",
    "pump_speed": "Toerental circulatiepomp",
    # Defrosting (outdoor unit)
    "defrosting": "Ontdooien",
    "time_to_defrost": "Tijd tot ontdooien",
    # Additional heat (ELK)
    "aux_heater": "Bijverwarming actieve trappen",
    "aux_blocked": "Bijverwarming geblokkeerd",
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
    # Outdoor unit internals
    "outdoor_unit_outdoor_temp": "Buitentemperatuur buitendeel",
    "outdoor_unit_return_temp": "Retour buitendeel",
    "condenser_temp": "Condensor",
    "discharge_temp": "Persgas",
    "liquid_line_temp": "Vloeistofleiding",
    "suction_gas_temp": "Zuiggas",
    "evaporator_temp": "Verdamper",
}
