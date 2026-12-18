"""Short explanations of heat pump terms, shown as (?) help and page introductions.

One place for the wording, so a term means the same on every page. Written for someone who just got a heat pump;
NIBE terms where NIBE has its own (degree minutes, ELK steps). Nothing here claims a factory default or a menu number
unless it is in the project notes (CLAUDE.md).
"""

from __future__ import annotations

import streamlit as st

HELP = {
    "outdoor_temp": "Gemeten door de buitenvoeler van de regelaar. Hiermee rekent de pomp via de stooklijn uit hoe "
    "warm "
    "het verwarmingswater moet zijn.",
    "supply_temp": "Aanvoer: de temperatuur van het water dat van de warmtepomp naar de verwarming (vloer, radiatoren) "
    "gaat.",
    "supply_target": "Berekende aanvoer: de aanvoertemperatuur die de pomp nu wil halen, uitgerekend uit de "
    "buitentemperatuur en de stooklijn.",
    "return_temp": "Retour: het water dat afgekoeld terugkomt uit de verwarming. ΔT is het verschil tussen aanvoer en "
    "retour: hoeveel graden het water in het huis heeft afgegeven.",
    "pump_speed": "Hoe hard de circulatiepomp het verwarmingswater rondpompt, in procent van zijn maximum. Meer "
    "snelheid geeft meer debiet (liters per minuut) en een kleinere ΔT.",
    "charge_pump_speed": "Hoe hard de laadpomp (GP12) het water door het buitendeel pompt, in procent van zijn "
    "regelbereik, niet van het debiet. De pomp regelt op de ΔT over het buitendeel: draait de compressor laag, dan "
    "is weinig debiet nodig en staat de pomp op zijn minimum (1 %) en draait toch gewoon.",
    "condenser_temp": "Water uit de condensor van het buitendeel: zo warm komt het water uit de warmtepomp, vóór de "
    "bijverwarming en de 3-wegklep.",
    "outdoor_unit_return_temp": "Water dat het buitendeel in gaat: de retour van verwarming of boiler, net vóór de "
    "warmtepomp.",
    "delta_t": "ΔT = aanvoer − retour. Hoe groter, hoe meer warmte elke liter water afgeeft. Voor dezelfde warmte "
    "geeft minder debiet een grotere ΔT.",
    "dhw_top": "Temperatuur bovenin de boiler (warm water). Daar tap je uit; onderin is het water kouder.",
    "degree_minutes": "Graadminuten (GM) tellen elke minuut het verschil tussen de werkelijke en de berekende aanvoer "
    "op. Negatief betekent: het huis krijgt minder warmte dan de stooklijn vraagt. Zakt het tot de startwaarde, dan "
    "start de compressor; zakt het nog verder, dan helpt de bijverwarming. Bij de stopwaarde stopt de compressor weer.",
    "compressor_hz": "Hoe hard de compressor draait. Een invertercompressor regelt zijn toerental (in Hz) mee met de "
    "vraag: 0 Hz is uit. Lang en rustig op een lage frequentie is het zuinigst.",
    "aux_heater": "Bijverwarming (ELK): een elektrisch element dat bijspringt als de warmtepomp het alleen niet "
    "redt, bijvoorbeeld bij strenge vorst of als de graadminuten ver wegzakken. Het werkt in trappen; elke trap "
    "voegt een vast vermogen toe. Elektrisch verwarmen kost per kWh warmte ongeveer twee tot vier keer zoveel stroom "
    "als de compressor, dus weinig ELK is beter.",
    "electric_power": "Het elektrisch vermogen dat de installatie nu opneemt, zoals de pomp het zelf berekent.",
    "meter_power": "Het elektrisch vermogen gemeten door de kWh-meter in de voeding van de warmtepomp.",
    "priority": "Waar de pomp nu mee bezig is: verwarmen, warm water maken, of niets. De pomp doet één ding tegelijk.",
    "heating_curve": "De stooklijn koppelt buitentemperatuur aan aanvoertemperatuur: hoe kouder buiten, hoe warmer "
    "het verwarmingswater. Bij NIBE stel je de helling (curve) en een verschuiving (offset) in. Te hoog kost "
    "stroom, te "
    "laag en het huis wordt niet warm.",
    "heating_offset": "De verschuiving (offset) schuift de hele stooklijn omhoog of omlaag: bij elke buitentemperatuur "
    "evenveel warmer of kouder water.",
    "supply_min": "De aanvoer gaat nooit onder deze grens, ook niet als de stooklijn bij zacht weer lager uitkomt.",
    "supply_max": "De aanvoer gaat nooit boven deze grens, ook niet bij strenge vorst. Beschermt bijvoorbeeld "
    "vloerverwarming tegen te heet water.",
    "room_temp": "Gemeten binnentemperatuur. Zegt of de stooklijn genoeg warmte levert.",
    "lift": "Lift: aanvoer min buitentemperatuur terwijl de compressor het huis verwarmt. Hoe kleiner het verschil "
    "dat de compressor moet overbruggen, hoe zuiniger hij werkt.",
    "defrost": "Rond het vriespunt bevriest de verdamper van het buitendeel. De pomp ontdooit hem door de kringloop "
    "kort om te keren: dan haalt hij warmte uit het verwarmingswater. Dat hoort erbij, maar kost energie.",
    "sg_ready": "SG Ready is een standaard waarmee een energiemanagementsysteem de pomp een seintje "
    "geeft via twee contacten (A en B): normaal, blokkeren, goedkope stroom (laagtarief) of overcapaciteit (stroom "
    "over, bijvoorbeeld van zonnepanelen). Bij goedkope stroom of overschot mag de pomp wat meer opwarmen.",
    "degree_days": "Graaddagen meten hoe koud het was: per dag de basistemperatuur (instelbaar, meestal 18 °C) min de "
    "gemiddelde buitentemperatuur, en 0 als het warmer was. Twee keer zoveel graaddagen betekent ongeveer twee keer "
    "zoveel warmtevraag.",
    "kwh_per_degree_day": "Elektra gedeeld door graaddagen: hoeveel stroom één graad kou kost. Daarmee kun je een "
    "koude "
    "en een zachte week eerlijk vergelijken; lager is zuiniger.",
    "compressor_run": "Een run is de tijd dat de compressor onafgebroken draait. Veel korte runs (pendelen) slijten de "
    "compressor en kosten rendement.",
    "dhw_charge_temp": "De temperatuur bij de voeler waarop de pomp het laden van de boiler regelt. Start en stop van "
    "een lading gaan over deze temperatuur, niet over boiler boven.",
    "dhw_mode": "De gekozen warmwaterstand op de pomp. Elke stand heeft een eigen start- en stoptemperatuur: een "
    "hogere stand geeft meer warm water, maar kost meer stroom.",
    "dhw_periodic": "Periodiek verhogen: de pomp warmt de boiler af en toe extra op, tegen legionella. Vaak helpt de "
    "bijverwarming daarbij, dus die ladingen kosten meer.",
    "dhw_charge": "Een lading is een keer dat de pomp de boiler opwarmt. De pomp start als de boiler onder de "
    "starttemperatuur zakt en stopt bij de stoptemperatuur.",
    "cop": "HeatZIE meet zelf geen warmte, alleen elektra en temperaturen. Houdt de pomp een energielog bij, dan "
    "toont Energie een geschatte COP uit dat log; hier staan maten per graaddag die ook zonder warmtemeting iets "
    "zeggen over hoe zuinig de installatie loopt.",
    "weather_expected": "HeatZIE trekt een lijn door de vergelijkingsdagen: verbruik per dag tegen de gemiddelde "
    "buitentemperatuur (de energiesignatuur). Op die lijn lees je af wat elke dag van nu had moeten kosten bij zijn "
    "eigen weer, als de installatie liep zoals toen. Gebruik je minder dan die verwachting, dan loopt hij zuiniger. "
    "Eerlijker dan per graaddag, omdat warm water en sluimerverbruik als vast deel meetellen in plaats van door de "
    "kou gedeeld te worden. Een schatting: zon, wind, bezoek en een andere wijziging tellen ook mee.",
    "estimated_cop": "COP = warmte gedeeld door elektra. Hier allebei volgens het energielog van de pomp zelf, "
    "zonder warmtemeter: een schatting om dagen en instellingen te vergelijken, geen gemeten rendement. Elektra is "
    "compressor plus bijverwarming.",
}


def intro(text: str, more: str | None = None) -> None:
    """A page's introduction: one to three sentences, with optional longer explanation behind a fold."""
    st.caption(text)
    if more:
        with st.expander("Meer uitleg", icon=":material/help:"):
            st.markdown(more)
