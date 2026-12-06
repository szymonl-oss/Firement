"""Infrastruktura techniczna Polski z OpenStreetMap: energetyka, paliwa i gaz, woda, drogi, kolej, lotniska i porty,
ratownictwo i zdrowie, obiekty wrażliwe, łączność.

Dwa etapy:
1. wyciąg z pełnego pliku PBF (filtr tagów w C++ + dopisanie węzłów/dróg, do których odwołują się obiekty)
   → raw/osm/infra.osm.pbf (~1–2% pierwotnego rozmiaru, liczony raz na nowy plik PBF);
2. przetworzenie wyciągu: punkty (węzły i środki obszarów), linie (drogi, kolej, linie WN, rurociągi, wały),
   obszary (powierzchnia zbiorników) → tabela `infra`; dla linii długość w komórkach H3 r6 → `infra_line_cell`.

Wzbogacenie: strefa zalewowa ISOK w miejscu obiektu (dla linii: km w strefie Q 10% i Q 1%), czas dojazdu
najbliższej jednostki PSP (`station_reach`), komórka siatki (gmina, powiat, KP PSP przez `grid_cell`).

To dane jawne i społecznościowe (OSM), nie urzędowy wykaz infrastruktury krytycznej (ten jest niejawny):
kompletność zależy od kategorii — dobrze zmapowane są linie WN, kolej, drogi, szpitale, zapory; słabiej
przepompownie, maszty i wały.
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from pathlib import Path

import h3
import numpy as np
import osmium
import pandas as pd
from shapely import wkb

from .. import db
from ..config import DATA_DIR, H3_GRID

log = logging.getLogger(__name__)

PBF = DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
EXTRACT = DATA_DIR / "raw" / "osm" / "infra.osm.pbf"
SAMPLE_KM = 0.1                     # próbkowanie linii (ISOK, komórki)

# rodzaj → (etykieta, sektor, geometria, waga krytyczności 1–3)
KINDS: dict[str, tuple[str, str, str, int]] = {
    "elektrownia": ("Elektrownia", "energetyka", "point", 3),
    "stacja_wn": ("Stacja elektroenergetyczna ≥ 110 kV", "energetyka", "point", 2),
    "linia_wn": ("Linia elektroenergetyczna ≥ 110 kV", "energetyka", "line", 2),
    "turbina_wiatrowa": ("Turbina wiatrowa", "energetyka", "point", 1),
    "gazociag": ("Gazociąg", "paliwa i gaz", "line", 2),
    "ropociag": ("Ropociąg / paliwociąg", "paliwa i gaz", "line", 2),
    "stacja_gazowa": ("Stacja gazowa (tłocznia, redukcyjna)", "paliwa i gaz", "point", 2),
    "baza_paliw": ("Rafineria / baza paliw", "paliwa i gaz", "point", 3),
    "stacja_paliw": ("Stacja paliw", "paliwa i gaz", "point", 1),
    "suw": ("Stacja uzdatniania / ujęcie wody", "woda", "point", 3),
    "oczyszczalnia": ("Oczyszczalnia ścieków", "woda", "point", 2),
    "wieza_cisnien": ("Wieża ciśnień", "woda", "point", 1),
    "przepompownia": ("Przepompownia", "woda", "point", 1),
    "zapora": ("Zapora", "woda", "point", 3),
    "jaz": ("Jaz", "woda", "point", 2),
    "wal": ("Wał przeciwpowodziowy", "woda", "line", 2),
    "zbiornik": ("Zbiornik retencyjny", "woda", "point", 2),
    "zbiornik_ppoz": ("Zbiornik przeciwpożarowy", "woda", "point", 2),
    "jezioro": ("Jezioro (≥ 1 km²)", "woda", "point", 1),
    "autostrada": ("Autostrada", "drogi", "line", 2),
    "droga_ekspresowa": ("Droga ekspresowa", "drogi", "line", 2),
    "droga_krajowa": ("Droga krajowa (trunk)", "drogi", "line", 2),
    "droga_glowna": ("Droga główna (krajowa / wojewódzka)", "drogi", "line", 1),
    "most_drogowy": ("Most / wiadukt drogowy", "drogi", "point", 2),
    "tunel": ("Tunel", "drogi", "point", 2),
    "wezel": ("Węzeł / zjazd z autostrady lub drogi ekspresowej", "drogi", "point", 1),
    "linia_kolejowa": ("Linia kolejowa", "kolej", "line", 2),
    "stacja_kolejowa": ("Stacja / przystanek kolejowy", "kolej", "point", 1),
    "most_kolejowy": ("Most / wiadukt kolejowy", "kolej", "point", 2),
    "lotnisko": ("Lotnisko", "lotniska i porty", "point", 2),
    "port": ("Port", "lotniska i porty", "point", 2),
    "szpital": ("Szpital", "ratownictwo i zdrowie", "point", 3),
    "pogotowie": ("Stacja pogotowia ratunkowego", "ratownictwo i zdrowie", "point", 2),
    "policja": ("Policja", "ratownictwo i zdrowie", "point", 1),
    "dps": ("Dom pomocy społecznej / opieki", "obiekty wrażliwe", "point", 3),
    "szkola": ("Szkoła", "obiekty wrażliwe", "point", 1),
    "przedszkole": ("Przedszkole", "obiekty wrażliwe", "point", 1),
    "maszt_telekom": ("Maszt / wieża telekomunikacyjna", "łączność", "point", 1),
    "wezel_telekom": ("Węzeł telekomunikacyjny / centrum danych", "łączność", "point", 2),
    "kopalnia": ("Kopalnia / odkrywka / szyb", "górnictwo", "point", 2),
    # etap K — obiekty ważne dla PSP (OSM + BDOT10k; katalog z kategoriami: data/obiekty_psp.json)
    "budynek_wysoki": ("Budynek ≥ 10 kondygnacji", "budynki wysokie", "point", 2),
    "budynek_wysokosciowy": ("Budynek ≥ 19 kondygnacji", "budynki wysokie", "point", 3),
    "obiekt_sakralny": ("Kościół / obiekt sakralny", "zgromadzenia ludzi", "point", 1),
    "kino_teatr": ("Kino / teatr / sala widowiskowa", "zgromadzenia ludzi", "point", 2),
    "klub_nocny": ("Klub nocny / dyskoteka", "zgromadzenia ludzi", "point", 2),
    "hala_stadion": ("Hala sportowa / stadion", "zgromadzenia ludzi", "point", 2),
    "centrum_handlowe": ("Centrum handlowe / dom towarowy", "zgromadzenia ludzi", "point", 2),
    "hotel": ("Hotel / obiekt noclegowy", "zgromadzenia ludzi", "point", 2),
    "uczelnia": ("Uczelnia", "zgromadzenia ludzi", "point", 1),
    "muzeum": ("Muzeum", "zgromadzenia ludzi", "point", 1),
    "dworzec_autobusowy": ("Dworzec autobusowy", "zgromadzenia ludzi", "point", 1),
    "zaklad_karny": ("Zakład karny / areszt", "obiekty wrażliwe", "point", 3),
    "placowka_opiekuncza": ("Dom dziecka / placówka opiekuńczo-wychowawcza", "obiekty wrażliwe", "point", 3),
    "stacja_lpg": ("Stacja paliw z LPG", "materiały niebezpieczne", "point", 2),
    "stacja_cng_lng": ("Stacja CNG / LNG / wodoru", "materiały niebezpieczne", "point", 2),
    "biogazownia": ("Biogazownia", "materiały niebezpieczne", "point", 2),
    "zbiornik_gazu": ("Zbiornik gazu / LPG", "materiały niebezpieczne", "point", 2),
    "zbiornik_paliw": ("Zbiornik paliw / oleju", "materiały niebezpieczne", "point", 2),
    "zbiornik_chemiczny": ("Zbiornik substancji chemicznej (chlor, kwas, amoniak…)", "materiały niebezpieczne", "point", 3),
    "skladowisko_odpadow": ("Składowisko odpadów", "materiały niebezpieczne", "point", 2),
    "zlomowisko": ("Złomowisko", "materiały niebezpieczne", "point", 1),
    "silos": ("Silos / elewator", "pożar i wybuch", "point", 2),
    "tartak": ("Tartak / zakład drzewny", "pożar i wybuch", "point", 2),
    "farma_pv": ("Farma fotowoltaiczna", "pożar i wybuch", "point", 1),
    "magazyn_energii": ("Magazyn energii (baterie)", "pożar i wybuch", "point", 2),
    "stacja_ladowania": ("Stacja ładowania pojazdów", "pożar i wybuch", "point", 1),
    "duzy_magazyn": ("Duży budynek magazynowy / produkcyjny", "pożar i wybuch", "point", 2),
    "zabytek": ("Zabytek (oznaczony w OSM)", "dziedzictwo", "point", 1),
    "drewniany_obiekt_sakralny": ("Drewniany kościół / kaplica", "dziedzictwo", "point", 3),
    # spoza OSM: wykazy GIOŚ (ingest/seveso.py)
    "seveso_zdr": ("Zakład dużego ryzyka (ZDR, Seveso)", "zakłady Seveso", "point", 3),
    "seveso_zzr": ("Zakład zwiększonego ryzyka (ZZR, Seveso)", "zakłady Seveso", "point", 2),
}
SECTORS = ["energetyka", "paliwa i gaz", "woda", "drogi", "kolej", "lotniska i porty", "ratownictwo i zdrowie",
           "obiekty wrażliwe", "łączność", "górnictwo", "zakłady Seveso", "budynki wysokie", "zgromadzenia ludzi",
           "materiały niebezpieczne", "pożar i wybuch", "dziedzictwo"]
MIN_AREA = {"zbiornik": 0.05, "jezioro": 1.0, "kopalnia": 0.05, "farma_pv": 0.01}      # km²
# obrys obszaru zostaje (kolumna `shape`) dla obiektów od tej powierzchni; mniejsze — tylko punkt
SHAPE_MIN_KM2 = 0.02
SHAPE_SIMPLIFY = 0.0001             # ~10 m
INDUSTRIAL_MAX_KM2 = 3.0            # tereny przemysłowe z OSM do obrysów zakładów Seveso (najmniejszy zawierający)
ATTRS = ("operator", "voltage", "plant:source", "plant:output:electricity", "generator:output:electricity", "capacity",
         "beds", "emergency", "electrified", "usage", "substance", "iata", "icao", "height", "maxspeed", "lanes",
         "highway", "railway", "bridge", "tunnel", "layer", "water", "dam:height", "website", "healthcare:speciality",
         "substation", "frequency", "cables", "circuits", "railway:traffic_mode", "gauge", "service", "resource",
         "aerodrome:type", "aeroway", "fuel:lpg", "fuel:cng", "fuel:lng", "fuel:h2", "content", "building:levels",
         "building:material", "heritage", "heritage:operator", "ref:nid", "historic", "denomination", "capacity:persons",
         "plant:method", "religion", "tourism", "leisure", "shop", "amenity", "craft", "landuse", "man_made")

# filtr wyciągu: (klucz, wartość) — wartości OR
FILTER_TAGS = [
    *[("power", v) for v in ("plant", "substation", "line", "generator")],
    *[("man_made", v) for v in ("pipeline", "water_works", "wastewater_plant", "water_tower", "pumping_station", "dyke",
                                "mast", "tower")],
    ("pipeline", "substation"), *[("industrial", v) for v in ("refinery", "oil", "fuel_depot", "port")],
    *[("amenity", v) for v in ("fuel", "hospital", "police", "nursing_home", "school", "kindergarten")],
    *[("waterway", v) for v in ("dam", "weir")], ("landuse", "reservoir"), ("landuse", "basin"), ("landuse", "port"),
    ("water", "reservoir"), ("water", "lake"), ("natural", "water"), ("harbour", "yes"),
    *[("highway", v) for v in ("motorway", "trunk", "primary", "secondary", "motorway_junction")],
    *[("railway", v) for v in ("rail", "station", "halt")], ("aeroway", "aerodrome"),
    ("emergency", "ambulance_station"), *[("social_facility", v) for v in ("nursing_home", "assisted_living")],
    ("telecom", "exchange"), ("telecom", "data_center"), ("building", "data_center"),
    ("landuse", "quarry"), ("industrial", "mine"), ("man_made", "mineshaft"), ("man_made", "adit"),
    ("landuse", "industrial"),
    # etap K — obiekty ważne dla PSP
    *[("amenity", v) for v in ("place_of_worship", "theatre", "cinema", "nightclub", "prison", "bus_station", "university",
                               "college", "charging_station", "events_venue", "conference_centre")],
    *[("tourism", v) for v in ("hotel", "motel", "hostel", "museum")], *[("leisure", v) for v in ("stadium", "sports_hall")],
    *[("shop", v) for v in ("mall", "department_store")], ("landuse", "landfill"), ("industrial", "scrap_yard"),
    ("industrial", "sawmill"), ("craft", "sawmill"), *[("man_made", v) for v in ("silo", "storage_tank", "bioreactor")],
    ("power", "storage"), *[("heritage", v) for v in ("1", "2", "3", "4", "5", "6", "7", "yes")],
]
_NUM = re.compile(r"\d+(?:\.\d+)?")


def kv(voltage: str | None) -> float:
    """Najwyższe napięcie [kV] z tagu voltage (V; wiele wartości po średniku)."""
    if not voltage:
        return 0.0
    vals = [float(x) for x in _NUM.findall(voltage.replace(",", "."))]
    return max(vals) / 1000 if vals else 0.0


def classify(t: dict, g: str) -> list[str]:
    """Rodzaje infrastruktury dla obiektu OSM. g: 'node' | 'way' (linia) | 'area' (obszar zamknięty)."""
    out: list[str] = []
    get = t.get
    pt = g in ("node", "area")
    p = get("power")
    if p == "plant" and pt:
        out.append("elektrownia")
    elif p == "substation" and pt and kv(get("voltage")) >= 110:
        out.append("stacja_wn")
    elif p == "line" and g == "way" and kv(get("voltage")) >= 110:
        out.append("linia_wn")
    elif p == "generator" and g == "node" and get("generator:source") == "wind":
        out.append("turbina_wiatrowa")
    mm = get("man_made")
    if mm == "pipeline" and g == "way":
        s = (get("substance") or get("type") or "").lower()
        if s in ("gas", "natural_gas", "cng", "lng"):
            out.append("gazociag")
        elif s in ("oil", "fuel", "petroleum", "diesel", "kerosene"):
            out.append("ropociag")
    if get("pipeline") == "substation" and pt:
        out.append("stacja_gazowa")
    if get("industrial") in ("refinery", "oil", "fuel_depot") and pt:
        out.append("baza_paliw")
    if get("amenity") == "fuel" and pt:
        out.append("stacja_paliw")
    if pt:
        out += {"water_works": ["suw"], "wastewater_plant": ["oczyszczalnia"], "water_tower": ["wieza_cisnien"],
                "pumping_station": ["przepompownia"]}.get(mm, [])
    ww = get("waterway")
    if ww == "dam":
        out.append("zapora")
    elif ww == "weir":
        out.append("jaz")
    if mm == "dyke" and g == "way":
        out.append("wal")
    if g == "area":
        if get("water") == "reservoir" or get("landuse") == "reservoir":
            out.append("zbiornik")
        elif get("natural") == "water" and get("water") in (None, "lake", "oxbow", "lagoon"):
            out.append("jezioro")
    hw = get("highway")
    if g == "way" and hw in ("motorway", "trunk", "primary"):
        ref = get("ref") or ""
        # w polskim OSM drogi ekspresowe dwujezdniowe mają zwykle highway=motorway — rozróżnia numer (A… / S…)
        if hw == "motorway" and not ref.startswith("S"):
            out.append("autostrada")
        elif hw in ("motorway", "trunk") and (ref.startswith("S") or get("motorroad") == "yes"):
            out.append("droga_ekspresowa")
        else:
            out.append("droga_krajowa" if hw == "trunk" else "droga_glowna")
    rw = get("railway")
    mainline = rw == "rail" and not get("service") and get("usage") not in ("military", "tourism")
    if g == "way" and mainline:
        out.append("linia_kolejowa")
    if g == "way" and get("bridge") not in (None, "no") and (hw in ("motorway", "trunk", "primary", "secondary") or mainline):
        out.append("most_kolejowy" if mainline else "most_drogowy")
    if g == "way" and get("tunnel") not in (None, "no", "culvert", "building_passage") and \
            (hw in ("motorway", "trunk", "primary", "secondary") or mainline):
        out.append("tunel")
    if hw == "motorway_junction" and g == "node":
        out.append("wezel")
    if rw in ("station", "halt") and pt and get("station") not in ("subway", "light_rail", "monorail") and get("train") != "no":
        out.append("stacja_kolejowa")
    if get("aeroway") == "aerodrome" and pt:
        out.append("lotnisko")
    if pt and (get("harbour") == "yes" or get("landuse") == "port" or get("industrial") == "port"):
        out.append("port")
    am = get("amenity")
    if pt:
        if am == "hospital":
            out.append("szpital")
        if get("emergency") == "ambulance_station":
            out.append("pogotowie")
        if am == "police":
            out.append("policja")
        if am == "nursing_home" or get("social_facility") in ("nursing_home", "assisted_living"):
            out.append("dps")
        if am == "school":
            out.append("szkola")
        if am == "kindergarten":
            out.append("przedszkole")
        if mm in ("mast", "tower") and (get("tower:type") == "communication" or
                                         any(k.startswith("communication:") and v == "yes" for k, v in t.items())):
            out.append("maszt_telekom")
        if get("telecom") in ("exchange", "data_center") or get("building") == "data_center":
            out.append("wezel_telekom")
    k_ = _psp_kinds(t, g)
    if k_:
        out += k_
    # górnictwo: odkrywki i kopalnie (obszary), szyby i sztolnie (punkty); bez nieczynnych
    if not (get("disused") == "yes" or get("abandoned") == "yes" or get("historic")):
        if g == "area" and (get("landuse") == "quarry" or get("industrial") == "mine"):
            out.append("kopalnia")
        elif g == "node" and (mm in ("mineshaft", "adit") or get("industrial") == "mine"):
            out.append("kopalnia")
    return list(dict.fromkeys(out))


GAS = {"gas", "lpg", "natural_gas", "propane", "butane", "biogas", "hydrogen", "lng", "cng", "methane"}
FUEL = {"oil", "fuel", "diesel", "petrol", "gasoline", "kerosene", "heating_oil", "crude_oil"}


def _psp_kinds(t: dict, g: str) -> list[str]:
    """Rodzaje z katalogu obiektów ważnych dla PSP (etap K). Tylko tagi OSM — bez zgadywania z nazw."""
    get = t.get
    pt = g in ("node", "area")
    if not pt or get("disused") == "yes" or get("abandoned") == "yes" or get("demolished"):
        return []
    out: list[str] = []
    am, mm, p = get("amenity"), get("man_made"), get("power")
    bld = g == "area" or bool(get("building"))
    if am == "fuel":
        if get("fuel:lpg") == "yes":
            out.append("stacja_lpg")
        if any(get(k) == "yes" for k in ("fuel:cng", "fuel:lng", "fuel:h2", "fuel:hydrogen")):
            out.append("stacja_cng_lng")
    if am == "place_of_worship" and (bld or get("name")):
        out.append("obiekt_sakralny")
        if (get("building:material") or get("material") or "") in ("wood", "timber"):
            out.append("drewniany_obiekt_sakralny")
    if am in ("theatre", "cinema", "events_venue", "conference_centre"):
        out.append("kino_teatr")
    if am == "nightclub":
        out.append("klub_nocny")
    if am == "prison":
        out.append("zaklad_karny")
    if am == "bus_station":
        out.append("dworzec_autobusowy")
    if am in ("university", "college"):
        out.append("uczelnia")
    if am == "charging_station":
        out.append("stacja_ladowania")
    tour = get("tourism")
    if tour in ("hotel", "motel", "hostel"):
        out.append("hotel")
    if tour == "museum":
        out.append("muzeum")
    if get("leisure") in ("stadium", "sports_hall"):
        out.append("hala_stadion")
    if get("shop") in ("mall", "department_store"):
        out.append("centrum_handlowe")
    if g == "area" and get("landuse") == "landfill":
        out.append("skladowisko_odpadow")
    if get("industrial") == "scrap_yard":
        out.append("zlomowisko")
    if mm == "silo":
        out.append("silos")
    if get("craft") == "sawmill" or get("industrial") == "sawmill":
        out.append("tartak")
    if mm == "storage_tank":
        c = (get("content") or get("substance") or "").lower()
        if c in GAS:
            out.append("zbiornik_gazu")
        elif c in FUEL:
            out.append("zbiornik_paliw")
    src = get("plant:source") or get("generator:source")
    if mm == "bioreactor" or (p == "plant" and src == "biogas"):
        out.append("biogazownia")
    if p == "plant" and src == "solar" and g == "area":
        out.append("farma_pv")
    if p == "storage" or (p == "plant" and src == "battery"):
        out.append("magazyn_energii")
    if get("heritage") and bld and get("historic") not in ("wayside_cross", "wayside_shrine", "memorial", "boundary_stone"):
        out.append("zabytek")
    return out


def crit(kind: str, t: dict) -> int:
    """Waga krytyczności: domyślna dla rodzaju, korekty dla dużych obiektów."""
    c = KINDS[kind][3]
    if kind == "stacja_wn" and kv(t.get("voltage")) >= 220:
        c = 3
    if kind == "elektrownia":
        out = t.get("plant:output:electricity") or ""
        mw = float(_NUM.findall(out)[0]) if _NUM.findall(out) else 0
        if "kw" in out.lower():
            mw /= 1000
        c = 3 if mw >= 50 or t.get("plant:source") in ("coal", "gas", "lignite", "hydro", "oil") else 2
    if kind == "szpital" and t.get("emergency") == "yes":
        c = 3
    if kind == "linia_wn" and kv(t.get("voltage")) >= 220:
        c = 3
    if kind == "lotnisko" and (t.get("iata") or t.get("aerodrome:type") == "international"):
        c = 3
    if kind == "most_drogowy" and t.get("highway") in ("motorway", "trunk"):
        c = 3
    if kind == "kopalnia" and (t.get("industrial") == "mine" or t.get("resource") in ("coal", "lignite", "copper", "salt")):
        c = 3
    return c


def hav_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * np.arcsin(np.sqrt(a))


def sample_line(coords: np.ndarray, step_km: float = SAMPLE_KM) -> np.ndarray:
    """Punkty co ~step_km wzdłuż linii (lon, lat) — środki odcinków o długości step_km; zwraca (m, 2)."""
    if len(coords) < 2:
        return coords[:, :2]
    seg = hav_km(coords[:-1, 1], coords[:-1, 0], coords[1:, 1], coords[1:, 0])
    cum = np.concatenate([[0], np.cumsum(seg)])
    total = cum[-1]
    if total <= 0:
        return coords[:1]
    n = max(1, int(round(total / step_km)))
    at = (np.arange(n) + 0.5) * total / n
    lon = np.interp(at, cum, coords[:, 0])
    lat = np.interp(at, cum, coords[:, 1])
    return np.column_stack([lon, lat])


# ------------------------------------------------------------------ etap 1: wyciąg
def extract(src: Path = PBF, dst: Path = EXTRACT) -> Path:
    tags = dst.with_suffix(".tags")
    sig = json.dumps(FILTER_TAGS)
    if dst.exists() and dst.stat().st_mtime > src.stat().st_mtime and tags.exists() and tags.read_text() == sig:
        return dst
    log.info("Wyciąg infrastruktury z %s …", src.name)
    flt = osmium.filter.TagFilter(*FILTER_TAGS)
    n = 0
    with osmium.BackReferenceWriter(str(dst), ref_src=str(src), overwrite=True) as w:
        for o in osmium.FileProcessor(str(src)).with_filter(flt):
            w.add(o)
            n += 1
    tags.write_text(sig)
    log.info("Wyciąg: %d obiektów, %.0f MB", n, dst.stat().st_size / 1e6)
    return dst


# ------------------------------------------------------------------ etap 2: przetworzenie
def _attrs(t: dict) -> dict:
    return {k: t[k] for k in ATTRS if k in t}


def read(path: Path = EXTRACT) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    """Zwraca (obiekty, geometrie linii {id: (n,2) lon/lat}). Obiekty z obszarów ≥ SHAPE_MIN_KM2 mają `shape`
    (shapely, uproszczony); tereny przemysłowe do obrysów Seveso — w `read.industrial` (lista (id, shapely))."""
    rows, lines = [], {}
    industrial: list[tuple[str, object]] = []
    wkbf = osmium.geom.WKBFactory()
    for o in osmium.FileProcessor(str(path)).with_locations().with_areas():
        if o.is_relation():
            continue
        t = {x.k: x.v for x in o.tags}
        if not t:
            continue
        if o.is_node():
            kinds = classify(t, "node")
            if kinds:
                lon, lat = o.location.lon, o.location.lat
                for k in kinds:
                    rows.append({"id": f"n{o.id}:{k}", "osm": f"node/{o.id}", "kind": k, "lat": lat, "lon": lon, "t": t})
        elif o.is_way():
            kinds = [k for k in classify(t, "way") if KINDS[k][2] == "line" or k in ("most_drogowy", "most_kolejowy", "tunel", "zapora", "jaz")]
            if not kinds:
                continue
            try:
                c = np.array([(n.lon, n.lat) for n in o.nodes], dtype=float)
            except osmium.InvalidLocationError:
                continue
            if len(c) < 2:
                continue
            length = float(hav_km(c[:-1, 1], c[:-1, 0], c[1:, 1], c[1:, 0]).sum())
            mid = sample_line(c, max(length, 1e-6))[0]
            for k in kinds:
                if KINDS[k][2] == "line":
                    lines[f"w{o.id}:{k}"] = c
                    rows.append({"id": f"w{o.id}:{k}", "osm": f"way/{o.id}", "kind": k, "lat": mid[1], "lon": mid[0],
                                 "length_km": length, "t": t})
                elif k in ("most_drogowy", "most_kolejowy", "tunel") and length < 0.015:
                    continue                                   # przepusty i kładki
                elif not o.is_closed():                        # zapora/jaz jako linia → punkt; zamknięte dają obszar
                    rows.append({"id": f"w{o.id}:{k}", "osm": f"way/{o.id}", "kind": k, "lat": mid[1], "lon": mid[0],
                                 "length_km": length, "t": t})
        elif o.is_area():
            kinds = [k for k in classify(t, "area") if KINDS[k][2] == "point"]
            if not kinds and t.get("landuse") == "industrial":
                try:
                    g = wkb.loads(wkbf.create_multipolygon(o), hex=True)
                except Exception:  # noqa: BLE001
                    continue
                if g.area * 111.32 ** 2 * math.cos(math.radians(g.centroid.y)) <= INDUSTRIAL_MAX_KM2:
                    industrial.append((f"{'w' if o.from_way() else 'r'}{o.orig_id()}",
                                       g.simplify(SHAPE_SIMPLIFY, preserve_topology=True)))
                continue
            if not kinds:
                continue
            try:
                g = wkb.loads(wkbf.create_multipolygon(o), hex=True)
            except Exception:  # noqa: BLE001 — uszkodzone wielokąty w OSM
                continue
            p = g.representative_point()
            area = g.area * 111.32 ** 2 * math.cos(math.radians(p.y))
            oid = f"{'w' if o.from_way() else 'r'}{o.orig_id()}"
            shape = g.simplify(SHAPE_SIMPLIFY, preserve_topology=True) if area >= SHAPE_MIN_KM2 else None
            for k in kinds:
                if area < MIN_AREA.get(k, 0):
                    continue
                rows.append({"id": f"{oid}:{k}", "osm": f"{'way' if o.from_way() else 'relation'}/{o.orig_id()}",
                             "kind": k, "lat": p.y, "lon": p.x, "area_km2": area, "t": t, "shape": shape})
    df = pd.DataFrame(rows)
    read.industrial = industrial
    log.info("Odczytano %d obiektów (%d z obrysem), %d linii, %d terenów przemysłowych", len(df),
             int(df["shape"].notna().sum()) if "shape" in df else 0, len(lines), len(industrial))
    return df, lines


def dedupe(df: pd.DataFrame) -> pd.DataFrame:
    """Ten sam obiekt jako węzeł i obszar (np. szpital): zostaje obszar, jeśli węzeł leży ≤ 150 m od niego
    albo wewnątrz jego obrysu (szyby na terenie kopalni, wieża kontroli na lotnisku)."""
    from shapely import STRtree, points as _points
    if "shape" in df:
        drop_in = []
        for k, g in df[df.kind.map(lambda k: KINDS[k][2] == "point")].groupby("kind"):
            shp = g[g["shape"].notna()]
            nodes = g[g.osm.str.startswith("node/")]
            if shp.empty or nodes.empty:
                continue
            tree = STRtree(list(shp["shape"]))
            pi, _ = tree.query(_points(nodes.lon.to_numpy(), nodes.lat.to_numpy()), predicate="within")
            drop_in += list(nodes.index[np.unique(pi)])
        df = df.drop(index=drop_in)
    pts = df[df.kind.map(lambda k: KINDS[k][2] == "point")]
    drop = []
    for k, g in pts.groupby("kind"):
        nodes, areas = g[g.osm.str.startswith("node/")], g[~g.osm.str.startswith("node/")]
        if nodes.empty or areas.empty:
            continue
        cell = defaultdict(list)
        for r in areas.itertuples():
            cell[h3.latlng_to_cell(r.lat, r.lon, 7)].append((r.lat, r.lon))
        for r in nodes.itertuples():
            c = h3.latlng_to_cell(r.lat, r.lon, 7)
            near = [p for cc in h3.grid_disk(c, 1) for p in cell.get(cc, [])]
            if near and min(hav_km(r.lat, r.lon, a, b) for a, b in near) <= 0.15:
                drop.append(r.Index)
    return df.drop(index=drop)


DDL = """
CREATE TABLE IF NOT EXISTS infra (
  id text PRIMARY KEY, osm text, kind text NOT NULL, sector text NOT NULL, name text, ref text, attrs jsonb,
  crit smallint, lat real, lon real, h3 text, length_km real, area_km2 real, isok smallint, km_q1 real, km_q10 real,
  t_psp real, geom geometry(Geometry, 4326));
