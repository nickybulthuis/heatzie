# Verbeterplan HeatZIE: efficiëntie, instellingen en historie

## Stand van uitvoering (12-12-2026)

| Fase | PR | Status |
|---|---|---|
| 0 fundament | #18 | Gedaan, behalve 0.2 (profiel verifiëren): wacht op de USB-registerexport na installatie van de pomp. |
| 1 instellingen-inzicht | #19 | Gedaan. |
| 2 efficiëntie | #20 | Gedaan, behalve "tijd op minimumfrequentie": de minimumfrequentie van de compressor volgt uit de export. |
| 3 echte meting | #21 | HomeWizard kWh-meter en vast tarief gedaan. Warmte en COP (3.2, 3.3) niet: er is geen warmtemeter. |
| 4 historie | #22 | Gedaan. Seizoen loopt van 1 juli tot 30 juni. |

Beslissingen van de gebruiker: HomeWizard kWh-meter (komt later), geen warmtemeter, boiler 280 L, vast tarief.
Nog in te vullen op de pagina Instellingen: boilerinhoud (280), vermogen per ELK-trap, stroomprijs.

Na installatie van de pomp: registerexport importeren (Registers → Registerexport pomp), adressen van de
nieuwe instellingsregisters (stooklijn 26, verschuiving 30, min/max aanvoer 34/38, periodiek verhogen 61/65/66)
controleren en op `verified: true` zetten.

Stand: 12-12-2026, op basis van `main` (a264895) plus de lopende wijziging rond de Huis-pagina
(stooklijnoordeel binnen vs. buiten, nog niet gecommit).

## 1. Wat er nu staat

| Laag | Huidige stand |
|---|---|
| Collector | Pollt alle gevonden registers elke 30 s; enum-registers en `aux_heater` gaan ook naar `changes` (exact log). Elk uur: events detecteren (compressorrun, boilerlading, geschatte ontdooiing) en downsamplen. |
| Opslag | `samples` (7 dagen ruw) → `samples_5m` (avg/min/max, 2 jaar); `changes`, `events` (2 jaar), `meta`. |
| Profielen | SMO S40: 31 registers, S2060-6: 16. **Geen enkel register `verified`.** Rollen `heating_curve`, `heating_offset`, `supply_min`, `supply_max` bestaan wel maar staan in geen profiel. Geen tellers voor energie (kWh) en geen debiet/warmte. |
| Pagina's | Nu, Huis, Graadminuten, Compressor, Stooklijn, Aanvoer/retour, Boiler, Ontdooien, SG Ready, Energie, Registers, Instellingen. Sterk in "wat gebeurt er"; per pagina een periodekiezer. |

De basis is goed: rollen, events die de week ruwe data overleven, en eerlijke labels (schatting, niet geverifieerd).
De gaten zitten vooral in drie dingen.

## 2. De belangrijkste gaten

1. **Instellingen hebben geen geschiedenis.** Boiler start/stop, graadminuten-startwaarde en (straks) stooklijn en
   verschuiving zijn gewone metingen: ze worden elke 30 s opnieuw opgeslagen en na een week tot 5-minutengemiddelden
   gemiddeld. Je kunt dus niet zien *wanneer* je iets veranderde, en ook niet wat het effect was. Dat is precies de
   vraag die je bij afstellen hebt ("werd het beter na stooklijn 7 → 6?").
2. **Efficiëntie is niet vergelijkbaar tussen dagen.** kWh en looptijd per dag hangen vooral af van het weer. Zonder
   normalisatie (graaddagen, energiesignatuur) zie je niet of een week zuinig was of alleen warm. Er is ook geen
   overzicht dat de signalen bundelt (pendelen, ELK-aandeel, aanvoertemperatuur, ontdooitijd, warm-water-aandeel).
3. **Historie is per pagina, kort en zwaar.** Energie haalt een jaar 5-minutendata op en rekent het per bezoek om.
   Er is geen dagtabel, geen vergelijking met vorige periode of vorig seizoen, en events/aggregaten verdwijnen na 2 jaar.

Daarnaast: de elektrameting komt uit het pompregister (`current_power`, niet geverifieerd) en de ELK telt alleen in
uren, niet in kWh. Een COP kan er (terecht) nog niet zijn: er is geen warmtebron.

