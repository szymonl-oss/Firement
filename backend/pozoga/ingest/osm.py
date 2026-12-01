"""OpenStreetMap: remizy (PSP/OSP), zabudowa, drogi i linie kolejowe.

Jeden przebieg po pliku PBF (pyosmium, indeks lokalizacji węzłów w pamięci):
* fire_station — amenity=fire_station (węzły i obrysy budynków -> centroid),
* zabudowa — liczba budynków w komórkach H3 r9 (~0,1 km²) -> tabela building_cell,
* drogi / kolej — długość odcinków w komórkach H3 r6 (cechy antropogeniczne modelu).
"""
from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from pathlib import Path

import h3
import osmium
import pandas as pd

from .. import db
from ..config import DATA_DIR, H3_GRID

log = logging.getLogger(__name__)

H3_BUILD = 9
ROAD_TYPES = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
              "track", "service", "motorway_link", "trunk_link", "primary_link", "secondary_link"}


def _station_kind(tags) -> str:
    text = " ".join(filter(None, [tags.get("name"), tags.get("operator"), tags.get("official_name"),
                                  tags.get("fire_station:type")])).lower()
    if any(k in text for k in ("ochotnicz", "osp")) or tags.get("fire_station:type") == "volunteer":
        return "OSP"
    if any(k in text for k in ("państwow", "psp", "jrg", "jednostka ratowniczo", "komenda")):
        return "PSP"
    if tags.get("fire_station:type") in ("professional", "state"):
        return "PSP"
    return "inna"


def _hav_km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * (1 - math.cos((lon2 - lon1) * p)) / 2
    return 12742 * math.asin(math.sqrt(a))


class Handler(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.stations: list[dict] = []
        self.buildings: Counter = Counter()
        self.road_km: defaultdict = defaultdict(float)
        self.rail_km: defaultdict = defaultdict(float)
        self.n_ways = 0

    def node(self, n):
        if n.tags.get("amenity") == "fire_station":
            self.stations.append({"id": n.id, "name": n.tags.get("name"), "kind": _station_kind(n.tags),
                                  "lat": n.location.lat, "lon": n.location.lon})

    def way(self, w):
        tags = w.tags
        b = tags.get("building")
        hw = tags.get("highway")
        rw = tags.get("railway")
        fs = tags.get("amenity") == "fire_station"
        if not (b or hw in ROAD_TYPES or rw == "rail" or fs):
            return
        try:
            pts = [(n.lat, n.lon) for n in w.nodes if n.location.valid()]
        except osmium.InvalidLocationError:
            return
        if not pts:
            return
        if b or fs:
            lat = sum(p[0] for p in pts) / len(pts)
            lon = sum(p[1] for p in pts) / len(pts)
            if b:
                self.buildings[h3.latlng_to_cell(lat, lon, H3_BUILD)] += 1
            if fs:
                self.stations.append({"id": -w.id, "name": tags.get("name"), "kind": _station_kind(tags),
                                      "lat": lat, "lon": lon})
            return
        target = self.road_km if hw in ROAD_TYPES else self.rail_km
        for (a1, o1), (a2, o2) in zip(pts, pts[1:]):
            target[h3.latlng_to_cell((a1 + a2) / 2, (o1 + o2) / 2, H3_GRID)] += _hav_km(a1, o1, a2, o2)
        self.n_ways += 1
        if self.n_ways % 1_000_000 == 0:
            log.info("drogi/kolej: %d linii", self.n_ways)


def load(pbf: Path | None = None) -> dict:
    pbf = pbf or DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
    h = Handler()
    log.info("Przetwarzanie %s ...", pbf)
    h.apply_file(str(pbf), locations=True, idx="flex_mem")
    log.info("Remizy: %d, komórek z zabudową: %d", len(h.stations), len(h.buildings))

    # Remizy
    st = pd.DataFrame(h.stations).drop_duplicates("id")
    db.execute("TRUNCATE fire_station")
    db.upsert_df(st, "fire_station", key=["id"], columns=["id", "name", "kind", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})

    # Zabudowa w komórkach r9
    bc = pd.DataFrame(list(h.buildings.items()), columns=["h3", "n"])
    bc[["lat", "lon"]] = [h3.cell_to_latlng(c) for c in bc.h3]
    bc["h3_r6"] = [h3.cell_to_parent(c, H3_GRID) for c in bc.h3]
    db.execute("""CREATE TABLE IF NOT EXISTS building_cell (
        h3 text PRIMARY KEY, h3_r6 text, n int, forest_frac real, is_wui boolean,
        geom geometry(Point, 4326))""")
    db.execute("CREATE INDEX IF NOT EXISTS building_cell_geom_idx ON building_cell USING gist (geom)")
    db.execute("TRUNCATE building_cell")
    db.upsert_df(bc, "building_cell", key=["h3"], columns=["h3", "h3_r6", "n", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})

    # Drogi i kolej w komórkach r6 — zapis pośredni (siatka może jeszcze nie istnieć)
    roads = pd.DataFrame({"h3": list(h.road_km), "road_km": [round(v, 2) for v in h.road_km.values()]})
    rails = pd.DataFrame({"h3": list(h.rail_km), "rail_km": [round(v, 2) for v in h.rail_km.values()]})
    lines = roads.merge(rails, on="h3", how="outer").fillna(0)
    (DATA_DIR / "derived").mkdir(exist_ok=True)
    lines.to_parquet(DATA_DIR / "derived" / "osm_lines_r6.parquet")
    apply_lines()
    db.log_job("osm", len(st))
    return {"stations": len(st), "building_cells": len(bc), "line_cells": len(lines)}


def apply_lines() -> int:
    """Przenosi długości dróg/kolei do grid_cell (uruchamiane po zbudowaniu siatki)."""
    path = DATA_DIR / "derived" / "osm_lines_r6.parquet"
    if not path.exists():
        return 0
    lines = pd.read_parquet(path)
    db.execute("ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS rail_km real")
    db.execute("UPDATE grid_cell SET road_km = 0, rail_km = 0")
    return db.update_df(lines, "grid_cell", key="h3", columns=["road_km", "rail_km"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(load())