CREATE INDEX IF NOT EXISTS infra_kind ON infra (kind);
CREATE INDEX IF NOT EXISTS infra_h3 ON infra (h3);
CREATE INDEX IF NOT EXISTS infra_geom ON infra USING gist (geom);
CREATE TABLE IF NOT EXISTS infra_line_cell (id text, h3 text, km real, km_q1 real, PRIMARY KEY (id, h3));
CREATE INDEX IF NOT EXISTS infra_line_cell_h3 ON infra_line_cell (h3);
ALTER TABLE infra ADD COLUMN IF NOT EXISTS shape geometry(MultiPolygon, 4326);
ALTER TABLE infra ADD COLUMN IF NOT EXISTS q1_frac real;
CREATE INDEX IF NOT EXISTS infra_shape ON infra USING gist (shape);
-- komórki r6 pokryte obrysem (ekspozycja dużych obiektów: jezioro, lotnisko, kopalnia leżą w wielu komórkach)
CREATE TABLE IF NOT EXISTS infra_area_cell (id text, h3 text, PRIMARY KEY (id, h3));
CREATE INDEX IF NOT EXISTS infra_area_cell_h3 ON infra_area_cell (h3);
-- tereny przemysłowe z OSM (≤ 3 km²) — obrysy zakładów Seveso
CREATE TABLE IF NOT EXISTS osm_industrial (id text PRIMARY KEY, geom geometry(MultiPolygon, 4326));
CREATE INDEX IF NOT EXISTS osm_industrial_geom ON osm_industrial USING gist (geom);
"""


ISOK_SAMPLES = 200


def shape_samples(g, n: int = ISOK_SAMPLES) -> np.ndarray:
    """Punkty (lon, lat) na regularnej siatce wewnątrz obrysu, najwyżej ~n; co najmniej punkt reprezentatywny."""
    from shapely import contains_xy
    x0, y0, x1, y1 = g.bounds
    k = max(2, int(math.sqrt(n * (x1 - x0) * (y1 - y0) / max(g.area, 1e-12))))
    xs, ys = np.meshgrid(np.linspace(x0, x1, k + 2)[1:-1], np.linspace(y0, y1, k + 2)[1:-1])
    xs, ys = xs.ravel(), ys.ravel()
    m = contains_xy(g, xs, ys)
    pts = np.column_stack([xs[m], ys[m]])[:n]
    if not len(pts):
        p = g.representative_point()
        pts = np.array([[p.x, p.y]])
    return pts


def shape_cells(g, res: int = H3_GRID) -> list[str]:
    """Komórki H3 pokryte obrysem (środek komórki w obrysie) + komórka punktu reprezentatywnego."""
    p = g.representative_point()
    out = {h3.latlng_to_cell(p.y, p.x, res)}
    try:
        out |= set(h3.geo_to_cells(g.__geo_interface__, res))
    except Exception:  # noqa: BLE001 — nietypowe wielokąty
        pass
    return sorted(out)


def _mwkt(g) -> str | None:
    from shapely import wkt as _w
    from shapely.geometry import MultiPolygon, Polygon
    if g is None or (isinstance(g, float) and math.isnan(g)) or g.is_empty:
        return None
    if isinstance(g, Polygon):
        g = MultiPolygon([g])
    return _w.dumps(g, rounding_precision=5)


def _isok_classes(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Klasa ISOK w punktach (0 brak, 1 Q 0,2%, 2 Q 1%, 3 Q 10%) — z kafli WMS (cache, brakujące pobiera)."""
    import httpx

    from ..config import HTTP_HEADERS
    from . import isok
    e, n = isok.TO_PL.transform(lon, lat)
    out = np.zeros(len(lat), dtype=np.uint8)
    ti, tj = np.floor(n / isok.SPAN).astype(int), np.floor(e / isok.SPAN).astype(int)
    keys = pd.DataFrame({"i": ti, "j": tj}).groupby(["i", "j"]).indices
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for (i, j), idx in keys.items():
            cls = isok._tile(client, int(i), int(j))
            if cls is not None:
                out[idx] = isok.lookup(cls, int(i), int(j), e[idx], n[idx])
    return out