## 3. Plan in fases

Elke stap is klein en los te leveren, met tests tegen de simulator.

### Fase 0: fundament (eerst, want de rest leunt erop)

| # | Stap | Waarom |
|---|---|---|
| 0.1 | Lopende Huis-wijziging afmaken en committen. | Schone basis. |
| 0.2 | **Profiel verifiëren tegen de eigen USB-registerexport** (registerpagina + import bestaan al): `verified: true` zetten, adressen corrigeren, en in de export zoeken naar stooklijn, verschuiving, min/max aanvoer, energielog/tellers (verbruikte en geleverde kWh per verwarming/warm water), legionella/periodiek verhogen, ELK-vermogen per trap, en een SG Ready-stand. | Alle analyses zijn zo goed als de registers. Geen adressen verzinnen: alleen uit export of M12676. |
| 0.3 | **Instellingen als soort register**: profielveld `kind: setting` (of groep `settings`). Settings worden net als states in `changes` gelogd, langzamer gepold (bijv. elke 10 min, plus bij opstarten) en niet meer elke 30 s als sample opgeslagen. | Basis voor fase 1; minder Modbus-verkeer. |
| 0.4 | **Dagtabel `daily`**: één rij per dag met kWh (totaal/warm water/verwarming), looptijd compressor en ELK, starts, ladingen, ontdooiingen, gemiddelde buiten/aanvoer/retour, graaddagen, en dekking (% van de dag met data). Gevuld door de collector bij het uurlijkse onderhoud, bewaard zonder einddatum. | Snelle jaargrafieken, vergelijkingen over seizoenen; overleeft de 2-jaarsgrens. |
| 0.5 | **Datadekking zichtbaar**: dagen met gaten (pomp offline, herstart) markeren in grafieken en tabellen. | Een kWh-dag met 4 uur gat is geen echte meting. |

### Fase 1: instellingen-inzicht

| # | Stap |
|---|---|
| 1.1 | Pagina **Instellingen-historie** (naam bijv. "Wijzigingen"): tijdlijn van elke gewijzigde instelling (oud → nieuw), uit het `changes`-log. |
| 1.2 | **Markeringen in alle tijdgrafieken**: een verticale lijn met label bij elke instellingswijziging (Stooklijn, Graadminuten, Boiler, Energie). |
| 1.3 | **Voor/na-vergelijking** per wijziging: N dagen ervoor tegen N dagen erna, genormaliseerd op graaddagen: kWh/graaddag, starts/dag, mediane runlengte, ELK-uren, gemiddelde aanvoer, binnentemperatuur (met Huis-sensoren). Met een duidelijke waarschuwing als het weer te verschillend was. |
| 1.4 | **Logboek**: eigen notities met datum ("radiatorkraan zolder open", "filter schoongemaakt") in de database, ook als markering in grafieken. |
| 1.5 | Stooklijn-pagina: de daadwerkelijke instellingen tonen zodra 0.2 de registers oplevert (code is er al), en het oordeel van de Huis-pagina koppelen aan de stooklijnhistorie. |

### Fase 2: efficiëntie zonder warmtemeting

Allemaal **indicatoren**, nooit als COP gepresenteerd.

