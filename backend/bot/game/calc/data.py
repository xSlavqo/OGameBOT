"""
Dane bazowe OGame: koszty poziomu 1, mnożniki, statki (prędkość, napęd, paliwo, ładownia).

Klucze = ID technologii z gry (te same co w eksporcie / obiektach planet).
`key` = nazwa jak w kalkulatorze ProxyForGame (do testów porównawczych).
"""

from __future__ import annotations

# id: (key, nazwa, (metal, kryształ, deuter, energia), mnożnik)
BUILDINGS: dict[int, tuple[str, str, tuple[int, int, int, int], float]] = {
    1: ("metal-mine", "Kopalnia metalu", (60, 15, 0, 0), 1.5),
    2: ("crystal-mine", "Kopalnia kryształu", (48, 24, 0, 0), 1.6),
    3: ("deut-synth", "Ekstraktor deuteru", (225, 75, 0, 0), 1.5),
    4: ("solar-plant", "Elektrownia słoneczna", (75, 30, 0, 0), 1.5),
    12: ("fusion-reactor", "Elektrownia fuzyjna", (900, 360, 180, 0), 1.8),
    14: ("robot-factory", "Fabryka robotów", (400, 120, 200, 0), 2),
    15: ("nanite-factory", "Fabryka nanitów", (1_000_000, 500_000, 100_000, 0), 2),
    21: ("shipyard", "Stocznia", (400, 200, 100, 0), 2),
    22: ("metal-storage", "Magazyn metalu", (1000, 0, 0, 0), 2),
    23: ("crystal-storage", "Magazyn kryształu", (1000, 500, 0, 0), 2),
    24: ("deuterium-tank", "Zbiornik deuteru", (1000, 1000, 0, 0), 2),
    31: ("research-lab", "Laboratorium badawcze", (200, 400, 200, 0), 2),
    33: ("terraformer", "Terraformer", (0, 50_000, 100_000, 1000), 2),
    34: ("alliance-depot", "Depozyt sojuszniczy", (20_000, 40_000, 0, 0), 2),
    36: ("spacedock", "Dok kosmiczny", (200, 0, 50, 50), 5),
    41: ("lunar-base", "Stacja księżycowa", (20_000, 40_000, 20_000, 0), 2),
    42: ("sensor-phalanx", "Falanga czujników", (20_000, 40_000, 20_000, 0), 2),
    43: ("jump-gate", "Teleporter", (2_000_000, 4_000_000, 2_000_000, 0), 2),
    44: ("missile-silo", "Silos rakietowy", (20_000, 20_000, 1000, 0), 2),
}

RESEARCH: dict[int, tuple[str, str, tuple[int, int, int, int], float]] = {
    106: ("esp-tech", "Technologia szpiegowska", (200, 1000, 200, 0), 2),
    108: ("comp-tech", "Technologia komputerowa", (0, 400, 600, 0), 2),
    109: ("weap-tech", "Technologia bojowa", (800, 200, 0, 0), 2),
    110: ("shield-tech", "Technologia ochronna", (200, 600, 0, 0), 2),
    111: ("armour-tech", "Opancerzenie", (1000, 0, 0, 0), 2),
    113: ("energy-tech", "Technologia energetyczna", (0, 800, 400, 0), 2),
    114: ("hyper-tech", "Technologia nadprzestrzenna", (0, 4000, 2000, 0), 2),
    115: ("comb-drive", "Napęd spalinowy", (400, 0, 600, 0), 2),
    117: ("imp-drive", "Napęd impulsowy", (2000, 4000, 600, 0), 2),
    118: ("hyper-drive", "Napęd nadprzestrzenny", (10_000, 20_000, 6000, 0), 2),
    120: ("laser-tech", "Technologia laserowa", (200, 100, 0, 0), 2),
    121: ("ion-tech", "Technologia jonowa", (1000, 300, 100, 0), 2),
    122: ("plasma-tech", "Technologia plazmowa", (2000, 4000, 1000, 0), 2),
    123: ("irn", "Międzygalaktyczna sieć badań", (240_000, 400_000, 160_000, 0), 2),
    124: ("astrophysics", "Astrofizyka", (4000, 8000, 4000, 0), 1.75),
    199: ("graviton", "Rozwój grawitonów", (0, 0, 0, 300_000), 3),
}

# Wymagania OGame: lab na planecie startu + poziomy innych badań.
# id: (lab, {id_badania: poziom})
RESEARCH_REQ: dict[int, tuple[int, dict[int, int]]] = {
    106: (3, {}),
    108: (1, {}),
    109: (4, {}),
    110: (6, {113: 3}),
    111: (2, {}),
    113: (1, {}),
    114: (7, {113: 5, 110: 5}),
    115: (1, {113: 1}),
    117: (2, {113: 1}),
    118: (7, {114: 3}),
    120: (1, {113: 2}),
    121: (4, {113: 4, 120: 5}),
    122: (4, {113: 8, 120: 10, 121: 5}),
    123: (10, {108: 8, 114: 8}),
    124: (3, {106: 4, 117: 3}),
    199: (12, {}),
}