def update() -> dict:
    db.execute(DDL)
    df, lines = read(extract())
    df = dedupe(df)
    t = df.pop("t")
    df["sector"] = df.kind.map(lambda k: KINDS[k][1])
    df["name"] = [x.get("name") or x.get("official_name") for x in t]
    df["ref"] = [x.get("ref") for x in t]
    df["attrs"] = [json.dumps(_attrs(x), ensure_ascii=False) for x in t]
    df["crit"] = [crit(k, x) for k, x in zip(df.kind, t)]
    df["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(df.lat, df.lon)]
    for c in ("length_km", "area_km2"):
        if c not in df:
            df[c] = np.nan

    # ISOK w punktach
    df["isok"] = _isok_classes(df.lat.to_numpy(), df.lon.to_numpy())
    # linie: próbki co 100 m → komórki r6 i ISOK
    ids, smp = [], []
    for lid, c in lines.items():
        s = sample_line(c)
        ids += [lid] * len(s)
        smp.append(s)
    s = np.vstack(smp) if smp else np.zeros((0, 2))
    lc = pd.DataFrame({"id": ids, "lon": s[:, 0], "lat": s[:, 1]})
    lc["cls"] = _isok_classes(lc.lat.to_numpy(), lc.lon.to_numpy())
    lc["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(lc.lat, lc.lon)]
    per = df.set_index("id").length_km
    lc["km"] = lc.id.map(per) / lc.groupby("id").id.transform("size")
    lc["km_q1"] = lc.km * (lc.cls >= 2)
    lc["km_q10"] = lc.km * (lc.cls == 3)
    agg = lc.groupby("id").agg(km_q1=("km_q1", "sum"), km_q10=("km_q10", "sum"), isok=("cls", "max"))
    df = df.set_index("id")
    df.loc[agg.index, ["km_q1", "km_q10"]] = agg[["km_q1", "km_q10"]].to_numpy()
    df.loc[agg.index, "isok"] = agg.isok.to_numpy()
    df = df.reset_index()
    cells = lc.groupby(["id", "h3"], as_index=False).agg(km=("km", "sum"), km_q1=("km_q1", "sum"))

    # geometria: punkty / linie (WKT)
    def wkt(r):
        c = lines.get(r.id)
        if c is not None:
            return "LINESTRING(" + ",".join(f"{x:.6f} {y:.6f}" for x, y in c) + ")"
        return f"POINT({r.lon:.6f} {r.lat:.6f})"
    df["wkt"] = [wkt(r) for r in df.itertuples()]

    # obrysy: ISOK z próbek wewnątrz (klasa max, udział w Q 1%), komórki r6 pokryte obrysem
    shapes = df[df["shape"].notna()] if "shape" in df else df.iloc[:0]
    df["shape_wkt"] = [_mwkt(g) for g in df["shape"]] if "shape" in df else None
    df["q1_frac"] = np.nan
    if len(shapes):
        sid, smp = [], []
        for r in shapes.itertuples():
            s_ = shape_samples(r.shape)
            sid += [r.id] * len(s_)
            smp.append(s_)
        sp = np.vstack(smp)
        ps = pd.DataFrame({"id": sid, "cls": _isok_classes(sp[:, 1], sp[:, 0])})
        ag = ps.groupby("id").agg(mx=("cls", "max"), q1=("cls", lambda c: float((c >= 2).mean())))
        df = df.set_index("id")
        df.loc[ag.index, "isok"] = np.maximum(df.loc[ag.index, "isok"].to_numpy(), ag.mx.to_numpy())
        df.loc[ag.index, "q1_frac"] = ag.q1.round(3).to_numpy()
        df = df.reset_index()
        acell = pd.DataFrame([(r.id, c) for r in shapes.itertuples() for c in shape_cells(r.shape)], columns=["id", "h3"])
    else:
        acell = pd.DataFrame(columns=["id", "h3"])

    db.execute("TRUNCATE infra; TRUNCATE infra_line_cell; TRUNCATE infra_area_cell; TRUNCATE osm_industrial")
    cols = ["id", "osm", "kind", "sector", "name", "ref", "attrs", "crit", "lat", "lon", "h3", "length_km", "area_km2",
            "isok", "km_q1", "km_q10", "q1_frac"]
    db.upsert_df(df[cols + ["wkt", "shape_wkt"]], "infra", key=["id"], columns=cols + ["wkt", "shape_wkt"],
                 geom_sql={"geom": "ST_GeomFromText(wkt, 4326)", "shape": "ST_Multi(ST_GeomFromText(shape_wkt, 4326))"})
    db.copy_df(cells, "infra_line_cell", ["id", "h3", "km", "km_q1"])
    db.copy_df(acell.drop_duplicates(), "infra_area_cell", ["id", "h3"])
    ind = getattr(read, "industrial", [])
    if ind:
        idf = pd.DataFrame({"id": [i for i, _ in ind], "wkt": [_mwkt(g) for _, g in ind]}).drop_duplicates("id")
        db.upsert_df(idf, "osm_industrial", key=["id"], columns=["id", "wkt"],
                     geom_sql={"geom": "ST_Multi(ST_GeomFromText(wkt, 4326))"})
    # dojazd najbliższej jednostki PSP (r6, Dijkstra z delta.coverage)
    db.execute("""UPDATE infra i SET t_psp = r.m FROM (
                    SELECT sr.h3, min(sr.minutes) m FROM station_reach sr JOIN fire_station f ON f.id = sr.station_id
                    WHERE f.kind = 'PSP' GROUP BY sr.h3) r WHERE r.h3 = i.h3""")
    try:
        from . import seveso
        seveso.load()
    except Exception as e:  # noqa: BLE001 — wykaz GIOŚ / geokoder niedostępny: reszta infrastruktury bez zmian
        log.warning("Seveso pominięte: %s", e)
    seveso_shapes()
    try:   # BDOT10k (rejestr budynków) — województwa z pobraną warstwą budynków (TRUNCATE wyżej usunął poprzednie)
        from . import bdot
        for woj in bdot.POWIATY:
            bdot.load(woj, download_missing=False)
    except Exception as e:  # noqa: BLE001
        log.warning("BDOT10k pominięte: %s", e)
    db.execute("ANALYZE infra")
    res = db.query_rows("""SELECT kind, count(*) n, round(sum(length_km)::numeric) km,
                                  count(*) FILTER (WHERE isok >= 2) q1 FROM infra GROUP BY 1 ORDER BY 1""")
    log.info("Infrastruktura: %s", res)
    return {r["kind"]: (r["n"], r["km"], r["q1"]) for r in res}


def seveso_shapes() -> int:
    """Zakład Seveso (punkt z wykazu GIOŚ) dostaje obrys najmniejszego terenu przemysłowego z OSM, w którym leży
    (≤ 3 km²) — przybliżony, oznaczony w atrybutach; komórki obrysu jak dla innych obszarów."""
    try:
        rows = db.query_rows("""
            UPDATE infra i SET shape = x.geom, area_km2 = round((ST_Area(x.geom::geography) / 1e6)::numeric, 3),
                   attrs = coalesce(i.attrs, '{}'::jsonb) || '{"shape_source": "teren przemysłowy z OSM (przybliżony)"}'
            FROM (SELECT DISTINCT ON (s.id) s.id, o.geom FROM infra s JOIN osm_industrial o ON ST_Contains(o.geom, s.geom)
                  WHERE s.kind LIKE 'seveso%' ORDER BY s.id, ST_Area(o.geom)) x
            WHERE i.id = x.id RETURNING i.id, ST_AsBinary(x.geom) g""")
    except Exception as e:  # noqa: BLE001
        log.warning("obrysy Seveso: %s", e)
        return 0
    if rows:
        cells = [(r["id"], c) for r in rows for c in shape_cells(wkb.loads(bytes(r["g"])))]
        db.execute("DELETE FROM infra_area_cell WHERE id LIKE %s", ("%seveso%",))
        db.copy_df(pd.DataFrame(cells, columns=["id", "h3"]).drop_duplicates(), "infra_area_cell", ["id", "h3"])
    log.info("Seveso: %d zakładów z obrysem terenu z OSM", len(rows))
    return len(rows)


OSM_SHAPE_DDL = ("CREATE TABLE IF NOT EXISTS osm_shape (id text PRIMARY KEY, geom geometry(MultiPolygon, 4326))",)
SMALL_SIMPLIFY = 0.00001            # ~1 m — obrys budynku / działki obiektu


def small_shapes(path: Path = EXTRACT) -> int:
    """Obrysy obiektów z OSM mniejszych niż SHAPE_MIN_KM2 (budynek szkoły, hotelu, mała elektrownia, stacja WN,
    oczyszczalnia): osobna tabela `osm_shape` z tymi samymi identyfikatorami co `infra` ({way|rel}:{rodzaj}).
    Na mapie obiektów PSP rysowane zamiast punktu, gdy obiekt nie ma obrysu terenu ani budynku z BDOT10k."""
    for q in OSM_SHAPE_DDL:
        db.execute(q)
    wkbf = osmium.geom.WKBFactory()
    rows = []
    for o in osmium.FileProcessor(str(path)).with_locations().with_areas():
        if not o.is_area():
            continue
        t = {x.k: x.v for x in o.tags}
        kinds = [k for k in classify(t, "area") if KINDS[k][2] == "point"] if t else []
        if not kinds:
            continue
        try:
            g = wkb.loads(wkbf.create_multipolygon(o), hex=True)
        except Exception:  # noqa: BLE001 — uszkodzone wielokąty w OSM
            continue
        area = g.area * 111.32 ** 2 * math.cos(math.radians(g.centroid.y))
        if area >= SHAPE_MIN_KM2:
            continue                                            # duże — już w infra.shape
        g = g.simplify(SMALL_SIMPLIFY, preserve_topology=True)
        oid = f"{'w' if o.from_way() else 'r'}{o.orig_id()}"
        rows += [(f"{oid}:{k}", _mwkt(g)) for k in kinds if area >= MIN_AREA.get(k, 0)]
    df = pd.DataFrame(rows, columns=["id", "wkt"]).dropna().drop_duplicates("id")
    db.execute("TRUNCATE osm_shape")
    n = db.upsert_df(df, "osm_shape", key=["id"], columns=["id", "wkt"],
                     geom_sql={"geom": "ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_GeomFromText(wkt, 4326)), 3))"})
    db.execute("DELETE FROM osm_shape WHERE geom IS NULL OR ST_IsEmpty(geom)")
    log.info("OSM: %d małych obrysów obiektów (< %.2f km²)", len(df), SHAPE_MIN_KM2)
    return n


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(small_shapes() if sys.argv[1:] == ["small-shapes"] else update())