| # | Stap |
|---|---|
| 2.1 | **Graaddagen** (basis instelbaar, standaard 18 °C; gewogen of ongewogen) per dag in de dagtabel; kWh per graaddag en compressoruren per graaddag als hoofdgetal op Energie. |
| 2.2 | **Energiesignatuur**: kWh/dag tegen buitentemperatuur met regressielijn. Helling = warmtevraag van het huis per K (inclusief rendement), snijpunt op stookgrens = warm water + sluimer. Afwijking van de lijn per week laat verslechtering of verbetering zien. |
| 2.3 | **ELK in kWh (schatting)**: actieve trappen × vermogen per trap (uit register of instelling). Daarmee ELK-aandeel in *energie* in plaats van alleen in tijd, apart voor verwarming, warm water en ontdooien. |
| 2.4 | **Temperatuurlift**: aanvoer − buiten, gewogen naar looptijd of kWh, per dag en per week. Lagere lift = efficiënter; goed te sturen met stooklijn en warmwatertemperatuur. |
| 2.5 | Nieuwe pagina **Overzicht** (of "Efficiëntie"): per week/maand de kerncijfers naast elkaar met trend t.o.v. vorige periode: kWh/graaddag, warm-water-aandeel, ELK-aandeel, pendelaandeel (< 10 min), starts per draaiuur, tijd op minimumfrequentie, ontdooitijd-aandeel, gemiddelde lift. Elk cijfer linkt naar zijn detailpagina. |
| 2.6 | **Boiler-efficiëntie**: kWh per lading en per K opwarming, stilstandsverlies in W (K/u × boilerinhoud, inhoud als instelling), legionella/periodiek-verhogen-ladingen herkennen en apart tellen, aandeel ELK in warmwater-kWh, en hoe vaak de compressor de stoptemperatuur niet haalt. |
| 2.7 | Graadminuten: tijd onder de ELK-drempel per dag, histogram, en hoe vaak de start-drempel gehaald wordt; koppelen aan de instellingshistorie. |

### Fase 3: echte meting (COP pas hier)

| # | Stap |
|---|---|
| 3.1 | **Externe kWh-meter via de bestaande MQTT-bron**: rollen `electric_power` en `electric_energy_total` uit een MQTT-topic (Shelly, HomeWizard via Node-RED, P1/DSMR). Snelste route: de MQTT-collector bestaat al. Tellers (kWh-totaal) gaan voor op integreren van vermogen. |
| 3.2 | **Warmte**: uit de export (energielog/geleverde energie) als de pomp het geeft, anders een warmtemeter via MQTT/Modbus, of een schatting uit debiet × ΔT als er een debietregister is. |
| 3.3 | **COP/SCOP-pagina**, alleen zichtbaar met een warmtebron (CLAUDE.md-regel), schatting altijd gelabeld: per dag, per week, tegen buitentemperatuur, apart voor verwarming en warm water, en seizoens-SCOP. |
| 3.4 | Optioneel **tarief**: vast of dynamisch (bijv. via MQTT uit Node-RED) → € per dag, per lading, en het effect van SG Ready (kWh en € per stand). |

### Fase 4: historisch inzicht

| # | Stap |
|---|---|
| 4.1 | **Periodevergelijking** op Overzicht en Energie: deze week/maand tegen vorige en tegen dezelfde periode vorig jaar, genormaliseerd op graaddagen. |
| 4.2 | **Seizoensrapport** (stookseizoen 1 sep - 31 mei of zelf te kiezen): totalen, kWh/graaddag, ELK, starts, ontdooiingen, belangrijkste instellingswijzigingen; te exporteren als CSV. |
| 4.3 | Langere periodekeuzes ("seizoen", "alles") op de pagina's die nu stoppen bij 30 dagen/1 jaar, gevoed door de dagtabel. |
| 4.4 | Bewaartermijn: dagtabel en `changes` van instellingen onbeperkt; events instelbaar. |

## 4. Volgorde en omvang (grof)

1. Fase 0 (0.1-0.5): eerst, ±3-4 PR's. 0.2 doe jij tegen de echte pomp; ik bouw wat de export oplevert in.
2. Fase 1.1-1.3: grootste winst voor "wat doen mijn instellingen", ±3 PR's.
3. Fase 2.1, 2.2, 2.5: efficiëntie vergelijkbaar maken, ±3 PR's. Daarna 2.3, 2.4, 2.6, 2.7.
4. Fase 3.1 zodra bekend is welke kWh-meter er is; 3.2-3.3 afhankelijk van wat de export geeft.
5. Fase 4 bouwt op de dagtabel en kan gaandeweg.

## 5. Open vragen

- Welke kWh-meter (P1, Shelly, HomeWizard, Modbus), en komt die al in Node-RED/MQTT binnen?
- Is er een warmtemeter, of geeft de energielog van de SMO S40 geleverde warmte? (Te zien in de export.)
- Firmwareversie SMO S40, en heb je de USB-registerexport al?
- Boilerinhoud en ELK-vermogen per trap (voor kWh-schattingen).
- Vast of dynamisch stroomtarief, en moet € erin?
- Graaddagen: basis 18 °C, gewogen (KNMI-stijl) of ongewogen?