# id: (key, nazwa, (metal, kryształ, deuter))
UNITS: dict[int, tuple[str, str, tuple[int, int, int]]] = {
    202: ("small-cargo", "Mały transporter", (2000, 2000, 0)),
    203: ("large-cargo", "Duży transporter", (6000, 6000, 0)),
    204: ("light-fighter", "Lekki myśliwiec", (3000, 1000, 0)),
    205: ("heavy-fighter", "Ciężki myśliwiec", (6000, 4000, 0)),
    206: ("cruiser", "Krążownik", (20_000, 7000, 2000)),
    207: ("battleship", "Okręt wojenny", (45_000, 15_000, 0)),
    208: ("colony-ship", "Statek kolonizacyjny", (10_000, 20_000, 10_000)),
    209: ("recycler", "Recykler", (10_000, 6000, 2000)),
    210: ("esp-probe", "Sonda szpiegowska", (0, 1000, 0)),
    211: ("bomber", "Bombowiec", (50_000, 25_000, 15_000)),
    212: ("solar-sat", "Satelita słoneczny", (0, 2000, 500)),
    213: ("destroyer", "Niszczyciel", (60_000, 50_000, 15_000)),
    214: ("death-star", "Gwiazda Śmierci", (5_000_000, 4_000_000, 1_000_000)),
    215: ("battlecruiser", "Pancernik", (30_000, 40_000, 15_000)),
    217: ("crawler", "Pełzacz", (2000, 2000, 1000)),
    218: ("reaper", "Rozpruwacz", (85_000, 55_000, 20_000)),
    219: ("pathfinder", "Pionier", (8000, 15_000, 8000)),
    401: ("rocket-launcher", "Wyrzutnia rakiet", (2000, 0, 0)),
    402: ("light-laser", "Lekkie działo laserowe", (1500, 500, 0)),
    403: ("heavy-laser", "Ciężkie działo laserowe", (6000, 2000, 0)),
    404: ("gauss-cannon", "Działo Gaussa", (20_000, 15_000, 2000)),
    405: ("ion-cannon", "Działo jonowe", (5000, 3000, 0)),
    406: ("plasma-turret", "Wyrzutnia plazmy", (50_000, 50_000, 30_000)),
    407: ("small-shield", "Mała powłoka ochronna", (10_000, 10_000, 0)),
    408: ("large-shield", "Duża powłoka ochronna", (50_000, 50_000, 0)),
    502: ("abm", "Przeciwrakieta", (8000, 0, 2000)),
    503: ("ipm", "Rakieta międzyplanetarna", (12_500, 2500, 10_000)),
}

# Napędy: (napęd, od jakiego poziomu tego napędu, prędkość bazowa, zużycie paliwa)
# Statek bierze najlepszy dostępny wiersz (ostatni spełniony).
COMBUSTION, IMPULSE, HYPERSPACE = "combustion", "impulse", "hyperspace"
DRIVE_BONUS = {COMBUSTION: 0.1, IMPULSE: 0.2, HYPERSPACE: 0.3}

SHIP_DRIVES: dict[int, list[tuple[str, int, int, int]]] = {
    202: [(COMBUSTION, 0, 5000, 10), (IMPULSE, 5, 10_000, 20)],
    203: [(COMBUSTION, 0, 7500, 50)],
    204: [(COMBUSTION, 0, 12_500, 20)],
    205: [(IMPULSE, 0, 10_000, 75)],
    206: [(IMPULSE, 0, 15_000, 300)],
    207: [(HYPERSPACE, 0, 10_000, 500)],
    208: [(IMPULSE, 0, 2500, 1000)],
    209: [(COMBUSTION, 0, 2000, 300), (IMPULSE, 17, 4000, 600), (HYPERSPACE, 15, 6000, 900)],
    210: [(COMBUSTION, 0, 100_000_000, 1)],
    211: [(IMPULSE, 0, 4000, 700), (HYPERSPACE, 8, 5000, 700)],
    213: [(HYPERSPACE, 0, 5000, 1000)],
    214: [(HYPERSPACE, 0, 100, 1)],
    215: [(HYPERSPACE, 0, 10_000, 250)],
    218: [(HYPERSPACE, 0, 7000, 1100)],
    219: [(HYPERSPACE, 0, 12_000, 300)],
}

SHIP_CARGO: dict[int, int] = {
    202: 5000, 203: 25_000, 204: 50, 205: 100, 206: 800, 207: 1500, 208: 7500,
    209: 20_000, 210: 0, 211: 500, 213: 2000, 214: 1_000_000, 215: 750, 218: 10_000, 219: 10_000,
}

CARGO_SHIPS = {202, 203}
COMBAT_SHIPS = {204, 205, 206, 207, 211, 213, 214, 215, 218}

ALL_ITEMS: dict[int, tuple[str, str]] = {
    **{i: (v[0], v[1]) for i, v in BUILDINGS.items()},
    **{i: (v[0], v[1]) for i, v in RESEARCH.items()},
    **{i: (v[0], v[1]) for i, v in UNITS.items()},
}
